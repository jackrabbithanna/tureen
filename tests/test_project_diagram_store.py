"""The named diagrams of a project as they are stored (step 25, WP-468, `project_diagram_store`): a database of version 70 upgraded with its plans and their approval as
they were; versions, whose they are and what a deletion leaves of their marks, names and the bounds; one removed and drawn again; which an approval holds, whatever comes
after, and what lets them go; two writers at once; the plans that show one; and a session's diagrams brought by the copy of its plan, all of it or nothing. No engine and no display."""
import threading
import time
import unittest
from unittest.mock import patch

from src import database, diagram_store
from src.engine import records as rec
from src.markdown_syntax import named_anew, named_blocks
from src.project_diagram_store import (DiagramsTaken, NewNameTaken, NoDiagramName, NotInProject, SourceTooLong, TooManyDiagrams)
from src.project_plan_store import PERSON, DiagramsChanged, PlanGone
from src.project_store import ProjectArchived, ProjectGone
from src.run_store import MOST_DOCUMENT_BYTES, DocumentTooLarge
from test_project_plan_store import PlanCase, whole
from test_project_store import StoreCase

FLOW = 'flowchart LR\n  A --> B'


def block(*names):
    return '\n'.join(f'```diagram\n{name}\n```\n' for name in names)


def drawn(source, title='The flow'):
    return lambda _newest: (title, source)


class DiagramCase(PlanCase):
    def setUp(self):
        super().setUp()
        self.drawings, self.own = self.db.project_diagrams, self.db.diagrams
        self.ran('s', 'r')

    def ran(self, session, *runs, project=None):
        """A session of the project with these runs, all ended, whose messages are its current ones."""
        self.session(session, project or self.project)
        for run in runs:
            self.begin(session, run)
            self.set_state(run, rec.COMPLETED)
            with self.db._get_conn() as conn:
                conn.execute("INSERT INTO messages(uid,session_id,run_id,position,is_current,role) VALUES (?,?,?,(SELECT count(*) FROM messages),1,'user')",
                             (f'm-{run}', session, run))
                conn.commit()

    def draw(self, name='flow', source=FLOW, title='The flow', session='s', run='r', project=None, **more):
        return self.drawings.write(project or self.project, name, drawn(source, title), session, run, **more)

    def of(self, name='flow'):
        return {'projectId': self.project, 'name': name}

    def kept(self, name='flow'):
        return [each['version'] for each in self.drawings.get(self.of(name))[1]]

    def approve(self, plan, version=1, **more):
        """The person's approval of a version, each diagram as it is shown now: the newest."""
        names = {each.source for each in named_blocks(self.plans.version(plan, version)['text'])}
        self.plans.approve(plan, version, {each['name']: each['version'] for each in self.drawings.listed(self.project) if each['name'] in names}, **more)

    def approved(self, plan):
        return self.plans.get(plan)['approved']['diagrams']

    def shown(self, name='One', *names):
        """A plan whose document shows these diagrams."""
        plan = self.plans.make(self.project, name)
        self.write(plan, block(*names))
        return plan


class UpgradeTests(StoreCase):
    def test_a_store_of_version_70_keeps_its_plans_and_their_approval_and_has_no_diagram_of_a_project(self):
        with patch.object(database, 'MIGRATIONS', database.MIGRATIONS[:39]):
            db = database.DatabaseManager(str(self.path))
        self.assertEqual(self.rows(db, 'PRAGMA user_version'), [(70,)])
        project = 'p'
        with db._get_conn() as conn:
            conn.execute("INSERT INTO projects(id,name,created_at,updated_at) VALUES ('p','Heron',1,2)")
            conn.commit()
        plan = db.project_plans.make(project, 'One')
        db.project_plans.write(plan, whole(block('flow')), PERSON)
        with db._get_conn() as conn:  # as an approval is, without the tables that come now
            conn.execute("UPDATE project_plans SET approved_version=1, approved_at=5.0")
            conn.commit()
        tables = ('projects', 'project_plans', 'project_plan_versions')
        before = {table: self.rows(db, f'SELECT * FROM {table}') for table in tables}
        db.close()
        db = self.open()
        self.assertEqual((db.upgraded_from, self.rows(db, 'PRAGMA user_version')), (70, [(database.target_version(),)]))
        self.assertEqual({table: self.rows(db, f'SELECT * FROM {table}') for table in tables}, before)
        self.assertEqual((db.project_diagrams.listed(project), db.projects.get(project)['diagrams'], db.project_plans.get(plan)['approved']['diagrams']), ([], 0, {}))
        self.assertEqual(db.project_diagrams.shown_by(project), {'flow': [{'id': plan, 'number': 1, 'name': 'One', 'approved': None}]})


class VersionTests(DiagramCase):
    def test_versions_are_numbered_in_their_diagram_and_say_whose_they_are(self):
        self.assertEqual((self.drawings.listed(self.project), self.drawings.get(self.of()), self.drawings.get({'id': 'gone'})), ([], (None, []), (None, [])))
        row, written = self.draw(source='é', title='Flow', agent_id='c1', agent_name='reader', seen=True, at=5.0)
        first = {'id': row['id'], 'project_id': self.project, 'name': 'flow', 'made_in': 'r', 'version': 1, 'at': 5.0, 'title': 'Flow', 'size': 2, 'author': 'agent',
                 'session_id': 's', 'run_id': 'r', 'agent_id': 'c1', 'agent_name': 'reader', 'seen': True}
        self.assertEqual((row, written), (first, True))
        self.ran('t', 'q')
        given = []
        self.drawings.write(self.project, 'flow', lambda newest: given.append(newest) or (newest['title'], newest['source'] + 'x'), 't', 'q', at=7.0)
        self.assertEqual(given, [{**first, 'source': 'é'}])
        self.draw('parts', 'p', 'Parts', at=6.0)
        self.assertEqual(self.draw(project=self.other)[0]['version'], 1)  # another project's
        self.db.close()
        self.db = self.open()
        self.drawings = self.db.project_diagrams
        second = {**first, 'version': 2, 'at': 7.0, 'size': 3, 'session_id': 't', 'run_id': 'q', 'agent_id': None, 'agent_name': None, 'seen': False}
        flow, parts = self.drawings.listed(self.project)
        self.assertEqual(flow, {**second, 'versions': [second, first]})
        self.assertEqual((parts['name'], parts['version'], self.drawings.names(self.project)), ('parts', 1, ['flow', 'parts']))
        self.assertEqual(self.drawings.get(self.of()), ({**second, 'source': 'éx'}, [second, first]))
        self.assertEqual(self.drawings.get({'id': row['id']}, 1), ({**first, 'source': 'é'}, [second, first]))
        self.assertEqual(self.drawings.get(self.of(), 3), (None, [second, first]))

    def test_the_same_again_makes_no_version_and_neither_does_removing_what_is_not_there(self):
        self.assertEqual(self.draw(source=''), (None, False))  # there never was one
        self.assertEqual(self.rows(self.db, 'SELECT count(*) FROM project_diagrams'), [(0,)])
        self.draw()
        self.ran('t', 'q')
        row, written = self.draw(session='t', run='q')
        self.assertEqual((row['version'], row['run_id'], written, 'source' in row), (1, 'r', False, False))
        self.assertEqual(self.draw(title='Another')[0]['version'], 2)
        self.assertIsNone(self.drawings.remove('gone'))
        gone = self.drawings.remove(row['id'])
        self.assertEqual(self.draw(title='A third', source=''), (gone, False))

    def test_what_does_not_fit_writes_nothing(self):
        for name in ('Flow', '', '1a', 'a b', 'a' * 65, 'é', 'a\n', '<b>'):
            with self.subTest(name=name), self.assertRaises(NoDiagramName):
                self.draw(name)
        for source in ('x' * 50_001, 'é' * 32_769):
            with self.assertRaises(SourceTooLong):
                self.draw(source=source)
        self.draw('a' * 64, 'x' * 50_000)
        with self.assertRaisesRegex(ValueError, 'no'):
            self.drawings.write(self.project, 'flow', lambda _newest: (_ for _ in ()).throw(ValueError('no')), 's', 'r')
        with self.assertRaises(ProjectGone):
            self.draw(project='gone')
        diagram = self.draw('there')[0]['id']
        self.projects.put({}, self.project, True)
        with self.assertRaises(ProjectArchived):
            self.draw()
        self.draw('there', 'changed')  # one that is there, in an archived project too, as a plan
        self.assertEqual((self.drawings.names(self.project), self.kept('there')), (['a' * 64, 'there'], [2, 1]))
        self.assertEqual(self.drawings.remove(diagram)['version'], 3)

    def test_a_fifty_first_is_refused_until_one_is_removed(self):
        self.assertEqual(diagram_store.MOST_DIAGRAMS, 50)
        for number in range(50):
            self.draw(f'd{number}')
        with self.assertRaises(TooManyDiagrams):
            self.draw()
        self.draw('d3', 'changed')
        self.assertIsNotNone(self.drawings.remove(self.drawings.get(self.of('d4'))[0]['id']))
        self.assertEqual(self.projects.get(self.project)['diagrams'], 49)
        self.draw()
        with self.assertRaises(TooManyDiagrams):
            self.draw('d4')  # drawn again it is one more too
        self.assertEqual((len(self.drawings.listed(self.project)), self.projects.get(self.project)['diagrams'], self.projects.get(self.other)['diagrams']), (50, 50, 0))

    def test_one_removed_keeps_its_id_and_its_numbers_and_whoever_draws_it_again_is_told(self):
        diagram = self.draw()[0]['id']
        self.draw(source='two')
        gone = self.drawings.remove(diagram, at=9.0)
        self.assertEqual({key: gone[key] for key in ('id', 'version', 'title', 'size', 'author', 'session_id', 'run_id', 'at')},
                         {'id': diagram, 'version': 3, 'title': 'The flow', 'size': 0, 'author': 'person', 'session_id': None, 'run_id': None, 'at': 9.0})
        self.assertIsNone(self.drawings.remove(diagram))
        newest, versions = self.drawings.get(self.of())
        self.assertEqual((newest, [each['size'] > 0 for each in versions], self.drawings.get(self.of(), 2)[0]['source']), (None, [False, True, True], 'two'))
        self.assertEqual((self.drawings.listed(self.project), self.projects.get(self.project)['diagrams']), ([], 0))
        given = []
        row, _written = self.drawings.write(self.project, 'flow', lambda newest: given.append(newest) or ('Again', 'three'), 's', 'r')
        self.assertEqual((given, row['id'], row['version']), ([{**gone, 'source': ''}], diagram, 4))

    def test_one_removed_between_a_look_and_the_write_can_be_refused_by_the_writer(self):
        diagram = self.draw()[0]['id']
        looked = self.drawings.get(self.of())[0]
        self.drawings.remove(diagram)

        def make(newest):
            if newest['version'] != looked['version']:
                raise ValueError(f'version {newest["version"]}, of {newest["size"]} bytes, by the {newest["author"]}')
            return looked['title'], 'a whole one'
        with self.assertRaisesRegex(ValueError, 'version 2, of 0 bytes, by the person'):
            self.drawings.write(self.project, 'flow', make, 's', 'r')
        self.assertEqual((self.kept(), self.drawings.names(self.project)), ([2, 1], []))

    def made_in(self, name='flow'):
        return self.rows(self.db, 'SELECT made_in FROM project_diagrams WHERE project_id=? AND name=?', self.project, name)[0][0]

    def test_after_the_person_removed_one_no_run_made_it_whoever_draws_it_again(self):
        self.ran('t', 'q')
        for name, session, run in (('flow', 's', 'r'), ('parts', 't', 'q')):
            with self.subTest(run=run):
                diagram = self.draw(name)[0]['id']
                self.assertEqual(self.made_in(name), 'r')
                self.assertIsNone(self.drawings.remove(diagram)['made_in'])
                self.assertIsNone(self.made_in(name))
                self.assertIsNone(self.draw(name, session=session, run=run)[0]['made_in'])
                self.draw(name, 'more', session=session, run=run)
                self.assertIsNone(self.made_in(name))

    def test_after_an_agent_removed_one_the_run_that_draws_it_again_made_it(self):
        self.ran('t', 'q')
        for name, session, run in (('flow', 's', 'r'), ('parts', 't', 'q')):
            with self.subTest(run=run):
                self.draw(name)
                self.draw(name, 'another', session='t', run='q')  # a change leaves who made it
                row, written = self.drawings.write(self.project, name, lambda newest: (newest['title'], ''), 't', 'q')
                self.assertEqual((row['size'], row['author'], row['made_in'], written), (0, 'agent', 'r', True))
                self.assertEqual(self.draw(name, session=session, run=run)[0]['made_in'], run)
                self.assertEqual(self.made_in(name), run)

    def test_the_run_that_made_one_is_known_after_more_versions_than_are_kept(self):
        for number in range(1, 61):
            self.draw(source=f'Text {number}')
        self.assertEqual(self.kept(), list(range(60, 10, -1)))
        self.assertEqual(self.drawings.get(self.of())[0]['made_in'], 'r')

    def test_the_newest_fifty_are_kept_and_those_in_use_which_are_asked_for_only_where_one_would_go(self):
        asked = []

        def in_use(*numbers):
            asked.append(True)
            yield from numbers
        for number in range(1, 51):
            self.draw(source=f'Text {number}', keep=in_use(1))
        self.assertEqual(asked, [])
        self.draw(source='Text 51', keep=in_use(1))
        self.assertEqual((self.kept(), asked), ([*range(51, 0, -1)], [True]))
        self.draw(source='Text 52', keep=in_use(2))
        self.assertEqual(self.kept(), [*range(52, 1, -1)])
        self.draw(source='Text 53')
        self.assertEqual(self.kept(), [*range(53, 3, -1)])

    def test_the_session_or_the_run_deleted_leaves_the_version_with_no_name(self):
        self.ran('t', 'q')
        self.draw(agent_id='c1', agent_name='reader')
        self.draw(source='two', session='t', run='q', agent_id='c2', agent_name='critic')
        with self.db._get_conn() as conn:
            conn.execute("DELETE FROM runs WHERE id='r'")
            conn.commit()
        self.runs.delete_session('t')
        newest, versions = self.drawings.get(self.of())
        marks = ('session_id', 'run_id', 'agent_id', 'agent_name')
        self.assertEqual([[each[key] for key in marks] for each in versions], [[None] * 4, ['s', None, None, None]])
        self.assertEqual((newest['source'], newest['author'], newest['made_in']), ('two', 'agent', None))
        self.assertEqual(self.rows(self.db, 'SELECT session_id, agent_name FROM project_diagram_versions ORDER BY version'), [('s', None), (None, None)])  # and in the file

    def test_the_project_deleted_takes_them(self):
        self.draw()
        self.draw(project=self.other)
        self.assertTrue(self.projects.delete(self.project))
        self.assertEqual([self.rows(self.db, f'SELECT count(*) FROM {table}') for table in ('project_diagrams', 'project_diagram_versions')], [[(1,)], [(1,)]])

    def test_of_two_that_change_one_passage_the_second_sees_what_the_first_wrote(self):
        self.draw(source='one')
        self.ran('t', 'q')
        gate, failed = threading.Barrier(2, timeout=20), []

        def change(word, session, run):
            def make(newest):
                if 'one' not in newest['source']:
                    raise ValueError(newest['source'])
                time.sleep(0.05)
                return newest['title'], newest['source'].replace('one', word)
            gate.wait()
            try:
                self.drawings.write(self.project, 'flow', make, session, run)
            except ValueError as exc:
                failed.append(str(exc))
        self.together((change, 'two', 's', 'r'), (change, 'three', 't', 'q'))
        self.assertEqual((self.kept(), failed), ([2, 1], [self.drawings.get(self.of())[0]['source']]))

    def test_of_two_that_make_one_of_a_name_there_is_one_diagram(self):
        self.ran('t', 'q')
        gate = threading.Barrier(2, timeout=20)

        def make(session, run):
            gate.wait()
            self.drawings.write(self.project, 'flow', lambda newest: ('T', f'{newest and newest["source"]} {run}'), session, run)
        self.together((make, 's', 'r'), (make, 't', 'q'))
        newest, versions = self.drawings.get(self.of())
        self.assertEqual(([each['version'] for each in versions], newest['made_in']), ([2, 1], versions[1]['run_id']))
        self.assertEqual(newest['source'], f'None {versions[1]["run_id"]} {newest["run_id"]}')

    def together(self, *calls):
        threads = [threading.Thread(target=call, args=args, daemon=True) for call, *args in calls]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join(20)
            self.assertFalse(thread.is_alive())


class ApprovalTests(DiagramCase):
    def many(self, count=50, name='flow'):
        for number in range(count):
            self.draw(name, f'{time.time()} {number}')

    def test_an_approved_version_gives_its_diagram_as_it_was_after_fifty_more_and_its_removal(self):
        diagram = self.draw(source='as approved')[0]['id']
        plan = self.shown('One', 'flow')
        self.approve(plan)
        self.many()
        self.assertEqual(self.kept(), [*range(51, 0, -1)])
        self.drawings.remove(diagram)
        self.assertEqual(self.kept(), [*range(52, 2, -1), 1])
        self.assertEqual((self.approved(plan), self.drawings.get(self.of(), 1)[0]['source']), ({'flow': 1}, 'as approved'))
        self.many(60)  # drawn again, it goes on from there, and the one approved is still that one
        self.assertEqual((self.kept(), self.drawings.get(self.of(), 1)[0]['source']), ([*range(112, 62, -1), 1], 'as approved'))

    def refused(self, plan, version, diagrams):
        before = self.rows(self.db, 'SELECT * FROM project_plans')
        with self.assertRaises(DiagramsChanged) as raised:
            self.plans.approve(plan, version, diagrams)
        self.assertEqual(self.rows(self.db, 'SELECT * FROM project_plans'), before)
        return raised.exception.diagrams

    def test_the_approval_names_those_the_text_shows_as_they_were_shown(self):
        for name in ('flow', 'flow', 'parts', 'gone', 'other'):
            self.many(1, name)
        self.drawings.remove(self.drawings.get(self.of('gone'))[0]['id'])
        self.draw('foreign', project=self.other)
        plan = self.plans.make(self.project, 'One')
        self.write(plan, block('parts', 'flow', 'flow', 'gone', 'none', 'foreign') + '\n```mermaid\nother\n```\n\n~~~ diagram\nother\nother\n~~~\n\n`other`\n')
        self.write(plan, 'Nothing.')
        right, now = {'flow': 2, 'parts': 1}, {'flow': 2, 'parts': 1}
        for given in ({}, {'flow': 2}, {**right, 'flow': 1}, {**right, 'flow': 3}, {**right, 'gone': 1}, {**right, 'gone': 2}, {**right, 'none': 1}, {**right, 'foreign': 1}):
            with self.subTest(given=given):
                self.assertEqual(self.refused(plan, 1, given), now)
        self.plans.approve(plan, 1, {**right, 'other': 9, 'nowhere': 1}, at=5.0)  # of names it does not show nothing is looked at, and nothing kept
        self.assertEqual(self.plans.get(plan)['approved'], {'version': 1, 'at': 5.0, 'diagrams': right, 'tasks': {},
                                                            'since': {'added': 0, 'out': 0, 'reworded': 0, 'elsewhere': 0}})
        self.many(1)
        self.assertEqual(self.approved(plan), right)  # as they were
        self.plans.approve(plan, 2)  # a text that shows none
        self.assertEqual(self.approved(plan), {})
        with self.assertRaises(PlanGone):
            self.plans.approve('gone', 1, right)

    def test_one_drawn_again_or_removed_between_the_look_and_the_approval_refuses_it(self):
        diagram = self.draw()[0]['id']
        plan = self.shown('One', 'flow')
        self.draw(source='unseen')
        self.assertEqual(self.refused(plan, 1, {'flow': 1}), {'flow': 2})
        self.drawings.remove(diagram)
        self.assertEqual(self.refused(plan, 1, {'flow': 2}), {})
        self.plans.approve(plan, 1)  # looked at again, it shows none
        self.assertEqual(self.approved(plan), {})
        self.draw()
        self.assertEqual(self.refused(plan, 1, {}), {'flow': 4})  # drawn since, where none was shown

    def test_what_is_shown_as_approved_can_be_approved_again(self):
        diagram = self.draw()[0]['id']
        plan, other = self.shown('One', 'flow'), self.shown('Two', 'flow')
        self.write(plan, block('flow') + 'Another.')
        self.approve(plan)
        self.draw(source='two')
        self.plans.approve(plan, 1, {'flow': 1}, at=6.0)  # after a later drawing
        self.assertEqual((self.approved(plan), self.plans.get(plan)['approved']['at']), ({'flow': 1}, 6.0))
        for of, version in ((other, 1), (plan, 2)):  # another plan, and another version of the document, were shown the newest
            self.assertEqual(self.refused(of, version, {'flow': 1}), {'flow': 2})
        self.drawings.remove(diagram)
        self.assertEqual(self.refused(plan, 1, {}), {})  # it is still shown there, as it was approved
        self.assertEqual(self.refused(plan, 1, {'flow': 2}), {})
        self.plans.approve(plan, 1, {'flow': 1})  # after a removal
        self.assertEqual(self.approved(plan), {'flow': 1})
        self.many()
        self.assertEqual((self.kept()[-1], self.drawings.get(self.of(), 1)[0]['source']), (1, FLOW))
        self.approve(plan)  # the newest, which takes the place of it
        self.assertEqual(self.approved(plan), {'flow': 53})
        self.plans.approve(plan, 2, {'flow': 53})
        self.assertEqual(self.refused(plan, 1, {'flow': 1}), {'flow': 53})

    def test_any_plan_s_approval_holds_one_and_what_ends_it_lets_it_go(self):
        self.draw()
        one, two = self.shown('One', 'flow'), self.shown('Two', 'flow')
        self.approve(one)
        self.draw(source='two')
        self.approve(two)
        self.shown('Three', 'flow')  # shows it, and approves nothing
        self.many(52)
        self.assertEqual(self.kept(), [*range(54, 4, -1), 2, 1])
        self.approve(one)  # at a later version: the earlier is no one's
        self.assertEqual((self.approved(one), self.approved(two)), ({'flow': 54}, {'flow': 2}))
        self.many(1)
        self.assertEqual(self.kept(), [*range(55, 5, -1), 2])
        self.plans.delete(two)
        self.many(50)
        self.assertEqual(self.kept(), [*range(105, 55, -1), 54])
        self.assertTrue(self.plans.take_back(one))
        self.many(1)
        self.assertEqual(self.kept(), [*range(106, 56, -1)])

    def test_another_project_s_approval_holds_nothing_here(self):
        self.draw()
        self.draw(project=self.other)
        plan = self.plans.make(self.other, 'One')
        self.write(plan, block('flow'))
        self.plans.approve(plan, 1, {'flow': 1})
        self.many()
        self.assertEqual(self.kept(), [*range(51, 1, -1)])

    def test_an_approval_beside_writes_is_refused_or_names_a_version_that_stays(self):
        self.draw()
        plan = self.shown('One', 'flow')
        self.many(48)
        stop, failed = threading.Event(), []

        def draws():
            try:
                for number in range(80):
                    self.draw(source=f'beside {number}')
            except Exception as exc:  # noqa: BLE001 - told below
                failed.append(exc)
            finally:
                stop.set()
        thread = threading.Thread(target=draws, daemon=True)
        thread.start()
        named = []
        for _ in range(500):  # as often as the writes let it
            last = stop.is_set()
            looked = self.drawings.get(self.of())[0]['version']
            try:
                self.plans.approve(plan, 1, {'flow': looked})
                named.append(looked)
            except DiagramsChanged:
                pass
            if named:
                self.assertEqual(self.approved(plan), {'flow': named[-1]})
                self.assertIsNotNone(self.drawings.get(self.of(), named[-1])[0])
            if last:
                break
        thread.join(20)
        self.assertEqual((failed, thread.is_alive(), named[-1]), ([], False, 129))
        self.many(51)
        self.assertEqual(self.kept()[-1], 129)

    def test_the_plans_that_show_one_in_their_newest_text_or_the_approved(self):
        self.draw()
        self.draw('parts')
        one, two, three = (self.plans.make(self.project, name) for name in ('One', 'Two <b>', 'Three'))
        self.write(one, block('flow'))
        self.approve(one)
        self.write(one, block('parts') + block('late'))  # the approved text shows flow, the newest parts
        self.write(two, block('flow'))
        self.write(two, 'A diagram of none.')  # an old version alone showed it
        self.write(three, '``` Diagram \n  flow\t\n```')
        self.plans.change(three, finished=True)
        self.draw(source='later')
        found = self.drawings.shown_by(self.project)
        self.assertEqual(found, {'flow': [{'id': one, 'number': 1, 'name': 'One', 'approved': 1}, {'id': three, 'number': 3, 'name': 'Three', 'approved': None}],
                                 'parts': [{'id': one, 'number': 1, 'name': 'One', 'approved': None}], 'late': [{'id': one, 'number': 1, 'name': 'One', 'approved': None}]})
        self.assertEqual(self.drawings.shown_by(self.other), {})


TABLES = ('project_plans', 'project_plan_versions', 'project_tasks', 'project_diagrams', 'project_diagram_versions', 'sessions', 'plan_documents', 'named_diagrams', 'projects')


class CopyTests(DiagramCase):
    def setUp(self):
        super().setUp()
        for name, source in (('flow', 'old'), ('flow', 'session flow'), ('parts', 'session parts'), ('unshown', 'x')):
            self.own.write('s', 'r', name, drawn(source, name.title()))
        self.planned('s', block('flow', 'parts', 'none', 'flow'))

    def planned(self, session, text):
        with self.db._get_conn() as conn:
            run = conn.execute('SELECT id FROM runs WHERE session_id=?', (session,)).fetchone()[0]
        self.runs.write_plan_document(session, run, whole(text))

    def copy(self, session='s', name='The Copy', **choices):
        return self.plans.copy(session, name, lambda: (self.runs.plan_document(session), []), lambda names: self.own.among(session, names), choices, at=5.0)

    def state(self):
        return {table: self.rows(self.db, f'SELECT * FROM {table}') for table in TABLES}

    def refused(self, error, *args, **choices):
        before = self.state()
        with self.assertRaises(error) as raised:
            self.copy(*args, **choices)
        self.assertEqual(self.state(), before)
        return raised.exception

    def sources(self):
        return {name: self.drawings.get(self.of(name))[0]['source'] for name in self.drawings.names(self.project)}

    def test_the_diagrams_the_document_shows_come_with_it_at_their_newest(self):
        before = self.own.listed('s')
        plan, _before, written = self.copy()
        self.assertEqual((written, self.sources()), (['flow', 'parts'], {'flow': 'session flow', 'parts': 'session parts'}))
        row = self.drawings.get(self.of())[0]
        self.assertEqual({key: row[key] for key in ('version', 'title', 'author', 'session_id', 'run_id', 'made_in', 'seen', 'at')},
                         {'version': 1, 'title': 'Flow', 'author': 'copied', 'session_id': 's', 'run_id': 'r', 'made_in': None, 'seen': False, 'at': 5.0})
        self.assertEqual(self.plans.version(plan)['text'], self.runs.plan_document('s')['text'])
        self.draw(source='changed')
        self.assertEqual(self.own.listed('s'), before)

    def test_a_name_taken_gets_another_which_the_text_then_has(self):
        self.draw()
        text = ('# flow\n\n```diagram\nflow\n```\n\n```mermaid\nflow\n```\n\n```\nflow\n```\n\n```diagram\nflow\nflow\n```\n\nThe `flow` and flow.\n'
                '- item\n\n  ~~~ Diagram\r\n\n   flow \r\n  ~~~\r\n\n```diagram\nparts\n```\n\n```diagram\nflow')
        self.planned('s', text)
        plan, _before, written = self.copy(flow='flow-2', parts='flow-3')
        said = ('# flow\n\n```diagram\nflow-2\n```\n\n```mermaid\nflow\n```\n\n```\nflow\n```\n\n```diagram\nflow\nflow\n```\n\nThe `flow` and flow.\n'
                '- item\n\n  ~~~ Diagram\r\n\n   flow-2 \r\n  ~~~\r\n\n```diagram\nflow-3\n```\n\n```diagram\nflow-2')
        self.assertEqual((self.plans.version(plan)['text'], written), (said, ['flow-2', 'flow-3']))
        self.assertEqual(self.sources(), {'flow': FLOW, 'flow-2': 'session flow', 'flow-3': 'session parts'})
        self.assertEqual(self.runs.plan_document('s')['text'], text)
        self.assertEqual(named_anew(text, {'parts': 'x', 'other': 'y'}), text.replace('parts', 'x'))

    def test_a_name_taken_can_be_left_to_the_project_s_own(self):
        self.draw()
        plan, _before, written = self.copy(flow=None, nothing=None, other='1 2')  # what is said of one it does not bring is not looked at
        self.assertEqual((written, self.kept(), self.sources()), (['parts'], [1], {'flow': FLOW, 'parts': 'session parts'}))
        self.assertEqual(self.plans.version(plan)['text'], self.runs.plan_document('s')['text'])
        self.approve(plan)
        self.assertEqual(self.approved(plan), {'flow': 1, 'parts': 1})

    def test_taken_and_nothing_said_names_them_all_and_writes_nothing(self):
        self.draw('parts')
        self.draw()
        self.draw('none')  # the session has none of this name, so it is not taken
        self.assertEqual(self.refused(DiagramsTaken).names, ['flow', 'parts'])
        self.assertEqual(self.refused(DiagramsTaken, flow='flow-2').names, ['parts'])

    def test_a_new_name_that_is_taken_is_no_name_or_is_given_twice_writes_nothing(self):
        for name in ('flow', 'there'):
            self.draw(name)
        for new, error in (('there', NewNameTaken), ('flow', NewNameTaken), ('parts', NewNameTaken), ('none', NewNameTaken), ('Flow 2', NoDiagramName), ('', NoDiagramName),
                           ('a' * 65, NoDiagramName)):
            with self.subTest(new=new):
                self.assertEqual(self.refused(error, flow=new).name, 'flow')  # also where it is the name of one that stays as it is
        exc = self.refused(NewNameTaken, flow='new', parts='new')
        self.assertEqual((exc.name, exc.new), ('parts', 'new'))
        exc = self.refused(NewNameTaken, flow='new', parts='flow')
        self.assertEqual((exc.name, exc.new), ('parts', 'flow'))
        self.refused(NotInProject, parts=None, flow='new')
        self.assertEqual(self.copy(flow='parts', parts='new')[2], ['parts', 'new'])

    def test_the_bound_of_fifty_counts_those_it_brings(self):
        for number in range(49):
            self.draw(f'd{number}')
        self.refused(TooManyDiagrams)
        diagram = self.draw('flow')[0]['id']
        self.assertEqual(self.refused(DiagramsTaken).names, ['flow'])
        self.refused(TooManyDiagrams, flow=None)
        self.drawings.remove(diagram)
        self.drawings.remove(self.drawings.get(self.of('d0'))[0]['id'])
        _plan, _before, written = self.copy()
        self.assertEqual((written, len(self.drawings.listed(self.project)), self.kept()), (['flow', 'parts'], 50, [3, 2, 1]))  # one removed has no name taken, and goes on

    def test_a_later_part_that_cannot_be_done_leaves_none_of_them(self):
        self.planned('s', block('flow') + 'x' * (MOST_DOCUMENT_BYTES - len(block('flow'))))
        self.draw()
        self.refused(DocumentTooLarge, flow='a-longer-name')
        self.plans.make(self.project, 'Taken')
        self.refused(ValueError, 's', 'taken', flow=None)
        self.assertEqual(self.copy(flow='f')[2], ['f'])

    def test_of_two_copies_at_once_the_second_finds_the_name_taken(self):
        self.ran('t', 'q')
        self.own.write('t', 'q', 'flow', drawn('another'))
        self.planned('t', block('flow'))
        gate, answers = threading.Barrier(2, timeout=20), {}

        def copies(session):
            gate.wait()
            try:
                answers[session] = self.copy(session, f'Of {session}')[2]
            except DiagramsTaken as exc:
                answers[session] = exc
        threads = [threading.Thread(target=copies, args=(session,), daemon=True) for session in ('s', 't')]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join(20)
        plan, = self.plans.plans(self.project)
        first, second = ('s', 't') if plan['name'] == 'Of s' else ('t', 's')
        self.assertEqual((answers[first], answers[second].names), ({'s': ['flow', 'parts'], 't': ['flow']}[first], ['flow']))
        self.assertEqual((self.kept(), self.sources()['flow']), ([1], {'s': 'session flow', 't': 'another'}[first]))
        self.assertEqual(self.works_on('sessions', second)[0], None)

    def test_one_a_turn_made_again_superseded_or_the_session_removed_is_not_brought(self):
        self.ran('t', 'q')
        self.own.write('t', 'q', 'flow', drawn('gone'))
        self.planned('t', block('flow', 'parts'))
        self.own.write('t', 'q', 'parts', drawn('x'))
        self.own.write('t', 'q', 'parts', drawn(''))
        self.assertEqual([each['name'] for each in self.own.among('t', {'flow', 'parts'})], ['flow'])
        with self.db._get_conn() as conn:
            conn.execute("UPDATE messages SET is_current=0 WHERE run_id='q'")
            conn.commit()
        self.assertEqual(self.own.among('t', {'flow', 'parts'}), [])
        self.assertEqual([each['name'] for each in self.own.among('s', {'flow', 'nothing'})], ['flow'])


class HostileTests(DiagramCase):
    def test_a_document_full_of_names_is_read_in_a_time_that_grows_with_its_length(self):
        plan = self.plans.make(self.project, 'One')
        self.draw('n1')
        text = ''.join(f'```diagram\nn{number}\n```\n' for number in range(11_000))[:MOST_DOCUMENT_BYTES]
        self.write(plan, text)
        began = time.monotonic()
        self.plans.approve(plan, 1, {'n1': 1})
        self.assertEqual(self.approved(plan), {'n1': 1})
        self.assertGreater(len(self.drawings.shown_by(self.project)), 9_000)
        self.assertLess(time.monotonic() - began, 10)


if __name__ == '__main__':
    unittest.main()
