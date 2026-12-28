"""The New Agent's page for users (`documentation/os-agent.md`, step 7, WP-189), read back against Tureen.

The page's first example is run as the page says, in a scratch folder: the folder `~/notes` is made under the test's
own home folder (`test_cli_commands`' temporary `HOME`), holding the file whose lines the page's `read` shows and the
folder its `ls` shows, granted as the Folders page grants it (`folders/add` from a window, at "Ask Before Writing")
in a daemon of the tests' own (`daemon_child.py --app`, its keys in memory, no model); then each command of the page's
example blocks, its `~` expanded as a shell expands it, is run as `tureen` in this process with no terminal, and
prints what the page shows, with the test's home folder where the page has `/home/you`. No model is asked.

The rest is read against the source: every command line the page shows parses as `tureen` or is the Flatpak's
override as the source writes it; the tools' table names the OS tools; the settings' table gives each setting's own
label and default; the words the page quotes from the app are its msgids; what each tool gives a model by its context
is what the tools' own helpers give (step 12, WP-281), and none of the fixed figures the page gave before is left; and
every relative link of the pages step 7 changed reaches a file and a heading."""
import io
import os
import re
import shlex
import shutil
import sys
import unittest
from pathlib import Path
from unittest.mock import patch

from src import flatpak
from src.agent import context as contexts
from src.cli import main as cli, statuses
from src.settings_registry import DEFAULT_NETWORK_PORTS, default_registry
from src.tools import os as os_tools
from src.tools import runner, web
from src.tools.types import ToolContext, reading_bytes, scaled
from test_cli_commands import ROOT, VERSION, Case, setUpModule, tearDownModule  # noqa: F401

DOCS = ROOT / 'documentation'
PAGE = DOCS / 'os-agent.md'
# The pages step 7 brought up to date, whose links are checked.
CHANGED = ('os-agent.md', 'README.md', 'agents.md', 'mcp-server.md', 'mcp-client.md', 'command-line.md',
           'data-and-upgrades.md')
# A fenced block: its language, a word after it, and its text.
BLOCK = re.compile(r'^```(\w+)(?: (\w+))?\n(.*?)^```$', re.M | re.S)
# What the page said of the file tools' figures before they followed the model (step 12, WP-279).
FIXED = ('gives at most 500 lines or 32 KiB a call', '`ls` and `find` give 1,000 entries', '`grep` 200 matching lines',
         'the last 200 lines or 16 KiB', 'which `read` pages')
# The contexts the page's table of what a tool gives a model names, by its first cell.
CONTEXTS = {'8,192 tokens': 8192, '32,768 tokens': 32768, '131,072 tokens': 131072, '262,144 tokens and more': 262144,
            'Not known': None}
# The home folder the page's example shows.
SHOWN_HOME = '/home/you'
LINK = re.compile(r'\[[^\]]*\]\(([^)\s]+)\)')


def text() -> str:
    return PAGE.read_text(encoding='utf-8')


def blocks(language: str, role=None) -> list:
    """The text of each fenced block of the page in `language`, with `role` after it or none."""
    return [found_text for found, said, found_text in BLOCK.findall(text())
            if found == language and (said or None) == role]


def section(heading: str) -> str:
    """The page's text under `heading` (a `##` or `###` line), to the next heading of any level."""
    found = re.search(rf'^#+ {re.escape(heading)}\n(.*?)(?=^#+ |\Z)', text(), re.M | re.S)
    assert found is not None, heading
    return found.group(1)


def table(heading: str) -> list:
    """The rows of the first table under `heading`, each a list of its cells, the header and rule left out."""
    rows = [line for line in section(heading).splitlines() if line.startswith('|')]
    return [[cell.strip() for cell in row.strip('|').split('|')] for row in rows[2:]]


def msgids() -> set:
    """Every msgid of the template, joined as gettext joins it."""
    found, current, reading = set(), [], False
    for line in (ROOT / 'po' / 'tureen.pot').read_text(encoding='utf-8').splitlines():
        if line.startswith('msgid '):
            current, reading = [line[6:]], True
        elif reading and line.startswith('"'):
            current.append(line)
        else:
            if reading:
                found.add(''.join(part[1:-1] for part in current).replace('\\"', '"'))
            reading = False
    return found


def slug(heading: str) -> str:
    """The anchor GitHub gives a heading: lower case, its marks but hyphens and underscores dropped, spaces as
    hyphens."""
    plain = re.sub(r'[`*]', '', heading).strip().lower()
    return re.sub(r'[^\w\- ]', '', plain).replace(' ', '-')


def anchors(path: Path) -> set:
    return {slug(line.lstrip('#')) for line in path.read_text(encoding='utf-8').splitlines()
            if re.match(r'#+ ', line)}


class ExampleTests(Case):
    """The page's first example, in a folder the test made under its own home folder, granted as the page says."""

    def setUp(self):
        super().setUp()
        self.home = os.path.realpath(os.environ['HOME'])
        self.notes = os.path.join(self.home, 'notes')
        os.makedirs(os.path.join(self.notes, 'drafts'))
        self.addCleanup(shutil.rmtree, self.notes, True)

    def tureen(self, *argv, out=None):
        """`tureen ARGV` in this process, its standard input empty: no terminal to ask on."""
        with patch.object(sys, 'stdin', io.TextIOWrapper(io.BytesIO(b''), encoding='utf-8')):
            return super().tureen(*argv, out=out)

    def test_the_first_example_lists_and_reads_the_granted_folder_as_the_page_shows(self):
        commands, shown = blocks('sh', 'example'), blocks('text', 'output')
        self.assertEqual(len(commands), len(shown))
        self.assertGreaterEqual(len(commands), 1)
        # The file the page's read shows whole, made with what it shows after its heading line.
        read, = [each for each in shown if ' — all ' in each.splitlines()[0]]
        content = read.split('\n\n', 1)[1]
        self.assertTrue(content.strip())
        Path(self.notes, 'ideas.md').write_text(content, encoding='utf-8')
        # Granted as the Folders page grants it: the path chosen, shown as it is, at Ask Before Writing.
        granted = self.client().add_folder({'path': self.notes, 'shown': self.notes, 'trust': 'ask'})
        self.assertEqual((granted['path'], granted['trust']), (self.notes, 'ask'))

        for command, output in zip(commands, shown):
            with self.subTest(command=command.strip()):
                argv = [os.path.expanduser(word) if word.startswith('~') else word
                        for word in shlex.split(command)]
                self.assertEqual(argv[:3], ['tureen', 'tools', 'call'])
                self.assertIn(self.notes, argv)
                status, out, err = self.tureen(*argv[1:])
                self.assertEqual(status, statuses.OK, err)
                self.assertEqual(out, output.replace(SHOWN_HOME, self.home))


class SourceTests(unittest.TestCase):
    """What the page names, against the source."""

    def test_every_tureen_line_parses_and_every_override_is_the_flatpak_s(self):
        parser = cli.parser(VERSION)
        lines = [line.strip() for found in blocks('sh') + blocks('sh', 'example') for line in found.splitlines()
                 if line.strip()]
        commands = [line for line in lines if line.startswith('tureen ')]
        self.assertGreaterEqual(len(commands), 4)
        for line in commands:
            with self.subTest(line=line):
                try:
                    parser.parse_args(shlex.split(line)[1:])
                except cli.Stop as stop:
                    self.fail(f'{line}: status {stop.status}')
        overrides = [line for line in lines if line.startswith('flatpak override ')]
        self.assertEqual(sorted(overrides), sorted([
            flatpak.override_command('FOLDER', {}),
            f'flatpak override --user --nofilesystem=FOLDER {flatpak.APP_ID}',
            f'flatpak override --user --talk-name=org.freedesktop.Flatpak {flatpak.APP_ID}',
            f'flatpak override --user --no-talk-name=org.freedesktop.Flatpak {flatpak.APP_ID}',
        ]))
        self.assertEqual(set(lines) - set(commands) - set(overrides), set())
        quoted = re.findall(r'^> (.*)$', section('A folder from the file dialog'), re.M)
        self.assertEqual(quoted, [flatpak.dialog_remedy('FOLDER', {})])

    def test_the_tools_table_names_the_os_tools_by_their_names_and_titles(self):
        from src.tools import git, os as os_tools, os_shell, os_write
        tools = (os_tools.List, os_tools.Find, os_tools.Grep, os_tools.Read, os_write.Write, os_write.Edit,
                 os_write.ExportDiagram, os_shell.Shell, git.Git)
        names = [tool.name for tool in tools]
        rows = table('The tools')
        self.assertEqual([row[0].strip('`') for row in rows], names)
        ids = msgids()
        for row in rows:
            self.assertIn(row[1].strip('*'), ids)

    def test_the_settings_table_gives_each_setting_s_label_and_default(self):
        registry = default_registry()
        rows = table('Settings')
        self.assertEqual(len(rows), 6)
        for row in rows:
            found = re.fullmatch(r'\*\*(.+)\*\* \(`([a-z_.]+)`\)', row[0])
            self.assertIsNotNone(found, row)
            label, key = found.groups()
            descriptor = registry.get(key)
            with self.subTest(key=key):
                self.assertEqual(label, descriptor.label())
                default = descriptor.default
                expected = {True: 'On', False: 'Off'}.get(default) if isinstance(default, bool) else \
                    'Empty' if default == [] else ', '.join(str(each) for each in default) \
                    if isinstance(default, list) else str(default)
                self.assertEqual(row[1], expected)
        self.assertEqual(registry.get('agent.network_ports').default, list(DEFAULT_NETWORK_PORTS))

    def test_what_a_tool_gives_a_model_is_what_the_tools_give_for_each_context(self):
        """Each cell, worked out by the helpers the tools use for a call whose model has that context, the two settings
        empty, as `test_result_limit.FileFiguresTests` does."""
        page = text()
        for words in FIXED:
            with self.subTest(gone=words):
                self.assertNotIn(words, page)

        def kib(size: int) -> str:
            self.assertEqual(size % 1024, 0, size)
            return f'{size // 1024} KiB'
        rows = table('What a tool gives a model')
        self.assertEqual([row[0] for row in rows], list(CONTEXTS))
        for row in rows:
            window = CONTEXTS[row[0]]
            figure = contexts.RESULT_BYTES_PER_TOKEN * contexts.result_tokens(None, None, window)
            ctx = ToolContext(result_bytes=figure, context_known=window is not None)
            read = reading_bytes(ctx, os_tools.READ_BYTES, reads=True)
            listed = reading_bytes(ctx, os_tools.SHOWN_BYTES)
            lines, tail = runner.tail_bounds(ctx)
            characters, fetched = web._bounds(None, ctx)
            with self.subTest(context=row[0]):
                self.assertEqual(row[1:], [
                    f'{kib(read)} or {scaled(os_tools.READ_LINES, read, os_tools.READ_BYTES):,} lines',
                    f'{kib(listed)} or {scaled(os_tools.LIST_ENTRIES, listed, os_tools.SHOWN_BYTES):,} entries',
                    f'{kib(listed)} or {scaled(os_tools.GREP_LINES, listed, os_tools.SHOWN_BYTES):,} lines',
                    f'{kib(tail)} or {lines:,} lines',
                    kib(fetched) if window else f'{characters:,} characters'])
                self.assertEqual(characters, web.MOST_CHARS if window else web.DEFAULT_CHARS)
        self.assertIn(f'never gives more than {web.MOST_CHARS:,} characters', page)
        # A file of 2,000 lines and 80 KB, read whole a page at a time.
        calls = []
        for window in (8192, 32768, 131072):
            figure = contexts.RESULT_BYTES_PER_TOKEN * contexts.result_tokens(None, None, window)
            most = reading_bytes(ToolContext(result_bytes=figure, context_known=True), os_tools.READ_BYTES, reads=True)
            pages = max(-(-2000 // scaled(os_tools.READ_LINES, most, os_tools.READ_BYTES)), -(-80_000 // most))
            calls.append(f'{pages} on one of {window:,}' if calls else f'{pages} calls of `read` on a model of {window:,}')
        self.assertIn(f'takes {calls[0]} tokens, {calls[1]} and {calls[2]}.', page)

    def test_every_setting_key_the_pages_quote_exists(self):
        registry = default_registry()
        prefixes = {descriptor.key.split('.')[0] for descriptor in registry if '.' in descriptor.key}
        for name in CHANGED:
            for key in re.findall(r'`([a-z_]+\.[a-z_]+)`', (DOCS / name).read_text(encoding='utf-8')):
                if key.split('.')[0] in prefixes:
                    with self.subTest(page=name, key=key):
                        self.assertIn(key, registry)

    def test_the_words_quoted_from_the_app_are_its_own(self):
        ids = msgids()
        said = [row[1] for row in table('Ask by Rule')]
        said += [row[1].split('. Asked first')[0].rstrip('.') + '.' for row in table('Granting a folder')]
        said += [re.sub(r'^\*\*|\*\*$', '', row[0]) for row in table('Granting a folder')]
        for words in said:
            with self.subTest(words=words):
                self.assertIn(words.replace('/usr/bin/bwrap to create', '{0} to create'), ids)
        for after in ('goes on', 'ends'):
            found = re.search(after + r': \*\*(.+?)\*\*', section('Ask by Rule'))
            self.assertIsNotNone(found, after)
            self.assertIn(found.group(1), ids)  # type: ignore[union-attr]


class LinkTests(unittest.TestCase):
    def test_every_relative_link_of_the_changed_pages_reaches_a_file_and_a_heading(self):
        self.assertIn('(os-agent.md)', (DOCS / 'README.md').read_text(encoding='utf-8'))
        self.assertIn('(os-agent.md)', (DOCS / 'agents.md').read_text(encoding='utf-8'))
        for name in CHANGED:
            page = DOCS / name
            for target in LINK.findall(page.read_text(encoding='utf-8')):
                if re.match(r'[a-z]+:', target):
                    continue
                with self.subTest(page=name, link=target):
                    path, _hash, anchor = target.partition('#')
                    found = (page.parent / path).resolve() if path else page
                    self.assertTrue(found.exists(), found)
                    if anchor and found.suffix == '.md':
                        self.assertIn(anchor, anchors(found))


if __name__ == '__main__':
    unittest.main()
