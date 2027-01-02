"""The page on projects (`documentation/projects.md`, step 23, WP-443), held to the source: the window's words it puts in bold, its figures,
the order of the parts of a project's page and of what an agent is sent, its commands, and the versions of the database it names.

**Its part on privacy is held by what is sent and printed** (`PrivacyTests`): a project whose description is a marker, the marker in no
request of its runs, its sub-agents' among them, and in nothing the commands print, while what the page says is sent is there. `cli.main` in this process
against an engine reached over a socket, every host scripted (`test_cli_project.Case`).

Every page's links are held by `test_step9_documentation`. Headless: no GTK."""
import json
import re
import shlex
import unittest

import test_cli_project
from src import history, project_giving, project_words
from src.agent import loop, notes
from src.agent.recipe import MOST_NAME
from src.agent.request import send_params
from src.cli import main as cli
from src.cli import statuses
from src.diagram_store import MOST_DIAGRAMS, MOST_VERSIONS
from src.engine import engine, own, projects
from src.engine import records as rec
from src.engine.errors import EngineError
from src.notes_store import MOST, PERSON, Place
from src.project_plan_store import MOST_PLANS
from src.project_task_store import MOST_TASKS, RESULT_CHARS, TASK_CHARS
from src.run_store import MOST_DOCUMENT_BYTES, MOST_DOCUMENT_VERSIONS
from src.run_words import plan_change_titles, read_plans_title
from src.settings_registry import OWN_INSTRUCTIONS_BYTES
from src.tools import commands
from src.tools.types import PLAN_CHANGES, PROJECT_PLANS
from test_agent_loop import TARGET
from test_agent_subagents import SubagentCase, spawn, wait
from test_chat_run import answering, call, done, piece
from test_cli_chat import setUpModule, tearDownModule  # noqa: F401
from test_project_store import add_collection
from test_step9_documentation import BLOCK, BOLD, DOCS, ROOT, SPAN, Words, anchors, options, page, reached, section, subcommands, table

PAGE = 'projects.md'
# The window's words the page puts in bold: its parts, buttons, menus, cards and questions.
QUOTED = (
    'Projects', 'New Project', 'Description', 'Main Folder', 'Further Folders', 'From Folders You Used…', 'Make Projects', 'Search projects',
    'Archive', 'Archived', 'Unarchive', 'Delete…', 'Project Not Deleted', 'Archive Instead', 'New', 'Edit…', 'Not granted', 'Grant…',
    'Not there any more', 'Repository', 'Refresh', 'Defaults', 'Clear', 'Needs attention', 'In progress', 'Plans', 'Diagrams', 'New Plan…', 'Finished', 'In Sessions', 'Make Project Plan', 'Another Name', 'Show', 'Remove…',
    'Recent Sessions', 'Knowledge', 'Use in Chat', 'Remove', 'Add Collection…', 'Approval Rules', 'Add Never…', 'Spending', 'No project',
    'Move to Project…', 'Open Project', 'New Session in Project', 'Remove from Project', 'No Project', 'New Project…', 'Undo',
    'This session keeps its folders, model, tools and instructions.', 'Its next runs use the collections of …',
    'Its next runs are sent the notes of …', 'Its next runs go by the approval rules of …',
    'The run under way goes on with what it began with.', 'Save as Project Defaults', 'Use the settings of “…”?', 'Keep My Settings',
    'Use the Project’s', 'Use This Model?', 'Cancel', 'Yes', 'Use This from Now On', 'Project Instructions', 'What Is Sent',
    'Project Collections', 'Other Collections', 'Always Allow in This Project', 'Never Allow in This Project', 'Add', 'Holds in',
    'Holds nowhere: none of its folders is a folder of the project now.', 'Queued: 2 runs begin before this one.', 'From a command',
    'Removed on', 'Keep activity for (days)', 'Record commands', 'Works On', 'Open', 'Approve Document Version', 'Take Approval Back',
    'This version was not shown to you before it was kept.', '(deleted plan)', 'Linked Plans', 'Rename…', 'Mark as Finished', 'Reopen',
    'See', 'For Every Agent', 'Sessions', 'Tasks', 'Add Task…', 'Move Up', 'Move Down', 'Reword…', 'Section', 'Go To', 'Result', 'Take Out', 'Taken Out', 'Bring Back',
    'Queued', 'Working', 'Waiting for you', 'Paused', 'Interrupted', 'Done', 'Stop Agent', 'Save All the Same', 'Close Without Saving', 'Compare',
    'Start Agent…', 'Start a Review Agent…', 'Start an Agent With These', 'Take Off', 'Review It Instead', 'May Change Files', 'Can read the project’s folders. Changes no file.',
    'Changes no file, unless you allow a command that does.', 'Project Plans', 'Read Project Plans', 'Go On with the New Words', 'Run It All the Same?', 'Do Not Run',
    'Project plans', 'Allow Without Asking', 'Write a Document', 'Link to a Plan…')
MARK = 'QUOLL-DESCRIPTION'


def source(name: str) -> str:
    """A widget's source, read, as it needs GTK to be loaded."""
    return (ROOT / 'src' / 'widgets' / name).read_text(encoding='utf-8')


class PageTests(unittest.TestCase):
    def test_the_index_and_the_pages_it_took_from_link_it_and_their_headings_stay(self):
        for name in ('README.md', 'chats.md', 'agents.md', 'command-line.md', 'knowledge.md', 'settings-file.md', 'data-and-upgrades.md',
                     'mcp-server.md', 'os-agent.md'):
            with self.subTest(page=name):
                self.assertIn('(projects.md', page(name))
        self.assertIn('(documentation/projects.md)', (ROOT / 'README.md').read_text(encoding='utf-8'))
        for name, kept in (('chats.md', {'a-projects-page', 'what-a-project-gives-a-new-session'}),
                           ('agents.md', {'in-a-project', 'approvals-in-a-project'}), ('command-line.md', {'projects'})):
            self.assertLessEqual(kept, anchors(DOCS / name))

    def test_the_window_s_words_in_bold_are_strings_of_the_source(self):
        words, bold = Words(), set(BOLD.findall(page(PAGE)))
        for each in QUOTED:
            with self.subTest(words=each):
                self.assertIn(each, bold)
                self.assertTrue(words.source(each), each)

    def test_the_parts_of_a_project_s_page_are_in_its_order(self):
        text = source('project_page.py')
        titles = {**dict(re.findall(r"self\.(\w+) = Part\(_\('([^']+)'\)", text)), 'repository': 'Repository', 'plans': 'Plans', 'diagrams': 'Diagrams', 'spending': 'Spending'}
        order = re.search(r'for part in \(head,(.*?)\):', text, re.S)
        assert order is not None
        self.assertEqual([row[0].strip('*') for row in table(section(PAGE, "The project's page"))],
                         [titles[name] for name in re.findall(r'self\.(\w+)', order.group(1)) if name in titles])

    def test_the_parts_of_a_request_are_in_the_order_they_are_sent(self):
        given = ('own', 'given', 'kept_notes', 'collections', 'plans_told', 'skills')
        sent = loop.system_prompt('<agent>', None, [], **{name: f'<{name}>' for name in given})
        self.assertEqual(re.findall(r'<(\w+)>', sent), [*given, 'agent'])
        said = section(PAGE, 'Instructions, notes and collections')
        self.assertIn('after [Your instructions](agents.md#your-instructions) and before the skills', said)
        self.assertEqual(re.findall(r"(?m)^\d\. \*\*(.+?)\*\*", said),
                         ["The project's instructions,", 'The notes:', "The names of the project's collections,", "The names of the project's plans"])

    def test_the_tools_of_the_plans_are_named_as_they_are(self):
        titles = {PROJECT_PLANS: read_plans_title(), **plan_change_titles()}
        self.assertEqual(set(titles), {PROJECT_PLANS, *PLAN_CHANGES})
        for name, title in titles.items():
            with self.subTest(tool=name):
                self.assertIn(f'**{title}** (`{name}`)', section('agents.md', 'Tools'))

    def test_its_commands_and_options_are_the_parser_s(self):
        root = subcommands(cli.parser('0.0-test'))
        found = set()
        for span in SPAN.findall(BLOCK.sub('', page(PAGE))):
            words = shlex.split(span)[1:]
            with self.subTest(span=span):
                self.assertIn(words[0], root)
                found.add(tuple(reached(words)[1]))
        self.assertLessEqual({('projects', 'list'), ('rules', 'list'), ('history', 'list'), ('history', 'show')}, found)
        self.assertIn('--json', options(reached(['projects', 'list'])[0]))
        said = section(PAGE, 'From a terminal')
        for name in ('chat', 'decide', 'image', 'run', 'recipe run'):
            with self.subTest(command=name):
                self.assertRegex(said, rf'`(tureen )?{name}`')
                self.assertLessEqual({'--project', '--no-log', '--save', '--ask-window'}, options(reached(name.split())[0]))

    def test_the_versions_of_the_database_are_in_the_history_and_here(self):
        rows = {int(row[0]): row[1] for row in table(section('data-and-upgrades.md', 'Schema history'))}
        here = {int(number): words for number, words in re.findall(r'(?m)^- \*\*(\d+):\*\* (.+)$', section(PAGE, 'After an upgrade'))}
        self.assertEqual(list(here), list(range(57, 74)))
        for number, word in ((57, 'project'), (58, 'read'), (59, 'note'), (60, 'approval rule'), (61, 'cost'), (62, 'instructions'),
                             (63, 'cost'), (64, 'trust'), (65, 'version'), (66, 'task'), (67, 'review'), (68, 'began to work'), (69, 'review'), (70, 'sent'),
                             (71, 'diagrams'), (72, 'text'), (73, 'comments')):
            with self.subTest(version=number):
                self.assertIn(word, rows[number])
                self.assertIn(word, here[number])


class FigureTests(unittest.TestCase):
    """Each figure the page gives, asserted against its constant, so that neither changes alone."""

    def held(self, heading, *figures):
        said = section(PAGE, heading)
        for words, value, expected in figures:
            with self.subTest(words=words):
                self.assertEqual(value, expected)
                self.assertIn(words, said)

    def test_a_project_s_own(self):
        self.held('Making and changing a project',
                  (f'at most {MOST_NAME} characters', MOST_NAME, 100),
                  (f'at most {own.PROJECT_DESCRIPTION:,} characters', own.PROJECT_DESCRIPTION, 2000),
                  (f'at most {own.PROJECT_FOLDERS} further folders', own.PROJECT_FOLDERS, 32),
                  (f'the {own.PROJECT_USED_FOLDERS} used last', own.PROJECT_USED_FOLDERS, 200))

    def test_its_page_s(self):
        self.held("The project's page",
                  ('ten at a time', int(re.findall(r'(?m)^SESSIONS = (\d+)$', source('project_page.py'))[0]), 10),
                  (f'at most {own.PROJECT_FILES}', own.PROJECT_FILES, 50),
                  (f"the project's {own.PROJECT_PLANS} agent sessions last active", own.PROJECT_PLANS, 20),
                  (f'in the last {projects.DAYS30 / 86400:.0f} days', projects.DAYS30, 30 * 86400))

    def test_the_sidebars(self):
        further = int(re.findall(r'(?m)^FURTHER = (\d+)$', source('history_sidebar.py'))[0])
        self.held('In the sidebars', ('the five used last', history.PROJECTS, 5), ('then returns to five', history.SHOWN, 5),
                  (f'up to {further} of its sessions, and {further} more each time', further, 50))

    def test_what_is_sent(self):
        self.assertEqual(project_words.MOST_BYTES, OWN_INSTRUCTIONS_BYTES)
        self.held('Instructions, notes and collections',
                  (f'at most {project_words.MOST_BYTES // 1024} KiB', project_words.MOST_BYTES, 8 * 1024),
                  (f'{notes.BYTES // 1024} KiB in all', notes.BYTES, 4 * 1024),
                  (f'at most {project_words.COLLECTIONS_BYTES // 1024} KiB', project_words.COLLECTIONS_BYTES, 1024),
                  (f'at most {project_words.PLANS_BYTES // 1024} KiB', project_words.PLANS_BYTES, 1024),
                  (f'takes {MOST} notes', MOST, 200))

    def test_what_is_kept_of_a_plan(self):
        self.assertEqual((MOST_DIAGRAMS, MOST_VERSIONS), (50, 50))
        self.held('What is kept of a plan',
                  (f'The newest {MOST_DOCUMENT_VERSIONS} versions', MOST_DOCUMENT_VERSIONS, 50),
                  (f'at most {MOST_DOCUMENT_BYTES // 1024} KiB', MOST_DOCUMENT_BYTES, 256 * 1024),
                  (f'At most {MOST_TASKS} tasks', MOST_TASKS, 100),
                  (f'at most {TASK_CHARS} characters with a result of at most {RESULT_CHARS:,}', (TASK_CHARS, RESULT_CHARS), (500, 2000)),
                  (f'At most {MOST_PLANS} plans', MOST_PLANS, 50),
                  (f'[{MOST_DIAGRAMS} diagrams]', MOST_DIAGRAMS, 50))

    def test_the_rest(self):
        self.held('How runs behave', ('**Four runs work at once,**', engine.MAX_RUNNING, 4))
        self.held('A default that is gone or leads elsewhere', (f'up to {project_giving.LOOK_SECONDS:.0f} seconds', project_giving.LOOK_SECONDS, 4.0))
        self.held('Refusing something without a card',
                  (f'at most {commands.NEVER_WORDS} words of {commands.NEVER_CHARACTERS} characters each',
                   (commands.NEVER_WORDS, commands.NEVER_CHARACTERS), (16, 200)))


class PrivacyTests(test_cli_project.Case):
    """What is sent of a project and what is printed of it, as the page's part on privacy says."""

    def setUp(self):
        super().setUp()
        for path in (self.work, self.other):
            self.db.folders.add(path, trust='ask')
        add_collection(self.db, 'papers')
        self.project = self.put(description=MARK, folder=self.work, folders=[self.other], collectionIds=['papers'],
                                defaults={**self.models(chat=test_cli_project.ONE, decision=test_cli_project.ONE, image=test_cli_project.ONE),
                                          'instructions': 'Use metric units.'})
        old = self.put('Osprey', description=MARK)
        self.engine.put_project({'id': old, 'archived': True})
        self.db.notes.add('Tests run with make check.', Place(None, self.project), PERSON)
        self.db.notes.add('Osprey nests high.', Place(None, old), PERSON)
        everywhere = self.db.rules.add(kind='tool', tool='kit_network')
        for project in (self.project, old):
            self.db.rules.add(kind='tool', tool='kit_read', effect='deny', project_id=project)
        self.engine.add_never({'project': self.project, 'from': {'rule': str(everywhere)}})

    def test_the_description_is_in_no_request_and_what_the_page_says_is_sent_is(self):
        self.db.settings.bind_role('orchestrator', 'a41d', 'one')
        self.replies([piece(calls=[call('recall', query='nests'), call('recall', query='make'), call('list_models', kind='collections'),
                                   call('kit_network', url='https://a.invalid')]), done()],
                     [piece('Done.'), done()])
        status, _out, err = self.tureen('run', 'Look.', '--project', 'Heron')
        self.assertEqual(status, statuses.OK, err)
        self.assertEqual([name for name, _how in (each[:2] for each in self.ended(self.last()['id']))],
                         ['recall', 'recall', 'list_models', 'kit_network'])
        system = self.calls[0]['messages'][0]['content']
        for sent in ('Use metric units.', 'For the project Heron:', 'Tests run with make check.', '- papers', self.work, self.other):
            with self.subTest(sent=sent):
                self.assertIn(sent, system)
        self.assertTrue(self.calls[0]['tools'])
        answered = str(self.calls[1]['messages'])
        self.assertIn('papers', answered)
        self.assertNotIn('Osprey nests high.', answered)  # another project's note is found by no search
        agents = len(self.calls)
        self.answers()
        self.assertEqual(self.tureen('chat', 'Hi.', '--project', 'Heron')[0], statuses.OK)
        chat = str(self.calls[agents])
        self.assertIn('Use metric units.', chat)
        for kept in ('make check', 'papers', self.work):
            self.assertNotIn(kept, chat)
        self.assertEqual(self.tureen(*test_cli_project.DECIDE, '--project', 'Heron')[0], statuses.OK)
        self.assertEqual(self.tureen(*self.picture(), '--project', 'Heron')[0], statuses.OK)
        for mock in (self.decide, self.image):
            asked = str(mock.call_args_list)
            self.assertEqual(mock.call_count, 1)
            for kept in ('Heron', 'metric', 'make check', 'papers'):
                self.assertNotIn(kept, asked)
        everything = [str(self.calls), str(self.decide.call_args_list), str(self.image.call_args_list), str(self.left)]
        self.assertEqual([MARK in each for each in everything], [False] * 4)

    def test_no_command_prints_it_and_the_service_gives_an_agent_s_own_command_none(self):
        self.answers()
        self.assertEqual(self.tureen('chat', 'Hi.', '--project', 'Heron', '--save')[0], statuses.OK)
        session = self.last()['contextId']
        for ran in (self.tureen, self.marked):
            for argv, shown in ((('projects', 'list'), ('Heron', self.work, self.project, 'Osprey')),
                                (('projects', 'list', '--json'), ('Heron', self.work, self.other)),
                                (('rules', 'list'), ('Heron', 'Osprey')), (('rules', 'list', '--json'), ('Heron', 'Osprey')),
                                (('history', 'list'), (session,)), (('history', 'list', '--json'), (session,)),
                                (('history', 'show', session), ('Hi.',)), (('history', 'show', session, '--json'), ('Hi.',))):
                with self.subTest(argv=argv, marked=ran == self.marked):
                    status, out, err = ran(*argv)
                    self.assertEqual(status, statuses.OK, err)
                    for each in shown:
                        self.assertIn(each, out)
                    self.assertNotIn(MARK, out + err)
        # Over the socket too: the window reads it, a command the person runs is given it, and one an agent started is not.
        self.assertIn(MARK, json.dumps(self.command_client.list_projects()))
        marked = test_cli_project.test_tool_run.ToolCase.client_of(self, 'command', marked=True)
        for answer in (marked.list_projects(), marked.get_project({'id': self.project}), marked.get_project({'name': 'Heron'})):
            text = json.dumps(answer)
            self.assertIn('Heron', text)
            self.assertNotIn(MARK, text)
            self.assertNotIn('description', text)
        self.assertEqual(marked.get_project({'id': self.project})['defaults']['instructions'], 'Use metric units.')
        with self.assertRaises(EngineError):
            marked.list_notes()


class ChildPrivacyTests(SubagentCase):
    def test_a_sub_agent_is_sent_what_its_agent_is_and_no_description(self):
        add_collection(self.db, 'papers')
        project = self.engine.put_project({'name': 'Heron', 'description': MARK, 'collectionIds': ['papers']})['project']['id']
        self.db.notes.add('Tests run with make check.', Place(None, project), PERSON)
        self.child('Look round.', answering(piece('Looked.'), done()))
        self.script += [answering(piece(calls=[spawn('Look round.', name='a')]), done()),
                        answering(piece(calls=[wait('a', seconds=30)]), done()), answering(piece('Done.'), done())]
        params = send_params('Do it.', TARGET, tools=['spawn_agent', 'wait_agent', 'search_collection'], project_id=project)
        params['metadata'][rec.EXT][project_words.FIELD] = {'project': 'Heron', 'text': 'Use metric units.'}
        self.reach(self.sent(params)['id'], rec.COMPLETED)
        asked, = self.asked['Look round.']
        for sent in ('Use metric units.', 'For the project Heron:', 'Tests run with make check.', '- papers'):
            for request in (self.calls[0], asked):
                self.assertIn(sent, request['messages'][0]['content'])
        self.assertNotIn(MARK, str(self.calls) + str(self.asked))


if __name__ == '__main__':
    unittest.main()
