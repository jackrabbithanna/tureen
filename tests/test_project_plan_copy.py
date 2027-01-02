"""A session's own plan made a project's (step 25, WP-465, `projectPlans/copySession`), in both forms of the engine (`engine_modes`): its document and its
steps, one without the other, and the session that works on the copy while its own plan stays; and each part that cannot be done, after which there is no
plan, no version and no task, and the session is as it was. No host and no display; every wait has a deadline."""
import sqlite3
import unittest

import engine_modes
from engine_kind import WAIT, until
from src.agent import plan as steps
from src.engine import events as ev
from src.engine import own
from src.engine import records as rec
from src.engine.errors import ProjectPlanRefusedError, ProjectRefusedError, SessionNotFoundError
from src.project_plan_store import MOST_PLANS
from src.run_store import MOST_DOCUMENT_BYTES
from test_engine import finishing
from test_project_calls import ProjectCase
from test_project_plan_calls import PlanCallCase

TEXT = '# Plan <b>\n\n## Store\n\nTables.\n'
STEPS = [('Tables & rows', steps.COMPLETED), ('<b>Calls</b>', steps.IN_PROGRESS), ('Window', steps.PENDING)]
TABLES = ('project_plans', 'project_plan_versions', 'project_tasks', 'sessions', 'plan_documents', 'projects')


class CopyTests(PlanCallCase):
    def setUp(self):
        super().setUp()
        self.project = self.put(name='Heron')['id']

    def planned(self, text=TEXT, given=STEPS, project=True):
        """A session whose run wrote a plan document, None for none, and steps."""
        def write(context):
            if given:
                context.emit(ev.activity_snapshot('plan', steps.TYPE, {'steps': [{'step': words, 'status': status} for words, status in given]}))
        task = self.begin([[write, finishing]], self.project if project else None)
        self.reach(task['id'], rec.COMPLETED)
        if text is not None:
            self.db.runs.write_plan_document(task['contextId'], task['id'], lambda _newest: text)
        return task['contextId'], task['id']

    def copy(self, context_id, name='The Copy'):
        return self.call('copy_session_plan', {'contextId': context_id, 'name': name})['plan']

    def kept(self):
        with self.db._get_conn() as conn:
            return {table: [tuple(row) for row in conn.execute(f'SELECT * FROM {table}')] for table in TABLES}

    def refused(self, context_id, error=ProjectPlanRefusedError, name='The Copy'):
        before = self.kept()
        exc = self.refusal(error, 'copy_session_plan', {'contextId': context_id, 'name': name})
        self.assertEqual(self.kept(), before)
        return exc

    def test_a_document_and_steps_become_a_plan_the_session_works_on(self):
        context_id, run = self.planned()
        old = self.plan(self.project, 'Old')
        self.update(context_id, planId=old, planSent='whole')
        own_plan = self.call('session_plan', {'contextId': context_id}), self.call('session_plan_document', {'contextId': context_id})
        notices, sessions = engine_modes.heard(self.engine, WAIT), []
        self.engine.listen_sessions(lambda changed: sessions.extend(changed['contextIds']))
        plan = self.copy(context_id)
        self.assertEqual((plan['name'], plan['number'], plan['approved'], plan['sessions'], plan['taskCounts']), ('The Copy', 2, None, 1, {'count': 3, 'done': 1}))
        version, = plan['versions']
        self.assertEqual((version['version'], version['author'], version['contextId'], version['taskId']), (1, 'copied', context_id, run))
        self.assertEqual(self.call('project_plan_version', {'id': plan['id']})['text'], TEXT)
        self.assertEqual([(task['number'], task['text'], task['status'], task['contextId'], task['holder'], task['marked']['by']) for task in plan['tasks']],
                         [(1, 'Tables & rows', 'done', None, None, 'copied'), (2, '<b>Calls</b>', 'in_progress', context_id, None, 'copied'),
                          (3, 'Window', 'pending', None, None, 'copied')])
        self.assertEqual([task['doneBy'] for task in plan['tasks']], [{'version': None, 'had': 'none', 'section': None}, None, None])
        self.assertEqual([self.session(context_id)[key] for key in ('planId', 'planSent')], [plan['id'], 'automatic'])
        self.assertEqual((self.call('session_plan', {'contextId': context_id}), self.call('session_plan_document', {'contextId': context_id})), own_plan)
        until(lambda: self.told(notices) and context_id in sessions, WAIT)
        self.assertEqual(self.told(notices), [{'projectId': self.project, 'planIds': [old, plan['id']]}])
        # A later change of either leaves the other.
        self.write(plan['id'], 'Another text', 1)
        self.call('change_plan_tasks', {'id': plan['id'], 'changes': [{'number': 3, 'revision': 1, 'text': 'Reworded'}]})
        self.assertEqual((self.call('session_plan', {'contextId': context_id}), self.call('session_plan_document', {'contextId': context_id})), own_plan)
        self.db.runs.write_plan_document(context_id, run, lambda _newest: 'The session’s next')
        self.assertEqual(self.call('project_plan_version', {'id': plan['id']})['text'], 'Another text')

    def test_a_document_alone_and_steps_alone(self):
        plan = self.copy(self.planned(given=())[0], 'Document')
        self.assertEqual((plan['newest']['version'], plan['tasks']), (1, []))
        plan = self.copy(self.planned(text=None)[0], 'Steps')
        self.assertEqual((plan['newest'], plan['versions'], len(plan['tasks'])), (None, [], 3))

    def test_where_a_part_cannot_be_done_none_is(self):
        context_id, _run = self.planned()
        self.plan(self.project, 'Taken')
        self.assertEqual(self.refused(context_id, name='taken').data['reason'], 'taken')
        self.assertEqual(self.refused(context_id, name=' ').data['field'], 'name')
        many, _run = self.planned(given=[('Step', steps.PENDING)] * 101)
        self.assertEqual(self.refused(many).data, {'reason': 'manyTasks', 'most': 100})
        long, run = self.planned()
        with self.db._get_conn() as conn:  # longer than one may be written
            conn.execute('UPDATE plan_documents SET text=? WHERE session_id=?', ('x' * (MOST_DOCUMENT_BYTES + 1), long))
            conn.commit()
        self.assertEqual(self.refused(long).data['reason'], 'long')
        exc = self.refused(self.planned(text=None, given=())[0])
        self.assertEqual((exc.message, exc.data), ('This session has no plan.', {'reason': 'noPlan'}))
        exc = self.refused(self.planned(project=False)[0])
        self.assertEqual((exc.message, exc.data), ('This session is in no project, so its plan cannot become a project plan.', {'reason': 'noProject'}))
        self.refused('gone', SessionNotFoundError)
        for number in range(MOST_PLANS - 1):
            self.db.project_plans.make(self.project, f'Plan {number}')
        self.assertEqual(self.refused(context_id).data['reason'], 'many')
        self.call('put_project', {'id': self.project, 'archived': True})
        self.assertEqual(self.refused(context_id, ProjectRefusedError).data['reason'], 'archived')

    def test_a_fault_at_the_last_statement_leaves_nothing(self):
        context_id, _run = self.planned()
        document = self.db.runs.plan_document(context_id)
        with self.db._get_conn() as conn:
            conn.execute("CREATE TRIGGER fault BEFORE UPDATE OF plan_id ON sessions BEGIN SELECT RAISE(ABORT, 'fault'); END")
            conn.commit()
        before = self.kept()
        with self.assertRaisesRegex(sqlite3.IntegrityError, 'fault'):
            self.db.project_plans.copy(context_id, 'The Copy', lambda: (document, [('One', 'done')]), lambda _names: [])
        self.assertEqual(self.kept(), before)
        with self.db._get_conn() as conn:
            conn.execute('DROP TRIGGER fault')
            conn.commit()
        self.assertEqual(self.copy(context_id)['number'], 1)
        self.assertEqual(own.CALLS['projectPlans/copySession'], 'copy_session_plan')


EXCLUDED: dict = {}
engine_modes.over_socket(globals(), ProjectCase, EXCLUDED)

if __name__ == '__main__':
    unittest.main()
