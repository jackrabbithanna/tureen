"""The built-in agent Small Model (step 14, WP-329, `agent.saved.small_model`): its document, held to the agent's checks
and to `documentation/small-models.md`; a scripted run with it, and one started from a command by its name; its name
beside a person's own agent's; and the instructions of a run no tool of which asks a model, which say nothing of roles,
where the default agent's are byte for byte what they were. No model is called: the host's chat is scripted. Its place
in the window is `test_saved_agents_view`'s."""
import hashlib
import json
import os
import re
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from src import flatpak
from src.agent import loop, own_instructions, presets, saved
from src.agent import context as contexts
from src.cli import statuses
from src.context import estimate_tokens
from src.engine import records as rec
from src.engine.errors import AgentRefusedError
from src.settings_registry import AUTO_OUTPUT_SHARE, OWN_INSTRUCTIONS_BYTES, READING_FACTOR, default_registry
from src.tools import contain, memory
from src.tools.registry import _wire
from src.tools.os_write import ExportDiagram
from src.tools.types import (ADD_TO_COLLECTION, CREATE_COLLECTION, FORGET, NOTIFY, READ_DOCUMENT, READ_RESOURCE, RECALL,
                             REMEMBER)
from test_chat_run import done, piece
from test_cli_agents import LOCAL, Case as CliCase
from test_cli_chat import BASES, setUpModule, tearDownModule  # noqa: F401
from test_new_agent import BY_RULE, NewAgentCase

PAGE = Path(__file__).resolve().parents[1] / 'documentation' / 'small-models.md'
TOOLS = ['ls', 'read', 'grep', 'edit', 'write']
EXPORT_DIAGRAM = ExportDiagram.name
SETTINGS = {'limits.max_turns': 20, 'limits.max_tool_calls': 40, 'limits.parallel_tool_calls': 1,
            'approval.plan_first': False, 'agent.instructions_kib': 4, 'agent.assumed_context': 8192}
SYSTEM = """You help the user with a task in their folder, one step at a time: call a tool, read its result, then decide \
the next step.
- Never guess what a file holds, and never answer "likely" or "probably": read the file first.
- Read a file whole: give read only its path.
- To find where a word or a function is, call grep with the word and no path.
- A folder's files are inside it: call ls on the folder, then read the files you need.
- Do not stop while a part of the question is unanswered. When you have read the answer to every part, answer the user \
in plain text."""
# The default agent's instructions in the scripted run below, with what WP-381 added on when to choose for a sub-agent: their
# length and SHA-256, the folder's path written WORK. A change of those instructions on purpose changes these.
IN_FOLDER = (3722, '59952634f87453b5c922d392e1696b2e0e4bb95475c0af05dd5a41c5dd3050b3')
IN_NONE = (2213, '8e90f841c78a4512dd4c17a70d109bf354cbbda69b2c59186ee72708994bb338')


def german(text):
    return {'Agent': 'Agent', 'Small Model': 'Kleines Modell'}.get(text, text)


class RunTests(NewAgentCase):
    def setUp(self):
        super().setUp()
        self.mode(BY_RULE)
        patcher = patch.object(flatpak, 'FLATPAK_INFO', os.path.join(self.root, 'none'))
        patcher.start()
        self.addCleanup(patcher.stop)

    def small(self, document, **fields):
        """A run started as a tab with Small Model chosen starts one."""
        return self.new_agent([piece('Done.'), done()], tools=document['tools'], system=document['system'],
                              thinking=document['thinking'], skills=document['skills'],
                              session_settings={'overrides': document['settings']}, **fields)

    def test_a_run_of_it_has_its_five_tools_its_six_lines_and_its_settings_and_nothing_of_roles_or_skills(self):
        task = self.small(saved.small_model()['document'])
        self.assertEqual(task['status']['state'], rec.COMPLETED)
        self.assertEqual(self.offered(), TOOLS)
        system = self.system()
        self.assertTrue(system.startswith(loop.RULES + '\n\nYour working folder is '), system)
        self.assertTrue(system.endswith('\n\n' + SYSTEM))
        for words in ('Roles:', 'takes a model by name', 'skill'):
            self.assertNotIn(words, system)
        request = self.db.runs.get_run(task['id'])['request']
        self.assertEqual({key: request['settings'][key] for key in SETTINGS},
                         {key: {'value': value, 'layer': 'session'} for key, value in SETTINGS.items()})

    def test_thinking_on_is_sent_only_to_a_model_that_offers_it(self):
        for details, sent in (({'thinking_levels': [False, True]}, True), ({'capabilities': ['thinking']}, True),
                              ({'capabilities': ['completion']}, None), ({'supports': {'thinking': False}}, None),
                              ({'thinking_levels': ['low', 'medium', 'high']}, None), (None, None)):
            with self.subTest(details=details):
                self.assertIs(loop.sent_thinking(saved.SMALL['thinking'], details), sent)

    def test_the_default_agent_s_instructions_are_byte_for_byte_what_they_were(self):
        for folder, expected in ((True, IN_FOLDER), (False, IN_NONE)):
            with self.subTest(folder=folder):
                self.calls.clear()
                self.new_agent([piece('Hello.'), done()], folder=folder)
                said = self.system().replace(self.work, 'WORK')
                self.assertEqual((len(said), hashlib.sha256(said.encode()).hexdigest()), expected)

    def test_the_roles_are_said_where_a_tool_that_is_on_takes_one_and_nowhere_else(self):
        for tools, told in ((['generate_text'], True), (['kit_read', 'decide'], True), (['generate_image'], True),
                            (['spawn_agent', 'wait_agent', 'send_input', 'close_agent', 'list_agents'], True),
                            (['list_models', 'search_collection', 'fetch_url'], False), (['kit_read'], False), ([], False)):
            with self.subTest(tools=tools):
                self.calls.clear()
                self.new_agent([piece('Hello.'), done()], folder=False, tools=tools)
                system = self.system()
                self.assertEqual(('Roles: a tool that asks a model' in system, 'takes a model by name' in system),
                                 (told, told))
        # One held back behind the tool search is on; one switched off is not.
        registry = self.runtime.context.tools
        self.assertTrue(loop.asks_models(registry.tool_set(['generate_text']).holding(['generate_text'])))
        self.assertFalse(loop.asks_models(registry.tool_set(['fetch_url'], off=['generate_text'])))

    def test_every_tool_that_takes_a_model_takes_a_role_too(self):
        """So the line on naming a model goes with the roles."""
        registry = self.runtime.context.tools
        for name in registry.names():
            if registry.source(name) not in ('tureen', 'agents', 'os'):
                continue
            taken = registry.get(name).input_schema.get('properties') or {}
            with self.subTest(tool=name):
                self.assertEqual('role' in taken, 'model' in taken)


class DocumentTests(NewAgentCase):
    def checked(self, document, imported=False, held=None):
        return saved.check(document, self.runtime.context.tools, self.db.settings, None, imported, held)

    def test_it_holds_what_was_settled_and_a_copy_passes_the_checks_of_an_agent_saved_and_of_one_imported(self):
        found = saved.small_model()
        document = found['document']
        self.assertEqual({key: value for key, value in document.items() if key != 'description'},
                         {'format': 1, 'name': 'Small Model', 'thinking': True, 'system': SYSTEM, 'tools': TOOLS,
                          'skills': {'on': False}, 'memory': {'on': False}, 'settings': SETTINGS})
        self.assertEqual([item['field'] for item in self.checked(document)], ['name'])  # its name alone is not free
        for imported in (False, True):
            self.assertEqual(self.checked({**document, 'name': 'Mine'}, imported), [])
        # Each is given a document of its own.
        document['tools'].clear()
        self.assertEqual(saved.small_model()['document']['tools'], TOOLS)
        self.assertEqual(found['name'], 'Small Model')

    def test_its_name_finds_it_in_english_and_in_the_running_language_and_agent_finds_none(self):
        with patch.object(saved, '_', german):
            for name in ('Small Model', 'small model', 'Kleines Modell', 'KLEINES MODELL'):
                with self.subTest(name=name):
                    self.assertEqual((saved.built_in(name) or {}).get('name'), 'Kleines Modell')
                    self.assertEqual([item['field'] for item in self.checked({'format': 1, 'name': name})], ['name'])
        for name in ('Agent', 'Small', 'Kleines Modell', ''):
            self.assertIsNone(saved.built_in(name))

    def test_an_agent_that_had_the_name_keeps_it_and_no_other_gets_it(self):
        store = self.runtime.engine.agent_store
        mine, _created = store.put({'format': 1, 'name': 'Small Model', 'system': 'Mine.'})
        other = self.runtime.engine.put_agent({'document': {'format': 1, 'name': 'Other'}})['agent']
        changed = {'format': 1, 'name': 'Small Model', 'system': 'Mine, changed.'}
        put = self.runtime.engine.put_agent({'document': changed, 'id': mine['id']})
        self.assertEqual((put['created'], store.get(mine['id'])['document']), (False, changed))
        store.delete(mine['id'])
        for given in ({}, {'id': other['id']}):
            with self.subTest(given=given), self.assertRaises(AgentRefusedError) as raised:
                self.runtime.engine.put_agent({'document': changed, **given})
            self.assertEqual(str(raised.exception.data['findings'][0]['message']),
                             'name: Small Model is a built-in agent’s name. Choose another.')
        self.assertEqual([row['name'] for row in store.agents()], ['Other'])


class CommandTests(CliCase):
    def setUp(self):
        super().setUp()
        root = os.path.realpath(tempfile.mkdtemp(dir=BASES[0]))
        self.home, self.work = (os.path.join(root, name) for name in ('home', 'work'))
        for path in (self.home, self.work):
            os.makedirs(path)
        self.db.folders.environ = {'HOME': self.home}
        self.db.folders.add(self.work, trust='ask')
        self.runtime.engine.containment = contain.Check(contain.ASK_BY_RULE, contain.SWITCHED_OFF, 'Not contained.')

    def run_it(self, *argv):
        self.calls.clear()
        self.replies([piece('Done.'), done()])
        status, out, err = self.ask('--agent', *argv, '--host', 'Local', '--model', 'one', 'Do it.')
        self.assertEqual((status, out), (statuses.OK, 'Done.\n'), err)
        return err

    def test_run_starts_with_its_document_and_with_no_folder_has_no_tool(self):
        self.assertEqual(self.run_it('small model', '--folder', self.work), 'tureen: Turn 1\n')
        request, session = self.request(), self.session()['settings']
        self.assertEqual((request['target'], request['tools'], request['system'], request['thinking'], request['skills']),
                         (rec.target(LOCAL['hostId'], LOCAL['model']), TOOLS, SYSTEM, True, {'on': False}))
        self.assertEqual(self.offered(), TOOLS)
        self.assertEqual((session['overrides'], session['agent']),
                         (SETTINGS, {'id': saved.SMALL_ID, 'name': 'Small Model', 'updatedAt': saved.SMALL_AT}))
        self.assertIn('Without --folder, the agent’s tools for files and commands are left out: ',
                      self.run_it('Small Model'))
        self.assertEqual((self.request()['tools'], self.offered()), ([], []))

    def test_a_person_s_own_agent_of_the_name_is_found_first(self):
        self.runtime.engine.agent_store.put({'format': 1, 'name': 'Small Model', 'system': 'Mine.', 'tools': ['kit_read']})
        self.run_it('Small Model')
        self.assertEqual((self.request()['system'], self.request()['tools']), ('Mine.', ['kit_read']))
        self.assertNotEqual(self.session()['settings']['agent']['id'], saved.SMALL_ID)
        self.assertEqual(self.agents(), ['Small Model'])

    def test_show_and_export_give_it_delete_refuses_it_and_list_does_not_list_it(self):
        status, out, err = self.tureen('agents', 'show', 'SMALL MODEL')
        self.assertEqual((status, err), (statuses.OK, ''))
        for line in ('Name: Small Model', 'Thinking: On', 'Skills: Off', '  limits.max_turns: 20',
                     '  ' + SYSTEM.splitlines()[0]):
            self.assertIn(line, out.splitlines())
        status, out, _err = self.tureen('agents', 'show', 'Small Model', '--json')
        self.assertEqual(json.loads(out), saved.small_model())
        status, out, err = self.tureen('agents', 'export', 'Small Model')
        self.assertEqual((status, json.loads(out)), (statuses.OK, saved.small_model()['document']), err)
        # The file, under another name, is imported.
        path = self.written({**json.loads(out), 'name': 'Mine'})
        self.assertEqual(self.tureen('agents', 'import', path)[0], statuses.OK)
        status, out, err = self.tureen('agents', 'delete', 'Small Model', '--yes-delete')
        self.assertEqual((status, out, err),
                         (statuses.USAGE, '', 'tureen: Small Model is built in, and cannot be deleted.\n'))
        status, out, _err = self.tureen('agents', 'list')
        self.assertEqual([line.split('\t')[0] for line in out.splitlines()], ['Mine'])
        status, _out, err = self.ask('--agent', 'Agent', 'Do it.')
        self.assertEqual((status, err), (statuses.USAGE, 'tureen: There is no agent named Agent. tureen agents list '
                                                         'gives the agents.\n'))


class PageTests(unittest.TestCase):
    def setUp(self):
        self.text = PAGE.read_text(encoding='utf-8')

    def test_what_a_person_s_own_instructions_add_is_what_they_come_to(self):
        """WP-365: some of the most the setting takes, by the estimate, with the lines round them."""
        found = re.search(r'(\d+) bytes of them about (\d+) tokens .*? the most they can be, (\d+) KiB, about ([\d,]+),', self.text)
        self.assertIsNotNone(found)
        some, taken, most, whole = (int(each.replace(',', '')) for each in found.groups())  # type: ignore[union-attr]
        self.assertEqual(most * 1024, OWN_INSTRUCTIONS_BYTES)
        for size, said in ((some, taken), (OWN_INSTRUCTIONS_BYTES, whole)):
            with self.subTest(size=size):
                self.assertAlmostEqual(estimate_tokens(own_instructions.block({'content': 'x' * size}) or ''), said, delta=20)
        self.assertIn(f'about {whole:,} at most', self.text)

    def rows(self, heading):
        """The rows of the table under the column names `heading`, without the line of dashes."""
        part = self.text[self.text.index(heading):].splitlines()[2:]
        end = next((number for number, line in enumerate(part) if not line.startswith('|')), len(part))
        return [[cell.strip() for cell in line.strip('|').split('|')] for line in part[:end]]

    def test_the_page_s_tables_are_what_the_agent_holds(self):
        named = [re.fullmatch(r'\*\*(.+)\*\* \(`(\w+)`\)', row[0]).groups()  # type: ignore[union-attr]
                 for row in self.rows('| Tool | Why |')]
        self.assertEqual([name for _title, name in named], saved.SMALL['tools'])
        registry = default_registry()
        values = {}
        for row in self.rows('| Setting | Value | Why |'):
            label, key = re.fullmatch(r'\*\*(.+)\*\* \(`([a-z_.]+)`\)', row[0]).groups()  # type: ignore[union-attr]
            self.assertEqual(label, registry.get(key).label())
            values[key] = row[1]
        self.assertEqual(values, {key: 'Off' if value is False else f'{value:,}'
                                  for key, value in SETTINGS.items()})
        self.assertIn(f'The usual {registry.get("agent.instructions_kib").default} could fill', self.text)
        self.assertIn(f'{registry.get("agent.assumed_context").default:,} unless you change it, and 8,192 with',
                      self.text)
        self.assertEqual(len(saved.SMALL['system'].splitlines()), 6)

    def test_the_sizes_table_is_what_the_settings_give(self):
        registry = default_registry()
        share, factor = registry.get(AUTO_OUTPUT_SHARE).default, registry.get(READING_FACTOR).default
        rows = self.rows("| The model's context |")
        self.assertEqual(len(rows), 3)
        for row, context in zip(rows, (8192, 16384, 32768)):
            with self.subTest(context=context):
                self.assertIn(f'({context:,})', row[0])
                self.assertEqual(row[1], f'{context * share // 100:,}')
                self.assertEqual(row[2], f'{int(context * contexts.AUTO_SHARE / 100) * factor * 4 // 1024} KiB')
        self.assertIn(f'**{registry.get(AUTO_OUTPUT_SHARE).label()}**, {share} unless changed', self.text)

    def test_the_tools_and_the_rows_it_names_are_tureen_s_and_the_index_and_the_agents_page_link_it(self):
        costs = [cell.strip('`') for row in self.rows('| Tool | Tokens |') for cell in row[::2]]
        self.assertEqual((len(costs), len(set(costs))), (21, 21))
        self.assertLessEqual(set(TOOLS), set(costs))
        for words in ('Context Size (tokens)', 'Context size (tokens)', 'Manage Models', 'Save as Agent…'):
            self.assertIn(f'**{words}**', self.text)
        for name in ('README.md', 'agents.md', 'command-line.md'):
            self.assertIn('(small-models.md', (PAGE.parent / name).read_text(encoding='utf-8'))


class CostTests(NewAgentCase):
    def test_the_tools_the_page_costs_are_a_new_tab_s_and_each_is_named_by_its_title(self):
        listed = {tool['name']: tool['title'] for tool in self.engine.list_tools({'preset': 'agent'})['tools']}
        text = PAGE.read_text(encoding='utf-8')
        named = set(re.findall(r'\| `(\w+)` \| \d+', text))
        # Commands and git, which the measured build did not offer, are not in the table, nor are `read_document` and the
        # two that keep something in the library and the one that sends a notification, which came after it (WP-362,
        # WP-370, WP-372) and have a table of their own, with the three of an agent's notes (WP-374) and the one that draws
        # a diagram into a file (WP-399), the one that writes a skill (WP-422) and the one that reads a project's plans (WP-466).
        registry = self.runtime.context.tools
        self.assertEqual({*registry.names('tureen'), *registry.names('os'), *presets.OWN_TOOLS}
                         - {'shell', 'command', 'git', 'read_document', EXPORT_DIAGRAM, presets.PROJECT_PLANS}, named)
        self.assertIn('**Read Document** (`read_document`)', text)
        for later in ('**Create Collection** (`create_collection`)', '**Add to Collection** (`add_to_collection`)',
                      '**Send Notification** (`notify`)', '**Save Note** (`remember`)', '**Find Notes** (`recall`)',
                      '**Forget Note** (`forget`)', '**Create a Skill** (`create_skill`)', '**Export Diagram** (`export_diagram`)', '**Read Resource** (`read_resource`)',
                      '**Read Project Plans** (`project_plans`)', '**Write Project Plan** (`write_project_plan`)',
                      '**Update Project Tasks** (`update_project_tasks`)', '**Draw Project Diagram** (`draw_project_diagram`)'):
            self.assertIn(later, text)
        for title, name in re.findall(r'\*\*([^*|]+)\*\* \(`(\w+)`\)', text):
            if name in listed and name != 'shell':
                self.assertEqual(title, listed[name])

    def test_the_later_tools_figures_are_their_definitions_by_the_estimate(self):
        """WP-365: the second table, and what the page says a new tab's request takes."""
        text = PAGE.read_text(encoding='utf-8')
        rows = re.findall(r'^\| \*\*[^*|]+\*\* \(`(\w+)`\)[^|]*\| ([\d,]+) \| ([\d,]+) \|$', text, re.M)
        self.assertEqual([name for name, *_figures in rows], [READ_DOCUMENT, CREATE_COLLECTION, ADD_TO_COLLECTION, NOTIFY,
                                                              REMEMBER, RECALL, FORGET, presets.CREATE_SKILL, EXPORT_DIAGRAM,
                                                              READ_RESOURCE, presets.PROJECT_PLANS, *presets.PLAN_CHANGES])
        for name, size, tokens in rows:
            wire, = self.runtime.context.tools.tool_set([name]).wire_tools()
            said = json.dumps(wire, ensure_ascii=False)
            with self.subTest(tool=name):
                self.assertEqual((size, tokens), (f'{len(said.encode()):,}', f'{estimate_tokens(said):,}'))
        # And in a run that began in a project (WP-438).
        said = json.dumps(_wire(memory.ProjectRemember(*[None] * 5)), ensure_ascii=False)
        self.assertIn(f'for the project too, which makes it {len(said.encode()):,} bytes, about {estimate_tokens(said):,} tokens.', text)
        found = re.search(r'all its tools take about ([\d,]+) tokens in a working folder and ([\d,]+) with none', text)
        self.assertIsNotNone(found)
        registry = self.runtime.context.tools
        with patch.object(flatpak, 'FLATPAK_INFO', os.path.join(self.root, 'none')):  # git is offered
            for folder, said in zip((True, False), found.groups()):  # type: ignore[union-attr]
                names = presets.default_tools(presets.PRESETS['agent'], registry, folder=folder)
                names = [name for name in names if name != READ_RESOURCE and not name.startswith('kit_')]
                names = presets.with_document([*names, *registry.names('memory'), *presets.OWN_TOOLS, presets.CREATE_SKILL])
                names = [name for name in names if name not in (presets.PROJECT_PLANS, *presets.PLAN_CHANGES)]  # a session in a project alone
                taken = estimate_tokens(json.dumps(registry.tool_set(names).wire_tools(), ensure_ascii=False))
                # What was measured has the two that load and read a skill too, which a run is given by its skills.
                with self.subTest(folder=folder, taken=taken):
                    self.assertTrue(taken < int(said.replace(',', '')) < taken + 500)


if __name__ == '__main__':
    unittest.main()
