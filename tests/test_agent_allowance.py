"""What a person lets outside MCP clients start, worked out from the agents as they are now (`agent.allowance`, WP-360):
what an agent is laid with, kind by kind; what goes beyond what was allowed and what does not; and `agents/forClients`,
how each entry of `mcp_server.agents` stands and what each saved agent's tools do."""
import unittest
from dataclasses import replace
from unittest.mock import patch

from src.agent import allowance, presets
from src.engine import own
from src.settings_registry import MCP_AGENTS
from src.tools import contain
from src.tools.types import NEVER_OUTSIDE
from test_agent_folders import Places
from test_agent_loop import AgentCase

HOST, OTHER = 'a41d', 'b52e'
SUB_AGENTS = ['spawn_agent', 'wait_agent', 'send_input', 'close_agent', 'list_agents']
CALLS = 'limits.max_tool_calls'


def model(host=HOST, name='one'):
    return {'hostId': host, 'model': name}


class AllowanceCase(Places, AgentCase):
    def setUp(self):
        super().setUp()
        self.make_places()
        self.db.folders.environ = self.environ
        self.granted = self.db.folders.add(self.work)
        for host in (HOST, OTHER):
            self.db.settings.add_allowed_model('mcp', host, None)
        self.engine.containment = contain.Check(contain.ASK_BY_RULE, contain.SWITCHED_OFF, 'Not contained.')
        # The one default with the loop's own tools, as the application has it, and the kit's.
        default = presets.PRESETS[presets.AGENT]
        self.enterContext(patch.dict(presets.PRESETS, {presets.AGENT: presets.Preset(
            default.name, default.sources, default.prompt, own=(*presets.OWN_TOOLS, presets.CREATE_SKILL))}))
        for name in ('Ask', 'Tell'):
            self.engine.put_recipe({'document': {'format': 1, 'name': name, 'prompt': 'Answer it.'}})

    def agent(self, name='Reviewer', agent_id=None, **document) -> str:
        made = {'format': 1, 'name': name, **document}
        return self.engine.put_agent({'document': {key: value for key, value in made.items() if value is not None},
                                      **({'id': agent_id} if agent_id else {})})['agent']['id']

    def now(self, agent_id) -> dict:
        return allowance.allowance(self.engine.get_agent({'id': agent_id}), allowance.Around(self.engine))

    def listing(self) -> dict:
        made = self.engine.agents_for_clients()
        own.result('agents/forClients', made)
        return made

    def allow(self, *ids, folder=None, folders=()):
        self.engine.set_setting({'key': MCP_AGENTS, 'value': [
            {'agent': agent_id, 'folder': folder or self.work, 'folders': list(folders), 'allowed': self.now(agent_id)}
            for agent_id in ids]})


class AllowanceTests(AllowanceCase):
    def test_what_an_agent_is_laid_with_is_kept_by_kind_sorted_and_once(self):
        gone = self.engine.put_recipe({'document': {'format': 1, 'name': 'Missing', 'prompt': 'Answer it.'}})['recipe']
        made = self.agent(
            tools=['write', 'read', *SUB_AGENTS], target=model(),
            roles={'writer': model(OTHER, 'org/two')}, agentRecipes=['tell', 'Ask', 'Missing'],
            allowedModels=[{'hostId': HOST, 'model': None}], skills={'choices': {'b': 'always', 'a': 'off'}})
        self.engine.delete_recipe({'id': gone['id']})
        self.assertEqual(self.now(made), {'tools': sorted(['write', 'read', *SUB_AGENTS]),
                                 'runs': ['a41d/one', 'b52e/org/two'], 'models': ['a41d/*'], 'skills': ['!a', '*', 'b'],
                                 'recipes': ['Ask', 'tell'], 'subagents': True})

    def test_an_agent_that_names_nothing_has_the_default_s_tools_and_every_model(self):
        found = self.now(self.agent())
        default = [tool['name'] for tool in self.engine.list_tools({'preset': 'agent'})['tools']
                   if tool['name'] not in NEVER_OUTSIDE]  # which no client's run has
        self.assertEqual((found['tools'], found['runs'], found['models'], found['skills'], found['recipes']),
                         (sorted(default), [], ['*'], ['*'], []))
        # Recipes are for sub-agents, and no skills are none by any name.
        found = self.now(self.agent('Alone', tools=['read'], agentRecipes=['Ask'],
                                    skills={'on': False, 'choices': {'a': 'always'}}))
        self.assertEqual((found['recipes'], found['skills'], found['subagents']), ([], [], False))

    def test_each_kind_of_widening_is_seen_and_each_other_change_is_none(self):
        base = {'tools': ['read', 'write'], 'target': model(), 'allowedModels': [model()], 'agentRecipes': ['Ask'],
                'skills': {'choices': {'a': 'off', 'b': 'choose'}}, 'settings': {CALLS: 5}}
        delegating = {**base, 'tools': ['read', *SUB_AGENTS]}
        unlisted = {**base, 'allowedModels': None}
        nothing = {'tools': [], 'runs': [], 'models': [], 'skills': [], 'recipes': [], 'subagents': False}
        cases = [
            ('a tool', base, {'tools': ['read', 'write', 'edit']}, {'tools': ['edit']}),
            ('the default tools', {**base, 'tools': ['read']}, {'tools': ['read', *SUB_AGENTS]},
             {'subagents': True, 'recipes': ['Ask']}),
            ('one of sub-agents alone', base, {'tools': ['read', 'spawn_agent']}, {'tools': ['spawn_agent']}),
            ('a target', base, {'target': model(name='two')}, {'runs': ['a41d/two']}),
            ('a target where there was none', {**base, 'target': None}, {'target': model()}, {'runs': ['a41d/one']}),
            ('a target with no list', unlisted, {'target': model(OTHER, 'z')}, {'runs': ['b52e/z']}),
            ('a target of a host its list has whole', {**base, 'allowedModels': [{'hostId': HOST, 'model': None}]},
             {'target': model(name='two')}, {'runs': ['a41d/two']}),
            ('a role', base, {'roles': {'writer': model(OTHER)}}, {'runs': ['b52e/one']}),
            ('a role\'s model with no list', {**unlisted, 'roles': {'writer': model(OTHER)}},
             {'roles': {'writer': model(OTHER, 'z')}}, {'runs': ['b52e/z']}),
            ('an allowed model', base, {'allowedModels': [model(), model(OTHER, 'x/y')]}, {'models': ['b52e/x/y']}),
            ('a host', base, {'allowedModels': [{'hostId': HOST, 'model': None}]}, {'models': ['a41d/*']}),
            ('every model', base, {'allowedModels': None}, {'models': ['*']}),
            ('a skill no longer off', base, {'skills': {'choices': {'b': 'choose'}}}, {'skills': ['a']}),
            ('a skill off now offered', base, {'skills': {'choices': {'a': 'always', 'b': 'off'}}}, {'skills': ['a']}),
            ('a skill named', base, {'skills': {'choices': {'a': 'off', 'b': 'choose', 'c': 'always'}}},
             {'skills': ['c']}),
            ('skills at all', {**base, 'skills': {'on': False}}, {'skills': None}, {'skills': ['*']}),
            ('a recipe', delegating, {'agentRecipes': ['Ask', 'Tell']}, {'recipes': ['Tell']}),
            # None of these is more.
            ('a name and words', base, {'name': 'Other', 'description': 'New.', 'system': 'Be brief.'}, {}),
            ('thinking and a limit', base, {'thinking': True, 'settings': {CALLS: 500}, 'speed': 'fast'}, {}),
            ('less', delegating, {'tools': ['read'], 'agentRecipes': None, 'allowedModels': [],
                                  'skills': {'on': False}}, {}),
            ('a target taken away', unlisted, {'target': None}, {}),
            ('a role\'s model taken away', {**unlisted, 'roles': {'writer': model(OTHER)}}, {'roles': None}, {}),
            ('a model of an allowed host', {**base, 'allowedModels': [{'hostId': HOST, 'model': None}]},
             {'allowedModels': [model(name='two')]}, {}),
            ('a skill loaded that was offered', base, {'skills': {'choices': {'a': 'off', 'b': 'always'}}}, {}),
            ('a skill switched off', base, {'skills': {'choices': {'a': 'off', 'b': 'off'}}}, {}),
            ('a recipe\'s case', delegating, {'agentRecipes': ['ASK']}, {})]
        for number, (what, before, change, new) in enumerate(cases):
            with self.subTest(what=what):
                agent_id = self.agent(f'Agent {number}', **before)
                self.allow(agent_id)
                self.agent(agent_id=agent_id, **{'name': f'Agent {number}', **before, **change})
                entry, = self.listing()['entries']
                self.assertEqual((entry['state'], entry.get('new')),
                                 ('widened', {**nothing, **new}) if new else ('offered', None))
                self.engine.delete_agent({'id': agent_id})
                self.assertEqual(self.listing()['entries'][0]['state'], 'gone')

    def test_a_tool_the_default_gets_later_is_a_new_one(self):
        agent_id = self.agent()
        self.allow(agent_id)
        held = allowance.entries(self.engine)[0]
        fewer = {**held['allowed'], 'tools': [name for name in held['allowed']['tools'] if name != 'kit_read']}
        self.engine.set_setting({'key': MCP_AGENTS, 'value': [{**held, 'allowed': fewer}]})
        self.assertEqual(self.listing()['entries'][0]['new']['tools'], ['kit_read'])

    def test_one_that_names_no_tools_and_was_allowed_before_the_search_was_a_default_waits_again(self):
        """WP-379: the host's web search, which the default has since, is a tool more."""
        agent_id = self.agent()
        named = self.agent('Named', tools=['read'])
        self.assertIn('web_search', self.now(agent_id)['tools'])
        self.allow(agent_id, named)
        held, other = allowance.entries(self.engine)
        fewer = {**held['allowed'], 'tools': [name for name in held['allowed']['tools'] if name != 'web_search']}
        self.engine.set_setting({'key': MCP_AGENTS, 'value': [{**held, 'allowed': fewer}, other]})
        first, second = self.listing()['entries']
        self.assertEqual((first['state'], first['new']['tools']), (allowance.WIDENED, ['web_search']))
        self.assertNotEqual(second['state'], allowance.WIDENED)

    def test_a_tool_no_client_s_run_has_is_no_part_of_what_was_allowed(self):
        """WP-374: one of `NEVER_OUTSIDE` the default gets later, or an agent names, widens nothing."""
        found = presets.PRESETS[presets.AGENT]
        self.enterContext(patch.dict(presets.PRESETS, {presets.AGENT: replace(
            found, sources=(*found.sources, 'servers', 'collections', 'notices'), alone=(presets.MEMORY,))}))
        default = {tool['name'] for tool in self.engine.list_tools({'preset': 'agent'})['tools']}
        # The two that change a project's plans are in no list: they come with `project_plans`, which is in this one (WP-466).
        self.assertEqual(set(NEVER_OUTSIDE) - default, set(presets.PLAN_CHANGES))
        agent_id = self.agent()
        self.assertEqual(self.now(agent_id)['tools'], sorted(default - set(NEVER_OUTSIDE)))
        self.allow(agent_id)  # as an entry kept before any of them was
        held = allowance.entries(self.engine)[0]

        def state(tools):
            self.engine.set_setting({'key': MCP_AGENTS, 'value': [{**held, 'allowed': {**held['allowed'], 'tools': tools}}]})
            entry, = self.listing()['entries']
            return entry['state'], entry.get('new', {}).get('tools')
        before = held['allowed']['tools']
        self.assertEqual(state(before), ('offered', None))
        self.assertEqual(state(sorted([*before, *NEVER_OUTSIDE])), ('offered', None))  # one kept with them
        self.assertEqual(state([name for name in before if name != 'read_document']), ('widened', ['read_document']))
        named = self.agent('Named', tools=['kit_read'])
        self.allow(named)
        self.agent('Named', agent_id=named, tools=['kit_read', 'remember', 'notify'])
        self.assertEqual((self.listing()['entries'][0]['state'], self.now(named)['tools']), ('offered', ['kit_read']))
        # One that names the tool that writes a skill, allowed while clients' runs still had it (WP-422).
        writer = self.agent('Writer', tools=['kit_read', presets.CREATE_SKILL])
        self.allow(writer)
        held = allowance.entries(self.engine)[0]
        self.assertEqual(state(['create_skill', 'kit_read']), ('offered', None))
        self.assertEqual(self.now(writer)['tools'], ['kit_read'])

    def test_how_an_entry_stands_and_what_an_agent_s_tools_do(self):
        first, second = self.agent('A', tools=['grep', 'read', 'edit', 'shell', 'command', 'git', 'kit_read']), \
            self.agent('B', tools=['kit_read'])
        self.db.folders.add(self.other)
        self.allow(first, second, folders=[self.other])
        found = self.listing()
        self.assertEqual([(one['name'], one['reaches'], one['outside']) for one in found['agents']], [
            ('A', {'read': ['grep', 'read'], 'change': ['edit'], 'run': ['shell', 'command'], 'git': ['git']}, False),
            ('B', {'read': [], 'change': [], 'run': [], 'git': []}, False)])
        self.assertEqual([one['state'] for one in found['entries']], ['offered', 'offered'])
        self.engine.set_setting({'key': CALLS, 'value': None, 'profile': 'mcp'})
        self.agent('B', agent_id=second, tools=['kit_read'], settings={CALLS: 9})  # its own limit is one
        self.assertEqual([one['state'] for one in self.listing()['entries']], ['noLimit', 'offered'])
        self.db.folders.remove(next(row['id'] for row in self.db.folders.folders() if row['path'] == self.other))
        for entry in self.listing()['entries']:
            self.assertEqual((entry['state'], entry['missing']), ('notGranted', self.other))

    def test_an_agent_and_its_entry_are_of_one_reading(self):
        agent_id = self.agent(tools=['read'])
        self.allow(agent_id)
        self.agent(agent_id=agent_id, tools=['read', 'write'])
        with patch.object(self.engine, 'get_agent', side_effect=AssertionError('The agent is read again')):
            found = self.listing()
        self.assertEqual((found['agents'][0]['allowed']['tools'], found['entries'][0]['new']['tools']),
                         (['read', 'write'], ['write']))

    def test_a_model_of_its_own_that_clients_may_not_use_is_said_after_every_other_state(self):
        own_model, none = self.agent('A', target=model(name='two')), self.agent('B')
        self.allow(own_model, none)

        def states():
            return [one['state'] for one in self.listing()['entries']]
        self.assertEqual(states(), ['offered', 'offered'])
        self.db.settings.set_allowed_models('mcp', [(HOST, 'one')])
        self.assertEqual(states(), ['modelNotAllowed', 'offered'])
        self.engine.set_setting({'key': CALLS, 'value': None, 'profile': 'mcp'})
        self.assertEqual(states(), ['noLimit', 'noLimit'])
        self.engine.clear_setting({'key': CALLS, 'profile': 'mcp'})
        self.db.settings.set_allowed_models('mcp', [(HOST, 'two')])
        self.assertEqual(states(), ['offered', 'offered'])


if __name__ == '__main__':
    unittest.main()
