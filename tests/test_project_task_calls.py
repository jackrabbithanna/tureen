"""Tureen's own calls on the tasks of a project's plan (step 25, WP-465), in both forms of the engine (`engine_modes`): tasks made, changed and read
with the plan, each change told and none that is refused or changes nothing; every refusal in words, with the task as it is now; who is at work on one,
through a run's life; and which tasks a version left without a section. Over the socket only: a command, one an agent started, and an outside MCP client may make
none of the calls and are told of no task. No host and no display; every wait has a deadline."""
import json
import unittest

import engine_modes
from engine_kind import WAIT, Gate, until
from src.engine import own
from src.engine import records as rec
from src.engine.calls import OWN_ACCESS, WINDOW
from src.engine.errors import (ClientNotPermittedError, InvalidParamsError, ProjectPlanBusyError, ProjectPlanNotFoundError,
                               ProjectPlanRefusedError)
from src.project_plan_store import AGENT
from src.project_task_store import DONE, IN_PROGRESS, MOST_CHANGES, MOST_TASKS
from test_engine import asking, finishing, user
from test_mcp_door import INITIALIZE, DoorCase
from test_project_calls import AGENT as RECORD, ProjectCase
from test_project_plan_calls import PlanCallCase

TEXT = '# Plan\n\n## Store\n\nTables.\n'
STORE = {'version': 1, 'name': 'store'}


class TaskCallTests(PlanCallCase):
    def setUp(self):
        super().setUp()
        self.project = self.put(name='Heron')['id']
        self.one = self.plan(self.project)

    def change(self, *changes):
        return self.call('change_plan_tasks', {'id': self.one, 'changes': list(changes)})

    def of(self, number, **fields):
        task = next(task for task in self.get(self.one)['tasks'] if task['number'] == number)
        return {'number': number, 'revision': task['revision'], **({'state': task['state']} if {'status', 'result'} & set(fields) else {}), **fields}

    def refused(self, *changes):
        return self.refusal(ProjectPlanRefusedError, 'change_plan_tasks', {'id': self.one, 'changes': list(changes)})

    def test_tasks_are_made_changed_and_read_with_their_plan_and_each_change_is_told(self):
        self.write(self.one, TEXT)
        notices = engine_modes.heard(self.engine, WAIT)
        words = ' <b>A & b</b> \u200b*x*\r\n\r\nMore \x07 '
        made = self.change({'text': words, 'section': STORE}, {'text': 'First', 'after': None})
        self.assertEqual([task['number'] for task in made['tasks']], [1, 2])
        kept = '<b>A & b</b> \u200b*x*\n\nMore \ufffd'
        found = self.get(self.one)
        self.assertEqual([task['number'] for task in found['tasks']], [2, 1])
        task = found['tasks'][1]
        self.assertEqual(task, made['tasks'][0])
        self.assertEqual({key: task[key] for key in ('text', 'revision', 'status', 'state', 'result', 'doneBy', 'contextId', 'holder', 'outAt')}, {
            'text': kept, 'revision': 1, 'status': 'pending', 'state': 1, 'result': None, 'doneBy': None, 'contextId': None, 'holder': None, 'outAt': None})
        self.assertEqual((task['section']['state'], task['section']['name'], task['marked']['by']), ('found', 'store', 'person'))
        done, = self.change(self.of(1, status=DONE, result=words))['tasks']
        self.assertEqual((done['result']['text'], done['result']['revision'], done['result']['before'], done['result']['by']), (kept, 1, False, 'person'))
        self.assertEqual(done['doneBy'], {'version': 1, 'had': 'all', 'section': 'same'})
        self.assertFalse(self.change(self.of(1, text=words, status=DONE))['written'])
        self.change(self.of(2, out=True))
        found = self.get(self.one)
        self.assertEqual(([task['number'] for task in found['tasksOut']], found['taskCounts']), ([2], {'count': 1, 'done': 1}))
        self.assertIsNotNone(found['tasksOut'][0]['outAt'])
        self.assertEqual(self.call('list_project_plans', {'projectId': self.project})['plans'][0]['taskCounts'], {'count': 1, 'done': 1})
        last = self.plan(self.project, 'Last')
        until(lambda: {'projectId': self.project, 'planIds': [last]} in self.told(notices), WAIT)
        self.assertEqual([each['planIds'] for each in self.told(notices)], [[self.one]] * 3 + [[last]])

    def test_a_refusal_says_why_in_words_and_gives_the_task_as_it_is_now(self):
        self.change({'text': 'One'}, {'text': 'Two'})
        notices = engine_modes.heard(self.engine, WAIT)
        window = self.of(1, status=DONE)
        self.change({'number': 1, 'revision': 1, 'text': 'One, reworded'})
        exc = self.refused({'text': 'Not kept'}, window)
        self.assertEqual((exc.message, exc.data['reason'], exc.data['task']['text'], exc.data['task']['changed']['by']),
                         ('Task 1 was changed since, so nothing was saved.', 'taskChanged', 'One, reworded', 'person'))
        window = self.of(1, status=IN_PROGRESS)
        self.change(self.of(1, status=DONE))
        exc = self.refused(window)
        self.assertEqual((exc.message, exc.data['reason'], exc.data['task']['status'], exc.data['task']['marked']['by']),
                         ('Task 1 was marked or given a result since, so nothing was saved.', 'taskMarked', DONE, 'person'))
        window = self.of(1, text='Mine')
        self.change(self.of(1, out=True))
        exc = self.refused(window)
        self.assertEqual((exc.message, exc.data['reason']), ('Task 1 was taken out, so nothing was saved.', 'taskOut'))
        self.assertIsNotNone(exc.data['task']['outAt'])
        exc = self.refused({'number': 9, 'revision': 1, 'text': 'x'})
        self.assertEqual((exc.message, exc.data), ('This plan has no task 9.', {'reason': 'taskGone', 'number': 9}))
        for change, said, data in (
                (self.of(2, text='x' * 501), 'This task has 501 characters, and a task may have at most 500, so nothing was saved.',
                 {'field': 'text', 'reason': 'long', 'number': 2, 'size': 501, 'most': 500}),
                (self.of(2, result='x' * 2001), 'This result has 2001 characters, and a result may have at most 2000, so nothing was saved.',
                 {'field': 'result', 'reason': 'long', 'number': 2, 'size': 2001, 'most': 2000}),
                ({'text': ' '}, 'A task must have a text.', {'field': 'text', 'reason': 'empty', 'number': None, 'size': 0, 'most': 500})):
            exc = self.refused(change)
            self.assertEqual((exc.message, exc.data), (said, data))
        exc = self.refused(*({'text': 'x'} for _ in range(MOST_TASKS)))
        self.assertEqual((exc.message, exc.data), ('A plan may have at most 100 tasks that are not taken out, so nothing was saved.',
                                                   {'reason': 'manyTasks', 'most': 100}))
        self.assertEqual(self.refused(self.of(2, section=STORE)).data, {'reason': 'versionGone', 'version': 1})
        self.write(self.one, TEXT)
        for change in ({'number': 2, 'revision': 1, 'status': DONE}, {'number': 2, 'text': 'x'}, {'text': 'x', 'status': DONE},
                       {'number': 2, 'revision': 7, 'text': 'x'}, self.of(2, after=2), self.of(2, section={'version': 1, 'name': 'none'})):
            with self.subTest(change=change):
                self.refusal(InvalidParamsError, 'change_plan_tasks', {'id': self.one, 'changes': [change]})
        self.refusal(InvalidParamsError, 'change_plan_tasks', {'id': self.one, 'changes': []})
        self.refusal(InvalidParamsError, 'change_plan_tasks', {'id': self.one, 'changes': [{'text': 'x'}] * (MOST_CHANGES + 1)})
        self.refusal(ProjectPlanNotFoundError, 'change_plan_tasks', {'id': 'gone', 'changes': [{'text': 'x'}]})
        last = self.plan(self.project, 'Last')
        until(lambda: {'projectId': self.project, 'planIds': [last]} in self.told(notices), WAIT)
        self.assertEqual(len(self.told(notices)), 5)  # three changes, a version and the last plan, and no refusal

    def test_the_writer_of_a_version_is_told_which_tasks_it_left_and_an_approval_what_changed(self):
        self.write(self.one, TEXT)
        self.change({'text': 'One', 'section': STORE}, {'text': 'Two'})
        approved = self.call('approve_plan_version', {'id': self.one, 'version': 1})['plan']['approved']
        self.assertEqual((approved['tasks'], set(approved['since'].values())), ({'1': 1, '2': 1}, {0}))
        left = self.call('write_plan_version', {'id': self.one, 'text': '# Plan\n', 'from': 1})['tasksLeft']
        self.assertEqual(left, [{'number': 1, 'text': 'One', 'section': {'words': 'Store', 'above': ['Plan']}, 'state': 'gone'}])
        self.assertEqual(self.call('restore_plan_version', {'id': self.one, 'version': 1})['tasksLeft'], [])
        self.assertEqual(self.call('restore_plan_version', {'id': self.one, 'version': 2})['tasksLeft'], left)
        self.change(self.of(1, section=None), self.of(2, text='Two, reworded'), {'text': 'Three'})
        self.assertEqual(self.get(self.one)['approved']['since'], {'added': 1, 'takenOut': 0, 'reworded': 1, 'otherSection': 1})

    def test_a_task_says_who_is_at_work_on_it_until_the_run_ends(self):
        self.change({'text': 'One'})
        context_id, gate = self.session_in(self.project), Gate()
        self.kinds['agent'].script(context_id, [[gate, asking(('question', 'Which?'))], [finishing]])
        run = self.engine.send(rec.send_params(user('Go', context_id), RECORD))['id']
        gate.wait_reached()
        self.db.project_tasks.change(self.one, [{'number': 1, 'status': IN_PROGRESS}], AGENT, context_id, run)

        def holder():
            return self.get(self.one)['tasks'][0]['holder']
        self.assertEqual(holder(), {'taskId': run, 'contextId': context_id, 'title': 'A', 'state': 'working'})
        self.assertEqual([each['taskId'] for each in self.refusal(ProjectPlanBusyError, 'delete_project_plan', {'id': self.one}).data['runs']], [run])
        gate.open()
        self.reach(run, rec.INPUT_REQUIRED)
        self.assertEqual(holder()['state'], 'waiting')
        self.assertEqual(self.change(self.of(1, text='Reworded'))['tasks'][0]['holder']['taskId'], run)
        self.engine.cancel_task({'id': run})
        self.reach(run, rec.CANCELED)
        task, = self.get(self.one)['tasks']
        self.assertEqual((task['holder'], task['contextId'], task['status']), (None, context_id, IN_PROGRESS))
        self.assertEqual(self.call('delete_project_plan', {'id': self.one}), {'deleted': True})


class AccessTests(DoorCase):
    def test_the_calls_are_the_window_s_alone_and_no_other_is_told_of_a_task(self):
        project = self.engine.put_project({'name': 'Heron'})['project']['id']
        window, command = self.client('window'), self.client('command')
        self.marked = True
        marked = self.client('command')
        self.marked = False
        plan = window.put_project_plan({'projectId': project, 'name': 'One'})['plan']['id']
        context_id = self.session('window')
        window.update_session({'contextId': context_id, 'projectId': project, 'planId': plan})
        heard = [engine_modes.heard(engine_modes.SocketEngine(self.engine, client), WAIT) for client in (window, command, marked)]
        window.change_plan_tasks({'id': plan, 'changes': [{'text': 'The heron is grey.'}]})
        door = self.door()
        told = [door.ask('initialize', INITIALIZE)]
        for method, params in (('projectPlans/changeTasks', {'id': plan, 'changes': [{'text': 'x'}]}),
                               ('projectPlans/copySession', {'contextId': context_id, 'name': 'Two'})):
            self.assertEqual(OWN_ACCESS[method], WINDOW)
            for client in (command, marked):
                with self.subTest(method=method), self.assertRaises(ClientNotPermittedError):
                    getattr(client, own.CALLS[method])(params)
            told.append(door.ask(method, params))
            self.assertEqual(told[-1]['error']['code'], -32601)
        for client in (command, marked):
            told += [client.get_session({'contextId': context_id}), client.list_sessions({}), client.get_project({'id': project}),
                     client.list_projects({}), client.project_overview({'id': project})]
        self.assertNotIn('The heron is grey.', json.dumps(told))
        self.assertEqual(len(window.get_project_plan({'id': plan})['tasks']), 1)
        window.put_project({'id': project, 'name': 'Heron 2'})
        for notices in heard:
            until(lambda notices=notices: any(item['method'] == own.PROJECTS_CHANGED for item in notices), WAIT)
        self.assertEqual([sum(item['method'] == own.PROJECT_PLANS_CHANGED for item in notices) for notices in heard], [1, 0, 0])


EXCLUDED: dict = {}
engine_modes.over_socket(globals(), ProjectCase, EXCLUDED)

if __name__ == '__main__':
    unittest.main()
