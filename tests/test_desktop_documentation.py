"""Tureen on the GNOME desktop, the page for users (`documentation/desktop.md`, step 8, WP-212), read against the
source: the settings' table gives each setting's own label and default, and every setting the page names is in it;
its commands are the launcher's word for quick ask (`cli.names.QUICK_ASK`), as a native install and the Flatpak
(`flatpak.APP_ID`) run it, the forms the man page gives too, and its file's address goes to the window; the types it
lists are the desktop file's `MimeType`; the words it quotes from the app are its msgids; and the index links it, and
every relative link of the pages step 8 changed reaches a file and a heading.

Headless: no `gi`. `preferences.quick_ask_command` needs GTK, so its Flatpak form is held to `flatpak.APP_ID`."""
import os
import re
import shlex
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from src import flatpak
from src.cli import names
from src.settings_descriptors import DESKTOP_SEARCH
from src.settings_registry import (DEFAULT_MODEL, QUICK_ASK_MODEL, QUICK_ASK_SHORTCUT, SEARCH_ENABLED,
                                   SEARCH_MESSAGE_TEXT, default_registry)

ROOT = Path(__file__).resolve().parents[1]
DOCS = ROOT / 'documentation'
PAGE = DOCS / 'desktop.md'
DESKTOP_FILE = ROOT / 'data' / 'io.github.jackrabbithanna.Tureen.desktop.in'
MAN_PAGE = ROOT / 'data' / 'tureen.1'
# The pages step 8 changed, whose links are checked.
CHANGED = ('desktop.md', 'README.md', 'command-line.md', 'agents.md', 'data-and-upgrades.md')
# The settings the page must name.
NAMED = (SEARCH_ENABLED, SEARCH_MESSAGE_TEXT, QUICK_ASK_MODEL, DEFAULT_MODEL.key, QUICK_ASK_SHORTCUT)
# The words the page quotes in bold from the window, Preferences and the desktop file.
QUOTED = ('Show sessions in desktop search', 'Include message text', 'Desktop Search', 'Models', 'Quick ask model',
          'Default model', 'Quick ask shortcut', 'Set Shortcut…', 'Turn Off', 'Quick Ask', 'Continue in Tureen',
          'Open Preferences', 'Retry', 'Stop', 'Open Documents?', 'Cancel', 'Attach to a New Chat',
          'Import into a Collection…', 'Add Files', 'Import', 'Chat', 'Comparison', 'Model to Model Conversation',
          'Decision', 'Image', 'Agent Run')
BLOCK = re.compile(r'^ *```(\w+)\n(.*?)^ *```$', re.M | re.S)
LINK = re.compile(r'\[[^\]]*\]\(([^)\s]+)\)')


def text() -> str:
    return PAGE.read_text(encoding='utf-8')


def section(heading: str) -> str:
    """The page's text under `heading` (a `##` line), to the next `##` heading."""
    found = re.search(rf'^## {re.escape(heading)}\n(.*?)(?=^## |\Z)', text(), re.M | re.S)
    assert found is not None, heading
    return found.group(1)


def tables(heading: str) -> list:
    """The tables under `heading`, each a list of its rows, each a list of its cells, the header and rule left out."""
    found, current = [], []
    for line in section(heading).splitlines() + ['']:
        if line.startswith('|'):
            current.append([cell.strip() for cell in line.strip().strip('|').split('|')])
        elif current:
            found.append(current[2:])
            current = []
    return found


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


def desktop_key(key: str) -> str:
    found = re.search(rf'^{key}=(.*)$', DESKTOP_FILE.read_text(encoding='utf-8'), re.M)
    assert found is not None, key
    return found.group(1)


class SettingsTests(unittest.TestCase):
    def test_the_settings_table_gives_each_setting_s_label_and_default(self):
        registry = default_registry()
        settings, _commands = tables('Settings')
        keys = []
        for row in settings:
            found = re.fullmatch(r'\*\*(.+)\*\* \(`([a-z_.]+)`\)', row[0])
            self.assertIsNotNone(found, row)
            label, key = found.groups()  # type: ignore[union-attr]
            keys.append(key)
            with self.subTest(key=key):
                self.assertIn(key, registry)
                descriptor = registry.get(key)
                self.assertEqual(label, descriptor.label())
                default = descriptor.default
                self.assertEqual(row[1], {True: 'On', False: 'Off'}[default] if isinstance(default, bool) else
                                 'None' if default is None else str(default))
        self.assertEqual(sorted(keys), sorted(NAMED))

    def test_every_setting_the_page_names_is_in_its_table(self):
        registry = default_registry()
        prefixes = {descriptor.key.split('.')[0] for descriptor in registry if '.' in descriptor.key}
        quoted = {key for key in re.findall(r'`([a-z_]+(?:\.[a-z_]+)?)`', text())
                  if key in registry or key.split('.')[0] in prefixes}
        self.assertEqual(quoted, set(NAMED))
        for key in quoted:
            self.assertIn(key, registry)

    def test_the_search_switches_table_names_both_switches_by_their_labels(self):
        registry = default_registry()
        rows, = tables('Desktop search')
        self.assertEqual([row[0] for row in rows],
                         [f'**{registry.get(key).label()}** (`{key}`)' for key in (SEARCH_ENABLED, SEARCH_MESSAGE_TEXT)])


    def test_the_desktop_search_group_says_gnome_s_switch_is_off_to_begin_with_in_the_flatpak_as_the_page_does(self):
        """WP-237: in the Flatpak GNOME's own switch for Tureen is off to begin with (Flatpak's export of the search
        provider's file), and the group's description says so there alone; both are msgids, and the page says it."""
        ids = msgids()
        with tempfile.TemporaryDirectory(prefix='tureen-desktop-') as temp:
            info = os.path.join(temp, 'flatpak-info')
            with open(info, 'w', encoding='utf-8') as stream:
                stream.write('[Application]\n')
            with mock.patch.object(flatpak, 'FLATPAK_INFO', info):
                inside = DESKTOP_SEARCH.description()
            with mock.patch.object(flatpak, 'FLATPAK_INFO', os.path.join(temp, 'none')):
                native = DESKTOP_SEARCH.description()
        self.assertTrue(native.endswith('GNOME’s Settings, under Search, can also switch Tureen off.'), native)
        self.assertTrue(inside.endswith('In the Flatpak, Tureen must also be switched on in GNOME’s Settings, under '
                                        'Search, where it is off to begin with.'), inside)
        self.assertIn(native, ids)
        self.assertIn(inside, ids)
        self.assertIn('In the Flatpak, GNOME\'s switch for Tureen is off to begin with', section('Desktop search'))


class CommandTests(unittest.TestCase):
    NATIVE = f'tureen {names.QUICK_ASK}'
    FLATPAK = f'flatpak run {flatpak.APP_ID} {names.QUICK_ASK}'

    def test_the_commands_are_the_launcher_s_word_for_quick_ask(self):
        lines = [line.strip() for language, found in BLOCK.findall(text()) if language == 'sh'
                 for line in found.splitlines() if line.strip()]
        self.assertIn(self.NATIVE, lines)
        self.assertIn(self.FLATPAK, lines)
        for line in lines:
            with self.subTest(line=line):
                if line == self.FLATPAK:
                    continue
                words = shlex.split(line)
                self.assertEqual(words[0], 'tureen')
                # The word alone, and a file's address, go to the window, not the command line.
                self.assertEqual(names.branch(words[1:]), names.WINDOW)
        _settings, commands = tables('Settings')
        self.assertEqual([row[0] for row in commands], [f'`{self.NATIVE}`', f'`{self.FLATPAK}`'])

    def test_the_man_page_gives_the_same_two_commands(self):
        man = MAN_PAGE.read_text(encoding='utf-8').replace('\\-', '-')
        self.assertIn(self.NATIVE, man)
        self.assertIn(self.FLATPAK, man)

    def test_the_launcher_s_quick_ask_action_is_the_command(self):
        desktop = DESKTOP_FILE.read_text(encoding='utf-8')
        self.assertIn('quick-ask', desktop_key('Actions').split(';'))
        found = re.search(r'^\[Desktop Action quick-ask\]\nName=(.*)\nExec=(.*)$', desktop, re.M)
        self.assertIsNotNone(found)
        self.assertEqual(found.groups(), ('Quick Ask', self.NATIVE))  # type: ignore[union-attr]


class WordsTests(unittest.TestCase):
    def test_the_types_listed_are_the_desktop_file_s(self):
        offered = [kind for kind in desktop_key('MimeType').split(';') if kind and not kind.startswith('x-scheme')]
        rows, = tables('Open With')
        listed = [kind for row in rows for kind in re.findall(r'`([a-z]+/[a-z0-9.+-]+)`', row[1])]
        self.assertEqual(sorted(listed), sorted(offered))
        self.assertEqual(len(listed), len(set(listed)))

    def test_the_words_quoted_from_the_app_are_its_own(self):
        ids, page = msgids(), text()
        for words in QUOTED:
            with self.subTest(words=words):
                self.assertIn(f'**{words}**', page)
                self.assertIn(words, ids)
        # The question about documents, and the words with no model, as the page shows them.
        self.assertIn('Open “{0}”?', ids)
        self.assertIn('**Open “ideas.md”?**', page)
        said = re.search(r'the window says so: \*\*(.+?)\*\*', page)
        self.assertIsNotNone(said)
        self.assertIn(said.group(1), ids)  # type: ignore[union-attr]


class LinkTests(unittest.TestCase):
    def test_the_index_links_the_page(self):
        self.assertIn('(desktop.md)', (DOCS / 'README.md').read_text(encoding='utf-8'))

    def test_every_relative_link_of_the_changed_pages_reaches_a_file_and_a_heading(self):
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
