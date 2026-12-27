"""The Agents group of Preferences' MCP clients page (WP-360, `widgets.mcp_agents`), over an engine in process with the
kit's tools and the file tools: nothing allowed to begin with; an agent allowed by the dialog, listed by an outside client
and gone from it once removed; the sentence of what a client could have an agent do; an agent that has more since, by each
kind, allowed again; one with no more; one gone, one whose folder is no longer granted, one with no limit of tool calls;
an entry's folders edited; and two windows that write one after the other. Every wait is for what it asserts."""
import os
import shutil
import tempfile
import unittest
from unittest.mock import patch

from mcp_client import FIRST, McpClient
from src.agent import presets
from src.agent.subagents import agent_tools
from src.engine.calls import EngineService
from src.engine.server import Server
from src.settings_registry import MCP_AGENTS
from src.tools import contain, git, os as os_tools, os_shell, os_write
from src.tools.registry import AGENTS
from src.widgets import mcp_agents
from src.widgets.mcp_agents import McpAgents, does_words, new_words, with_entry
from test_preferences import PageCase, label_texts
from test_ui import pump_until

CALLS = 'limits.max_tool_calls'
NOTHING: dict = {'tools': [], 'runs': [], 'models': [], 'skills': [], 'recipes': [], 'subagents': False}

UNASKED = 'In this folder it changes files without asking you.'
CONTAINED = 'A command that runs contained with the network off is not asked about.'


class AgentsPageTests(PageCase):
    def prepare(self):
        super().prepare()
        self.engine = self.context.engine
        self.engine.containment = contain.Check(contain.ASK_BY_RULE, contain.SWITCHED_OFF, 'Not contained.')
        # The file tools and the tools of sub-agents, as the runtime registers them: named here, and never called.
        self.context.tools.register(os_tools.SOURCE, [
            *os_tools.os_tools(), *os_write.write_tools(None, None),
            *os_shell.shell_tools(lambda: None, None, None, lambda: None, None, None),
            *git.git_tools(None, None, None, lambda: None)])
        self.context.tools.register(AGENTS, agent_tools())
        self.root = os.path.realpath(tempfile.mkdtemp(prefix='tureen-agents-page-'))
        self.addCleanup(shutil.rmtree, self.root, True)
        self.folders: dict = {}

    def folder(self, name, trust='ask') -> str:
        path = os.path.join(self.root, name)
        os.makedirs(path)
        self.folders[path] = self.engine.add_folder({'path': path, 'trust': trust})['id']
        return path

    def agent(self, name='Reviewer', agent_id=None, **document) -> str:
        return self.engine.put_agent({'document': {'format': 1, 'name': name, **document},
                                      **({'id': agent_id} if agent_id else {})})['agent']['id']

    def allow(self, agent_id, folder, folders=()):
        """An entry written elsewhere, as another window writes it."""
        allowed, = [each['allowed'] for each in self.engine.agents_for_clients()['agents'] if each['id'] == agent_id]
        self.engine.set_setting({'key': MCP_AGENTS, 'value': [*self.entries(), {
            'agent': agent_id, 'folder': folder, 'folders': list(folders), 'allowed': allowed}]})

    def entries(self) -> list:
        return self.engine.get_settings({'keys': [MCP_AGENTS]})['values'][MCP_AGENTS]['value']

    @property
    def page(self) -> McpAgents:
        found = next(row for row in self.dialog.column_rows if type(row) is McpAgents)
        pump_until(lambda: found.loaded)
        return found

    def said(self, agent_id) -> str:
        row = self.page.rows.get(agent_id)
        return row.get_subtitle() if row is not None else ''

    def says(self, agent_id, words):
        pump_until(lambda: words in self.said(agent_id))

    def opened(self, button):
        button.emit('clicked')
        dialog = self.page.dialog
        pump_until(lambda: dialog.get_mapped())
        return dialog

    def client(self) -> McpClient:
        folder = tempfile.mkdtemp(prefix='ta')
        self.addCleanup(shutil.rmtree, folder, True)
        path = os.path.join(folder, 's')
        engine = getattr(self.engine, 'inner', self.engine)
        server = Server(path, EngineService(engine, f'unix:{path}', '0.0-test'), marks=lambda _sock: False).start()
        self.addCleanup(server.stop)
        made = McpClient(path, FIRST)
        self.addCleanup(made.close)
        made.initialize()
        return made

    def test_an_agent_is_allowed_by_the_dialog_offered_to_a_client_and_removed(self):
        page, client = self.page, self.client()
        self.assertEqual((page.rows, page.list.get_visible()), ({}, False))
        dialog = self.opened(page.allow_button)
        self.assertIn('Save an agent in the Agents tab first.', label_texts(dialog))
        self.assertFalse(dialog.allow_button.get_sensitive())
        # Read again as an agent is saved and a folder is granted, the dialog open.
        agent_id = self.agent(tools=['read', 'edit'])
        pump_until(lambda: 'Grant a folder to agents first.' in label_texts(dialog))
        self.assertFalse(dialog.allow_button.get_sensitive())
        work, other = self.folder('work'), self.folder('other', 'trusted')
        pump_until(lambda: dialog.allow_button.get_sensitive() and len(dialog.paths) == 2)
        dialog.folder_row.set_selected(dialog.paths.index(work))
        self.assertEqual(dialog.folder_row.get_subtitle(), 'Ask Before Writing')
        self.assertEqual(dialog.sentence.get_text(),
                         f'A client can have it read files (read) and change files (edit) in {work}.')
        self.assertEqual(dialog.bounds.get_text(), 'A client’s run is never without a limit of tool calls, works for 30 '
                                                   'minutes at most, and each client has one at a time.')
        self.assertEqual((list(dialog.further), dialog.further[other].get_subtitle()),
                         ([other], 'Write Without Asking'))
        dialog.further[other].set_active(True)
        self.assertTrue(dialog.sentence.get_text().endswith(f'in {work}, and in 1 more folder.'))
        dialog.allow_button.emit('clicked')
        self.says(agent_id, f'change files (edit) in {work}, and in 1 more folder.')
        entry, = self.entries()
        self.assertEqual((entry['agent'], entry['folder'], entry['folders'], entry['allowed']['tools']),
                         (agent_id, work, [other], ['edit', 'read']))
        self.assertEqual(page.rows[agent_id].get_title(), 'Reviewer')
        self.assertIn('- Reviewer', client.result('tools/list')['tools'][-3]['description'])
        dialog = self.opened(page.allow_button)
        self.assertIn('Every agent you saved is allowed already.', label_texts(dialog))
        dialog.force_close()
        page.removers[agent_id].emit('clicked')
        pump_until(lambda: not page.rows and self.entries() == [])
        self.assertNotIn('run_agent', [tool['name'] for tool in client.result('tools/list')['tools']])
        self.assertEqual(client.tool('run_agent', {'agent': 'Reviewer', 'task': 'x'})['error']['message'],
                         'Unknown tool: run_agent')

    def test_the_sentence_says_what_the_agent_s_tools_do_and_where_it_does_not_ask(self):
        work, free = self.folder('work'), self.folder('free', 'trusted')
        cases = [(['ls', 'write', 'shell', 'command', 'git'], work,
                  f'A client can have it read files (ls), change files (write), run commands (shell, command) and use git '
                  f'(git) in {work}. {CONTAINED}'),
                 (['write'], work, f'A client can have it change files (write) in {work}.'),
                 (['ls'], free, f'A client can have it read files (ls) in {free}.'),
                 (['write'], free, f'A client can have it change files (write) in {free}. {UNASKED}'),
                 (['git'], free, f'A client can have it use git (git) in {free}. {UNASKED}'),
                 (['shell'], free, f'A client can have it run commands (shell) in {free}. {CONTAINED}'),
                 (['write', 'shell'], free, 'A client can have it change files (write) and run commands (shell) in '
                                            f'{free}. {UNASKED} {CONTAINED}'),
                 (['kit_read'], free, 'A client can have it work with its other tools. It reaches no files and runs no '
                                      'commands.')]
        for number, (tools, folder, words) in enumerate(cases):
            with self.subTest(tools=tools):
                agent_id = self.agent(f'Agent {number}', tools=tools)
                self.allow(agent_id, folder)
                self.says(agent_id, words)
                self.assertEqual(self.said(agent_id), words)
        outside = {'reaches': {'read': [], 'change': [], 'run': [], 'git': []}, 'outside': True}
        self.assertIn('those of outside MCP servers among them', does_words(outside, work, 0, 'ask'))

    def test_an_agent_that_has_more_waits_until_it_is_allowed_again(self):
        work = self.folder('work')
        default = presets.PRESETS[presets.AGENT]
        own = patch.dict(presets.PRESETS, {presets.AGENT: presets.Preset(default.name, default.sources, default.prompt,
                                                                         own=presets.OWN_TOOLS)})
        self.enterContext(own)
        self.engine.put_recipe({'document': {'format': 1, 'name': 'Ask', 'prompt': 'Answer it.'}})
        host = self.host['id']
        self.engine.set_allowed_models({'profile': 'mcp', 'models': [{'hostId': host, 'model': None}]})
        base = {'tools': ['read'], 'allowedModels': [{'hostId': host, 'model': 'one'}],
                'skills': {'choices': {'tidy': 'off'}}}
        agent_id = self.agent(**base)
        self.allow(agent_id, work)
        self.says(agent_id, 'read files (read)')
        page, named = self.page, self.host['name']
        # Another change of it leaves it offered.
        self.agent('Editor', agent_id, **base, system='Be brief.')
        pump_until(lambda: page.rows[agent_id].get_title() == 'Editor')
        self.assertNotIn(agent_id, page.again)
        base = {**base, 'tools': ['read', *presets.AGENT_TOOLS]}
        for change, words in (
                ({}, 'sub-agents'), ({'target': {'hostId': host, 'model': 'one'}}, f'the model one on {named}'),
                ({'tools': [*base['tools'], 'write']}, 'the tool write'),
                ({'allowedModels': [{'hostId': host, 'model': 'one'}, {'hostId': host, 'model': 'two'}]},
                 f'the model two on {named}'),
                ({'allowedModels': [{'hostId': host, 'model': None}]}, f'every model of {named}'),
                ({'skills': {}}, 'the skill tidy'), ({'agentRecipes': ['Ask']}, 'the recipe Ask')):
            with self.subTest(words=words):
                base = {**base, **change}
                self.agent('Editor', agent_id, **base)
                self.says(agent_id, f'Changed since you allowed it: it now also has {words}. Clients cannot start it '
                                    'until you allow it again.')
                page.again[agent_id].emit('clicked')
                self.says(agent_id, 'A client can have it read files')
                self.assertNotIn(agent_id, page.again)

    def test_a_model_clients_may_not_use_is_said_until_it_is_added(self):
        host = self.host['id']
        agent_id = self.agent(tools=['read'], target={'hostId': host, 'model': 'one'})
        self.allow(agent_id, self.folder('work'))
        self.says(agent_id, 'Its model is not among the models MCP clients may use, so its runs are refused. Add it under '
                            'Models, or choose another for the agent.')
        self.engine.set_allowed_models({'profile': 'mcp', 'models': [{'hostId': host, 'model': 'one'}]})
        self.says(agent_id, 'A client can have it read files (read)')

    def test_a_model_new_twice_over_is_said_once(self):
        self.assertEqual(new_words({**NOTHING, 'runs': ['h/one', 'h/two'], 'models': ['h/one']}, str),
                         'the models one on h, two on h')

    def test_at_most_six_names_are_said_by_kind(self):
        words = new_words({**NOTHING, 'subagents': True, 'tools': ['a', 'b', 'c'], 'models': ['*', 'h/m/n'],
                           'skills': ['s'], 'recipes': ['r', 't']}, lambda host: host.upper())
        self.assertEqual(words, 'sub-agents, the tools a, b, c, every model, the model m/n on H and 3 more')

    def test_an_agent_gone_a_folder_no_longer_granted_and_no_limit_are_said(self):
        work, other = self.folder('work'), self.folder('other')
        first, second = self.agent('First', tools=['read']), self.agent('Second', tools=['read'])
        self.allow(first, work, [other])
        self.allow(second, work)
        self.says(first, 'and in 1 more folder.')
        self.engine.set_setting({'key': CALLS, 'value': None, 'profile': 'mcp'})
        self.says(second, 'Its tool calls have no limit, so clients cannot start it.')
        self.engine.clear_setting({'key': CALLS, 'profile': 'mcp'})
        self.engine.remove_folder({'id': self.folders[other]})
        self.says(first, f'{other} is no longer granted to agents. Clients cannot start it until you grant the folder '
                         'again or choose another.')
        self.engine.delete_agent({'id': first})
        self.says(first, 'This agent no longer exists.')
        page = self.page
        self.assertFalse(page.editors[first].get_sensitive())
        # The gone one does not keep the other from being edited, and can be removed.
        third = self.folder('third')
        pump_until(lambda: len(page.folders) == 2)
        dialog = self.opened(page.editors[second])
        self.assertEqual((dialog.get_title(), dialog.agent_row.get_visible(), dialog.folder), ('Edit Second', False, work))
        dialog.folder_row.set_selected(dialog.paths.index(third))
        dialog.allow_button.emit('clicked')
        self.says(second, f'in {third}.')
        page.removers[first].emit('clicked')
        pump_until(lambda: [entry['agent'] for entry in self.entries()] == [second])
        self.assertFalse(page.notice.get_visible())

    def test_a_write_drops_no_entry_another_window_wrote_and_puts_none_back(self):
        work = self.folder('work')
        first, second = self.agent('First', tools=['read']), self.agent('Second', tools=['read'])
        self.allow(first, work)
        self.says(first, 'read files')
        page = self.page
        dialog = self.opened(page.editors[first])
        with patch.object(page, 'refresh'):  # what this page shows stays as it was read before the other's writes
            self.allow(second, work)
            page.removers[first].emit('clicked')
            pump_until(lambda: [entry['agent'] for entry in self.entries()] == [second])
            dialog.allow_button.emit('clicked')  # saved after the entry was removed: it is not put back
            page.lane.submit(lambda: None)
            self.settle()
        page.refresh()
        self.says(second, 'read files')
        self.assertEqual([entry['agent'] for entry in self.entries()], [second])
        entry = {'agent': first, 'folder': work}
        self.assertEqual((with_entry([], entry, True), with_entry([], entry, False)), ([entry], []))
        self.assertEqual(mcp_agents.with_entry([{'agent': first}, {'agent': second}], entry, True),
                         [entry, {'agent': second}])


if __name__ == '__main__':
    unittest.main()
