"""The pages for users that step 9 changed (WP-234), read against the source: the settings file's page
(`documentation/settings-file.md`), Run Again, Edit and earlier versions in `chats.md`, a recipe for the New Agent and
its check in `recipes.md`, roots and a contained server's network switch in `mcp-client.md`, a host's changed
address in `hosts-and-providers.md`, `settings export` and `import` and `recipe run --folder` in `command-line.md`, and
what changed in `os-agent.md`, `desktop.md` and `data-and-upgrades.md`.

What the pages quote in bold from the window, a command or a dialog is a msgid of the template (`po/tureen.pot`, made
from the source by xgettext), or an instance of one, its placeholders filled; every bold span of the settings file's
page is that or one of the page's own few words of emphasis. Every setting key the pages name is in the registry; every
`tureen` line and option they give is the parser's; every number the source has as a constant is held to it; the
settings file's example passes the check an import gives a file (`settings_changes.read` and `check`) and, imported into
an empty store, does what the page says; the recipe for the New Agent passes `recipe.check` with the New Agent's tools
registered; and every relative link and heading anchor of every page under `documentation/` reaches a file and a
heading.

Headless: no `gi`. Nothing is started and nothing is written but the temporary database of `test_recipe`'s fixture."""
import argparse
import json
import re
import shlex
import unittest
from pathlib import Path

from src import image_bounds, search_reader, settings_changes, settings_file
from src.agent import recipe
from src.cli import main as cli, statuses
from src.cli import recipe as cli_recipe
from src.cli import settings as cli_settings
from src.engine.settings_import import MOST_WAITING
from src.import_words import details, title
from src.providers.registry import PROVIDERS
from src.settings_registry import default_registry
from test_recipe import Fixture
from tool_kit import KitTool, _object

ROOT = Path(__file__).resolve().parents[1]
DOCS = ROOT / 'documentation'
# The pages step 9 changed.
CHANGED = ('settings-file.md', 'README.md', 'chats.md', 'recipes.md', 'mcp-client.md', 'hosts-and-providers.md',
           'command-line.md', 'os-agent.md', 'desktop.md', 'data-and-upgrades.md')
# The pages that speak of carrying settings to another computer, each linking the settings file's page.
MOVING = ('README.md', 'data-and-upgrades.md', 'command-line.md', 'hosts-and-providers.md', 'mcp-client.md',
          'recipes.md')
# The words each page quotes in bold from the app, for what step 9 built.
QUOTED = {
    'chats.md': ('Run Again', 'Copy Answer', 'Edit', 'Cancel', 'Replace Turns?', 'Send Message',
                 'Editing a message. Send replaces its turn and every turn after it.',
                 'This turn has images: select a vision model to run it again.', '1 earlier version',
                 '2 earlier versions', 'Earlier Versions', 'Asked at', 'Close'),
    'recipes.md': ('Save Run as Recipe…', 'Save Task as Recipe…', 'New Agent', 'Working Folder', 'Further Folders',
                   'Run', 'Run Command', 'Contain commands', 'Hide the home folder from commands',
                   'Ask Before Writing', 'Changes', 'Finish Here',
                   'A run that worked in a folder is not saved as steps: a recipe’s fixed steps write no file and run '
                   'no command. Save Task as Recipe saves its task instead.',
                   'Choose a working folder: this recipe works in one of the granted folders.',
                   'Works in a folder you choose, with the agent’s file and command tools',
                   'The recipe’s check',
                   'The recipe’s check: Tureen runs it in the working folder once the model has answered, and the run '
                   'completes only when it passes.',
                   'The recipe’s check, run 1', 'The recipe’s check failed: … ended with exit status …',
                   'The recipe’s check did not run, so the run failed: …',
                   'The run reached the limit … before its recipe’s check could run, so the run failed.',
                   'When the run ends, runs this command in the folder: …',
                   'If it fails, the model is told and may fix the work, up to 2 times, before the run fails.'),
    'mcp-client.md': ('Tell This Server the Agent’s Folders', 'Network', 'Run in a Sandbox',
                      'While a call of an agent’s run with a working folder waits, the server may ask for the folders '
                      'that run works in, and is told their real paths. A server reached over HTTP is told them too, '
                      'and may be on another computer. A change takes effect when the server is next connected.',
                      'On: the server can reach the network, and services on this computer.',
                      'Off: the server cannot reach the network, nor services on this computer.'),
    'hosts-and-providers.md': ('Leave blank to keep the existing key.',
                               'Its address now names another server, so its saved API key was removed and is not '
                               'sent there. Edit this host to enter a key for the new address.'),
    'command-line.md': ('Changes', 'Applied', 'Run Again', 'Edit', 'The recipe’s check, run 1',
                        '3 changes wait for confirmation in Tureen’s window', 'The file changes nothing here.',
                        'It can run on a terminal, once each folder no grant holds is granted there for this run.'),
    'os-agent.md': ('Save Task as Recipe…',
                    'Allowing this change, once or for this run, also lets this run’s later changes of files in this '
                    'folder go through without asking, a commit among them, but not one that also reaches the '
                    'network, such as a pull.',
                    'The agent’s file tools ask every time before reading Tureen’s own data and settings inside it, '
                    'and never change them. Commands in the sandbox do not see them, and while the folder is not read '
                    'only, the sandbox runs no command in it.'),
    'data-and-upgrades.md': ('General',),
}
# The settings file's page's own words of emphasis, in bold, which are no label of the app's; every other bold span on
# that page is the app's.
EMPHASIS = {'A change to a server here switches it off', 'A folder', 'A host', 'A host of a type that needs an API key',
            'Allowed models', 'A new server arrives switched off, with no tool accepted', 'An import from elsewhere',
            'Applied at once:', 'A role', 'A rule', 'A rule that allows', 'A server', 'A server reached another way',
            'A server that keeps secret values', 'A setting', 'Closing the dialog', 'Each change is a row:',
            'Each row\'s switch is off to begin with.',
            'Environment values, headers, a server\'s sandbox folders and a folder\'s bound-back folders',
            'Every folder in the Flatpak:', 'Everything else waits for confirmation:', 'How long an import waits:',
            'It never holds a key or any other secret.', 'Nothing is removed.', 'Nothing of this computer\'s own.',
            'Secrets.', 'Secrets on arrival.', 'Studio'}
# What the pages no longer say of what step 9 built.
GONE = {'mcp-client.md': ('A server in a sandbox with the network off', 'The network stays on',
                          'Agent\'s Folders'),
        'os-agent.md': ('a Conductor run, a chat, a recipe and a program', 'The patterns also cover `.env.example`'),
        'recipes.md': ('never switches a tool on',),
        'command-line.md': ('`history list` and `show`, `settings`, `rules list`',)}
BOLD = re.compile(r'\*\*(.+?)\*\*')
BLOCK = re.compile(r'^```(\w+)(?: ([\w-]+))?\n(.*?)^```$', re.M | re.S)
LINK = re.compile(r'\[[^\]]*\]\(([^)\s]+)\)')
SPAN = re.compile(r'`(tureen [^`]+)`')
PLACEHOLDER = re.compile(r'\{[^{}]*\}')


def page(name: str) -> str:
    return (DOCS / name).read_text(encoding='utf-8')


def prose(name: str) -> str:
    """A page without its fenced blocks."""
    return BLOCK.sub('', page(name))


def section(name: str, heading: str) -> str:
    """A page's text under `heading` (a line of any level), to the next heading of that level or above."""
    found = re.search(rf'^(#+) {re.escape(heading)}\n', page(name), re.M)
    assert found is not None, (name, heading)
    rest = page(name)[found.end():]
    after = re.search(rf'^#{{1,{len(found.group(1))}}} ', rest, re.M)
    return rest[:after.start()] if after else rest


def blocks(name: str, language: str, role=None) -> list:
    return [text for found, said, text in BLOCK.findall(page(name))
            if found == language and (said or None) == role]


def table(text: str) -> list:
    """The rows of the first table in `text`, each a list of its cells, the header and rule left out."""
    rows = [line for line in text.splitlines() if line.startswith('|')]
    return [[cell.strip() for cell in row.strip().strip('|').split('|')] for row in rows[2:]]


def msgids() -> set:
    """Every msgid and msgid_plural of the template, joined as gettext joins them."""
    found, current, reading = set(), [], False
    for line in (ROOT / 'po' / 'tureen.pot').read_text(encoding='utf-8').splitlines():
        start = re.match(r'(msgid|msgid_plural) (".*")$', line)
        if start:
            if reading:
                found.add(''.join(part[1:-1] for part in current).replace('\\"', '"'))
            current, reading = [start.group(2)], True
        elif reading and line.startswith('"'):
            current.append(line)
        else:
            if reading:
                found.add(''.join(part[1:-1] for part in current).replace('\\"', '"'))
            reading = False
    return found


class Words:
    """The template's strings, and whether words a page quotes are one of them: as written; an instance of one, its
    placeholders filled (`8, was 12` of `{0}, was {1}`); one whose parts the page leaves out as `…`; or one whose last
    placeholder the page leaves for the text after it (`Asked at` of `Asked at {0}`)."""

    def __init__(self):
        self.ids = msgids()
        # A template whose own words are fewer than three letters (`{0}: {1}`, `{0} ({1})`) would take any words.
        self.templates = [(msgid, re.compile(''.join('.+' if PLACEHOLDER.fullmatch(part) else re.escape(part)
                                                      for part in re.split(r'(\{[^{}]*\})', msgid)), re.S))
                          for msgid in self.ids if PLACEHOLDER.search(msgid)
                          and len(re.findall(r'[^\W\d_]', PLACEHOLDER.sub('', msgid))) >= 3]

    def source(self, words: str) -> bool:
        if words in self.ids:
            return True
        if any(pattern.fullmatch(words) for _msgid, pattern in self.templates):
            return True
        if '…' in words and words.strip('…'):
            loose = re.compile('.*'.join(re.escape(part) for part in words.split('…')), re.S)
            if any(loose.fullmatch(msgid) for msgid, _pattern in self.templates):
                return True
        return any(msgid.endswith('}') and PLACEHOLDER.sub('', msgid[msgid.rindex('{'):]) == ''
                   and msgid[:msgid.rindex('{')].rstrip() == words for msgid, _pattern in self.templates)


def subcommands(parser) -> dict:
    for action in parser._actions:
        if isinstance(action, argparse._SubParsersAction):
            return dict(action.choices)
    return {}


def options(parser) -> set:
    return {name for action in parser._actions for name in action.option_strings}


def reached(words: list):
    """The parser `tureen WORDS` reaches through its commands, and the commands passed."""
    parser, path = cli.parser('0.0-test'), []
    for word in words:
        found = subcommands(parser).get(word)
        if found is None:
            break
        parser, path = found, path + [word]
    return parser, path


def command_lines(name: str) -> list:
    """Each `tureen` line of a page's `sh` blocks, a line continued with `\\` joined, that has no pipe or
    redirection."""
    made = []
    for language, _role, text in BLOCK.findall(page(name)):
        if language != 'sh':
            continue
        for line in text.replace('\\\n', ' ').splitlines():
            line = line.strip()
            if line.startswith('tureen ') and not re.search(r'[|<>]', line):
                made.append(line)
    return made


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

    def test_every_bold_span_of_the_settings_file_s_page_is_the_app_s_or_the_page_s_own_emphasis(self):
        spans = set(BOLD.findall(prose('settings-file.md')))
        for words in sorted(spans - EMPHASIS):
            with self.subTest(words=words):
                self.assertTrue(self.words.source(words) or self.words.source(words.rstrip(':')), words)
        for words in sorted(EMPHASIS):
            with self.subTest(emphasis=words):
                self.assertIn(words, spans)
                self.assertFalse(self.words.source(words), f'{words} is the app\'s: hold it as a label')

    def test_the_command_line_quotes_a_recipe_for_the_new_agent_s_refusals_from_its_command(self):
        text = page('command-line.md')
        for words in (cli_recipe.no_folder_words(), cli_recipe.not_granted_words()):
            with self.subTest(words=words):
                self.assertIn(f'**{words}**', text)

    def test_what_step_9_built_is_no_longer_said_to_be_missing(self):
        for name, said in GONE.items():
            for words in said:
                with self.subTest(page=name, words=words):
                    self.assertNotIn(words, page(name))


class SettingsTests(unittest.TestCase):
    def test_every_setting_key_the_pages_name_is_in_the_registry(self):
        registry = default_registry()
        prefixes = {descriptor.key.split('.')[0] for descriptor in registry if '.' in descriptor.key}
        for name in CHANGED:
            for key in set(re.findall(r'`([a-z_]+\.[a-z_]+)`', page(name))):
                if key.split('.')[0] in prefixes:
                    with self.subTest(page=name, key=key):
                        self.assertIn(key, registry)

    def test_the_settings_an_import_applies_at_once_are_those_whose_descriptor_says_so_by_their_labels(self):
        registry = default_registry()
        said = section('settings-file.md', 'Import')
        found = re.search(r'\*\*Applied at once:\*\*(.*?)\n', said)
        self.assertIsNotNone(found)
        named = re.findall(r'\*\*(.+?)\*\* \(`([a-z_.]+)`\)', found.group(1))  # type: ignore[union-attr]
        applied = sorted(descriptor.key for descriptor in registry if descriptor.imports == 'apply')
        self.assertEqual(sorted(key for _label, key in named), applied)
        for label, key in named:
            with self.subTest(key=key):
                self.assertEqual(label, registry.get(key).label())


class CommandTests(unittest.TestCase):
    def test_every_tureen_line_of_the_pages_blocks_parses(self):
        lines = [(name, line) for name in CHANGED for line in command_lines(name)]
        self.assertTrue(any('settings export' in line for _name, line in lines))
        self.assertTrue(any('settings import' in line for _name, line in lines))
        self.assertTrue(any('recipe run' in line and '--folder' in line for _name, line in lines))
        root = cli.parser('0.0-test')
        for name, line in lines:
            words = shlex.split(line)[1:]
            if words[0] not in subcommands(root):
                continue  # an address for the window, not a command
            with self.subTest(page=name, line=line):
                try:
                    cli.parser('0.0-test').parse_args(words)
                except cli.Stop as stop:
                    self.fail(f'{line}: status {stop.status}')

    def test_every_tureen_command_and_option_the_pages_name_is_the_parser_s(self):
        """Each `tureen …` the pages' text names, through the commands it names, its options those of the last;
        one that names no command (an address for the window, a placeholder) only by its options."""
        root = subcommands(cli.parser('0.0-test'))
        named = set()
        for name in CHANGED:
            for span in set(SPAN.findall(BLOCK.sub('', page(name)))):
                try:
                    words = shlex.split(span)[1:]
                except ValueError:
                    words = span.split()[1:]
                if not words or words[0] not in root and not words[0].startswith('-'):
                    continue
                with self.subTest(page=name, span=span):
                    parser, path = reached(words)
                    named.add(' '.join(path))
                    for word in words[len(path):]:
                        if re.match(r'--?[a-z]', word):
                            self.assertIn(word.split('=')[0], options(parser), span)
        self.assertLessEqual({'settings export', 'settings import', 'recipe run', 'history show', 'history export'},
                             named)

    def test_the_step_9_commands_have_the_options_the_pages_give(self):
        expected = {('settings', 'export'): {'-o', '--output'}, ('settings', 'import'): {'--json'},
                    ('recipe', 'run'): {'--folder', '--allow-folder', '--explain', '--var', '--yes'},
                    ('recipe', 'import'): {'--dry-run', '--json'}, ('recipe', 'export'): {'-o'}}
        for words, wanted in expected.items():
            with self.subTest(command=words):
                parser, path = reached(list(words))
                self.assertEqual(tuple(path), words)
                self.assertLessEqual(wanted, options(parser))
        # The options the settings file's page gives alone are those of its two commands.
        export, _path = reached(['settings', 'export'])
        importing, _path = reached(['settings', 'import'])
        given = set(re.findall(r'`(--?[a-z][a-z-]*)`', prose('settings-file.md')))
        self.assertEqual(given, {'-o', '--json'})
        self.assertLessEqual(given, options(export) | options(importing))
        self.assertIn(f'`{cli_settings.FILE_NAME}`', page('settings-file.md'))
        self.assertIn(f'`{cli_settings.FILE_NAME}`', page('command-line.md'))

    def test_the_settings_commands_statuses_are_the_source_s(self):
        rows = table(section('settings-file.md', 'From a terminal'))
        self.assertEqual([int(row[0]) for row in rows], [statuses.OK, statuses.USAGE, statuses.REFUSED])
        said = section('settings-file.md', 'From a terminal')
        self.assertIn(f'ends with {statuses.OK}; {statuses.FAILED} when the file could not be written; '
                      f'{statuses.USAGE} when `-o`', said)

    def test_the_recipe_run_statuses_are_the_source_s(self):
        said = section('command-line.md', 'recipe')
        rows = table(said[said.index('**Statuses.**'):])
        numbers = {int(row[0]) for row in rows}
        self.assertLessEqual({statuses.OK, statuses.FAILED, statuses.USAGE, statuses.REFUSED, statuses.LIMIT,
                              statuses.INTERRUPTED}, numbers)
        by_status = {int(row[0]): row[1] for row in rows}
        self.assertIn('check', by_status[statuses.FAILED])
        self.assertIn('--folder', by_status[statuses.USAGE])
        self.assertIn('folder no grant holds', by_status[statuses.REFUSED])


class NumberTests(unittest.TestCase):
    def test_the_pixel_bound_is_the_header_reader_s(self):
        found = re.search(r'more than (\d+) million pixels', page('desktop.md'))
        self.assertIsNotNone(found)
        self.assertEqual(int(found.group(1)) * 1_000_000, image_bounds.MOST_PIXELS)  # type: ignore[union-attr]

    def test_a_check_s_bounds_are_the_recipe_s(self):
        sizes = {row[0]: row[1] for row in table(section('recipes.md', 'Sizes'))}
        self.assertEqual(sizes["A check's command"], f'{recipe.MOST_COMMAND} characters, one line')
        self.assertEqual(sizes["A check's tries"], str(recipe.MOST_TRIES))
        said = section('recipes.md', 'The check')
        self.assertIn(f'is one line, at most {recipe.MOST_COMMAND} characters', said)
        self.assertIn(f'from 1 to {recipe.MOST_TRIES} and 1 without it', said)
        self.assertEqual(recipe.CHECK_FIELDS, ('command', 'tries'))

    def test_the_settings_file_s_limits_are_the_import_s(self):
        text = page('settings-file.md')
        self.assertEqual(settings_changes.MOST_BYTES, 1024 * 1024)
        self.assertIn('larger than 1 MiB', text)
        self.assertNotRegex(text, r'\d+ (KiB|MB|bytes)')
        for most, words in ((settings_changes.MOST_ENTRIES, 'entries in one member'),
                            (settings_changes.MOST_MODELS, 'models in one allowed list'),
                            (settings_changes.MOST_ITEMS, 'items in a list inside an entry')):
            with self.subTest(words=words):
                self.assertIn(f'more than {most:,} {words}', text)
        self.assertIn(f'At most {MOST_WAITING} imports wait at once.', text)

    def test_the_schema_version_and_the_backup_s_name_are_the_database_s(self):
        text = page('data-and-upgrades.md')
        version = search_reader.SCHEMA_VERSION
        self.assertIn(f'database schema version {version}.', text)
        self.assertIn(f'`tureen.db.pre-v{version}-<timestamp>.bak`', text)
        rows = table(section('data-and-upgrades.md', 'Schema history'))
        self.assertEqual(int(rows[-1][0]), version)
        self.assertIn('Adds what each skill Tureen installed was', rows[-1][1])
        self.assertIn('Adds what each granted folder keeps of skills by name', rows[-2][1])
        self.assertEqual(int(rows[-2][0]), version - 1)
        self.assertIn('is offered the skills of its project', rows[-3][1])
        self.assertEqual(int(rows[-3][0]), version - 2)
        self.assertIn('Adds what you said of each skill', rows[-4][1])
        self.assertEqual(int(rows[-4][0]), version - 3)
        self.assertIn('Adds the planner role, bound to no model', rows[-5][1])
        self.assertEqual(int(rows[-5][0]), version - 4)
        self.assertIn("Adds each session's approval of its plan", rows[-6][1])
        self.assertEqual(int(rows[-6][0]), version - 5)
        self.assertIn('Adds saved agents', rows[-7][1])
        self.assertEqual(int(rows[-7][0]), version - 6)
        self.assertIn('Marks each agent session and unsent agent draft that named neither its tools nor its kind',
                      rows[-8][1])
        self.assertEqual(int(rows[-8][0]), version - 7)
        self.assertIn("each granted folder's choice of whether an agent's run in it reads its AGENTS.md file", rows[-9][1])
        self.assertIn('Ask for every folder kept before', rows[-9][1])
        self.assertEqual(int(rows[-9][0]), version - 8)


class SettingsFileExampleTests(unittest.TestCase):
    """The page's example, as an import reads it, and imported into a store that holds nothing."""

    def document(self) -> dict:
        texts = blocks('settings-file.md', 'json', 'settings-file')
        self.assertEqual(len(texts), 1)
        return settings_changes.read(texts[0].encode('utf-8'))  # the size, UTF-8, JSON, the schema, the version

    def test_the_example_passes_the_check_an_import_gives_a_file(self):
        made = self.document()
        settings_file.check(made)
        settings_changes.check(made, default_registry())
        self.assertEqual(list(made), ['format', 'version', 'exported', 'tureen', *settings_file.MEMBERS])
        self.assertEqual((made['format'], made['version']), (settings_file.FORMAT, settings_file.VERSION))
        # As an export writes it: every field of a server, and a secret only as its marker.
        server, = made['mcpServers']
        self.assertEqual(set(server), set(settings_file.SERVER_FIELDS))
        self.assertEqual(server['headers'], {'Authorization': settings_file.SECRET})
        self.assertEqual(made['hosts'][1]['apiKey'], settings_file.SECRET)
        self.assertEqual([entry['profile'] for entry in made['allowedModels']], list(settings_file.PROFILES))
        # Made-up names and addresses alone.
        for host in made['hosts']:
            self.assertTrue(host['url'].split('/')[2].split(':')[0].endswith('example.org'), host['url'])

    def test_imported_into_an_empty_store_it_applies_one_switch_and_the_rest_waits_as_the_page_says(self):
        registry = default_registry()
        held = settings_changes.Held(
            settings=[], rules=[], allowed={}, roles=[], hosts=[], servers=[], folders=[],
            types={kind: {'requiresKey': bool(cls.requires_key), 'keyOptional': bool(cls.key_optional)}
                   for kind, cls in PROVIDERS.items()})
        plan = settings_changes.plan(self.document(), registry, held, lambda path: (path, None))
        self.assertEqual([entry['key'] for entry in plan.apply], ['notify.reply_finished'])
        text = page('settings-file.md')
        self.assertIn('`notify.reply_finished` is applied at once', text)
        titles = {title(change.public(), registry): details(change.public(), registry) for change in plan.changes}
        for said in ('Set Maximum turns (limits.max_turns) for commands', 'Add the host Lab Box (ollama)',
                     'Grant the folder /home/you/notes'):
            with self.subTest(title=said):
                self.assertIn(said, titles)
                self.assertIn(f'**{said}**', text)
        self.assertIn('8, was 12', titles['Set Maximum turns (limits.max_turns) for commands'])
        self.assertIn('**8, was 12**', text)
        studio = titles['Add the host Studio (lmstudio)']
        self.assertIn('Its API key is not in the file: edit the host to enter it.', studio)
        self.assertTrue(all(change.importable for change in plan.changes))
        server = next(change for change in plan.changes if change.kind == 'server')
        self.assertNotIn('isEnabled', server.becomes)  # a server added arrives off


class OsTool(KitTool):
    """Stands for one of the New Agent's tools, under the source `os`."""
    description = 'An OS tool.'
    input_schema = _object({'path': {'type': 'string'}}, [])


def os_tools(names) -> list:
    return [type(f'Os_{name}', (OsTool,), {'name': name, 'title': name})() for name in names]


class RecipeExampleTests(Fixture):
    """The recipe for the New Agent on the recipes' page, checked as a window's import checks it, the New Agent's
    tools registered."""

    def document(self) -> dict:
        texts = blocks('recipes.md', 'json', 'agent')
        self.assertEqual(len(texts), 1)
        return json.loads(texts[0])

    def test_the_recipe_for_the_new_agent_passes_the_checks_with_its_check(self):
        made = self.document()
        self.tools.register('os', os_tools(made['tools']))
        self.assertEqual(self.found(made), [])
        self.assertTrue(recipe.works_in_folder(made))
        self.assertEqual(recipe.check_of(made), made['check'])
        self.assertIn(recipe.SHELL, made['tools'])
        # The field shown alone on the page is the example's.
        snippets = [json.loads('{' + text + '}') for text in blocks('recipes.md', 'json')
                    if text.lstrip().startswith('"check"')]
        self.assertEqual(snippets, [{'check': made['check']}])
        # And its command line names it.
        lines = [line for line in command_lines('recipes.md') + command_lines('command-line.md')
                 if made['name'] in line]
        self.assertTrue(lines)
        for line in lines:
            self.assertIn('--folder', shlex.split(line))
        self.assertIn(f'`tureen recipe run "{made["name"]}"', page('recipes.md'))

    def test_without_the_shell_or_with_steps_or_a_folder_it_is_refused_as_the_page_says(self):
        made = self.document()
        self.tools.register('os', os_tools(made['tools']))
        fields = lambda document: {item['field'] for item in self.found(document)}  # noqa: E731
        self.assertIn('check', fields(dict(made, tools=[name for name in made['tools'] if name != 'shell'])))
        self.assertIn('folder', fields(dict(made, folder='/home/you/projects/site')))
        self.assertIn('check', fields(dict(made, preset='conductor', tools=None)))
        self.assertIn('check.command', fields(dict(made, check={'command': 'git commit -am done'})))
        self.assertIn('check.tries', fields(dict(made, check=dict(made['check'], tries=recipe.MOST_TRIES + 1))))

    def test_the_page_s_other_examples_still_pass_the_checks(self):
        for text in blocks('recipes.md', 'json'):
            if text.lstrip().startswith('{'):
                with self.subTest(name=json.loads(text)['name']):
                    self.assertEqual(recipe.check(json.loads(text)), [])
        self.assertEqual(recipe.check(self.document()), [])


def slug(heading: str) -> str:
    """The anchor GitHub gives a heading: lower case, its marks but hyphens and underscores dropped, spaces as
    hyphens."""
    plain = re.sub(r'[`*]', '', heading).strip().lower()
    return re.sub(r'[^\w\- ]', '', plain).replace(' ', '-')


def anchors(path: Path) -> set:
    return {slug(line.lstrip('#')) for line in BLOCK.sub('', path.read_text(encoding='utf-8')).splitlines()
            if re.match(r'#+ ', line)}


class LinkTests(unittest.TestCase):
    def test_the_index_links_the_settings_file_s_page_and_the_pages_that_move_settings_link_it(self):
        for name in MOVING:
            with self.subTest(page=name):
                self.assertIn('(settings-file.md', page(name))

    def test_every_relative_link_of_every_page_reaches_a_file_and_a_heading(self):
        pages = sorted(DOCS.glob('*.md'))
        self.assertIn(DOCS / 'settings-file.md', pages)
        self.assertIn(DOCS / 'model-updates.md', pages)
        for path in pages:
            for target in LINK.findall(BLOCK.sub('', path.read_text(encoding='utf-8'))):
                if re.match(r'[a-z]+:', target):
                    continue
                with self.subTest(page=path.name, link=target):
                    where, _hash, anchor = target.partition('#')
                    found = (path.parent / where).resolve() if where else path
                    self.assertTrue(found.exists(), found)
                    if anchor and found.suffix == '.md':
                        self.assertIn(anchor, anchors(found))


if __name__ == '__main__':
    unittest.main()
