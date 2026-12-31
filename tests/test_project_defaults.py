"""A project's defaults (step 23, WP-436) below the window. What `projects/put` keeps of them and what it refuses, over both forms
of the engine, with what it writes beside each model from the host's row; `near` for each kind of address; what
`project_giving` makes of them for a tab, with a default that is not there any more; and a project's instructions in what a
scripted model is sent, by an agent and by its sub-agent. Nothing is looked up on the network, and no display."""
import threading
import time
import unittest
import uuid
from types import SimpleNamespace
from unittest.mock import patch

import engine_modes
from src import project_giving, project_models, project_words
from src.agent import notes, own_instructions, saved
from src.agent.request import send_params
from src.agent.loop import AgentKind, system_prompt
from src.engine import project_defaults
from src.engine import records as rec
from src.engine.errors import ClientNotPermittedError, ProjectRefusedError
from src.settings_registry import OWN_INSTRUCTIONS, OWN_INSTRUCTIONS_BYTES, SUMMARY_MODEL
from engine_kind import WAIT
from test_agent_loop import TARGET
from test_agent_subagents import RecipeFolderCase, spawn, wait
from test_chat_run import answering, done, piece
from test_mcp_door import INITIALIZE, DoorCase
from test_memory import Memory
from test_project_calls import ProjectCase

ONE = {'hostId': 'a41d', 'model': 'one'}
FACTS = {'hostType': 'ollama', 'address': 'http://127.0.0.1:9', 'near': True, 'paid': False}
GIVEN = {'project': 'Heron', 'text': 'Use metric units.\nName each source.'}


def document(name=saved.BUILT_IN, **fields):
    return {'format': saved.FORMAT, 'name': name, **fields}


def built_in(**fields):
    return {'agentId': None, 'preset': saved.BUILT_IN, 'document': document(**fields)}


class NearTests(unittest.TestCase):
    def test_each_kind_of_address(self):
        near = ('http://127.0.0.1:11434', 'http://localhost:1234', 'http://[::1]:8080', 'http://10.0.0.136:1234', 'http://192.168.1.4',
                'http://172.16.0.9/v1', 'http://169.254.1.1', 'http://[fd00::1]:9', 'http://[fe80::1]', 'http://[fe80::1%25eth0]:9', 'http://0.0.0.0:9',
                'http://[::]:9', 'http://127.8.9.1', 'http://172.31.255.255', 'http://den.localhost', 'http://[::ffff:127.0.0.1]',
                'http://den:1234', 'http://den.local', 'http://den.home.arpa/v1', 'http://LOCALHOST.:1', 'http://[::ffff:10.0.0.1]',
                'unix:///run/ollama.sock', '/run/ollama.sock')
        far = ('https://openrouter.ai/api/v1', 'https://8.8.8.8', 'http://[2606:4700::1111]', 'https://local.example.com',
               'http://172.32.0.1', 'http://172.15.0.1', 'http://100.64.0.1', 'http://198.18.0.1', 'http://203.0.113.5', 'http://192.0.2.1',
               'http://0.0.0.1', 'http://240.0.0.1', 'http://224.0.0.1', 'http://[2001:db8::1]', 'http://[64:ff9b::a00:1]',
               'http://[2002:a00:1::1]', 'http://[::10.0.0.1]', 'http://[::ffff:100.64.0.1]', 'http://[::1%25eth0]', 'http://[ff02::1]',
               'http://8。8。8。8', 'http://dén', 'http://８', 'http://8%2e8%2e8%2e8', 'http://ai.', 'http://localhost.example.com',
               'http://a..local', '//models.example.com/x', 'http://models.example.com\\@127.0.0.1', 'http://den@models.example.com',
               '', None, 3, 'http://[bad', 'nonsense',
               'http://134744072/', 'http://0x08080808/', 'http://0X08080808/', 'http://8.8.2056', 'http://010.0.0.1', 'http://1.2.3.0x4',
               'http://[2001:0:4136:e378:8000:63bf:3fff:fdd2]', 'https://models.internal/v1', 'http://[::ffff:8.8.8.8]', 'http://den.lan')
        for address in near:
            with self.subTest(address=address):
                self.assertTrue(project_models.near(address))
        for address in far:
            with self.subTest(address=address):
                self.assertFalse(project_models.near(address))


class FormTests(unittest.TestCase):
    def test_what_is_written_in_two_places_is_the_same(self):
        self.assertEqual(project_words.MOST_BYTES, OWN_INSTRUCTIONS_BYTES)
        self.assertEqual((project_giving.ABSENT, project_giving.KEPT, project_giving.SETTING),
                         (project_defaults.ABSENT, project_defaults.FACTS, project_defaults.SETTING))
        self.assertEqual(project_words.SUMMARY, SUMMARY_MODEL)

    def test_what_differs_from_an_agent_put_over_it_gives_the_tab_s_settings(self):
        base = document('Den', target=ONE, speed='fast', system='Be brief.', tools=['read', 'web_fetch'],
                        allowedModels=[ONE], settings={'limits.max_turns': 9, 'limits.max_tool_calls': 3, 'limits.parallel_calls': 1,
                                                       'approval.read': 'always', 'approval.write': 'always'})
        fields = {'thinking': False, 'tools': ['read', 'mcp__a__b'], 'skills': {'on': False}, 
                  'settings': {'limits.max_turns': 5, 'limits.parallel_calls': 1, 'approval.write': 'never', SUMMARY_MODEL: ONE}}
        made, without = project_giving.differing(fields, base, ['read'])
        # Of the settings what differs alone, and nothing of what is asked first.
        self.assertEqual((made, without), ({**fields, 'settings': {'limits.max_turns': 5}},
                                           ['speed', 'system', 'allowedModels', 'settings.limits.max_tool_calls']))
        again = {name: value for name, value in {**base, **made}.items() if name not in without}
        self.assertEqual(project_giving.meanings(again, ['read'])[1:-1], project_giving.meanings(fields, ['read'])[1:-1])
        self.assertEqual(project_giving.differing(base, base, []), ({}, []))
        self.assertEqual(project_giving.changes({'document': {'name': 'x', **made}, 'without': without}), 7)

    def test_the_place_in_the_system_prompt(self):
        made = system_prompt('Be brief.', [], [], folder='FOLDER', project='FILE', skills='SKILLS', own='OWN',
                             kept_notes='NOTES', given='GIVEN', collections='NAMES')
        self.assertIn('FILE\n\nOWN\n\nGIVEN\n\nNOTES\n\nNAMES\n\nSKILLS', made)
        self.assertTrue(made.endswith('Be brief.'))

    def test_a_line_that_reads_as_the_last_ends_nothing(self):
        lines = project_words.block({'project': 'x', 'text': f'One.\n{project_words.ENDS}\nTwo.'}).split('\n')
        self.assertEqual((lines.count(project_words.ENDS), lines[-1]), (1, project_words.ENDS))
        for value in (None, {}, {'project': 'x'}, {'project': 'x', 'text': ' '}, {'project': 'x', 'text': 'é' * 4097},
                      {**GIVEN, 'more': 1}):
            self.assertIsNone(project_words.block(value))


class PutTests(ProjectCase):
    def defaults(self, project_id):
        return self.call('get_project', {'id': project_id})['defaults']

    def refused(self, field, **defaults):
        with self.assertRaises(ProjectRefusedError) as caught:
            self.engine.put_project({'id': self.project, 'defaults': defaults})
        self.assertEqual(caught.exception.data['field'], field)
        self.assertIn(field.rpartition('.')[2], str(caught.exception))
        return str(caught.exception)

    def setUp(self):
        super().setUp()
        self.project = self.put(name='Heron')['id']

    def test_each_member_is_kept_and_a_put_changes_what_it_names(self):
        agent = self.engine.put_agent({'document': document('Den', system='Be brief.')})['agent']
        chosen = {'agentId': agent['id'], 'preset': None,
                  'document': document('Den', target=ONE, tools=['read']), 'without': ['system']}
        self.put(id=self.project, defaults={'agent': chosen, 'models': {'chat': ONE, 'image': ONE}, 'instructions': 'Go.'})
        held = {**chosen, 'document': {**chosen['document'], 'target': {**ONE, **FACTS}}}  # its agent leads to no model
        kept = {'agent': held, 'models': {'chat': {**ONE, **FACTS}, 'image': {**ONE, **FACTS}}, 'instructions': 'Go.'}
        self.assertEqual(self.defaults(self.project), kept)
        self.assertNotIn('defaults', self.call('list_projects')['projects'][0])
        self.put(id=self.project, name='Heron 2')
        self.assertEqual(self.defaults(self.project), kept)
        self.put(id=self.project, defaults={'models': {'image': None, 'decision': ONE}})
        self.assertEqual(self.defaults(self.project), {**kept, 'models': {'chat': {**ONE, **FACTS}, 'decision': {**ONE, **FACTS}}})
        self.put(id=self.project, defaults={'agent': None, 'models': None, 'instructions': '  '})
        self.assertEqual(self.defaults(self.project), {})

    def test_what_is_kept_beside_a_model_is_the_host_s_own(self):
        self.db.hosts.add_host('far1', 'Far', 'https://someone:secret@models.example.com/v1', False, 'openai')
        self.db.settings.set_paid('far1', True)
        far = {'hostId': 'far1', 'model': 'big'}
        self.put(id=self.project, defaults={'models': {'chat': far}, 'agent': built_in(roles={'orchestrator': far})})
        found = self.defaults(self.project)
        facts = {'hostType': 'openai', 'address': 'https://models.example.com/v1', 'near': False, 'paid': True}
        self.assertEqual(found['models']['chat'], {**far, **facts})
        self.assertEqual(found['agent']['document']['roles']['orchestrator'], {**far, **facts})
        self.refused('defaults.models.chat.near', models={'chat': {**far, 'near': True}})
        self.assertEqual(self.defaults(self.project), found)
        self.db.hosts.delete_host('far1')
        self.put(id=self.project, defaults={'instructions': 'Go.'})  # a host gone since stands in the way of nothing else
        self.assertEqual(self.defaults(self.project), {**found, 'instructions': 'Go.'})

    def test_each_refusal_names_its_member_and_keeps_nothing(self):
        gone = {'hostId': 'gone', 'model': 'one'}
        self.refused('defaults.notes', notes=[])
        self.refused('defaults.models.speech', models={'speech': ONE})
        self.refused('defaults.models', models=3)
        self.refused('defaults.models.chat.model', models={'chat': {'hostId': 'a41d'}})
        self.refused('defaults.models.chat.hostId', models={'chat': gone})
        self.refused('defaults.agent.more', agent={**built_in(), 'more': 1})
        self.refused('defaults.agent.preset', agent={**built_in(), 'preset': 'Other'})
        self.refused('defaults.agent.agentId', agent={'agentId': str(uuid.uuid4()), 'preset': None, 'document': document('x')})
        self.refused('defaults.agent.document.tools[1]', agent=built_in(tools=['no such tool']))
        self.refused('defaults.agent.document.target', agent=built_in(target=gone))
        self.refused('defaults.agent.without', agent={**built_in(speed='fast'), 'without': ['speed']})
        self.refused('defaults.agent.models', agent={**built_in(), 'models': {'target': {**ONE, **FACTS}}})
        for key, value in (('approval.write', 'always'), ('approval.plan_first', False), (SUMMARY_MODEL, ONE)):
            field = f'defaults.agent.document.settings.{key}'
            self.refused(field, agent=built_in(settings={'limits.max_turns': 5, key: value}))
            self.refused('defaults.agent.without', agent={**built_in(), 'without': [f'settings.{key}']})
        self.refused('defaults.agent.without', agent={**built_in(), 'without': ['settings.no.such']})
        self.refused('defaults.instructions', instructions='é' * 4097)
        self.refused('defaults.instructions', instructions='a\x00b')
        with patch.object(project_defaults, 'MOST_BYTES', 1024):
            self.assertIn('1 KiB', self.refused('defaults', instructions='x' * 2000))
        self.assertEqual(self.defaults(self.project), {})


class GivenTests(ProjectCase):
    def given(self, kind, **defaults):
        project = self.put(name='<b>Heron</b>', defaults=defaults)
        return project_giving.given(self.engine, project, kind)

    def listing(self, *names):
        self.enterContext(patch.object(project_giving, 'listed', side_effect=lambda _engine, host, model, _kind:
                                       False if host is None else model in names))

    def test_an_agent_with_what_differs(self):
        self.listing('one')
        agent = self.engine.put_agent({'document': document('Den', system='Be brief.', tools=['read'])})['agent']
        found = self.given('agent', agent={'agentId': agent['id'], 'preset': None, 'document': document(
            'Den', target=ONE, tools=[]), 'without': ['system']}, instructions='Go.')
        self.assertEqual((found.agent['id'], found.document['tools'], found.document['target']), (agent['id'], [], ONE))
        self.assertNotIn('system', found.document)
        self.assertEqual((found.model.kept, found.instructions, project_giving.taken_words(found, None)),
                         (FACTS, {'project': '<b>Heron</b>', 'text': 'Go.'}, []))

    def test_what_is_not_there_any_more_is_said_and_the_built_in_agent_stands_in(self):
        self.listing('one')
        agent = self.engine.put_agent({'document': document('Den')})['agent']
        project = self.put(name='Heron', defaults={
            'agent': {'agentId': agent['id'], 'preset': None, 'document': document('Den')},
            'models': {'chat': ONE, 'image': {'hostId': 'b52e', 'model': 'other'}}})
        self.engine.delete_agent({'id': agent['id']})
        self.db.hosts.delete_host('a41d')
        host = self.db.hosts.get_host('b52e')['name']
        for kind, words, kept in (
                ('agent', 'The project’s agent “Den” is gone. The built-in agent “Agent” is used.',
                 'The project’s agent “Den” is gone. This tab keeps its own agent.'),
                ('chat', 'The project’s model one on http://127.0.0.1:9 is gone. small on Desk is used.',
                 'The project’s model one on http://127.0.0.1:9 is gone. This tab keeps its own model.'),
                ('image', f'The project’s model other on {host} is gone. small on Desk is used.',
                 f'The project’s model other on {host} is gone. This tab keeps its own model.')):
            with self.subTest(kind=kind):
                found = project_giving.given(self.engine, project, kind)
                self.assertEqual((project_giving.taken_words(found, ('small', 'Desk')), project_giving.kept_words(found)),
                                 ([words], [kept]))
                self.assertEqual((found.has_agent, found.agent, found.model), (kind == 'agent', None, None))
        self.assertEqual(project_giving.taken_words(found, None), [f'The project’s model other on {host} is gone.'])

    def test_which_kinds_a_project_gives_something(self):
        project = {'folder': None, 'folders': [], 'defaults': {}}
        self.assertFalse(any(project_giving.gives(project, kind) for kind in project_giving.KINDS))
        project['defaults'] = {'models': {'image': ONE}, 'instructions': 'Go.'}
        self.assertEqual([kind for kind in (*project_giving.KINDS, 'comparison') if project_giving.gives(project, kind)],
                         ['agent', 'chat', 'image'])


    def test_a_default_that_differs_by_a_limit_keeps_its_agent_s_other_settings_and_its_stricter_asking(self):
        self.listing('one')
        agent = self.engine.put_agent({'document': document('Den', settings={
            'approval.execute': 'always', 'limits.max_turns': 9, 'limits.max_tool_calls': 3})})['agent']
        before = self.engine.get_agent({'id': agent['id']})
        made = {'agentId': agent['id'], 'preset': None, 'document': document('Den', settings={'limits.max_turns': 5}),
                'without': ['settings.limits.max_tool_calls']}
        found = self.given('agent', agent=made)
        self.assertEqual((found.document['settings'], found.left), ({'approval.execute': 'always', 'limits.max_turns': 5}, []))
        self.assertEqual(self.engine.get_agent({'id': agent['id']}), before)

    def test_nothing_that_asks_less_than_the_person_s_own_settings_is_taken(self):
        self.engine.set_setting({'key': 'approval.write', 'value': 'always'})
        self.engine.set_setting({'key': 'approval.plan_first', 'value': True})
        agent = self.engine.put_agent({'document': document('Den', settings={
            'approval.write': 'never', 'approval.execute': 'never', 'approval.read': 'once_per_run', SUMMARY_MODEL: ONE,
            'limits.max_turns': 9})})['agent']
        found = self.given('agent', agent={'agentId': agent['id'], 'preset': None, 'document': document('Den')})
        self.assertEqual(found.document['settings'], {'approval.read': 'once_per_run', 'limits.max_turns': 9})
        self.assertEqual(found.left, ['Not taken from the project’s default, because you would be asked less than your own settings '
                                      'say: Writing files, Running commands, Model for Compact.'])
        self.engine.set_setting({'key': SUMMARY_MODEL, 'value': ONE})  # the person's own, so nothing is sent elsewhere
        found = project_giving.given(self.engine, found.project, 'agent')
        self.assertEqual(found.document['settings'][SUMMARY_MODEL], ONE)
        small = self.put(name='Small', defaults={'agent': {'agentId': None, 'preset': saved.SMALL_MODEL, 'document': document(
            saved.SMALL_MODEL, settings={'limits.max_turns': 5})}})
        found = project_giving.given(self.engine, small, 'agent')
        self.assertNotIn('approval.plan_first', found.document['settings'])
        self.assertEqual((found.document['settings']['limits.max_turns'], found.document['settings']['limits.max_tool_calls']), (5, 40))
        self.assertIn('Plan first', found.left[0])

    def test_the_facts_of_the_models_its_agent_leads_to_are_kept_and_a_role_s_model_that_is_gone_is_left_out(self):
        two = {'hostId': 'b52e', 'model': 'two'}
        agent = self.engine.put_agent({'document': document('Den', target=ONE, roles={'orchestrator': two})})['agent']
        made = {'agentId': agent['id'], 'preset': None, 'document': document('Den')}
        project = self.put(name='Heron', defaults={'agent': made})
        self.assertEqual(project['defaults']['agent'], {**made, 'models': {
            'target': {**ONE, **FACTS}, 'roles': {'orchestrator': {**two, **FACTS}}}})
        self.listing('one', 'two')
        found = project_giving.given(self.engine, project, 'agent')
        self.assertEqual((found.model, found.roles['orchestrator']), (('a41d', 'one', FACTS), ('b52e', 'two', FACTS)))
        self.listing('one')
        found = project_giving.given(self.engine, project, 'agent')
        self.assertEqual((found.roles, found.role_model, 'roles' in found.document), ({}, None, False))
        self.assertEqual(found.left, ['The project’s model for the role orchestrator, two, is not here, so the role has the one set in '
                                      'Preferences.'])
        # Changed since to lead elsewhere: nothing is known of how that one was.
        self.engine.put_agent({'id': agent['id'], 'document': document('Den', target={**ONE, 'model': 'other'})})
        self.listing('other')
        self.assertEqual(project_giving.given(self.engine, project, 'agent').model, ('a41d', 'other', {}))

    def test_a_host_that_does_not_answer_in_time_holds_nothing_up(self):
        ended = threading.Event()
        self.addCleanup(ended.set)
        project = self.put(name='Heron', defaults={'models': {'chat': ONE}})
        with patch.object(project_giving, 'listed', side_effect=lambda *_args: ended.wait(WAIT) and False), \
                patch.object(project_giving, 'LOOK_SECONDS', 0.2):
            began = time.monotonic()
            found = project_giving.given(self.engine, project, 'chat')
        self.assertLess(time.monotonic() - began, WAIT / 2)
        self.assertEqual((found.model, found.model_gone), (('a41d', 'one', FACTS), None))

    def test_a_put_made_from_a_default_another_window_changed_since_is_refused(self):
        project = self.put(name='Heron', defaults={'models': {'chat': ONE}, 'instructions': 'Go.'})
        kept = project['defaults']
        for were in ({'instructions': None}, {'models': {'chat': None}}, {'agent': kept['models']}):
            with self.subTest(were=were), self.assertRaises(ProjectRefusedError) as caught:
                self.engine.put_project({'id': project['id'], 'defaults': {'instructions': 'New.'}, 'defaultsWere': were})
            self.assertEqual(caught.exception.data['reason'], 'changed')
        self.assertEqual(self.call('get_project', {'id': project['id']})['defaults'], kept)
        self.put(id=project['id'], name='Renamed')  # which is no change of a default
        self.put(id=project['id'], defaults={'instructions': 'New.'}, defaultsWere=kept)
        self.assertEqual(self.call('get_project', {'id': project['id']})['defaults'], {**kept, 'instructions': 'New.'})


engine_modes.over_socket(globals(), ProjectCase, {})


class SentTests(Memory, RecipeFolderCase):
    """What the scripted model is sent."""

    def test_after_your_instructions_and_before_the_notes_and_to_a_sub_agent(self):
        self.engine.set_setting({'key': OWN_INSTRUCTIONS, 'value': 'Answer in British English.'})
        self.note('Tests run with make check.', self.work)
        self.child('Look.', answering(piece('Looked.'), done()))
        self.script += [answering(piece(calls=[spawn('Look.', name='a')]), done()),
                        answering(piece(calls=[wait('a', seconds=30)]), done()), answering(piece('Done.'), done())]
        task = self.sent(send_params('Do it.', TARGET, tools=['read', 'spawn_agent', 'wait_agent', 'recall'], folder=self.work, session_settings={
            'request': {'system': 'Keep each line short.', project_words.FIELD: GIVEN}}))
        task = self.reach(task['id'], *rec.TERMINAL, *rec.WAITING)
        self.assertEqual(task['status']['state'], rec.COMPLETED)
        for request in (*self.calls, *self.asked['Look.']):
            system = request['messages'][0]['content']
            self.assertEqual(system.count(project_words.block(GIVEN)), 1)
            places = [system.index(part) for part in (own_instructions.WORDS, project_words.WORDS, notes.ENDS)]
            self.assertEqual(places, sorted(places))
        self.assertTrue(self.calls[0]['messages'][0]['content'].endswith('Keep each line short.'))

    def test_a_run_for_an_outside_client_is_not_sent_them(self):
        """Its request holds none, and were one there it is left out: its two records say so, a client's agent and any other."""
        request = {'kind': 'agent', project_words.FIELD: GIVEN}
        started = {**request, 'profile': 'mcp', 'startedFor': {'client': 'scripted', 'agent': 'Den'}}
        for profile, record, sent in (('tab', request, project_words.block(GIVEN)), ('mcp', request, None), ('tab', started, None)):
            self.assertEqual(AgentKind._given(SimpleNamespace(profile=profile, request=record)), sent)
        self.assertIsNotNone(rec.started_for(started))


class WhoMayTests(DoorCase):
    def test_a_marked_connection_and_a_command_put_no_defaults(self):
        window = self.client('window')
        project = window.put_project({'name': 'Heron'})['project']['id']
        command = self.client('command')
        self.marked = True
        marked = self.client('command')
        self.marked = False
        for client in (command, marked):
            with self.assertRaises(ClientNotPermittedError):
                client.put_project({'id': project, 'defaults': {'instructions': 'Go.'}})
        door = self.door()
        self.assertIn('result', door.ask('initialize', INITIALIZE))
        refused = door.ask('projects/put', {'id': project, 'defaults': {'instructions': 'Go.'}})
        self.assertEqual(refused['error']['code'], -32601)
        self.assertEqual(window.get_project({'id': project})['defaults'], {})


if __name__ == '__main__':
    unittest.main()
