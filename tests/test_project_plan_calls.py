"""Tureen's own calls on the plans of a project (step 25, WP-465), in both forms of the engine (`engine_modes`): a plan made, listed,
read, renamed, finished and deleted, each change told and none that is refused; its versions read with their sections, written with the number of the one they were made
from, and restored; the approval; its sections for every agent, and which the newest version has no more; the plan a session or a draft
works on, set, cleared by a move and by a deletion, and handed over by a first message; and what holds none of it: the settings file and a
session's export. Over the socket only: a command may read the plans and change none, one an agent started is told of none where its run is not known
(`test_caller_run` has the others), and an outside MCP client is refused each call; none of them is told of a change. No host and no display; every wait has a deadline."""
import json
import unittest
import uuid

import engine_modes
from engine_kind import WAIT, Gate, until
from src.engine import names, own
from src.engine import records as rec
from src.engine.calls import OWN_ACCESS, READ, WINDOW, own_methods
from src.engine.artifacts import read_whole
from src.engine.errors import (ClientNotPermittedError, InvalidParamsError, ProjectBusyError, ProjectNotFoundError, ProjectPlanBusyError,
                               ProjectPlanNotFoundError, ProjectPlanRefusedError)
from src.engine.server import Caller
from src.project_plan_store import AGENT, MOST_PLANS
from src.run_store import MOST_DOCUMENT_BYTES
from test_engine import asking, finishing, user
from test_mcp_door import INITIALIZE, DoorCase
from test_project_calls import AGENT as RECORD, ProjectCase, naming

TEXT = '# A\n\n## Rules <b> & \u200bx\n\none\n\n# B\n\n## Tests\n\ntwo\n'
PLAN_CALLS = sorted(method for method in own.CALLS if method.startswith('projectPlans/'))
# What a caller that is no window may read.
READS = {'projectPlans/list', 'projectPlans/get', 'projectPlans/version'}
# What each call may be sent, so that who asks is all that is refused.
SENT = {'list': {'projectId': 'p'}, 'get': {'id': 'x'}, 'put': {'id': 'x', 'name': 'One'}, 'delete': {'id': 'x'}, 'version': {'id': 'x'},
        'write': {'id': 'x', 'text': 'One', 'from': None}, 'restore': {'id': 'x', 'version': 1}, 'approve': {'id': 'x', 'version': 1},
        'takeBack': {'id': 'x'}, 'changeTasks': {'id': 'x', 'changes': [{'text': 'One'}]}, 'copySession': {'contextId': 'x', 'name': 'One'},
        'text': {'id': 'x'}, 'keepText': {'id': 'x', 'text': 'One', 'from': None, 'revision': None}, 'changeComments': {'id': 'x', 'remove': [1]},
        'sendComments': {'id': 'x', 'comments': [1], 'taskId': 'y', 'text': 'Look.'}}


class PlanCallCase(ProjectCase):
    def plan(self, project_id, name='One'):
        return self.call('put_project_plan', {'projectId': project_id, 'name': name})['plan']['id']

    def get(self, plan_id):
        return self.call('get_project_plan', {'id': plan_id})

    def write(self, plan_id, text, made_from=None):
        return self.call('write_plan_version', {'id': plan_id, 'text': text, 'from': made_from})

    def update(self, context_id, **fields):
        return self.call('update_session', {'contextId': context_id, **fields})

    def refusal(self, error, name, params):
        with self.assertRaises(error) as raised:
            getattr(self.engine, name)(params)
        return raised.exception

    def told(self, notices, method=own.PROJECT_PLANS_CHANGED):
        return [item['params'] for item in notices if item['method'] == method]

    def session_in(self, project_id):
        context_id = str(uuid.uuid4())
        self.db.runs.create_session(context_id, 'agent', 'A')
        if project_id is not None:
            self.move(context_id, project_id)
        return context_id


class PlanCallTests(PlanCallCase):
    def test_a_plan_is_made_listed_changed_and_deleted_and_each_change_is_told(self):
        project = self.put(name='Heron')['id']
        notices = engine_modes.heard(self.engine, WAIT)
        self.assertEqual(self.call('list_project_plans', {'projectId': project}), {'plans': []})
        name = '<b>A & b</b> \u200bx'
        put = self.call('put_project_plan', {'projectId': project, 'name': name})
        plan = put['plan']
        self.assertEqual((put['created'], plan['number'], plan['name'], plan['newest'], plan['approved'], plan['finishedAt'], plan['versions']),
                         (True, 1, name, None, None, None, []))
        self.assertIsNone(self.call('project_plan_version', {'id': plan['id']}))
        self.write(plan['id'], TEXT)
        listed, = self.call('list_project_plans', {'projectId': project})['plans']
        self.assertEqual((listed['newest']['version'], listed['newest']['size'], listed['sessions']), (1, len(TEXT.encode()), 0))
        self.assertNotIn('versions', listed)
        changed = self.call('put_project_plan', {'id': plan['id'], 'name': 'Two', 'finished': True})
        self.assertEqual((changed['created'], changed['plan']['name']), (False, 'Two'))
        self.assertIsNotNone(changed['plan']['finishedAt'])
        self.assertIsNone(self.call('put_project_plan', {'id': plan['id'], 'finished': False})['plan']['finishedAt'])
        self.assertEqual(self.call('get_project', {'id': project})['counts']['plans'], 1)
        for error, call, params in ((ProjectNotFoundError, 'list_project_plans', {'projectId': 'gone'}),
                                    (ProjectNotFoundError, 'put_project_plan', {'projectId': 'gone', 'name': 'x'}),
                                    (InvalidParamsError, 'put_project_plan', {'projectId': project}),
                                    (InvalidParamsError, 'put_project_plan', {'projectId': project, 'id': plan['id'], 'name': 'x'}),
                                    *((ProjectPlanNotFoundError, call, {'id': 'gone', **params}) for call, params in (
                                        ('get_project_plan', {}), ('put_project_plan', {'name': 'x'}), ('project_plan_version', {}),
                                        ('write_plan_version', {'text': 'x', 'from': None}), ('restore_plan_version', {'version': 1}),
                                        ('approve_plan_version', {'version': 1}), ('take_back_plan_version', {})))):
            with self.subTest(call=call, params=params):
                self.refusal(error, call, params)
        self.assertEqual([self.call('delete_project_plan', {'id': plan['id']}) for _ in range(2)], [{'deleted': True}, {'deleted': False}])
        last = self.plan(project, 'Two')
        until(lambda: {'projectId': project, 'planIds': [last]} in self.told(notices), WAIT)
        self.assertEqual(self.told(notices), [{'projectId': project, 'planIds': [each]} for each in [plan['id']] * 5 + [last]])
        self.assertEqual(self.get(last)['number'], 2)

    def test_a_name_that_does_not_fit_or_is_taken_and_one_plan_too_many_are_refused_in_words(self):
        project = self.put(name='Heron')['id']
        first = self.plan(project, 'The Store')
        self.call('put_project_plan', {'id': first, 'finished': True})
        for name, said in ((' ', 'name: must not be empty.'), ('a ', 'name: must not begin or end with a space.'),
                           ('the store', 'Another plan of this project is named The Store.')):
            refused = self.refusal(ProjectPlanRefusedError, 'put_project_plan', {'projectId': project, 'name': name})
            self.assertEqual((refused.message, refused.data['field']), (said, 'name'))
        self.assertEqual(refused.data, {'field': 'name', 'reason': 'taken', 'name': 'The Store'})
        for number in range(MOST_PLANS):
            self.db.project_plans.make(project, f'Plan {number}')
        refused = self.refusal(ProjectPlanRefusedError, 'put_project_plan', {'id': first, 'finished': False})
        self.assertEqual((refused.data, refused.message.partition('.')[0]),
                         ({'reason': 'many', 'most': 50}, 'This project has 50 plans that are not finished, which is the most it may have'))

    def test_a_text_is_written_over_the_version_it_was_made_from_alone(self):
        project = self.put(name='Heron')['id']
        plan = self.plan(project)
        made = self.write(plan, 'One\r\ntwo \x07')
        self.assertEqual((made['written'], made['version']['version'], made['version']['author']), (True, 1, 'person'))
        read = self.call('project_plan_version', {'id': plan})
        self.assertEqual(read['text'], 'One\ntwo \ufffd')  # cleaned as a session's is
        self.db.project_plans.write(plan, lambda _newest: 'By an agent', AGENT)
        refused = self.refusal(ProjectPlanRefusedError, 'write_plan_version', {'id': plan, 'text': 'Mine', 'from': 1})
        self.assertEqual(refused.message, 'Version 2 of this plan was written since, so nothing was saved.')
        self.assertEqual((refused.data['reason'], refused.data['newest']['version'], refused.data['newest']['author']), ('newer', 2, 'agent'))
        self.refusal(ProjectPlanRefusedError, 'write_plan_version', {'id': plan, 'text': 'Mine', 'from': None})
        self.refusal(InvalidParamsError, 'write_plan_version', {'id': plan, 'text': 'Mine', 'from': 9})
        self.assertEqual(self.write(plan, 'By an agent', 1)['written'], False)  # what is there already is no conflict
        self.assertEqual(self.write(plan, 'Mine', 2)['version']['version'], 3)
        refused = self.refusal(ProjectPlanRefusedError, 'write_plan_version', {'id': plan, 'text': 'x' * (MOST_DOCUMENT_BYTES + 1), 'from': 3})
        self.assertEqual(refused.data, {'field': 'text', 'reason': 'long', 'size': 262145, 'most': 262144})
        for words in ('262145', '262144', 'plan of their own', 'plan:N'):
            self.assertIn(words, refused.message)
        self.write(plan, 'x' * MOST_DOCUMENT_BYTES, 3)
        self.write(plan, '', 4)
        for version, reason in ((9, 'versionGone'), (5, 'versionEmpty')):
            for call in ('restore_plan_version', 'approve_plan_version'):
                self.assertEqual(self.refusal(ProjectPlanRefusedError, call, {'id': plan, 'version': version}).data,
                                 {'reason': reason, 'version': version})
        back = self.call('restore_plan_version', {'id': plan, 'version': 2})
        self.assertEqual((back['version']['version'], back['version']['author']), (6, 'person'))
        self.assertEqual([each['version'] for each in self.get(plan)['versions']], [6, 5, 4, 3, 2, 1])

    def test_an_approval_is_of_one_version_and_no_later_one_takes_it(self):
        plan = self.plan(self.put(name='Heron')['id'])
        self.write(plan, 'One')
        self.assertEqual(self.call('approve_plan_version', {'id': plan, 'version': 1})['plan']['approved']['version'], 1)
        self.write(plan, 'Two', 1)
        approved = self.get(plan)['approved']
        self.assertEqual((approved['version'], approved['diagrams'], approved['tasks']), (1, {}, {}))
        self.assertEqual(self.call('approve_plan_version', {'id': plan, 'version': 2})['plan']['approved']['version'], 2)
        for _time in range(2):
            self.assertIsNone(self.call('take_back_plan_version', {'id': plan})['plan']['approved'])

    def test_the_sections_of_a_version_and_those_for_every_agent(self):
        plan = self.plan(self.put(name='Heron')['id'])
        self.write(plan, 'Opening.\n\n' + TEXT)
        sections = self.call('project_plan_version', {'id': plan, 'version': 1})['sections']
        self.assertEqual([(each['level'], each['words'], each['name']) for each in sections],
                         [(0, '', ''), (1, 'A', 'a'), (2, 'Rules <b> & \u200bx', 'rules-b--x'), (1, 'B', 'b'), (2, 'Tests', 'tests')])
        found = self.call('put_project_plan', {'id': plan, 'addEveryAgent': {'version': 1, 'names': ['rules-b--x', 'tests']}})['plan']['everyAgent']
        self.assertEqual([(each['section']['words'], each['state'], each['name']) for each in found],
                         [('Rules <b> & \u200bx', 'found', 'rules-b--x'), ('Tests', 'found', 'tests')])
        self.write(plan, 'Opening.\n\n' + TEXT + '\n# C\n\n## Tests\n', 1)  # another heading alike: marked again, it is the same mark
        again = self.call('put_project_plan', {'id': plan, 'addEveryAgent': {'version': 2, 'names': ['tests']}})['plan']['everyAgent']
        self.assertEqual([each['section'] for each in again], [each['section'] for each in found])
        self.write(plan, TEXT.replace('Tests', 'Checks'), 2)
        self.assertEqual(self.get(plan)['everyAgent'][1], {'section': found[1]['section'], 'state': 'gone'})
        self.assertIsNone(self.get(plan)['approved'])
        left = self.call('put_project_plan', {'id': plan, 'removeEveryAgent': [found[1]['section']]})['plan']['everyAgent']
        self.assertEqual([each['section'] for each in left], [found[0]['section']])
        self.refusal(InvalidParamsError, 'put_project_plan', {'id': plan, 'addEveryAgent': {'version': 3, 'names': ['tests']}})
        self.assertEqual(self.refusal(ProjectPlanRefusedError, 'put_project_plan', {
            'id': plan, 'addEveryAgent': {'version': 7, 'names': ['a']}}).data, {'reason': 'versionGone', 'version': 7})

    def test_one_taken_out_and_added_in_one_call_is_there_and_one_marked_twice_is_there_once(self):
        plan = self.plan(self.put(name='Heron')['id'])
        alone, beside = '# A\n\n## Tests\n\none\n', '# A\n\n## Tests\n\none\n\n# B\n\n## Tests\n\ntwo\n'

        def put(version, *out):
            params = {'id': plan, 'addEveryAgent': {'version': version, 'names': ['tests']}, **({'removeEveryAgent': list(out)} if out else {})}
            return [each['section'] for each in self.call('put_project_plan', params)['plan']['everyAgent']]
        self.write(plan, alone)
        self.write(plan, beside, 1)
        self.write(plan, alone, 2)
        plain = {'words': 'Tests', 'above': ['A']}
        alike = {**plain, 'alike': True}
        self.assertEqual(put(1), [plain])
        self.assertEqual(put(1, plain), [plain])  # out, and in again
        self.assertEqual(put(2), [plain])  # the same section, which would be kept in the other form now
        self.assertEqual(put(2, plain), [alike])
        self.assertEqual(put(3), [alike])  # and the other way round
        self.assertEqual(put(3, alike), [plain])

    def test_which_plans_lead_to_one_is_read_for_the_question_before_it_is_deleted(self):
        project = self.put(name='Heron')['id']
        one, two = self.plan(project), self.plan(project, 'Two')
        self.write(two, 'See [one](plan:1#a) and [itself](plan:2).')
        self.assertEqual(self.get(one)['linkedFrom'], [{'id': two, 'number': 2, 'name': 'Two'}])
        self.assertEqual(self.get(two)['linksTo'], [{'id': one, 'number': 1, 'name': 'One'}])
        self.assertEqual(self.get(two)['linkedFrom'], [])
        self.call('delete_project_plan', {'id': one})
        self.assertEqual(self.get(two)['linksTo'], [])

    def test_a_session_works_on_a_plan_of_its_project_and_a_move_clears_it(self):
        project, other = self.put(name='Heron')['id'], self.put(name='Other')['id']
        plan, second, foreign = self.plan(project), self.plan(project, 'Two'), self.plan(other)
        context_id, alone = self.session_in(project), self.session_in(None)
        notices = engine_modes.heard(self.engine, WAIT)
        self.assertEqual([self.session(context_id)[key] for key in ('planId', 'planSent')], [None, 'automatic'])
        found = self.update(context_id, planId=plan, planSent='sections')
        self.assertEqual((found['planId'], found['planSent']), (plan, 'sections'))
        self.assertEqual(self.update(context_id, title='B')['planSent'], 'sections')
        self.assertEqual(self.update(context_id, planSent='whole')['planSent'], 'whole')
        listed = {each['contextId']: each['planId'] for each in self.call('list_sessions', {})['sessions']}
        self.assertEqual((listed[context_id], listed[alone]), (plan, None))
        self.assertEqual(self.get(plan)['sessions'], 1)
        for session, params, error in ((context_id, {'planId': foreign}, ProjectPlanRefusedError), (alone, {'planId': plan}, ProjectPlanRefusedError),
                                       (context_id, {'planId': plan, 'projectId': other}, ProjectPlanRefusedError),
                                       (context_id, {'planId': 'gone'}, ProjectPlanNotFoundError), (alone, {'planSent': 'whole'}, InvalidParamsError)):
            with self.subTest(params=params):
                self.refusal(error, 'update_session', {'contextId': session, 'title': 'Not kept', **params})
                self.assertNotEqual(self.session(session)['title'], 'Not kept')
        self.assertEqual((self.session(context_id)['planId'], self.session(context_id)['projectId']), (plan, project))
        self.assertEqual(self.call('move_effects', {'contextId': context_id, 'projectId': other})['plan'], {'id': plan, 'number': 1, 'name': 'One'})
        self.assertNotIn('plan', self.call('move_effects', {'contextId': context_id, 'projectId': project}))
        moved = self.move(context_id, other)
        self.assertEqual((moved['planId'], moved['planSent']), (None, 'automatic'))
        self.assertNotIn('plan', self.call('move_effects', {'contextId': context_id, 'projectId': project}))
        self.assertEqual(self.update(context_id, projectId=project, planId=second)['planId'], second)  # both at once
        self.move(context_id, None)
        until(lambda: len(self.told(notices)) >= 4, WAIT)
        self.assertEqual([each['planIds'] for each in self.told(notices)], [[plan], [plan], [second], [second]])
        self.assertEqual({each['projectId'] for each in self.told(notices)}, {project})

    def test_a_run_keeps_its_plan_and_a_plan_with_one_unfinished_is_not_deleted(self):
        project = self.put(name='Heron')['id']
        plan, context_id, gate = self.plan(project), self.session_in(project), Gate()
        self.update(context_id, planId=plan)
        self.kinds['agent'].script(context_id, [[gate, asking(('question', 'Which?'))], [finishing]])
        task = self.engine.send(rec.send_params(user('Go', context_id), RECORD))['id']
        gate.wait_reached()
        self.move(context_id, None)
        refused = self.refusal(ProjectPlanBusyError, 'delete_project_plan', {'id': plan})
        self.assertEqual([(run['taskId'], run['contextId'], run['state']) for run in refused.data['runs']], [(task, context_id, rec.WORKING)])
        self.assertIn('You can mark it as finished instead.', refused.message)
        gate.open()
        self.reach(task, rec.INPUT_REQUIRED)
        self.assertEqual(self.refusal(ProjectPlanBusyError, 'delete_project_plan', {'id': plan}).data['runs'][0]['state'], rec.INPUT_REQUIRED)
        self.refusal(ProjectBusyError, 'delete_project', {'id': project})
        self.engine.cancel_task({'id': task})
        self.reach(task, rec.CANCELED)
        self.move(context_id, project)
        self.update(context_id, planId=plan, planSent='whole')
        notices = engine_modes.heard(self.engine, WAIT)
        self.assertEqual(self.call('delete_project_plan', {'id': plan}), {'deleted': True})
        self.assertEqual([self.session(context_id)[key] for key in ('projectId', 'planId', 'planSent')], [project, None, 'automatic'])
        last = self.plan(project)
        self.assertEqual(self.call('delete_project', {'id': project}), {'deleted': True})
        until(lambda: len(self.told(notices)) >= 3, WAIT)
        self.assertEqual([each['planIds'] for each in self.told(notices)], [[plan], [last], [last]])
        self.refusal(ProjectPlanNotFoundError, 'get_project_plan', {'id': last})

    def test_a_version_stays_the_newest_as_its_turn_is_made_again(self):
        project = self.put(name='Heron')['id']
        plan = self.plan(project)
        task = self.begin([[finishing]], project)
        context_id = task['contextId']
        self.reach(task['id'], rec.COMPLETED)
        self.db.project_plans.write(plan, lambda _newest: 'By it', AGENT, context_id, task['id'], seen=True)
        self.kinds['agent'].script(context_id, [[finishing]])
        message = {**user('Again', context_id), 'metadata': {rec.EXT: {
            'supersedes': [row['uid'] for row in self.db.runs.context_messages(context_id)]}}}
        self.reach(self.engine.send(rec.send_params(message, RECORD))['id'], rec.COMPLETED)
        version, = self.get(plan)['versions']
        self.assertEqual((version['version'], version['contextId'], version['taskId'], version['seen']), (1, context_id, task['id'], True))

    def test_a_draft_works_on_a_plan_and_hands_it_to_its_session(self):
        project, other = self.put(name='Heron')['id'], self.put(name='Other')['id']
        plan, revision = self.plan(project), iter(range(1, 20))

        def save(**fields):
            self.call('save_draft', {'draft': {'id': 'd', 'mode': 'agent', 'revision': next(revision), 'text': 'Go', **fields}})
            found = self.call('get_draft', {'id': 'd'})
            return found['projectId'], found['planId'], found['planSent']
        self.assertEqual(save(projectId=project, planId=plan, planSent='whole'), (project, plan, 'whole'))
        self.assertEqual(save(projectId=project), (project, plan, 'whole'))
        self.assertEqual(self.call('move_effects', {'draftId': 'd', 'projectId': None})['plan']['id'], plan)
        self.assertEqual(save(projectId=other), (other, None, 'automatic'))
        for error, fields in ((ProjectPlanRefusedError, {'projectId': other, 'planId': plan}), (ProjectPlanRefusedError, {'planId': plan}),
                              (ProjectPlanNotFoundError, {'projectId': project, 'planId': 'gone'}),
                              (InvalidParamsError, {'contextId': self.session_in(project), 'planId': plan})):
            with self.subTest(fields=fields), self.assertRaises(error):
                save(**fields)
        self.assertEqual(save(projectId=project, planId=plan, planSent='sections'), (project, plan, 'sections'))
        context_id = str(uuid.uuid4())
        self.kinds['agent'].script(context_id, [[finishing]])
        message = naming(project, context_id)
        message['metadata'][rec.EXT]['draft'] = {'id': 'd', 'revision': next(revision) - 1}
        task = self.engine.send(rec.send_params(message, RECORD))['id']
        self.reach(task, rec.COMPLETED)
        self.assertEqual([self.session(context_id)[key] for key in ('planId', 'planSent')], [plan, 'sections'])
        self.assertIsNone(self.call('get_draft', {'id': 'd'}))
        with self.db._get_conn() as conn:
            self.assertEqual(conn.execute('SELECT plan_id FROM runs WHERE id=?', (task,)).fetchone()[0], plan)

    def test_the_settings_file_and_a_session_s_export_hold_no_plan_of_a_project(self):
        project = self.put(name='Heron')['id']
        plan = self.plan(project, 'Herons of the plan')
        self.write(plan, 'The heron is grey.')
        task = self.begin([[finishing]], project)
        self.reach(task['id'], rec.COMPLETED)
        self.update(task['contextId'], planId=plan)
        held = [json.dumps(self.engine.export_settings({}), ensure_ascii=False)]
        for form in ('json', 'markdown'):
            made = self.engine.export_session({'contextId': task['contextId'], 'format': form})
            held.append(read_whole(self.engine, made['artifactId'])[0].decode())
        for text in held:
            for words in (plan, 'Herons of the plan', 'The heron is grey.'):
                self.assertNotIn(words, text)


class AccessTests(DoorCase):
    def test_every_change_is_the_window_s_alone_and_no_other_is_told_of_one(self):
        self.assertEqual({method.partition('/')[2] for method in PLAN_CALLS}, set(SENT))
        self.assertEqual({method: OWN_ACCESS[method] for method in PLAN_CALLS}, {method: READ if method in READS else WINDOW for method in PLAN_CALLS})
        project = self.engine.put_project({'name': 'Heron'})['project']['id']
        window, command = self.client('window'), self.client('command')
        self.marked = True
        marked = self.client('command')
        marked_window = self.client('window')
        self.marked = False
        heard = [engine_modes.heard(engine_modes.SocketEngine(self.engine, client), WAIT) for client in (window, command, marked, marked_window)]
        plan = window.put_project_plan({'projectId': project, 'name': 'One'})['plan']['id']
        door = self.door()
        told = [door.ask('initialize', INITIALIZE)]
        for method in PLAN_CALLS:
            for client in (command, marked, marked_window):
                if client is command and method in READS:
                    continue
                with self.subTest(method=method), self.assertRaises(ClientNotPermittedError):
                    getattr(client, own.CALLS[method])(SENT[method.partition('/')[2]])
            told.append(door.ask(method, SENT[method.partition('/')[2]]))
            self.assertEqual(told[-1]['error']['code'], -32601)
        for client in (window, command):
            self.assertEqual(client.list_project_plans({'projectId': project})['plans'][0]['id'], plan)
        context_id = self.session('window')
        window.update_session({'contextId': context_id, 'projectId': project})
        for fields in ({'planId': plan}, {'planId': None}, {'planSent': 'automatic'}):
            with self.assertRaises(ClientNotPermittedError):
                command.update_session({'contextId': context_id, **fields})
            with self.assertRaises(ClientNotPermittedError):
                command.save_draft({'draft': {'id': 'd', 'mode': 'agent', 'revision': 1, 'projectId': project, **fields}})
        self.assertIsNone(window.get_draft({'id': 'd'}))
        command.save_draft({'draft': {'id': 'd', 'mode': 'agent', 'revision': 1, 'text': 'Go', 'projectId': project}})
        self.assertEqual(command.get_project({'id': project})['counts']['plans'], 1)
        self.assertNotIn('plans', marked.get_project({'id': project})['counts'])
        # That a session or a draft works on one: told to a command the person typed, and not to one an agent started, whichever plans that may read.
        window.update_session({'contextId': context_id, 'planId': plan, 'planSent': 'whole'})
        window.save_draft({'draft': {'id': 'd', 'mode': 'agent', 'revision': 2, 'text': 'Go', 'projectId': project, 'planId': plan}})
        renamed = {method.name: method.call for method in own_methods(self.engine)}['sessions/update']  # refused to a marked one before this

        def answers(client, caller):
            return [client.get_session({'contextId': context_id}), client.list_sessions({})['sessions'][0],
                    client.list_sessions({'projectId': project})['sessions'][0], renamed(caller, {'contextId': context_id, 'title': 'B'}),
                    client.get_draft({'id': 'd'})]
        for client, kind in ((window, 'window'), (command, 'command')):
            self.assertEqual([(each['planId'], each['planSent']) for each in answers(client, Caller(kind, kind, False, 0))],
                             [(plan, 'whole')] * 4 + [(plan, 'automatic')])
        for client, kind in ((marked, 'command'), (marked_window, 'window')):
            for number, each in enumerate(answers(client, Caller(kind, kind, True, 0))):
                with self.subTest(kind=kind, number=number):
                    self.assertEqual(each['projectId'], project)
                    self.assertFalse({'planId', 'planSent'} & set(each))
                    self.assertNotIn(plan, json.dumps(each))
            with self.assertRaises(ClientNotPermittedError):
                client.update_session({'contextId': context_id, 'title': 'C'})
        window.update_session({'contextId': context_id, 'planId': None})
        window.put_project({'id': project, 'name': 'Heron 2'})
        for notices in heard:
            until(lambda notices=notices: any(item['method'] == own.PROJECTS_CHANGED for item in notices), WAIT)
        self.assertEqual([sum(item['method'] == names.PROJECT_PLANS_CHANGED for item in notices) for notices in heard], [3, 0, 0, 0])
        told.append(door.ask('tools/list', {}))  # and nothing of a change before its answer
        for word in ('notifications', plan, project):
            self.assertNotIn(word, json.dumps(told))


EXCLUDED: dict = {}
engine_modes.over_socket(globals(), ProjectCase, EXCLUDED)

if __name__ == '__main__':
    unittest.main()
