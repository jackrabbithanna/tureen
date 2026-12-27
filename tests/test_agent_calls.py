"""Tureen's own calls on saved agents (step 11, WP-271), in both forms of the engine (`engine_modes`): an agent put,
listed, read by its id and by its name whatever its case, renamed by a put with its id, and deleted, each change told;
a document refused in words that name the field, against the tools the engine has, the settings and the saved recipes;
a put as the person set it, an import that may only narrow and tighten for every profile a run of it may have, one
only tried, one kept; the built-in agent's name refused; and the session's `agent` part, which `sessions/update` keeps and gives back. Over the socket only: the window
may make every call, a command each but the put, and a marked connection may list and read and is refused the rest."""
import copy
import os
import shutil
import tempfile
import unittest
import uuid

import engine_modes
import test_engine
from engine_kind import WAIT, until
from src.engine import own
from src.engine.calls import EngineService
from src.engine.client import EngineClient
from src.engine.connection import Connection, hello
from src.engine.errors import AgentNotFoundError, AgentRefusedError, ClientNotPermittedError, InvalidParamsError
from src.engine.server import Server
from test_socket import Checker

AGENT = {
    'format': 1, 'name': 'Reviewer', 'description': 'Reads a change and says what is wrong.',
    'target': {'hostId': 'a41d', 'model': 'one'}, 'thinking': True, 'system': 'Be exact.',
    'tools': ['list_models', 'read', 'update_plan'], 'agentRecipes': ['ask'],
    'roles': {'writer': {'hostId': 'a41d', 'model': 'one'}},
    'allowedModels': [{'hostId': 'a41d', 'model': None}], 'settings': {'limits.max_tool_calls': 4},
}
RECIPE = {'format': 1, 'name': 'Ask', 'prompt': 'Answer it.'}
ROW = ('id', 'name', 'description', 'createdAt', 'updatedAt')


def changed(document, **parts):
    made = copy.deepcopy(document)
    for name, value in parts.items():
        if value is None:
            made.pop(name, None)
        else:
            made[name] = value
    return made


class AgentCase(test_engine.EngineCase):
    mode = 'in-process'

    def setUp(self):
        super().setUp()
        self.engine.put_recipe({'document': RECIPE})

    def call(self, name, params=None):
        method = {value: key for key, value in own.CALLS.items()}[name]
        made = getattr(self.engine, name)(params) if params is not None else getattr(self.engine, name)()
        own.result(method, made)
        return made

    def notices(self):
        """The notices from now on, and none of a call made before."""
        return engine_modes.heard(self.engine, WAIT)

    def told(self, notices, count):
        until(lambda: len([item for item in notices if item['method'] == own.AGENTS_CHANGED]) >= count, WAIT)
        return [item['params'] for item in notices if item['method'] == own.AGENTS_CHANGED]


class AgentCallTests(AgentCase):
    def test_an_agent_is_put_listed_read_renamed_and_deleted_and_each_change_is_told(self):
        notices = self.notices()
        self.assertEqual(self.call('list_agents'), {'agents': []})
        put = self.call('put_agent', {'document': AGENT})
        self.assertTrue(put['created'])
        made = put['agent']
        self.assertEqual(tuple(made), ROW)
        self.assertEqual((made['name'], made['description']), ('Reviewer', 'Reads a change and says what is wrong.'))
        other = self.call('put_agent', {'document': {'format': 1, 'name': 'author'}})['agent']
        self.assertEqual(other['description'], '')
        # By name, case set aside.
        self.assertEqual(self.call('list_agents'), {'agents': [other, made]})
        got = self.call('get_agent', {'id': made['id']})
        self.assertEqual(got, {'id': made['id'], 'name': 'Reviewer', 'document': AGENT, 'format': 1,
                               'createdAt': made['createdAt'], 'updatedAt': made['updatedAt']})
        self.assertEqual(self.call('get_agent', {'name': 'REVIEWER'})['id'], made['id'])
        self.assertIsNone(self.call('get_agent', {'name': 'Nobody'}))
        self.assertIsNone(self.call('get_agent', {'id': 'gone'}))
        # A put with its id replaces it: a rename.
        again = self.call('put_agent', {'document': changed(AGENT, name='Critic'), 'id': made['id']})
        self.assertEqual((again['created'], again['agent']['id'], again['agent']['name']),
                         (False, made['id'], 'Critic'))
        self.assertEqual(self.call('get_agent', {'id': made['id']})['document']['name'], 'Critic')
        self.assertIsNone(self.call('get_agent', {'name': 'Reviewer'}))
        self.assertEqual(self.call('delete_agent', {'id': other['id']}), {'deleted': True})
        self.assertEqual(self.call('delete_agent', {'id': other['id']}), {'deleted': False})
        self.assertEqual([row['id'] for row in self.call('list_agents')['agents']], [made['id']])
        self.assertEqual(self.told(notices, 4), [{'agentIds': [made['id']]}, {'agentIds': [other['id']]},
                                                 {'agentIds': [made['id']]}, {'agentIds': [other['id']]}])

    def test_a_put_that_its_checks_refuse_stores_nothing_and_says_why(self):
        notices = self.notices()
        bad = changed(AGENT, folder='/var/tmp', tools=['list_models', 'write_poem'], agentRecipes=['Nothing'],
                      target={'hostId': 'a41d'}, roles={'writer': 'one'}, allowedModels=[{'hostId': None, 'model': 'm'}],
                      settings={'approval.wait_seconds': 9})
        with self.assertRaises(AgentRefusedError) as raised:
            self.engine.put_agent({'document': bad})
        self.assertEqual(str(raised.exception), 'folder: an agent has no such field.')
        self.assertEqual([(item['field'], item['message'].split(': ', 1)[1])
                          for item in raised.exception.data['findings']], [
            ('folder', 'an agent has no such field.'),
            ('allowedModels[1]', 'names a model on no host.'),
            ('target', 'must be an object of hostId and model.'),
            ('tools[2]', 'there is no tool named write_poem.'),
            ('agentRecipes[1]', 'there is no saved prompt recipe named Nothing.'),
            ('roles.writer', 'must be null or an object of hostId and model.'),
            ('settings.approval.wait_seconds', 'approval.wait_seconds can only be set in Preferences.')])
        self.assertEqual(self.call('list_agents'), {'agents': []})
        made = self.call('put_agent', {'document': AGENT})['agent']
        # A name another agent has, whatever its case, is refused naming `name`; an id no agent has is not found.
        with self.assertRaises(AgentRefusedError) as raised:
            self.engine.put_agent({'document': changed(AGENT, name='reviewer')})
        self.assertEqual(str(raised.exception), 'name: another agent is named Reviewer.')
        self.assertEqual(raised.exception.data['findings'],
                         [{'field': 'name', 'message': 'name: another agent is named Reviewer.'}])
        with self.assertRaises(AgentNotFoundError):
            self.engine.put_agent({'document': changed(AGENT, name='Elsewhere'), 'id': 'gone'})
        self.assertEqual([row['id'] for row in self.call('list_agents')['agents']], [made['id']])
        for params in ({'document': 'text'}, {}, {'document': AGENT, 'more': 1}):
            with self.subTest(params=params):
                with self.assertRaises(InvalidParamsError):
                    self.engine.put_agent(params)
        with self.assertRaises(InvalidParamsError):
            self.engine.get_agent({'id': 'x', 'name': 'y'})
        self.assertEqual(self.told(notices, 1), [{'agentIds': [made['id']]}])

    def test_an_import_may_only_narrow_and_tighten_what_a_put_keeps_as_set(self):
        """The window's put holds what the person set; the same document from elsewhere is refused where it loosens
        a setting, widens the allowed models or binds a role to a model the profile does not allow."""
        self.db.settings.set('limits.max_tool_calls', 3, 'agent')
        self.db.settings.set_allowed_models('agent', [('a41d', None)])
        document = changed(AGENT, allowedModels=[{'hostId': 'b52e', 'model': None}], target=None,
                           roles={'writer': {'hostId': 'b52e', 'model': 'two'}})
        found = self.call('import_agent', {'document': document, 'dryRun': True})
        self.assertEqual(found, {'findings': [
            {'field': 'allowedModels[1]', 'message': 'allowedModels[1]: allows what the allowed models do not, and an '
                                                     'imported agent may only narrow them.'},
            {'field': 'roles.writer', 'message': 'roles.writer: binds the role to a model this agent may not use.'},
            {'field': 'settings.limits.max_tool_calls',
             'message': 'settings.limits.max_tool_calls: limits.max_tool_calls can only be made stricter here.'}]})
        self.assertNotIn('agent', self.call('import_agent', {'document': document}))
        self.assertEqual(self.call('list_agents'), {'agents': []})
        self.assertTrue(self.call('put_agent', {'document': document})['created'])
        # The target too.
        self.assertEqual(self.call('import_agent', {'document': changed(
            AGENT, name='Other', settings=None, target={'hostId': 'b52e', 'model': 'two'}), 'dryRun': True}),
            {'findings': [{'field': 'target', 'message': 'target: names a model this agent may not use.'}]})

    def test_an_import_is_narrowed_for_every_profile_a_run_of_it_may_have(self):
        """A setting, an allowed model or a binding fine for one of `saved.RUN_PROFILES` and not for the other, either
        way round, refuses the import from the window or in process; put, it is kept."""
        for strict, loose in (('agent', 'cli'), ('cli', 'agent')):
            self.db.settings.clear('limits.max_tool_calls', loose)
            self.db.settings.set_allowed_models(loose, [(None, None)])
            self.db.settings.set('limits.max_tool_calls', 3, strict)
            self.db.settings.set_allowed_models(strict, [('a41d', None)])
            for field, document in (
                    ('settings.limits.max_tool_calls', AGENT),
                    ('allowedModels[1]', changed(AGENT, allowedModels=[{'hostId': 'b52e', 'model': None}], target=None,
                                                 roles=None, settings=None)),
                    ('roles.writer', changed(AGENT, allowedModels=None, target=None, settings=None,
                                             roles={'writer': {'hostId': 'b52e', 'model': 'two'}}))):
                with self.subTest(strict=strict, field=field):
                    found = self.call('import_agent', {'document': document})
                    self.assertEqual([item['field'] for item in found['findings']], [field])
                    self.assertNotIn('agent', found)
        self.assertEqual(self.call('list_agents'), {'agents': []})
        self.assertTrue(self.call('put_agent', {'document': AGENT})['created'])

    def test_the_built_in_agent_s_name_is_refused_by_put_and_import(self):
        for name in ('Agent', 'agent', 'AGENT', 'small model'):
            with self.subTest(name=name):
                words = [{'field': 'name', 'message': f'name: {name} is a built-in agent’s name. Choose another.'}]
                with self.assertRaises(AgentRefusedError) as raised:
                    self.engine.put_agent({'document': changed(AGENT, name=name)})
                self.assertEqual(raised.exception.data['findings'], words)
                self.assertEqual(self.call('import_agent', {'document': changed(AGENT, name=name)}),
                                 {'findings': words})
        self.assertEqual(self.call('list_agents'), {'agents': []})

    def test_an_import_is_tried_kept_or_refused_with_what_its_checks_found(self):
        notices = self.notices()
        self.assertEqual(self.call('import_agent', {'document': AGENT, 'dryRun': True}), {'findings': []})
        self.assertEqual(self.call('list_agents'), {'agents': []})
        kept = self.call('import_agent', {'document': AGENT})
        self.assertEqual((kept['findings'], kept['created'], kept['agent']['name']), ([], True, 'Reviewer'))
        self.assertEqual(self.call('get_agent', {'id': kept['agent']['id']})['document'], AGENT)
        # The same name, whatever its case, is a finding naming the agent as it is named; nothing is stored.
        for name in ('Reviewer', 'REVIEWER'):
            with self.subTest(name=name):
                self.assertEqual(self.call('import_agent', {'document': changed(AGENT, name=name)}),
                                 {'findings': [{'field': 'name', 'message': 'name: another agent is named Reviewer.'}]})
        found = self.call('import_agent', {'document': changed(AGENT, name='Other', task='Fix it.')})
        self.assertEqual(found, {'findings': [{'field': 'task', 'message': 'task: an agent has no such field.'}]})
        self.assertEqual(len(self.call('list_agents')['agents']), 1)
        self.assertEqual(self.told(notices, 1), [{'agentIds': [kept['agent']['id']]}])

    def test_a_name_taken_between_the_look_and_the_write_is_a_finding(self):
        notices = self.notices()
        other = self.call('put_agent', {'document': AGENT})['agent']
        looked = self.engine.agent_store.named
        self.engine.agent_store.named = lambda name: None  # the look finds nothing; the write then does
        try:
            made = self.call('import_agent', {'document': changed(AGENT, name='reviewer')})
        finally:
            self.engine.agent_store.named = looked
        self.assertEqual(made, {'findings': [{'field': 'name', 'message': 'name: another agent is named Reviewer.'}]})
        self.assertEqual([row['id'] for row in self.call('list_agents')['agents']], [other['id']])
        self.assertEqual(self.told(notices, 1), [{'agentIds': [other['id']]}])


class SessionAgentTests(AgentCase):
    """A session's settings name the saved agent they were taken from (`agent`: its id, name and `updatedAt`), a part
    `sessions/update` writes alone and the session's read gives back; a malformed one is refused."""

    def session(self, settings=None):
        context_id = str(uuid.uuid4())
        self.db.runs.create_session(context_id, 'agent', 'Agent', origin='window', settings=settings)
        return context_id

    def test_the_agent_part_is_kept_given_back_and_removed_by_null(self):
        made = self.call('put_agent', {'document': AGENT})['agent']
        taken = {'id': made['id'], 'name': made['name'], 'updatedAt': made['updatedAt']}
        context_id = self.session({'request': {'kind': 'agent', 'tools': ['read']}})
        updated = self.call('update_session', {'contextId': context_id, 'settingsChange': {'agent': taken}})
        settings = {'request': {'kind': 'agent', 'tools': ['read']}, 'agent': taken}
        self.assertEqual(updated['settings'], settings)
        self.assertEqual(self.call('get_session', {'contextId': context_id})['settings'], settings)
        self.assertEqual(self.db.runs.get_session(context_id)['settings'], settings)
        # The agent deleted, the session keeps what it took.
        self.call('delete_agent', {'id': made['id']})
        self.assertEqual(self.call('get_session', {'contextId': context_id})['settings'], settings)
        self.call('update_session', {'contextId': context_id, 'settingsChange': {'agent': None}})
        self.assertEqual(self.call('get_session', {'contextId': context_id})['settings'],
                         {'request': {'kind': 'agent', 'tools': ['read']}})
        # Whole settings may hold it too.
        self.call('update_session', {'contextId': context_id, 'settings': {'agent': taken}})
        self.assertEqual(self.db.runs.get_session(context_id)['settings'], {'agent': taken})

    def test_a_malformed_agent_part_is_refused_and_nothing_is_written(self):
        context_id = self.session({'overrides': {'approval.paid': 'never'}})
        for agent in ('Reviewer', {'id': 'a1', 'name': 'Reviewer'}, {'id': 'a1', 'name': '', 'updatedAt': 't'},
                      {'id': 'a1', 'name': 'R', 'updatedAt': 't', 'document': {}}):
            with self.subTest(agent=agent):
                with self.assertRaises(InvalidParamsError):
                    self.engine.update_session({'contextId': context_id, 'settingsChange': {'agent': agent}})
                with self.assertRaises(InvalidParamsError):
                    self.engine.update_session({'contextId': context_id, 'settings': {'agent': agent}})
        self.assertEqual(self.db.runs.get_session(context_id)['settings'], {'overrides': {'approval.paid': 'never'}})


EXCLUDED: dict = {}
engine_modes.over_socket(globals(), AgentCase, EXCLUDED)


class AgentAccessTests(AgentCase):
    """Over the socket alone: what the window, a command and a marked connection may do."""

    def connect(self, marked, kind):
        folder = tempfile.mkdtemp(prefix='tc')
        self.addCleanup(shutil.rmtree, folder, True)
        path = os.path.join(folder, 's')
        server = Server(path, EngineService(self.engine, f'unix:{path}', '0.0-test'),
                        marks=lambda _sock: marked).start()
        self.addCleanup(server.stop)
        checker = Checker()
        made = EngineClient(Connection.open(path, hello('test', '0', kind), tap=checker))
        self.addCleanup(made.close)
        return made, checker

    def test_the_window_may_make_every_call(self):
        client, checker = self.connect(False, 'window')
        notices = []
        client.listen_changes(notices.append)
        made = client.put_agent({'document': AGENT})['agent']
        self.assertEqual(client.list_agents()['agents'], [made])
        self.assertEqual(client.get_agent({'name': 'Reviewer'})['document'], AGENT)
        kept = client.import_agent({'document': changed(AGENT, name='Other')})['agent']
        self.assertEqual(client.delete_agent({'id': kept['id']}), {'deleted': True})
        until(lambda: len([item for item in notices if item['method'] == own.AGENTS_CHANGED]) >= 3, WAIT)
        self.assertEqual([item['params'] for item in notices if item['method'] == own.AGENTS_CHANGED],
                         [{'agentIds': [made['id']]}, {'agentIds': [kept['id']]}, {'agentIds': [kept['id']]}])
        checker.assertClean(self)

    def test_a_command_may_import_and_delete_and_not_put_and_its_import_is_narrowed_for_every_profile(self):
        client, checker = self.connect(False, 'command')
        with self.assertRaises(ClientNotPermittedError):
            client.put_agent({'document': AGENT})
        with self.assertRaises(ClientNotPermittedError):
            client.put_agent({'document': AGENT, 'id': 'x'})
        # A command's import is checked for the window's agent's profile as well as its own, either way round.
        for strict, loose in (('agent', 'cli'), ('cli', 'agent')):
            self.db.settings.clear('limits.max_tool_calls', loose)
            self.db.settings.set('limits.max_tool_calls', 3, strict)
            with self.subTest(strict=strict):
                self.assertEqual([item['field'] for item in client.import_agent({'document': AGENT})['findings']],
                                 ['settings.limits.max_tool_calls'])
        for profile in ('agent', 'cli'):
            self.db.settings.clear('limits.max_tool_calls', profile)
        kept = client.import_agent({'document': AGENT})['agent']
        self.assertEqual(client.list_agents()['agents'], [kept])
        self.assertEqual(client.get_agent({'id': kept['id']})['document'], AGENT)
        self.assertEqual(client.delete_agent({'id': kept['id']}), {'deleted': True})
        checker.assertClean(self)

    def test_a_marked_connection_may_list_and_read_and_nothing_else(self):
        made = self.engine.put_agent({'document': AGENT})['agent']
        client, checker = self.connect(True, 'command')
        self.assertEqual([row['id'] for row in client.list_agents()['agents']], [made['id']])
        self.assertEqual(client.get_agent({'id': made['id']})['document'], AGENT)
        for call, params in (('put_agent', {'document': changed(AGENT, name='Other')}),
                             ('put_agent', {'document': changed(AGENT, name='Renamed'), 'id': made['id']}),
                             ('delete_agent', {'id': made['id']}),
                             ('import_agent', {'document': changed(AGENT, name='Other')}),
                             ('import_agent', {'document': changed(AGENT, name='Other'), 'dryRun': True})):
            with self.subTest(call=call, params=sorted(params)):
                with self.assertRaises(ClientNotPermittedError) as raised:
                    getattr(client, call)(params)
                self.assertEqual(raised.exception.data, {'reason': 'marked'})
        self.assertEqual([(row['id'], row['name']) for row in self.engine.list_agents()['agents']],
                         [(made['id'], 'Reviewer')])
        checker.assertClean(self)


if __name__ == '__main__':
    unittest.main()
