"""Fewer questions, and no counted limits, by default (step 21, WP-410): the defaults of each profile, the values a person
kept, and an agent's run through the engine with a scripted host and nothing set: one of over 50 turns and 100 calls, a
sub-agent on a paid host, one yes for the run's commands, the web search of the model's host, the level a new folder is
granted at, a recipe's limits, and the package's done test. Beside each, a terminal, which asks and stops as before."""
import copy
import os
import unittest
from dataclasses import replace
from unittest.mock import patch

from src.agent import subagents
from src.engine import events as ev
from src.engine import records as rec
from src.providers import LOCAL_SERVER, OllamaProvider
from src.settings_registry import default_registry
from src.settings_policy import (COST_BUDGET, HOST_SEARCH_ASKING, MAX_MINUTES, MAX_TOOL_CALLS, MAX_TURNS,
                                 WRITE_ASKING)
from src.tools import host_search, policy, types
from test_agent_loop import TARGET, AgentCase, send_params
from test_agent_subagents import FolderCase, file_call, spawn, wait
from test_chat_run import answering, call, done, piece
from test_recipe import Fixture
from test_recipe_calls import PROMPT
from test_tool_policy import TOOLS
from test_tool_policy import call as policy_call
from test_tool_run import in_process
from tool_kit import ASKS, LIMITS, shell_call

EXECUTE, PAID, NETWORK = 'approval.execute', 'approval.paid', 'approval.network'
PROFILES = ('tab', 'agent', 'cli', 'mcp')
WINDOW = {MAX_TURNS: None, MAX_TOOL_CALLS: None, WRITE_ASKING: 'never', EXECUTE: 'once_per_run', PAID: 'never',
          HOST_SEARCH_ASKING: 'never', NETWORK: 'always', COST_BUDGET: None, MAX_MINUTES: None}
CLI = {**WINDOW, MAX_TURNS: 50, MAX_TOOL_CALLS: 100, WRITE_ASKING: 'once_per_run', EXECUTE: 'always', PAID: 'always',
       HOST_SEARCH_ASKING: 'always'}
DEFAULTS = {'tab': WINDOW, 'agent': WINDOW, 'cli': CLI, 'mcp': {**CLI, MAX_TOOL_CALLS: 50}}
# Past both of a terminal's limits: 52 turns of two calls.
TURNS = 52
PAID_MODEL = {'host': 'b52e', 'name': 'two'}


class DefaultTests(Fixture):
    def test_each_profile_s_defaults_on_an_empty_database(self):
        for profile in PROFILES:
            for key, value in DEFAULTS[profile].items():
                with self.subTest(profile=profile, key=key):
                    described = default_registry().get(key)
                    self.assertEqual(described.profile_defaults.get(profile, described.default), value)
                    self.assertEqual(self.settings.resolve(key, profile).value, value)

    def test_a_value_kept_stays_and_one_cleared_gets_the_new_default(self):
        kept = {MAX_TURNS: 50, EXECUTE: 'always', PAID: 'once_per_run', NETWORK: 'once_per_run'}
        for key, value in kept.items():
            self.settings.set(key, value)
        self.db.close()
        self.db = self.open()
        self.settings = self.db.settings
        for key, value in kept.items():
            for profile in PROFILES:
                with self.subTest(profile=profile, key=key):
                    self.assertEqual(tuple(self.settings.resolve(key, profile)), (value, 'global'))
            self.settings.clear(key)
            for profile in PROFILES:
                self.assertEqual(self.settings.resolve(key, profile).value, DEFAULTS[profile][key])

    def test_a_recipe_of_200_turns_is_taken_in_the_window_and_refused_on_a_terminal(self):
        document = dict(copy.deepcopy(PROMPT), tools=['kit_read'], settings={MAX_TURNS: 200})
        self.assertEqual(self.found(document, 'agent'), [])
        for profile in ('cli', 'mcp'):
            self.refused(document, f'settings.{MAX_TURNS}', 'can only be made stricter', profile)


class PolicyTests(unittest.TestCase):
    def test_a_paid_host_a_command_and_the_host_s_search_for_each_profile(self):
        # An outside client starts an agent's run only through its door, where its agents are allowed one by one: what it
        # is asked is held here, with the settings it has when nothing is set.
        search = host_search.WebSearch()
        for profile in PROFILES:
            window = profile in ('tab', 'agent')
            for risk, tool, first, later in ((types.PAID, None, not window, not window),
                                             (types.EXECUTE, None, True, not window),
                                             (types.NETWORK, search, not window, not window),
                                             (types.NETWORK, None, True, True)):
                with self.subTest(profile=profile, risk=risk, tool=tool):
                    asked = policy.check(policy_call(risk, tool, kind='agent', profile=profile, values={}))
                    self.assertEqual(isinstance(asked, policy.Ask), first, asked)
                    named = (tool or TOOLS[risk]).name
                    again = policy.check(policy_call(risk, tool, kind='agent', profile=profile, values={}, answers=(
                        policy.Answer(policy.ALLOW_ONCE, named, risk),)))
                    self.assertEqual(isinstance(again, policy.Ask), later, again)


class Unset(AgentCase):
    """Nothing set: the shared fixture's values, a terminal's, taken away."""

    def setUp(self):
        super().setUp()
        for key in (*ASKS, *LIMITS):
            self.db.settings.clear(key)

    def questions(self, task_id):
        """What each question of the run was about: its tool, or the limit reached."""
        found = []
        for finished in self.stored_of(task_id, ev.RUN_FINISHED):
            for item in (finished.get('outcome') or {}).get('interrupts') or ():
                ours = self.ours(item)
                found.append(ours['limit']['key'] if item['reason'] == ev.LIMIT else ours['tool'])
        return found

    def run_on(self, *replies, profile='tab', prompt='Do it.', **fields):
        """The run started from `profile` once it waits or ends, where its model gives `replies`."""
        self.script[:] = [answering(*chunks) for chunks in replies]
        params = send_params(prompt, TARGET, **fields)
        if profile == 'cli':  # a terminal with somebody at it, who may answer in the window here
            params['metadata'][rec.EXT]['askWindow'] = True
        task = self.sent(params, profile)
        return self.reach(task['id'], *rec.TERMINAL, *rec.WAITING)

    def searching(self):
        """Every model's host can search the web itself."""
        able = replace(LOCAL_SERVER, web_search=True)
        patched = patch.object(OllamaProvider, 'model_capabilities', lambda provider, details: able)
        patched.start()
        self.addCleanup(patched.stop)

    def search_offered(self):
        return [any(tool.get('type') == 'web_search' for tool in request.get('tools') or ()) for request in self.calls]


class RunTests(Unset):
    def long(self):
        return [[piece(calls=[call('kit_read', key=f'{turn}a'), call('kit_read', key=f'{turn}b')]), done()]
                for turn in range(TURNS)] + [[piece('Read them all.'), done()]]

    def test_an_agent_works_over_50_turns_and_100_calls_with_no_question_and_a_terminal_stops_at_50(self):
        task = self.run_on(*self.long())
        self.assertEqual(task['status']['state'], rec.COMPLETED, task['status'])
        self.assertEqual((len(self.calls), len(self.kit['kit_read'].calls)), (TURNS + 1, 2 * TURNS))
        self.assertEqual(self.questions(task['id']), [])
        self.calls.clear()
        task = self.run_on(*self.long(), profile='cli')
        self.assertEqual(task['status']['state'], rec.INPUT_REQUIRED)
        limit = self.ours(self.asked(task['id']))['limit']
        self.assertEqual((limit['key'], limit['value'], len(self.calls)), (MAX_TURNS, 50, 50))

    def test_one_yes_lets_the_run_s_later_commands_contained_or_not_with_the_network_or_not(self):
        apart = ({'contained': True, 'network': True}, {'contained': False})
        for first, second in (apart, apart[::-1]):
            with self.subTest(first=first):
                self.kit['kit_execute'].calls.clear()
                task = self.run_on([piece(calls=[call('kit_execute', **shell_call('make one', **first))]), done()],
                                   [piece(calls=[call('kit_execute', **shell_call('make two', **second))]), done()],
                                   [piece('Made.'), done()])
                self.assertEqual(task['status']['state'], rec.AUTH_REQUIRED)
                self.assertIn('this run’s later commands run without asking too', str(self.asked(task['id'])))
                task = self.respond(task['id'], 'allow_once')
                self.assertEqual(task['status']['state'], rec.COMPLETED)
                self.assertEqual(self.questions(task['id']), ['kit_execute'])
                self.assertEqual([made['command'] for made in self.kit['kit_execute'].calls], ['make one', 'make two'])

    def test_a_terminal_is_asked_about_each_command(self):
        task = self.run_on([piece(calls=[call('kit_execute', **shell_call('make one'))]), done()],
                           [piece(calls=[call('kit_execute', **shell_call('make two'))]), done()], profile='cli')
        self.assertNotIn('later commands', str(self.asked(task['id'])))
        task = self.respond(task['id'], 'allow_once')
        self.assertEqual((task['status']['state'], self.questions(task['id'])),
                         (rec.AUTH_REQUIRED, ['kit_execute', 'kit_execute']))

    def test_the_host_s_search_is_offered_unasked_whatever_network_access_says(self):
        self.searching()
        for network in (None, 'always', 'once_per_run'):
            with self.subTest(network=network):
                if network:
                    self.db.settings.set(NETWORK, network)
                self.calls.clear()
                task = self.run_on([piece('Found.'), done()], tools=['web_search'])
                self.assertEqual((task['status']['state'], self.questions(task['id'])), (rec.COMPLETED, []))
                self.assertEqual(self.search_offered(), [True])

    def test_its_own_setting_asks_in_the_window_and_network_access_alone_does_not_decide(self):
        self.searching()
        self.db.settings.set(HOST_SEARCH_ASKING, 'once_per_run')
        self.db.settings.set(NETWORK, 'never')
        task = self.run_on([piece('Found.'), done()], tools=['web_search'])
        self.assertEqual((task['status']['state'], self.questions(task['id'])), (rec.AUTH_REQUIRED, ['web_search']))
        self.assertEqual(self.calls, [])

    def test_a_terminal_goes_by_network_access(self):
        self.searching()
        for network, state in ((None, rec.AUTH_REQUIRED), ('never', rec.COMPLETED)):
            with self.subTest(network=network):
                if network:
                    self.db.settings.set(NETWORK, network)
                task = self.run_on([piece('Found.'), done()], tools=['web_search'], profile='cli')
                self.assertEqual(task['status']['state'], state)

    def test_a_never_allow_rule_refuses_the_search_in_the_window(self):
        self.searching()
        self.db.rules.add('tool', 'deny', tool='web_search')
        task = self.run_on([piece('Not looked up.'), done()], tools=['web_search'])
        self.assertEqual((task['status']['state'], self.questions(task['id'])), (rec.COMPLETED, []))
        self.assertEqual(self.search_offered(), [False])


class FolderRunTests(Unset, FolderCase):
    """Runs with sub-agents, and in folders granted in the test itself through `folders/add`."""

    def setUp(self):
        super().setUp()
        self.root = os.path.dirname(self.work)

    def place(self, name):
        path = os.path.join(self.root, name)
        os.makedirs(path)
        return path

    def grant(self, path, trust='trusted', **given):
        return in_process(self.engine).add_folder({'path': path, 'trust': trust, **given})

    def new_trust(self):
        return in_process(self.engine).list_folders()['newTrust']

    def writes(self, folder):
        return self.run_on([piece(calls=[file_call('write', 'made.txt', content='x\n')]), done()],
                           [piece('Written.'), done()], tools=['read', 'write'], folder=folder)

    def test_a_sub_agent_on_a_paid_host_starts_unasked_and_a_terminal_is_asked(self):
        self.db.settings.set_paid('b52e', True)
        starts = [[piece(calls=[spawn('Task A.', name='a', model=PAID_MODEL)]), done()],
                  [piece(calls=[wait('a', seconds=30)]), done()], [piece('Done.'), done()]]
        self.child('Task A.', answering(piece('A.'), done()))
        task = self.run_on(*starts, tools=[*subagents.NAMES])
        self.assertEqual((task['status']['state'], self.questions(task['id'])), (rec.COMPLETED, []))
        self.assertEqual(len(self.asked['Task A.']), 1)  # type: ignore[index]
        task = self.run_on(*starts, tools=[*subagents.NAMES], profile='cli')
        self.assertEqual((task['status']['state'], self.questions(task['id'])), (rec.AUTH_REQUIRED, [subagents.SPAWN]))

    def test_writing_files_decides_the_level_of_a_folder_granted_from_now_on(self):
        before, after = self.place('before'), self.place('after')
        self.assertEqual(self.grant(before, 'ask')['trust'], 'ask')  # as a grant of an earlier Tureen
        self.assertEqual(self.new_trust(), 'trusted')
        self.assertEqual(self.grant(after, self.new_trust())['trust'], 'trusted')
        task = self.writes(after)
        self.assertEqual((task['status']['state'], self.questions(task['id'])), (rec.COMPLETED, []))
        self.assertTrue(os.path.exists(os.path.join(after, 'made.txt')))
        task = self.writes(before)
        self.assertEqual((task['status']['state'], self.questions(task['id'])), (rec.AUTH_REQUIRED, ['write']))
        self.assertFalse(os.path.exists(os.path.join(before, 'made.txt')))

    def test_the_daemon_brings_down_a_level_the_setting_does_not_give(self):
        for asking in ('once_per_run', 'always'):
            with self.subTest(asking=asking):
                self.db.settings.set(WRITE_ASKING, asking)
                self.assertEqual(self.new_trust(), 'ask')
                self.assertEqual(self.grant(self.place(asking))['trust'], 'ask')
        kept = {folder['path']: folder['trust'] for folder in self.db.folders.folders()}
        self.assertEqual(kept[self.work], 'trusted')  # the fixture's, granted before

    def test_the_home_folder_is_granted_at_ask_whatever_the_setting(self):
        self.assertEqual(self.new_trust(), 'trusted')
        self.assertEqual(self.grant(self.home, homeConfirmed=True)['trust'], 'ask')

    def test_an_agent_on_a_paid_host_in_a_folder_just_granted_is_asked_about_its_first_command_alone(self):
        # The package's done test: an empty database but for the hosts, both paid.
        for host_id in (TARGET['hostId'], 'b52e'):
            self.db.settings.set_paid(host_id, True)
        folder = self.place('project')
        self.grant(folder, self.new_trust())
        self.child('Task A.', answering(piece(calls=[call('kit_execute', **shell_call('make check'))]), done()),
                   answering(piece('A.'), done()))
        task = self.run_on(
            [piece(calls=[file_call('write', 'made.txt', content='x\n')]), done()],
            [piece(calls=[call('kit_execute', **shell_call('make', contained=True, network=True))]), done()],
            [piece(calls=[spawn('Task A.', name='a', model=PAID_MODEL)]), done()],
            [piece(calls=[wait('a', seconds=30)]), done()], [piece('Done.'), done()],
            tools=['read', 'write', 'kit_execute', *subagents.NAMES], folder=folder)
        self.assertEqual(task['status']['state'], rec.AUTH_REQUIRED)
        task = self.respond(task['id'], 'allow_once')
        self.assertEqual(task['status']['state'], rec.COMPLETED, task['status'])
        # One yes, and the sub-agent's command, outside the sandbox and on its own host, goes by it too.
        self.assertEqual(self.questions(task['id']), ['kit_execute'])
        self.assertEqual([made['command'] for made in self.kit['kit_execute'].calls], ['make', 'make check'])
        self.assertTrue(os.path.exists(os.path.join(folder, 'made.txt')))


if __name__ == '__main__':
    unittest.main()
