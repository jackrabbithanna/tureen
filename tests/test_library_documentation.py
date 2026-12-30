"""What the pages say of the library to outside clients, of what outside MCP servers offer, and of the tools that came with
them (step 17, WP-365), held to the source: the words quoted from the app, the figures, and the tools' names. The pages'
links, commands and setting keys are held with every page's (`test_step9_documentation`)."""
import re
import unittest

from src import attached_text
from src.mcp import client
from src.settings_registry import (MCP_COLLECTIONS, MEMORY, NOTIFY_AGENT_MESSAGE, OWN_INSTRUCTIONS, OWN_INSTRUCTIONS_BYTES,
                                   default_registry)
from src.agent import notes
from src.engine import changes
from src.file_changes import OUTSIDE_MOST
from src.notes_store import CHARACTERS, MOST
from src.tools import collections, documents, git, memory, notify, resources, runner
from src.tools.types import ADD_TO_COLLECTION, CREATE_COLLECTION, NOTIFY, READ_DOCUMENT, READ_RESOURCE
from test_step9_documentation import ROOT, Words, page, section

# The words each page quotes in bold from the app.
QUOTED = {
    'mcp-server.md': (
        'MCP Clients', 'Collections', '2/3 documents ready',
        'An MCP client can search a collection you share here and read its documents whole. It may send what it reads to '
        'the company whose model it uses.'),
    'knowledge.md': ('MCP Clients', 'Collections', 'Save to Collection…', 'Add to Collection', 'From the MCP server',
                     'Fetch Again…', 'Create Collection', 'Saved by the agent', 'Saved by an agent', 'written by the agent',
                     'Open Session'),
    'agents.md': ('Read Document', 'Read Resource', 'Resources and Prompts', 'Ask Every Time', 'Thinking...',
                  'Your Instructions', 'Apply', 'Allow for This Run', 'Everywhere', 'Belongs To', 'By you', 'Open Session',
                  'Its session was deleted', 'Edit…', 'Add Note', 'Forget…', 'Forget All…', 'Forget All Notes…', 'Open Memory',
                  'Forgotten', 'Changed since', 'Show Changes', 'This Run', 'The Whole Session', 'Revert…', 'Revert All…'),
    'os-agent.md': ('Show Changes', 'This Run', 'The Whole Session', 'Made', 'Changed', 'Changed since', 'Removed since',
                    'Previous Change', 'Next Change', 'Changed by a command, by git or by something else', 'Revert…',
                    'Commands ran in this run. What they changed is not followed.', 'Revert All…', 'Files Changed Since',
                    'Revert Anyway'),
    'mcp-client.md': (
        'Resources and Prompts', 'Read Resource', 'Attach from a Server', 'Save to Collection…', 'Insert', 'Always Allow',
        'Let agents open what this server offers to read, and offer its prompts where you write a message. What a resource '
        'or a prompt says is the server’s, not yours.'),
    'chats.md': ('Resources and Prompts', 'Attach from a Server', 'Attach', 'Open', 'Save to Collection…'),
}


class LibraryPagesTests(unittest.TestCase):
    def test_the_words_each_page_quotes_from_the_app_are_its_own(self):
        words = Words()
        for name, quoted in QUOTED.items():
            text = page(name)
            for each in quoted:
                with self.subTest(page=name, words=each):
                    self.assertIn(f'**{each}**', text)
                    self.assertTrue(words.source(each) or each in ('From the MCP server', 'Saved by the agent',
                                                                   'Saved by an agent'), each)

    def test_where_a_document_came_from_begins_as_the_app_says_it(self):
        from src.run_words import origin_words
        given = {'kind': 'server', 'server': 'S', 'address': 'a:b'}
        self.assertEqual(origin_words(given), 'From the MCP server S: a:b')
        own = {'kind': 'agent', 'address': None, 'path': None, 'server': None}
        self.assertEqual(origin_words(dict(own, agent=None)), 'Saved by an agent: written by the agent')
        self.assertEqual(origin_words(dict(own, agent='A')), 'Saved by the agent A: written by the agent')

    def test_the_tools_table_names_each_tool_by_its_title(self):
        said = section('agents.md', 'Tools')
        for title, name in ((documents.ReadDocument(None, None).title, READ_DOCUMENT),
                            (resources.ReadResource(None, None).title, READ_RESOURCE),
                            (notify.Notify(None, None, None).title, NOTIFY),
                            *((tool.title, tool.name) for tool in (collections.CreateCollection(None, None, None),
                                                                   collections.AddToCollection(None, None, None)))):
            with self.subTest(tool=name):
                self.assertRegex(said, rf'\| \*\*{re.escape(title)}\*\* \| `{name}` \|')
        self.assertEqual({CREATE_COLLECTION, ADD_TO_COLLECTION}, {'create_collection', 'add_to_collection'})

    def test_the_part_on_memory_names_the_tools_and_the_figures(self):
        """WP-374: the notes an agent keeps between sessions."""
        table, said = section('agents.md', 'Tools'), page('agents.md').split('\n### Memory\n')[1].split('\n## ')[0]
        for tool in (memory.Remember(*[None] * 5), memory.Recall(*[None] * 5), memory.Forget(*[None] * 5)):
            with self.subTest(tool=tool.name):
                self.assertRegex(table, rf'\| \*\*{re.escape(tool.title)}\*\* \| `{tool.name}` \|')
                self.assertIn(f'**{tool.title}** (`{tool.name}`)', said)
        self.assertIn(f'{CHARACTERS} characters a note, on one line, and {MOST} notes for each folder, {MOST} for each project and {MOST} for '
                      'every folder', said)
        self.assertIn(f'{notes.BYTES // 1024} KiB in all', said)

    def test_what_a_person_s_own_instructions_may_hold(self):
        """WP-373."""
        said = section('agents.md', 'Your instructions')
        self.assertIn(f'the setting `{OWN_INSTRUCTIONS}`', said)
        self.assertIn(f'{OWN_INSTRUCTIONS_BYTES // 1024} KiB of text at most', said)

    def test_the_four_more_instructions_are_the_registry_s(self):
        """WP-430: each setting by its label and its key, what they may hold, and that an import asks about each."""
        registry, said, file = default_registry(), section('agents.md', 'Four more instructions'), page('settings-file.md')
        keys = [descriptor.key for descriptor in registry
                if descriptor.kind == 'text' and descriptor.most is not None and descriptor.key != OWN_INSTRUCTIONS]
        self.assertEqual(re.findall(r'(?m)^\| \*\*([^*]+)\*\* \(`([^`]+)`\)', said),
                         [(registry.get(key).label(), key) for key in keys])
        for key in keys:
            self.assertEqual((registry.get(key).most, registry.get(key).imports), (OWN_INSTRUCTIONS_BYTES, 'confirm'))
            self.assertIn(f'`{key}`', file)
        self.assertIn(f'{OWN_INSTRUCTIONS_BYTES // 1024} KiB of text at most', said)

    def test_what_a_run_changed_gives_the_modules_figures(self):
        """WP-376 and WP-377."""
        said = section('os-agent.md', 'What a run changed')
        self.assertIn(f'larger than {changes.COMPARED_BYTES // 1024 ** 2} MiB', said)
        self.assertIn(f'more than {changes.COMPARE_SECONDS:.0f} seconds to compare', said)
        said = section('os-agent.md', 'What commands changed')
        self.assertIn(f'more than {git.DIFFERING_SECONDS:.0f} seconds, or more than {git.DIFFERING_MOST:,} files differ', said)
        self.assertIn(f'At most {OUTSIDE_MOST:,} files a run', said)

    def test_the_settings_an_import_asks_about_are_those(self):
        registry, said = default_registry(), section('settings-file.md', 'What an import changes')
        for key in (OWN_INSTRUCTIONS, MEMORY):
            with self.subTest(key=key):
                self.assertIn(f'(`{key}`)', said)
                self.assertEqual(registry.get(key).imports, 'confirm')

    def test_the_figures_are_the_modules(self):
        said = section('agents.md', 'While it works')
        self.assertEqual((runner.ACTIVITY_BYTES, runner.ACTIVITY_SECONDS, runner.ACTIVITY_FAST_SECONDS,
                          runner.ACTIVITY_SLOW_SECONDS), (1024, 0.5, 10.0, 5.0))
        self.assertIn('about a kilobyte, twice a second for the first ten seconds and then once in five', said)
        self.assertEqual((notify.APART_SECONDS, notify.MOST), (30, 10))
        self.assertIn('At most one is sent in 30 seconds and ten in a run', section('agents.md', 'Tools'))
        said = page('mcp-client.md')
        self.assertIn(f'At most {client.RESOURCES_MOST:,} resources and {client.TEMPLATES_MOST} patterns of a server', said)
        self.assertIn(f'a resource of more than {client.LINE_LIMIT // 1024 ** 2} MiB cannot be read', said)
        source = (ROOT / 'src' / 'widgets' / 'server_prompts.py').read_text(encoding='utf-8')  # read, as a widget needs GTK
        self.assertRegex(source, r'(?m)^OFFERS = 8$')
        self.assertIn('At most eight prompts are shown at once', said)
        said = section('chats.md', 'Attaching from a server')
        self.assertIn(f'It may be at most {attached_text.TEXT_MOST // 1024 ** 2} MiB', said)
        self.assertEqual(attached_text.SERVED_MOST, 8)
        self.assertIn('**At most eight** attachments from servers go with one message', said)

    def test_what_begins_off_and_on_does(self):
        registry = default_registry()
        self.assertFalse(registry.get(MCP_COLLECTIONS).default)
        self.assertTrue(registry.get(NOTIFY_AGENT_MESSAGE).default)


if __name__ == '__main__':
    unittest.main()
