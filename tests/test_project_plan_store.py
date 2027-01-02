"""The plans of a project as they are stored (step 25, WP-465, `project_plan_store`): a database of version 64 upgraded with everything as
it was; names and numbers; versions, whose they are, which are kept and what a deletion leaves of their marks; the approval of one; the
bound; links; and the plan a session, a draft and a run work on, through a move, a deletion, a first message and a restart. No engine
and no display."""
import sqlite3
import threading
import unittest
from unittest.mock import patch

from src import database, diagram_store, run_store
from src.engine import own
from src.engine import records as rec
from src.plan_sections import Sections
from src.project_plan_store import (AGENT, COPIED, FILE, MOST_PLANS, PERSON, PlanBusy, PlanFinished, TooManyPlans, VersionEmpty,
                                    VersionGone)
from src.project_store import SENT, NameTaken, PlanElsewhere, PlanGone, ProjectArchived, ProjectBusy, ProjectGone
from src.run_store import MOST_DOCUMENT_BYTES, DocumentTooLarge
from test_project_store import StoreCase

AGENTS = {'kind': 'agent', 'title': 'A session'}
TABLES = ('projects', 'sessions', 'runs', 'drafts', 'plan_documents', 'notes', 'approval_rules')


def whole(text):
    return lambda _newest: text


class PlanCase(StoreCase):
    def setUp(self):
        super().setUp()
        self.db = self.open()
        self.plans, self.runs, self.projects = self.db.project_plans, self.db.runs, self.db.projects
        self.project, self.other = (self.projects.put({'name': name})[0]['id'] for name in ('Heron', 'Other'))

    def write(self, plan, text, author=PERSON, **more):
        return self.plans.write(plan, whole(text), author, **more)

    def numbers(self, plan):
        return [each['version'] for each in self.plans.get(plan)['versions']]

    def session(self, session_id, project=None, plan=None, sent=None):
        self.runs.create_session(session_id, 'agent', 'A')
        self.projects.move(session_id, project)
        if plan is not None:
            self.projects.work_on(session_id, plan, sent)

    def works_on(self, table, row_id):
        found, = self.rows(self.db, f'SELECT plan_id{", plan_sent" if table != "runs" else ""} FROM {table} WHERE id=?', row_id)
        return found if table != 'runs' else found[0]

    def begin(self, session_id, run_id, **more):
        return self.runs.start_run(session_id, run_id, 'agent', {}, {}, **more)

    def set_state(self, run_id, state):
        with self.db._get_conn() as conn:
            conn.execute('UPDATE runs SET state=? WHERE id=?', (state, run_id))
            conn.commit()

    def draft(self, draft_id='d', revision=1, **more):
        self.runs.save_named_draft({'id': draft_id, 'mode': 'agent', 'text': 'Go', 'revision': revision, **more}, [])


class UpgradeTests(StoreCase):
    def test_a_store_of_version_64_is_as_it_was_and_works_on_no_plan(self):
        with patch.object(database, 'MIGRATIONS', database.MIGRATIONS[:33]):
            db = database.DatabaseManager(str(self.path))
        with db._get_conn() as conn:
            self.assertEqual(conn.execute('PRAGMA user_version').fetchone()[0], 64)
            conn.execute("INSERT INTO projects(id,name,created_at,updated_at) VALUES ('p','Heron',1,2)")
            conn.execute("INSERT INTO sessions(id,kind,title,created_at,updated_at,project_id) VALUES ('s','agent','A',1,2,'p')")
            conn.execute("INSERT INTO runs(id,session_id,ordinal,kind,state,request,created_at,updated_at,project_id) "
                         "VALUES ('r','s',1,'agent',?,'{}',1,2,'p')", (rec.INPUT_REQUIRED,))
            conn.execute("INSERT INTO drafts(id,mode,session_id,text,settings,targets,revision,updated_at,project_id) "
                         "VALUES ('d','agent',NULL,'words','{}','[]',3,4,'p')")
            conn.commit()
        db.runs.write_plan_document('s', 'r', whole('# The session’s own'))
        before = {table: self.rows(db, f'SELECT * FROM {table}') for table in TABLES}
        db.close()
        db = self.open()
        self.assertEqual((db.upgraded_from, self.rows(db, 'PRAGMA user_version')), (64, [(database.target_version(),)]))
        added = {'projects': (1,), 'sessions': (None, 'automatic', 'plan', None, 0), 'drafts': (None, 'automatic', 'plan', None, None, None, 0), 'runs': (None, 'plan', None, 0, 'automatic')}
        for table in TABLES:
            self.assertEqual(self.rows(db, f'SELECT * FROM {table}'), [row + added.get(table, ()) for row in before[table]], table)
        self.assertEqual((db.project_plans.plans('p'), db.projects.get('p')['plans']), ([], 0))
        db.project_plans.make('p', 'First')
        self.assertEqual(db.project_plans.plans('p')[0]['number'], 1)

    def test_the_words_kept_twice_are_the_same(self):
        self.assertEqual(own.PLAN_SENT['enum'], list(SENT))


class PlanTests(PlanCase):
    def test_a_name_is_no_other_plan_s_and_a_number_is_given_once(self):
        first = self.plans.make(self.project, 'The Store')
        self.plans.change(first, finished=True)
        with self.assertRaises(NameTaken) as raised:
            self.plans.make(self.project, 'the store')
        self.assertEqual((raised.exception.name, raised.exception.id), ('The Store', first))
        self.plans.make(self.other, 'The Store')  # another project's
        second = self.plans.make(self.project, 'Window')
        with self.assertRaises(NameTaken):
            self.plans.change(second, name='THE STORE')
        self.plans.change(first, name='The store')  # its own, in another case
        self.assertTrue(self.plans.delete(first))
        again = self.plans.make(self.project, 'The Store')
        self.assertNotEqual(again, first)
        self.plans.delete(again)
        last = self.plans.make(self.project, 'Last')
        self.assertEqual([(each['number'], each['name']) for each in self.plans.plans(self.project)], [(2, 'Window'), (4, 'Last')])
        self.assertEqual(self.plans.ids(self.project), [second, last])
        name = '<b>A & b</b> \u200bx'
        self.plans.change(last, name=name)
        self.assertEqual(self.plans.get(last)['name'], name)
        self.assertEqual(self.projects.get(self.project)['plans'], 2)

    def test_a_plan_is_made_in_an_active_project_and_changed_in_any(self):
        plan = self.plans.make(self.project, 'One')
        with self.assertRaises(ProjectGone):
            self.plans.make('gone', 'One')
        self.projects.put({}, self.project, True)
        with self.assertRaises(ProjectArchived):
            self.plans.make(self.project, 'Two')
        self.plans.change(plan, name='Two')
        self.write(plan, 'Text')
        for call in (lambda: self.plans.change('gone', name='x'), lambda: self.write('gone', 'x'), lambda: self.plans.approve('gone', 1),
                     lambda: self.plans.take_back('gone'), lambda: self.plans.restore('gone', 1), lambda: self.plans.project_of('gone')):
            with self.assertRaises(PlanGone):
                call()
        self.assertEqual((self.plans.get('gone'), self.plans.version('gone'), self.plans.named('gone'), self.plans.delete('gone')),
                         (None, None, None, False))

    def test_at_most_fifty_that_are_not_finished(self):
        made = [self.plans.make(self.project, f'Plan {number}') for number in range(MOST_PLANS)]
        with self.assertRaises(TooManyPlans):
            self.plans.make(self.project, 'One more')
        self.plans.change(made[0], finished=True)
        self.plans.make(self.project, 'One more')
        with self.assertRaises(TooManyPlans):
            self.plans.change(made[0], finished=False)
        self.plans.change(made[1], finished=False)  # it is open as it is
        self.assertEqual(self.plans.plans(self.project)[-1]['id'], made[0])  # the finished last
        self.assertEqual(len(self.plans.plans(self.project)), MOST_PLANS + 1)

    def test_a_finished_plan_refuses_an_agent_s_version_alone_until_it_is_reopened(self):
        plan = self.plans.make(self.project, 'One')
        self.write(plan, 'One', AGENT)
        self.plans.change(plan, finished=True, at=5.0)
        self.plans.change(plan, finished=True, at=9.0)
        self.assertEqual(self.plans.get(plan)['finished_at'], 5.0)
        with self.assertRaises(PlanFinished):
            self.write(plan, 'Two', AGENT)
        self.write(plan, 'Two')
        self.plans.approve(plan, 2)
        self.plans.change(plan, finished=False)
        self.assertEqual(self.write(plan, 'Three', AGENT)[0]['version'], 3)

    def test_the_sections_for_every_agent_are_kept_as_they_are_given(self):
        plan = self.plans.make(self.project, 'One')
        sections = Sections('# A\n\n## <b>Rules</b> & \u200bmore\n')
        rules, first = (sections.keep(each) for each in (sections.all[1], sections.all[0]))
        self.plans.change(plan, mark=lambda _marks: [rules, first, rules])
        self.assertEqual(self.plans.get(plan)['marked'], [rules, first])
        self.plans.change(plan, unmark=[rules, {'words': 'None', 'above': []}])
        self.assertEqual(self.plans.get(plan)['marked'], [first])

    def test_what_is_marked_is_worked_out_from_the_marks_that_are_left_and_nothing_is_kept_of_one_refused(self):
        plan = self.plans.make(self.project, 'One')
        first, second = ({'words': words, 'above': []} for words in ('A', 'B'))
        given = []

        def mark(marks):
            given.append(marks)
            return [second]
        self.plans.change(plan, mark=lambda _marks: [first, second])
        self.plans.change(plan, unmark=[second], mark=mark)
        self.assertEqual((given, self.plans.get(plan)['marked']), ([[first]], [first, second]))
        with self.assertRaises(ZeroDivisionError):
            self.plans.change(plan, name='Two', unmark=[first], mark=lambda _marks: 1 / 0)
        self.assertEqual([self.plans.get(plan)[key] for key in ('name', 'marked')], ['One', [first, second]])


class VersionTests(PlanCase):
    def setUp(self):
        super().setUp()
        self.plan = self.plans.make(self.project, 'One')

    def test_a_version_says_whose_it_is_and_stays_when_its_session_goes(self):
        self.assertIsNone(self.plans.version(self.plan))
        self.assertEqual(self.write(self.plan, ''), (None, False, []))
        self.session('s', self.project, self.plan)
        self.begin('s', 'r')
        row, written, left = self.write(self.plan, 'By an agent é', AGENT, session_id='s', run_id='r', seen=True, at=5.0)
        self.assertEqual((row, written, left), ({'version': 1, 'at': 5.0, 'size': 14, 'author': AGENT, 'file_name': None, 'session_id': 's',
                                           'run_id': 'r', 'seen': True, 'links': []}, True, []))
        self.assertEqual(self.plans.version(self.plan), {**row, 'text': 'By an agent é'})
        self.assertEqual(self.write(self.plan, 'By an agent é')[1], False)  # the text there is already
        self.write(self.plan, 'From a file', FILE, file_name='<b>plan & more.md')
        self.write(self.plan, 'Copied', COPIED, session_id='s')
        self.set_state('r', rec.COMPLETED)
        self.runs.delete_session('s')
        versions = self.plans.get(self.plan)['versions']
        self.assertEqual([(each['version'], each['author'], each['file_name'], each['session_id'], each['run_id']) for each in versions],
                         [(3, COPIED, None, None, None), (2, FILE, '<b>plan & more.md', None, None), (1, AGENT, None, None, None)])
        self.assertEqual(self.plans.version(self.plan, 1)['text'], 'By an agent é')

    def test_of_two_writers_of_one_passage_the_second_is_given_what_the_first_wrote(self):
        self.write(self.plan, 'one')
        failed, gate = [], threading.Barrier(2, timeout=10)

        def change(word):
            def make(newest):
                if 'one' not in newest['text']:
                    raise ValueError(newest['text'])
                return newest['text'].replace('one', word)
            gate.wait()
            try:
                self.plans.write(self.plan, make, AGENT)
            except ValueError as exc:
                failed.append(str(exc))
        threads = [threading.Thread(target=change, args=(word,), daemon=True) for word in ('two', 'three')]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join(20)
        self.assertEqual(self.numbers(self.plan), [2, 1])
        self.assertEqual(failed, [self.plans.version(self.plan)['text']])

    def test_the_newest_fifty_are_kept_and_besides_them_the_approved_and_those_in_use(self):
        for number in range(1, 4):
            self.write(self.plan, f'Text {number}')
        self.plans.approve(self.plan, 2)
        for number in range(4, 64):
            self.write(self.plan, f'Text {number}', keep={1, 5} if number < 63 else ())
            if number == 62:
                self.assertEqual(self.numbers(self.plan), [*range(62, 12, -1), 5, 2, 1])
        self.assertEqual(self.numbers(self.plan), [*range(63, 13, -1), 2])  # those in use are so no more
        self.assertEqual(self.plans.version(self.plan, 2)['text'], 'Text 2')
        self.assertEqual(self.write(self.plan, 'More', keep=range(1, 65))[0]['version'], 64)
        self.assertEqual(self.numbers(self.plan), [*range(64, 13, -1), 2])  # each of fifty in use, and the one before the newest too
        self.plans.take_back(self.plan)
        self.write(self.plan, 'Most')
        self.assertEqual(self.numbers(self.plan), [*range(65, 15, -1)])

    def test_one_approval_until_it_is_taken_back_or_another_takes_its_place(self):
        for text in ('One', 'Two', ''):
            self.write(self.plan, text)
        for version, error in ((9, VersionGone), (3, VersionEmpty)):
            with self.assertRaises(error):
                self.plans.approve(self.plan, version)
        self.assertIsNone(self.plans.get(self.plan)['approved'])
        none = {'added': 0, 'out': 0, 'reworded': 0, 'elsewhere': 0}
        self.plans.approve(self.plan, 1, at=5.0)  # which diagrams it names: `test_project_diagram_store`
        kept = {'version': 1, 'at': 5.0, 'diagrams': {}, 'tasks': {}, 'since': none}
        self.write(self.plan, 'Four')
        self.assertEqual(self.plans.get(self.plan)['approved'], kept)
        self.plans.approve(self.plan, 4, at=6.0)
        self.assertEqual(self.plans.plans(self.project)[0]['approved'], {'version': 4, 'at': 6.0, 'diagrams': {}, 'tasks': {}, 'since': none})
        self.assertEqual([self.plans.take_back(self.plan) for _ in range(2)], [True, False])
        self.assertIsNone(self.plans.get(self.plan)['approved'])

    def test_a_version_restored_is_the_person_s_newest(self):
        self.write(self.plan, 'One', AGENT)
        self.write(self.plan, '')
        row, written, _left = self.plans.restore(self.plan, 1)
        self.assertEqual((row['version'], row['author'], written, self.plans.version(self.plan)['text']), (3, PERSON, True, 'One'))
        self.assertEqual(self.plans.restore(self.plan, 1)[1], False)
        for version, error in ((9, VersionGone), (2, VersionEmpty)):
            with self.assertRaises(error):
                self.plans.restore(self.plan, version)

    def test_the_bound_is_256_kib_and_a_diagram_s_64(self):
        self.assertEqual((MOST_DOCUMENT_BYTES, run_store.MOST_DOCUMENT_VERSIONS, diagram_store.MOST_BYTES), (262144, 50, 65536))
        self.write(self.plan, 'é' * 131072)
        with self.assertRaises(DocumentTooLarge) as raised:
            self.write(self.plan, 'é' * 131072 + 'x')
        self.assertEqual((raised.exception.size, self.numbers(self.plan)), (262145, [1]))

    def test_links_say_which_plans_lead_where(self):
        others = [self.plans.make(self.project, f'Plan {number}') for number in range(2, 5)]
        self.plans.make(self.other, 'Elsewhere')
        self.write(self.plan, '[a](plan:2), [b](plan:3#the-store), [it](plan:1), [none](plan:99)\n\n`[c](plan:4)`\n')
        self.assertEqual(self.plans.get(self.plan)['versions'][0]['links'], [1, 2, 3, 99])
        for other in others:
            self.write(other, 'See [one](plan:1).')
        self.plans.change(self.plan, name='Renamed')

        def leads(plan):
            found = self.plans.get(plan)
            return [[each['number'] for each in found[key]] for key in ('links_to', 'linked_from')]
        self.assertEqual(leads(self.plan), [[2, 3], [2, 3, 4]])
        self.assertEqual(self.plans.get(others[0])['links_to'], [{'id': self.plan, 'number': 1, 'name': 'Renamed'}])
        self.write(others[2], 'No more.')
        self.plans.delete(others[0])
        self.assertEqual(leads(self.plan), [[3], [3]])
        self.assertIn('plan:2', self.plans.version(self.plan)['text'])


class WorksOnTests(PlanCase):
    def setUp(self):
        super().setUp()
        self.plan, self.second = (self.plans.make(self.project, name) for name in ('One', 'Two'))
        self.foreign = self.plans.make(self.other, 'One')

    def test_a_session_works_on_a_plan_of_its_own_project_until_it_is_moved(self):
        self.session('s', self.project, self.plan, 'whole')
        self.assertEqual(self.works_on('sessions', 's'), (self.plan, 'whole'))
        for plan, error in ((self.foreign, PlanElsewhere), ('gone', PlanGone)):
            with self.assertRaises(error):
                self.projects.work_on('s', plan)
        self.projects.work_on('s', self.plan)
        self.assertEqual(self.works_on('sessions', 's'), (self.plan, 'whole'))
        self.projects.work_on('s', self.second)
        self.assertEqual(self.works_on('sessions', 's'), (self.second, 'automatic'))
        self.projects.move('s', self.project)  # where it is already
        self.assertEqual(self.works_on('sessions', 's')[0], self.second)
        for project in (self.other, None):
            self.projects.move('s', self.project)
            self.projects.work_on('s', self.plan, 'sections')
            self.projects.move('s', project)
            self.assertEqual(self.works_on('sessions', 's'), (None, 'automatic'))
        with self.assertRaises(PlanElsewhere):  # it is in no project
            self.projects.work_on('s', self.plan)
        self.assertFalse(self.projects.work_on('gone', None))
        self.plans.change(self.plan, finished=True)
        self.projects.move('s', self.project)
        self.assertTrue(self.projects.work_on('s', self.plan))

    def test_a_run_keeps_the_plan_it_began_with(self):
        self.session('s', self.project, self.plan)
        self.begin('s', 'r')
        self.projects.move('s', None)
        self.assertEqual((self.works_on('sessions', 's')[0], self.works_on('runs', 'r')), (None, self.plan))
        self.set_state('r', rec.INPUT_REQUIRED)
        self.runs.close_interrupted()
        self.assertEqual(self.works_on('runs', 'r'), self.plan)
        self.set_state('r', rec.WORKING)
        self.runs.close_interrupted()
        self.assertEqual(self.works_on('runs', 'r'), self.plan)
        self.begin('s', 'later')
        self.assertIsNone(self.works_on('runs', 'later'))
        self.db.close()
        self.db = self.open()
        self.assertEqual(self.works_on('runs', 'r'), self.plan)

    def test_a_closed_draft_works_on_a_plan_until_it_leaves_its_project(self):
        kept = {'project_id': self.project, 'plan_id': self.plan, 'plan_sent': 'sections'}
        self.draft(**kept)
        self.assertEqual(self.works_on('drafts', 'd'), (self.plan, 'sections'))
        self.draft(revision=2, project_id=self.project)  # one that says nothing of its plan
        self.assertEqual(self.works_on('drafts', 'd'), (self.plan, 'sections'))
        for plan, error in ((self.foreign, PlanElsewhere), ('gone', PlanGone)):
            with self.assertRaises(error):
                self.draft(revision=3, project_id=self.project, plan_id=plan)
        self.draft(revision=3, project_id=self.project, plan_id=None)
        self.assertEqual(self.works_on('drafts', 'd'), (None, 'automatic'))
        for revision, project in ((4, self.other), (6, None)):
            self.draft(revision=revision, **kept)
            self.draft(revision=revision + 1, project_id=project)
            self.assertEqual(self.works_on('drafts', 'd'), (None, 'automatic'))
        self.draft(revision=8, **kept)
        self.projects.delete(self.project)
        self.assertEqual((self.works_on('drafts', 'd')[0], self.plans.get(self.plan)), (None, None))
        self.session('s')
        with self.assertRaises(sqlite3.IntegrityError), self.db._get_conn() as conn:  # a session's draft names none
            conn.execute("INSERT INTO drafts(id,mode,session_id,text,settings,targets,revision,updated_at,plan_id) "
                         "VALUES ('x','agent','s','','{}','[]',1,1,?)", (self.foreign,))

    def test_a_draft_that_becomes_a_session_hands_its_plan_to_it(self):
        self.draft(project_id=self.project, plan_id=self.plan, plan_sent='whole')
        self.begin('s', 'r', session={**AGENTS, 'project_id': self.project}, draft=('d', 1))
        self.assertEqual((self.works_on('sessions', 's'), self.works_on('runs', 'r')), ((self.plan, 'whole'), self.plan))
        self.assertIsNone(self.runs.get_draft_row('d'))
        self.draft('e', project_id=self.project, plan_id=self.plan)
        self.begin('t', 'q', session=AGENTS, draft=('e', 1))  # a message that is sent in no project
        self.assertEqual((self.works_on('sessions', 't'), self.works_on('runs', 'q')), ((None, 'automatic'), None))
        self.begin('u', 'p', session={**AGENTS, 'project_id': self.project})
        self.assertIsNone(self.works_on('runs', 'p'))

    def test_a_plan_is_not_deleted_while_a_run_that_works_on_it_is_not_finished(self):
        self.session('s', self.project, self.plan)
        self.begin('s', 'r')
        self.projects.work_on('s', None)
        for state in (rec.SUBMITTED, rec.WORKING, rec.INPUT_REQUIRED):
            self.set_state('r', state)
            with self.subTest(state=state), self.assertRaises(PlanBusy) as raised:
                self.plans.delete(self.plan)
            self.assertEqual([(run['id'], run['session_id'], run['state']) for run in raised.exception.runs], [('r', 's', state)])
            with self.assertRaises(ProjectBusy):
                self.projects.delete(self.project)
        self.assertEqual(len(self.plans.unfinished(self.plan)), 1)
        self.set_state('r', rec.COMPLETED)
        self.projects.work_on('s', self.plan)
        self.assertEqual((self.plans.sessions_on(self.plan), self.plans.get(self.plan)['sessions']), (['s'], 1))
        self.assertTrue(self.plans.delete(self.plan))
        self.assertEqual((self.works_on('sessions', 's')[0], self.works_on('runs', 'r')), (None, None))
        self.projects.work_on('s', self.second)
        self.write(self.second, 'Text')
        self.assertTrue(self.projects.delete(self.project))
        self.assertEqual(self.works_on('sessions', 's')[0], None)
        self.assertEqual(self.rows(self.db, 'SELECT count(*) FROM project_plan_versions'), [(0,)])
        self.assertEqual([each['id'] for each in self.plans.plans(self.other)], [self.foreign])


if __name__ == '__main__':
    unittest.main()
