"""The projects' store (step 23, WP-432): a database of version 56 upgraded with every session, run, draft and collection in no
project; a project kept, its name no other's with case set aside; the project of each session, run, draft and collection, and
what a deletion of each leaves, seen through the stores; a run's project written once, as its row is made; and a project not
deleted while a run that began in it is unfinished, in each of the four states. No engine and no display."""
import contextlib
import json
import sqlite3
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import ANY
from unittest.mock import patch

from src import database, history
from src.engine import records as rec
from src.knowledge import new_config
from src.project_store import CollectionGone, NameTaken, ProjectArchived, ProjectBusy, ProjectGone
from src.run_store import RunChange

SESSION = {'kind': 'agent', 'title': 'A session'}


def add_collection(db, name):
    """An empty collection of the library, its id its name."""
    config = new_config('embed', 'd' * 64)
    db.knowledge.add_embedding_config(config)
    db.knowledge.create_knowledge_collection({
        'id': name, 'name': name, 'config_id': config['id'], 'host': 'http://127.0.0.1:9', 'model': 'embed',
        'chunk_size': 1600, 'overlap': 200, 'created_at': time.time(), 'updated_at': time.time()})
    return name


class StoreCase(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory(prefix='tureen-projects-')
        self.addCleanup(temp.cleanup)
        self.folder = Path(temp.name)
        self.path = self.folder / 'tureen.db'

    def open(self):
        db = database.DatabaseManager(str(self.path))
        self.addCleanup(db.close)
        return db

    def rows(self, db, sql, *values):
        with db._get_conn() as conn:
            return [tuple(row) for row in conn.execute(sql, values)]


class UpgradeTests(StoreCase):
    def test_a_store_of_version_56_upgrades_with_everything_in_no_project(self):
        with patch.object(database, 'MIGRATIONS', database.MIGRATIONS[:25]):
            db = database.DatabaseManager(str(self.path))
        with db._get_conn() as conn:
            self.assertEqual(conn.execute('PRAGMA user_version').fetchone()[0], 56)
            for session, state in (('done', rec.COMPLETED), ('waiting', rec.INPUT_REQUIRED)):
                conn.execute("INSERT INTO sessions(id,kind,title,created_at,updated_at) VALUES (?,'agent',?,1,2)",
                             (session, session.title()))
                conn.execute('INSERT INTO title_search(session_id,title) VALUES (?,?)', (session, session.title()))
                conn.execute("INSERT INTO runs(id,session_id,ordinal,kind,state,request,created_at,updated_at) "
                             "VALUES (?,?,1,'agent',?,'{}',1,2)", (session + '-run', session, state))
            for draft, session in (('new', None), ('bound', 'done')):
                conn.execute("INSERT INTO drafts VALUES (?,'agent',?,'words','{}','[]',3,4)", (draft, session))
            conn.commit()
        add_collection(db, 'Manuals')
        tables = ('sessions', 'runs', 'drafts', 'knowledge_collections')
        before = {table: self.rows(db, f'SELECT * FROM {table} ORDER BY id') for table in tables}
        db.close()

        db = self.open()
        self.assertEqual(self.rows(db, 'PRAGMA user_version'), [(database.target_version(),)])
        self.assertEqual(db.upgraded_from, 56)
        self.assertEqual([Path(db.backup_path)], list(self.folder.glob(f'tureen.db.pre-v{database.target_version()}-*.bak')))
        for table in tables:
            with self.subTest(table=table):
                # In no project, and a session read as of the upgrade (version 58, `session_states`).
                none = {'knowledge_collections': (), 'sessions': (None, ANY)}.get(table, (None,))
                # What the run that ended cost: it asked nothing (version 61, `run_costs`).
                costs = [(0.0, 0, 0), (None, None, None)] if table == 'runs' else [()] * len(before[table])
                # The plan of its project it works on: none (version 65, `project_plan_store`).
                plan = {'knowledge_collections': (), 'runs': (None,)}.get(table, (None, 'automatic'))
                # What for, and which task of it: the plan, and none (version 67, `plan_work_store`).
                work = {'knowledge_collections': (), 'drafts': ('plan', None, None, None, 0), 'runs': ('plan', None, 0, 'automatic')}.get(table, ('plan', None, 0))
                self.assertEqual(self.rows(db, f'SELECT * FROM {table} ORDER BY id'),
                                 [row + none + cost + plan + work for row, cost in zip(before[table], costs)])
        self.assertEqual((db.projects.projects(), self.rows(db, 'SELECT * FROM project_collections')), ([], []))
        self.assertEqual(db.runs.get_session('waiting')['project_id'], None)
        with contextlib.closing(sqlite3.connect(db.backup_path)) as conn:
            self.assertEqual(conn.execute('PRAGMA user_version').fetchone()[0], 56)


class SessionsOfAProjectTests(StoreCase):
    def test_a_project_s_sessions_are_read_by_their_project_with_statistics_or_without(self):
        db = self.open()
        project = db.projects.put({'name': 'One'})[0]['id']
        with db._get_conn() as conn:
            conn.executemany(
                "INSERT INTO sessions(id,kind,title,created_at,updated_at,is_pinned,project_id) VALUES (?,'chat','A',?,?,?,?)",
                [(f's{n}', n, n, n % 97 == 0, project if n % 50 == 0 else None) for n in range(3000)])
            conn.commit()
        said: list = []

        class Traced:
            @contextlib.contextmanager
            def connection(self):
                with db._get_conn() as conn:
                    conn.set_trace_callback(said.append)
                    try:
                        yield conn
                    finally:
                        conn.set_trace_callback(None)
        for analysed in (False, True):
            if analysed:
                with db._get_conn() as conn:
                    conn.execute('ANALYZE')
                    conn.commit()
            for given in (project, None):
                for after in (None, (0, 1000.0, 's1')):
                    with self.subTest(analysed=analysed, project=given, after=after):
                        self.assertTrue(history.session_page(Traced(), project=given, after=after))
                        page = [each for each in said if 'INDEXED BY sessions_of_project' in each][-1]  # its states are read after
                        plan = [row[3] for row in self.rows(db, 'EXPLAIN QUERY PLAN ' + page)]
                        self.assertEqual(plan[0], 'SEARCH s USING INDEX sessions_of_project (project_id=?)')
                        self.assertFalse([step for step in plan if 'sessions_recent' in step or 'SCAN' in step])


class ProjectTests(StoreCase):
    def setUp(self):
        super().setUp()
        self.db = self.open()
        self.projects = self.db.projects

    def make(self, name, **parts):
        return self.projects.put({'name': name}, **parts)[0]

    def run_in(self, session, run, project=None, kind='agent', origin='window'):
        """A run of `session`, which is made with it, in `project`, when there is none; the run's project as kept."""
        new = {**SESSION, 'kind': kind, 'origin': origin, 'project_id': project}
        self.db.runs.start_run(session, run, kind, {}, {}, session=new if self.db.runs.get_session(session) is None else None)
        return self.project_of(run)

    def project_of(self, run):
        return self.rows(self.db, 'SELECT project_id FROM runs WHERE id=?', run)[0][0]

    def end(self, run, state=rec.CANCELED):
        self.db.runs.record_change(run, RunChange({}, state))

    def test_a_project_is_made_changed_and_found_by_id_and_name(self):
        made, created = self.projects.put({'name': 'Tureen', 'description': 'A', 'folder': '/a', 'folders': ['/b', '/a', '/b']},
                                          at=5)
        self.assertTrue(created)
        self.assertEqual({key: value for key, value in made.items() if key != 'id'}, {
            'name': 'Tureen', 'description': 'A', 'folder': '/a', 'folders': ['/b'], 'defaults': {}, 'created_at': 5,
            'updated_at': 5, 'archived_at': None, 'last_active_at': None, 'collections': [],
            'sessions': 0, 'drafts': 0, 'notes': 0, 'rules': 0, 'plans': 0, 'diagrams': 0, 'waiting': 0, 'working': 0})
        self.assertEqual((self.projects.get(made['id']), self.projects.named('TUREEN')), (made, made))
        self.assertEqual((self.projects.get('gone'), self.projects.named('gone')), (None, None))
        changed, created = self.projects.put({'description': 'B'}, made['id'], archived=True, at=6)
        self.assertFalse(created)
        self.assertEqual(changed, {**made, 'description': 'B', 'updated_at': 6, 'archived_at': 6})
        # Archived again, it keeps when it was; its main folder made a further one is not among those.
        changed = self.projects.put({'folder': '/b'}, made['id'], archived=True, at=7)[0]
        self.assertEqual((changed['archived_at'], changed['folder'], changed['folders']), (6, '/b', []))
        self.assertIsNone(self.projects.put({}, made['id'], archived=False)[0]['archived_at'])
        with self.assertRaises(ProjectGone):
            self.projects.put({'name': 'x'}, 'gone')

    def test_a_name_is_no_other_s_with_case_set_aside(self):
        kept = self.make('Tureen')
        self.make('Straße')
        self.make('İzmir', archived=True)
        # `casefold` makes `ß` `ss`, and `İ` an `i` and a combining dot, which a plain `i` is not.
        for name, held in (('tureen', 'Tureen'), ('STRASSE', 'Straße'), ('i̇zmir', 'İzmir')):
            with self.subTest(name=name), self.assertRaises(NameTaken) as raised:
                self.make(name)
            self.assertEqual(raised.exception.name, held)
        self.make('izmir')
        other = self.make('Other')
        with self.assertRaises(NameTaken):
            self.projects.put({'name': 'TUREEN'}, other['id'])
        self.assertEqual(self.projects.get(other['id']), other)
        self.assertEqual(self.projects.put({'name': 'TUREEN'}, kept['id'])[0]['name'], 'TUREEN')
        with self.assertRaises(sqlite3.IntegrityError), self.db._get_conn() as conn:  # the table's own word on it
            conn.execute("UPDATE projects SET name='other' WHERE id=?", (kept['id'],))

    def test_the_active_come_first_by_name_with_when_a_session_was_last_active(self):
        for name in ('beta', 'Alpha', 'gamma'):
            self.make(name)
        self.make('Aardvark', archived=True)
        self.run_in('s', 'r', self.projects.named('beta')['id'])
        found = self.projects.projects()
        self.assertEqual([row['name'] for row in found], ['Alpha', 'beta', 'gamma', 'Aardvark'])
        self.assertEqual([row['last_active_at'] for row in found],
                         [None, self.db.runs.get_session('s')['updated_at'], None, None])

    def test_the_sessions_of_a_project_are_read_by_the_index(self):
        for sql, index in (('SELECT id FROM sessions WHERE project_id=? ORDER BY updated_at DESC,id', 'sessions_of_project'),
                           ('SELECT id FROM runs WHERE project_id=? ORDER BY created_at DESC', 'runs_of_project')):
            plan = ' '.join(str(row[3]) for row in self.rows(self.db, f'EXPLAIN QUERY PLAN {sql}', 'x'))
            self.assertIn(index, plan)
            self.assertNotIn('TEMP B-TREE', plan)

    def test_a_deleted_project_leaves_its_sessions_runs_drafts_and_collections_in_none(self):
        add_collection(self.db, 'Manuals')
        project = self.make('One', collections=['Manuals', 'Manuals'])
        self.assertEqual(project['collections'], ['Manuals'])
        self.assertEqual(self.run_in('s', 'r', project['id']), project['id'])
        self.end('r')
        self.db.runs.save_named_draft({'id': 'd', 'mode': 'agent', 'text': 'words', 'project_id': project['id']}, [])
        self.assertEqual(self.db.runs.get_draft_row('d')['project_id'], project['id'])
        self.assertTrue(self.projects.delete(project['id']))
        self.assertFalse(self.projects.delete(project['id']))
        self.assertEqual((self.db.runs.get_session('s')['project_id'], self.project_of('r')), (None, None))
        self.assertEqual({key: self.db.runs.get_draft_row('d')[key] for key in ('text', 'project_id')},
                         {'text': 'words', 'project_id': None})
        self.assertEqual(self.rows(self.db, 'SELECT * FROM project_collections'), [])
        self.assertIsNotNone(self.db.knowledge.knowledge_collection('Manuals'))
        # Made anew under its name, it is another, with nothing in it.
        again = self.make('One')
        self.assertNotEqual(again['id'], project['id'])
        self.assertEqual((again['collections'], again['last_active_at']), ([], None))

    def test_a_deleted_collection_leaves_its_project_and_one_there_is_none_of_is_refused(self):
        for name in ('Manuals', 'Atlas'):
            add_collection(self.db, name)
        project = self.make('One', collections=['Manuals', 'Atlas'])
        self.assertEqual(project['collections'], ['Atlas', 'Manuals'])
        with self.assertRaises(CollectionGone) as raised:
            self.projects.put({'name': 'Two'}, project['id'], collections=['Atlas', 'gone'])
        self.assertEqual(raised.exception.id, 'gone')
        self.assertEqual(self.projects.get(project['id']), project)
        self.db.knowledge.delete_knowledge_collection('Manuals')
        self.assertEqual(self.projects.get(project['id'])['collections'], ['Atlas'])
        self.assertEqual(self.projects.put({}, project['id'], collections=[])[0]['collections'], [])

    def test_a_run_has_the_project_its_session_was_in_as_it_began(self):
        one, two = self.make('One')['id'], self.make('Two')['id']
        self.assertEqual(self.run_in('s', 'r1', one), one)
        self.assertTrue(self.projects.move('s', two))
        self.end('r1')
        # Any kind of run, a compact among them, has the project its session is in now.
        self.assertEqual(self.run_in('s', 'r2', kind='compact'), two)
        self.end('r2')
        self.assertTrue(self.projects.move('s', None))
        self.assertIsNone(self.run_in('s', 'r3'))
        self.assertEqual([self.project_of(run) for run in ('r1', 'r2')], [one, two])
        self.projects.put({}, one, archived=True)
        for project, error in ((one, ProjectArchived), ('gone', ProjectGone)):
            with self.subTest(error=error):
                with self.assertRaises(error):
                    self.projects.move('s', project)
                with self.assertRaises(error):
                    self.run_in('new', 'new-run', project)
                self.assertIsNone(self.db.runs.get_session('new'))
        self.assertIsNone(self.db.runs.get_session('s')['project_id'])
        self.assertFalse(self.projects.move('gone', None))

    def test_a_project_is_not_deleted_while_a_run_that_began_in_it_is_unfinished(self):
        project, other = self.make('One')['id'], self.make('Two')['id']
        states = (rec.SUBMITTED, rec.WORKING, rec.INPUT_REQUIRED, rec.AUTH_REQUIRED)
        self.assertEqual(set(states), set(rec.OPEN))
        for state in states:
            self.run_in(state, state + '-run', project, origin='cli')
            if state != rec.SUBMITTED:
                self.end(state + '-run', state)
        self.projects.move(rec.WORKING, other)
        self.projects.move(rec.INPUT_REQUIRED, None)
        left = list(states)
        while left:
            with self.assertRaises(ProjectBusy) as raised:
                self.projects.delete(project)
            self.assertEqual(sorted(raised.exception.runs, key=lambda run: run['id']), sorted(({
                'id': state + '-run', 'session_id': state, 'state': state, 'title': 'A session', 'kind': 'agent',
                'origin': 'cli', 'paused': 0} for state in left), key=lambda run: run['id']))
            self.assertIsNotNone(self.projects.get(project))
            self.end(left.pop() + '-run')
        self.assertTrue(self.projects.delete(project))

    def test_the_table_refuses_a_draft_a_session_and_a_project_at_once(self):
        project = self.make('One')['id']
        self.run_in('s', 'r')
        draft = {'id': 'd', 'mode': 'agent', 'text': '', 'session_id': 's', 'project_id': project}
        with self.assertRaises(sqlite3.IntegrityError):
            self.db.runs.save_named_draft(draft, [])
        self.assertIsNone(self.db.runs.get_draft_row('d'))
        self.db.runs.save_named_draft({**draft, 'session_id': None}, [])
        # Bound to a session, it has no project of its own.
        self.db.runs.save_named_draft({**draft, 'project_id': None, 'revision': 1}, [])
        self.assertIsNone(self.db.runs.get_draft_row('d')['project_id'])
        with self.assertRaises(ProjectGone):
            self.db.runs.save_named_draft({'id': 'e', 'mode': 'agent', 'project_id': 'gone'}, [])

    def test_what_is_kept_is_json_as_the_schema_says(self):
        project = self.projects.put({'name': 'É', 'folders': ['/é']})[0]['id']
        (folders, defaults), = self.rows(self.db, 'SELECT folders,defaults FROM projects WHERE id=?', project)
        self.assertEqual((json.loads(folders), json.loads(defaults)), (['/é'], {}))


if __name__ == '__main__':
    unittest.main()
