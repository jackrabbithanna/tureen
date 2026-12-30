"""Tureen's own calls on roles and allowed models, in both forms of the engine (`engine_modes`): each role listed with
its binding for every session, a session's own and the one that applies; a binding set and cleared for every session
(told) and for a session's own (the session's change); a role there is not, a model not allowed and a model of the
wrong kind refused in words; a profile's allowed models and a session's narrowing, and the list that applies, their
intersection. Over the socket only: a command may set a command's session's own but nothing for every session and
nothing of a window's session, and a marked connection may only list."""
import os
import shutil
import tempfile
import unittest
import uuid
from unittest.mock import patch

import engine_modes
import test_engine
from engine_kind import WAIT, until
from src import settings_store
from src.agent.request import send_params as agent_send
from src.engine import own
from src.engine import records as rec
from src.engine.calls import EngineService
from src.engine.client import EngineClient
from src.engine.connection import Connection, hello
from src.engine.errors import (ClientNotPermittedError, HostNotFoundError, InvalidParamsError, SessionNotFoundError,
                               SettingRefusedError)
from src.engine.server import Server
from src.project_models import PART
from test_socket import Checker

ANY = {'hostId': None, 'model': None}


class RoleCase(test_engine.EngineCase):
    mode = 'in-process'

    def call(self, name, params=None):
        method = {value: key for key, value in own.CALLS.items()}[name]
        made = getattr(self.engine, name)(params) if params is not None else getattr(self.engine, name)()
        own.result(method, made)
        return made

    def session(self, settings=None, kind='agent', origin='window'):
        context_id = str(uuid.uuid4())
        self.db.runs.create_session(context_id, kind, 'Agent', origin=origin, settings=settings)
        return context_id

    def notices(self):
        """The notices from now on, and none of a call made before."""
        return engine_modes.heard(self.engine, WAIT)


class RoleCallTests(RoleCase):
    def test_every_role_is_listed_with_its_kind_and_binding_and_the_one_that_applies(self):
        self.db.settings.bind_role('writer', 'a41d', 'one')
        roles = {role['name']: role for role in self.call('list_roles')['roles']}
        self.assertEqual(list(roles), ['writer', 'judge', 'illustrator', 'researcher', 'orchestrator', 'planner'])
        self.assertEqual(roles['writer'], {'name': 'writer', 'kind': 'chat', 'builtin': True,
                                           'binding': {'hostId': 'a41d', 'model': 'one'},
                                           'applies': {'hostId': 'a41d', 'model': 'one', 'layer': 'global'}})
        self.assertEqual((roles['judge']['kind'], roles['judge']['binding'], roles['judge']['applies']),
                         ('decision', None, None))
        self.assertNotIn('own', roles['writer'])
        # A session's own wins and is said; a profile that may not use the binding has none that applies.
        context_id = self.session({'roles': {'writer': {'hostId': 'b52e', 'model': 'two'}}})
        writer = self.call('list_roles', {'contextId': context_id})['roles'][0]
        self.assertEqual((writer['own'], writer['applies']), ({'hostId': 'b52e', 'model': 'two'},
                                                              {'hostId': 'b52e', 'model': 'two', 'layer': 'session'}))
        self.assertIsNone(self.call('list_roles', {'contextId': context_id})['roles'][1]['own'])
        self.db.settings.remove_allowed_model('mcp')
        self.assertIsNone(self.call('list_roles', {'profile': 'mcp'})['roles'][0]['applies'])
        with self.assertRaises(SessionNotFoundError):
            self.engine.list_roles({'contextId': 'gone'})
        with self.assertRaises(InvalidParamsError):
            self.engine.list_roles({'profile': 'nobody'})

    def test_a_binding_for_every_session_is_set_cleared_and_told(self):
        notices = self.notices()
        self.assertEqual(self.call('set_role', {'name': 'judge', 'hostId': 'a41d', 'model': 'seeing'}),
                         {'changed': True})
        self.assertEqual(self.db.settings.role('judge')['model'], 'seeing')
        until(lambda: notices, WAIT)
        self.assertEqual(notices, [{'method': own.SETTINGS_CHANGED, 'params': {'roles': ['judge']}}])
        self.assertEqual(self.call('clear_role', {'name': 'judge'}), {'changed': True})
        self.assertIsNone(self.db.settings.role('judge')['host_id'])
        until(lambda: len(notices) >= 2, WAIT)
        self.assertEqual(notices[1]['params'], {'roles': ['judge']})

    def test_a_session_s_own_binding_is_set_and_cleared_in_its_settings_and_told_as_its_change(self):
        context_id = self.session({'overrides': {'limits.max_turns': 5}})
        changed = []
        self.engine.listen_sessions(changed.append)
        self.call('set_role', {'name': 'writer', 'hostId': 'b52e', 'model': 'two', 'contextId': context_id})
        self.call('set_role', {'name': 'judge', 'hostId': 'a41d', 'model': 'seeing', 'contextId': context_id})
        settings = self.db.runs.get_session(context_id)['settings']
        self.assertEqual(settings, {'overrides': {'limits.max_turns': 5},
                                    'roles': {'writer': {'hostId': 'b52e', 'model': 'two'},
                                              'judge': {'hostId': 'a41d', 'model': 'seeing'}}})
        self.assertIsNone(self.db.settings.role('writer')['host_id'])  # the table's is left
        until(lambda: changed, WAIT)
        self.assertEqual(changed[0], {'contextIds': [context_id]})
        self.assertEqual(self.call('set_role', {'name': 'judge', 'hostId': 'a41d', 'model': 'seeing',
                                                'contextId': context_id}), {'changed': False})
        self.call('clear_role', {'name': 'writer', 'contextId': context_id})
        self.call('clear_role', {'name': 'judge', 'contextId': context_id})
        self.assertEqual(self.db.runs.get_session(context_id)['settings'], {'overrides': {'limits.max_turns': 5}})
        self.assertEqual(self.call('clear_role', {'name': 'judge', 'contextId': context_id}), {'changed': False})
        with self.assertRaises(SessionNotFoundError):
            self.engine.set_role({'name': 'writer', 'hostId': 'a41d', 'model': 'one', 'contextId': 'gone'})

    def test_a_role_there_is_not_a_host_there_is_not_and_a_model_not_allowed_are_refused_in_words(self):
        with self.assertRaises(InvalidParamsError) as raised:
            self.engine.set_role({'name': 'poet', 'hostId': 'a41d', 'model': 'one'})
        self.assertIn('There is no role named poet.', str(raised.exception))
        with self.assertRaises(InvalidParamsError):
            self.engine.clear_role({'name': 'poet'})
        with self.assertRaises(HostNotFoundError):
            self.engine.set_role({'name': 'writer', 'hostId': 'c63f', 'model': 'one'})
        self.db.settings.remove_allowed_model('tab')
        self.db.settings.add_allowed_model('tab', 'a41d', 'one')
        with self.assertRaises(SettingRefusedError) as raised:
            self.engine.set_role({'name': 'writer', 'hostId': 'b52e', 'model': 'two'})
        self.assertEqual(str(raised.exception), 'two on OpenRouter is not among the allowed models.')
        # A session's narrowing counts too, for its own.
        context_id = self.session({'allowedModels': [{'hostId': 'a41d', 'model': 'other'}]})
        with self.assertRaises(SettingRefusedError):
            self.engine.set_role({'name': 'writer', 'hostId': 'a41d', 'model': 'one', 'contextId': context_id})
        self.assertIsNone(self.db.settings.role('writer')['host_id'])
        self.assertEqual(self.db.runs.get_session(context_id)['settings'],
                         {'allowedModels': [{'hostId': 'a41d', 'model': 'other'}]})

    def test_a_model_of_the_wrong_kind_is_refused_where_the_host_s_list_is_held_and_nothing_is_asked(self):
        catalog = self.runtime.context.services.catalog
        held = {'decision_models': ['seeing'], 'models': ['one', 'seeing']}
        with patch.object(catalog, 'cached_list', side_effect=lambda _c, kind: held.get(kind)):
            with self.assertRaises(SettingRefusedError) as raised:
                self.engine.set_role({'name': 'judge', 'hostId': 'a41d', 'model': 'one'})
            self.assertEqual(str(raised.exception), 'one is not a decision model of Local.')
            self.call('set_role', {'name': 'judge', 'hostId': 'a41d', 'model': 'seeing'})
            # No image list held: not known, so taken.
            self.call('set_role', {'name': 'illustrator', 'hostId': 'a41d', 'model': 'one'})
        self.assertEqual(self.db.settings.role('illustrator')['model'], 'one')


class AllowedModelCallTests(RoleCase):
    def test_a_profile_s_list_is_listed_and_set_and_told(self):
        self.assertEqual(self.call('list_allowed_models'), {'allowed': [ANY], 'applies': [ANY]})
        notices = self.notices()
        models = [{'hostId': 'a41d', 'model': 'one'}, {'hostId': 'b52e', 'model': None}]
        self.assertEqual(self.call('set_allowed_models', {'models': models, 'profile': 'agent'}), {'changed': True})
        self.assertEqual(self.call('list_allowed_models', {'profile': 'agent'}), {'allowed': models, 'applies': models})
        self.assertEqual(self.call('list_allowed_models'), {'allowed': [ANY], 'applies': [ANY]})
        until(lambda: notices, WAIT)
        self.assertEqual(notices, [{'method': own.SETTINGS_CHANGED, 'params': {'allowedModels': ['agent']}}])
        self.assertEqual(self.call('set_allowed_models', {'models': models, 'profile': 'agent'}), {'changed': False})
        self.assertTrue(self.db.settings.is_allowed('agent', 'b52e', 'any'))
        self.assertFalse(self.db.settings.is_allowed('agent', 'a41d', 'two'))
        with self.assertRaises(HostNotFoundError):
            self.engine.set_allowed_models({'models': [{'hostId': 'c63f', 'model': None}]})
        with self.assertRaises(InvalidParamsError):
            self.engine.set_allowed_models({'models': None})
        with self.assertRaises(InvalidParamsError):
            self.engine.set_allowed_models({'models': [{'hostId': None, 'model': 'one'}]})

    def test_a_session_s_narrowing_is_set_and_what_applies_is_the_intersection(self):
        self.db.settings.remove_allowed_model('tab')
        self.db.settings.add_allowed_model('tab', 'a41d')
        self.db.settings.add_allowed_model('tab', 'b52e', 'two')
        context_id = self.session(kind='chat')  # a chat's runs get the profile tab
        self.assertEqual(self.call('list_allowed_models', {'contextId': context_id})['own'], None)
        narrowing = [{'hostId': 'a41d', 'model': 'one'}, {'hostId': 'b52e', 'model': None}]
        self.call('set_allowed_models', {'models': narrowing, 'contextId': context_id})
        found = self.call('list_allowed_models', {'contextId': context_id})
        self.assertEqual(found, {'allowed': [{'hostId': 'a41d', 'model': None}, {'hostId': 'b52e', 'model': 'two'}],
                                 'own': narrowing,
                                 'applies': [{'hostId': 'a41d', 'model': 'one'}, {'hostId': 'b52e', 'model': 'two'}]})
        self.assertEqual(self.db.settings.allowed('tab', session={'allowedModels': narrowing}),
                         [('a41d', 'one'), ('b52e', 'two')])
        # A narrowing that names nothing the profile allows lets nothing; null takes it away.
        self.call('set_allowed_models', {'models': [], 'contextId': context_id})
        self.assertEqual(self.call('list_allowed_models', {'contextId': context_id})['applies'], [])
        self.call('set_allowed_models', {'models': None, 'contextId': context_id})
        self.assertEqual(self.db.runs.get_session(context_id)['settings'], {})


    def test_a_session_s_binding_and_lists_are_checked_against_the_profile_its_runs_get(self):
        # The agent may use one on Local alone, a tab two on Local alone.
        for profile, model in (('agent', 'one'), ('tab', 'two')):
            self.db.settings.set_allowed_models(profile, [('a41d', model)])
        agent, chat = self.session(), self.session(kind='chat')
        for context_id, fits, unfit in ((agent, 'one', 'two'), (chat, 'two', 'one')):
            with self.subTest(fits=fits):
                # A profile named is not what decides: the session's runs' is.
                self.call('set_role', {'name': 'writer', 'hostId': 'a41d', 'model': fits, 'contextId': context_id,
                                       'profile': 'cli'})
                with self.assertRaises(SettingRefusedError):
                    self.engine.set_role({'name': 'writer', 'hostId': 'a41d', 'model': unfit, 'contextId': context_id})
                self.assertEqual(self.call('list_allowed_models', {'contextId': context_id})['applies'],
                                 [{'hostId': 'a41d', 'model': fits}])
                writer = self.call('list_roles', {'contextId': context_id})['roles'][0]
                self.assertEqual(writer['applies'], {'hostId': 'a41d', 'model': fits, 'layer': 'session'})
        # For every session, the profile named (the tab's without).
        with self.assertRaises(SettingRefusedError):
            self.engine.set_role({'name': 'writer', 'hostId': 'a41d', 'model': 'one'})
        self.call('set_role', {'name': 'writer', 'hostId': 'a41d', 'model': 'one', 'profile': 'agent'})


class SettingsChangeTests(RoleCase):
    """`sessions/update`'s `settingsChange`: parts of a session's settings written alone, in one transaction."""

    def test_the_parts_it_may_name_are_a_session_s_parts(self):
        # But for what the engine alone changes (`project_models`).
        self.assertEqual((*own.SESSION_PARTS, PART), settings_store.PARTS['session'])
        context_id = self.session({})
        part = {'project': 'p', 'target': {'hostId': 'a41d', 'model': 'one'}}
        for change in ({'settingsChange': {PART: part}}, {'settings': {PART: part}}):
            with self.assertRaises(InvalidParamsError):
                self.engine.update_session({'contextId': context_id, **change})

    def test_the_parts_named_are_written_and_the_others_kept(self):
        context_id = self.session({'roles': {'writer': {'hostId': 'a41d', 'model': 'one'}}})
        made = self.call('update_session', {'contextId': context_id, 'settingsChange': {
            'overrides': {'approval.paid': 'never'}, 'request': {'kind': 'agent', 'tools': ['decide']}}})
        settings = {'roles': {'writer': {'hostId': 'a41d', 'model': 'one'}}, 'overrides': {'approval.paid': 'never'},
                    'request': {'kind': 'agent', 'tools': ['decide']}}
        self.assertEqual(made['settings'], settings)
        self.assertEqual(self.db.runs.get_session(context_id)['settings'], settings)
        # Null removes a part.
        self.call('update_session', {'contextId': context_id, 'settingsChange': {'overrides': None, 'roles': None}})
        self.assertEqual(self.db.runs.get_session(context_id)['settings'], {'request': {'kind': 'agent',
                                                                                        'tools': ['decide']}})

    def test_a_change_that_does_not_read_is_refused_and_nothing_is_written(self):
        context_id = self.session({'overrides': {'approval.paid': 'never'}})
        for change in ({'nothing': {}}, {'overrides': {'approval.paid': 'sometimes'}}, {'roles': 'writer'}, {}):
            with self.subTest(change=change):
                with self.assertRaises(InvalidParamsError):
                    self.engine.update_session({'contextId': context_id, 'settingsChange': change})
        with self.assertRaises(InvalidParamsError):
            self.engine.update_session({'contextId': context_id, 'settings': {},
                                        'settingsChange': {'overrides': None}})
        with self.assertRaises(SessionNotFoundError):
            self.engine.update_session({'contextId': 'gone', 'settingsChange': {'overrides': None}})
        self.assertEqual(self.db.runs.get_session(context_id)['settings'], {'overrides': {'approval.paid': 'never'}})

    def test_a_write_the_engine_makes_between_two_of_the_window_s_is_kept(self):
        context_id = self.session()
        self.call('update_session', {'contextId': context_id, 'settingsChange': {'request': {'kind': 'agent'}}})
        # A run's "for the session" choice, or another window's binding, between the window's two writes.
        self.call('set_role', {'name': 'writer', 'hostId': 'a41d', 'model': 'one', 'contextId': context_id})
        self.call('update_session', {'contextId': context_id,
                                     'settingsChange': {'overrides': {'approval.read': 'always'}}})
        self.call('update_session', {'contextId': context_id, 'settingsChange': {
            'request': {'kind': 'agent', 'tools': []}}})
        self.assertEqual(self.db.runs.get_session(context_id)['settings'], {
            'request': {'kind': 'agent', 'tools': []}, 'roles': {'writer': {'hostId': 'a41d', 'model': 'one'}},
            'overrides': {'approval.read': 'always'}})


class PlanApprovalTests(RoleCase):
    """A session's approval of its plan (WP-285): a mark the engine alone writes as the person approves; `planAgain`
    clears it and no settings write sets it."""

    def test_plan_again_clears_the_mark_and_nothing_a_client_sends_sets_it(self):
        context_id = self.session({'overrides': {'approval.plan_first': True}})
        self.assertIsNone(self.call('get_session', {'contextId': context_id})['planApproval'])
        self.db.runs.approve_plan(context_id, {'at': 1000.0, 'taskId': 't1', 'text': 'Read, then change.'})
        found = self.call('get_session', {'contextId': context_id})
        self.assertEqual(found['planApproval']['taskId'], 't1')
        self.assertNotIn('text', found['planApproval'])
        self.assertEqual(self.call('session_plan', {'contextId': context_id})['text'], 'Read, then change.')
        # A change of the settings, whole or in parts, leaves the mark as it is and cannot name it.
        self.call('update_session', {'contextId': context_id, 'settingsChange': {
            'overrides': {'approval.plan_first': False}}})
        self.assertIsNotNone(self.db.runs.get_session(context_id)['plan_approval'])
        for refused in ({'settingsChange': {'planApproval': {'at': 1}}}, {'planApproval': {'at': 1}},
                        {'planAgain': False}, {'settings': {'planApproval': {}}}):
            with self.subTest(refused=refused):
                with self.assertRaises(InvalidParamsError):
                    self.engine.update_session({'contextId': context_id, **refused})
        made = self.call('update_session', {'contextId': context_id, 'planAgain': True})
        self.assertIsNone(made['planApproval'])
        self.assertIsNone(self.db.runs.get_session(context_id)['plan_approval'])
        self.assertIsNone(self.call('session_plan', {'contextId': context_id})['approval'])
        # Asked again, nothing to clear: the session as it is.
        self.assertIsNone(self.call('update_session', {'contextId': context_id, 'planAgain': True})['planApproval'])
        # A new session's own settings cannot mark it either.
        other = self.session({'overrides': {'approval.plan_first': True}})
        self.assertIsNone(self.db.runs.get_session(other)['plan_approval'])


EXCLUDED: dict = {}
engine_modes.over_socket(globals(), RoleCase, EXCLUDED)


class RoleAccessTests(RoleCase):
    """Over the socket alone: what a command and a marked connection may do."""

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

    def test_a_command_may_set_a_command_s_session_s_own_and_nothing_for_every_session_or_a_window_s(self):
        client, checker = self.connect(False, 'command')
        context_id = self.session(origin='cli')
        windows = self.session()
        for call, params in (('set_role', {'name': 'writer', 'hostId': 'a41d', 'model': 'one'}),
                             ('clear_role', {'name': 'writer'}),
                             ('set_allowed_models', {'models': [ANY]})):
            with self.subTest(call=call):
                with self.assertRaises(ClientNotPermittedError):
                    getattr(client, call)(params)
                with self.assertRaises(ClientNotPermittedError) as refused:
                    getattr(client, call)(dict(params, contextId=windows))
                self.assertEqual(refused.exception.data, {'reason': 'notCommands'})
                getattr(client, call)(dict(params, contextId=context_id))
        self.assertEqual(self.db.runs.get_session(context_id)['settings'], {'allowedModels': [ANY]})
        self.assertEqual(self.db.runs.get_session(windows)['settings'], {})
        self.assertIsNone(self.db.settings.role('writer')['host_id'])
        client.list_roles({'contextId': context_id})
        client.list_allowed_models({'profile': 'cli'})
        checker.assertClean(self)

    def test_a_marked_connection_may_list_and_nothing_else(self):
        client, checker = self.connect(True, 'command')
        context_id = self.session()
        client.list_roles({'contextId': context_id})
        client.list_allowed_models({'contextId': context_id})
        for call, params in (('set_role', {'name': 'writer', 'hostId': 'a41d', 'model': 'one'}),
                             ('clear_role', {'name': 'writer'}), ('set_allowed_models', {'models': [ANY]})):
            for own_one in (False, True):
                with self.subTest(call=call, own=own_one):
                    with self.assertRaises(ClientNotPermittedError):
                        getattr(client, call)(dict(params, contextId=context_id) if own_one else params)
        self.assertEqual(self.db.runs.get_session(context_id)['settings'], {})
        # Nor may it make a session with settings, as it may not start a run at all.
        made = str(uuid.uuid4())
        with self.assertRaises(ClientNotPermittedError):
            client.send(agent_send('Hi.', rec.target('a41d', 'one'), context_id=made,
                                   session_settings={'overrides': {'approval.read': 'always'}}))
        self.assertIsNone(self.db.runs.get_session(made))
        checker.assertClean(self)


if __name__ == '__main__':
    unittest.main()
