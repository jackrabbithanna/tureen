"""Tureen's own calls on projects (step 23, WP-432), in both forms of the engine (`engine_modes`): a project put, listed, read
and deleted, each change told and none that is refused; its folders checked as paths, kept by their real paths and granted to
nobody; a session moved, which leaves its earlier runs, and the one at work, where they were; a message that makes its session
in a project, and a draft in one; and a project not deleted while a run that began in it is unfinished, also where a message is
sent as it is deleted. Over the socket only: the window may do all of it, a command may read projects and start a session in one,
and an outside MCP client is told of none. No host and no display; every wait has a deadline."""
import collections
import json
import os
import shutil
import tempfile
import threading
import unittest
import uuid
from unittest.mock import patch

import engine_modes
import test_engine
from engine_kind import WAIT, Gate, safe_point, until
from src import history
from src.engine import engine as engine_module
from src.engine import events as ev
from src.engine import own
from src.engine import records as rec
from src.engine.errors import (ClientNotPermittedError, FolderRefusedError, InvalidParamsError, KnowledgeNotFoundError,
                               ProjectBusyError, ProjectNotFoundError, ProjectRefusedError)
from src.engine.projects import MOST_DESCRIPTION, MOST_FOLDERS, MOST_NAME
from test_engine import asking, finishing, user
from test_mcp_door import INITIALIZE, DoorCase
from test_project_store import add_collection

AGENT, CHAT = ({'kind': kind, 'target': rec.target('a41d', 'one')} for kind in ('agent', 'chat'))
ROW = {'id', 'name', 'description', 'folder', 'folders', 'archivedAt', 'createdAt', 'updatedAt', 'lastActiveAt'}


def naming(project_id, context_id=None, text='Go'):
    """A starting message that puts the session it makes in a project."""
    return {**user(text, context_id or str(uuid.uuid4())), 'metadata': rec.start_metadata(project_id=project_id)}


class ProjectCase(test_engine.EngineCase):
    mode = 'in-process'

    def call(self, name, params=None):
        method = {value: key for key, value in own.CALLS.items()}[name]
        made = getattr(self.engine, name)(params) if params is not None else getattr(self.engine, name)()
        own.result(method, made)
        return made

    def put(self, **fields):
        return self.call('put_project', fields)['project']

    def begin(self, stretches, project_id=None, record=AGENT, context_id=None, engine=None):
        """A run of the scripted kind in a new session, in the project where one is given; its task."""
        context_id = context_id or str(uuid.uuid4())
        self.kinds[record['kind']].script(context_id, stretches)
        message = user('Go', context_id) if project_id is None else naming(project_id, context_id)
        return (engine or self.engine).send(rec.send_params(message, record))

    def project_of(self, task_id):
        with self.db._get_conn() as conn:
            return conn.execute('SELECT project_id FROM runs WHERE id=?', (task_id,)).fetchone()[0]

    def session(self, context_id):
        return self.call('get_session', {'contextId': context_id})

    def move(self, context_id, project_id):
        return self.call('update_session', {'contextId': context_id, 'projectId': project_id})

    def counts(self):
        with self.db._get_conn() as conn:
            return [conn.execute(f'SELECT count(*) FROM {table}').fetchone()[0] for table in ('sessions', 'runs')]


class ProjectCallTests(ProjectCase):
    def test_a_project_is_put_listed_read_archived_and_deleted_and_each_change_is_told(self):
        notices = engine_modes.heard(self.engine, WAIT)
        add_collection(self.db, 'Manuals')
        self.assertEqual(self.call('list_projects'), {'projects': []})
        put = self.call('put_project', {'name': 'Tureen', 'description': 'The app.', 'collectionIds': ['Manuals']})
        made = put['project']
        self.assertEqual((put['created'], set(made)), (True, ROW | {'defaults', 'collectionIds', 'counts'}))
        self.assertEqual((made['defaults'], made['collectionIds'], made['folder'], made['folders'], made['archivedAt']),
                         ({}, ['Manuals'], None, [], None))
        self.assertEqual(self.call('get_project', {'id': made['id']}), made)
        self.assertEqual(self.call('get_project', {'name': 'TUREEN'}), made)
        self.assertEqual([self.call('get_project', named) for named in ({'id': 'gone'}, {'name': 'gone'})], [None, None])
        listed, = self.call('list_projects')['projects']
        self.assertEqual(listed, {key: made[key] for key in ROW})
        archived = self.call('put_project', {'id': made['id'], 'archived': True})
        self.assertFalse(archived['created'])
        self.assertIsNotNone(archived['project']['archivedAt'])
        self.assertEqual({key: archived['project'][key] for key in ('name', 'description', 'collectionIds')},
                         {key: made[key] for key in ('name', 'description', 'collectionIds')})
        self.put(name='Zebra')
        self.assertEqual([row['name'] for row in self.call('list_projects')['projects']], ['Zebra', 'Tureen'])
        self.assertIsNone(self.put(id=made['id'], archived=False)['archivedAt'])
        self.assertEqual(self.call('delete_project', {'id': made['id']}), {'deleted': True})
        self.assertEqual(self.call('delete_project', {'id': made['id']}), {'deleted': False})
        last = self.put(name='Tureen')
        self.assertNotEqual(last['id'], made['id'])
        self.assertEqual(last['collectionIds'], [])

        def told():
            return [item['params'] for item in notices if item['method'] == own.PROJECTS_CHANGED]
        until(lambda: {'projectIds': [last['id']]} in told(), WAIT)
        zebra = self.call('get_project', {'name': 'zebra'})['id']
        self.assertEqual(told(), [{'projectIds': [each]} for each in (made['id'], made['id'], zebra, made['id'], made['id'],
                                                                      last['id'])])

    def test_a_put_that_is_refused_keeps_nothing_says_why_and_is_not_told(self):
        notices = engine_modes.heard(self.engine, WAIT)
        kept = self.put(name='Tureen')
        for fields, said in (
                ({}, 'name: this field is needed.'),
                ({'name': ' '}, 'name: must not be empty.'),
                ({'name': 'a\nb'}, 'name: must be one line.'),
                ({'name': 'a '}, 'name: must not begin or end with a space.'),
                ({'name': 'x' * (MOST_NAME + 1)}, 'name: must hold at most 100 characters.'),
                ({'name': 'e\u0301'}, 'name: is not in Unicode’s composed form (NFC). Save it again as NFC.'),
                ({'name': 'a', 'description': 'x' * (MOST_DESCRIPTION + 1)},
                 'description: must hold at most 2000 characters.'),
                ({'name': 'tureen'}, 'name: another project is named Tureen.')):
            with self.subTest(said=said):
                with self.assertRaises(ProjectRefusedError) as raised:
                    self.engine.put_project(fields)
                self.assertEqual((raised.exception.message, raised.exception.data['field']), (said, said.partition(':')[0]))
        self.assertEqual(raised.exception.data, {'field': 'name', 'reason': 'taken', 'name': 'Tureen'})  # the last one's
        with self.assertRaises(ProjectNotFoundError):
            self.engine.put_project({'id': 'gone', 'name': 'x'})
        with self.assertRaises(KnowledgeNotFoundError) as raised:
            self.engine.put_project({'name': 'x', 'collectionIds': ['gone']})
        self.assertEqual(raised.exception.data, {'collectionId': 'gone'})
        for fields in ({'name': 'x', 'defaults': {}}, {'name': 3}, {'name': 'x', 'folders': [3]}):
            with self.subTest(fields=fields), self.assertRaises(InvalidParamsError):
                self.engine.put_project(fields)
        self.assertEqual(self.call('list_projects')['projects'], [{key: kept[key] for key in ROW}])
        last = self.put(id=kept['id'], name='TUREEN')
        until(lambda: len([item for item in notices if item['method'] == own.PROJECTS_CHANGED]) >= 2, WAIT)
        self.assertEqual([item['params'] for item in notices if item['method'] == own.PROJECTS_CHANGED],
                         [{'projectIds': [last['id']]}] * 2)

    def test_a_folder_is_kept_by_its_real_path_and_granted_to_nobody(self):
        # A folder of its own: the engine's holds Tureen's own data, which no folder may.
        root = os.path.realpath(tempfile.mkdtemp(prefix='tureen-folders-'))
        self.addCleanup(shutil.rmtree, root, True)
        main, further = (os.path.join(root, name) for name in ('main', 'further'))
        link, file = os.path.join(root, 'link'), os.path.join(root, 'file')
        os.mkdir(main)
        os.mkdir(further)
        os.symlink(main, link)
        with open(file, 'w'):
            pass
        made = self.put(name='One', folder=link, folders=[further, main, link, further])
        self.assertEqual((made['folder'], made['folders']), (main, [further]))
        self.assertEqual(self.call('list_folders')['folders'], [])
        for path, reason in (('here', 'notAbsolute'), ('/', 'root'), (file, 'missing'), (os.path.join(root, 'no'), 'missing'),
                             (self.folder, 'own')):
            for fields in ({'folder': path}, {'folders': [path]}):
                with self.subTest(fields=fields), self.assertRaises(FolderRefusedError) as raised:
                    self.engine.put_project({'id': made['id'], **fields})
                self.assertEqual(raised.exception.data, {'reason': reason, 'path': path})
        home = os.path.join(root, 'home')
        os.mkdir(home)
        with patch.object(self.db.folders, 'environ', {**os.environ, 'HOME': home}):
            with self.assertRaises(FolderRefusedError) as raised:
                self.engine.put_project({'id': made['id'], 'folders': [home]})
            self.assertEqual(raised.exception.data, {'reason': 'home', 'path': home})
            self.assertEqual(self.put(id=made['id'], folders=[home, further], homeConfirmed=True)['folders'], [home, further])
        # One it has already that is gone since is in the way of nothing.
        os.rmdir(further)
        self.assertEqual(self.put(id=made['id'], folder=main, folders=[further], description='B')['folders'], [further])
        with self.assertRaises(FolderRefusedError):
            self.engine.put_project({'name': 'Two', 'folder': further})
        many = [os.path.join(root, f'f{n}') for n in range(MOST_FOLDERS + 1)]
        for path in many:
            os.mkdir(path)
        with self.assertRaises(ProjectRefusedError) as raised:
            self.engine.put_project({'id': made['id'], 'folders': many})
        self.assertEqual(raised.exception.message, 'folders: may hold at most 32 items.')
        self.assertEqual(len(self.put(id=made['id'], folders=[*many[1:], main])['folders']), MOST_FOLDERS)
        self.assertIsNone(self.put(id=made['id'], folder=None)['folder'])

    def test_the_sessions_of_a_project_and_of_none_are_listed_pinned_first_in_pages_and_counted(self):
        add_collection(self.db, 'Manuals')
        project = self.put(name='One', collectionIds=['Manuals'])['id']
        runs = self.db.runs
        ids = [f's{n}' for n in range(7)]
        for number, session_id in enumerate(ids):
            kind = 'image' if number == 3 else 'chat'
            runs.create_session(session_id, kind, session_id, origin='cli' if number == 6 else 'window')
            with self.db._get_conn() as conn:  # made in one order, last active in another
                conn.execute('UPDATE sessions SET created_at=?, updated_at=?, is_pinned=? WHERE id=?',
                             (100 + number, 200 - number, number in (2, 4), session_id))
                conn.commit()
            if number != 5:
                self.move(session_id, project)

        def listed(**params):
            found = self.call('list_sessions', params)
            return [session['contextId'] for session in found['sessions']], found.get('nextCursor')
        self.assertEqual(listed(projectId=project), (['s2', 's4', 's0', 's1', 's3'], None))
        self.assertEqual(listed(projectId=None), (['s5'], None))
        self.assertEqual(listed(projectId=project, kinds=['image'])[0], ['s3'])
        self.assertEqual(listed(projectId=project, origin='cli')[0], ['s6'])  # a command's only where it is asked for
        self.assertEqual(listed()[0], ids[::-1])
        pages, cursor = [], None
        for _page in range(4):
            found, cursor = listed(projectId=project, limit=2, **({'cursor': cursor} if cursor else {}))
            pages.append(found)
            if cursor is None:
                break
        self.assertEqual(pages, [['s2', 's4'], ['s0', 's1'], ['s3']])
        plain = listed(limit=1)[1]
        with self.assertRaises(InvalidParamsError):
            self.engine.list_sessions({'projectId': project, 'cursor': plain})
        self.call('save_draft', {'draft': {'id': 'd1', 'mode': 'chat', 'revision': 1, 'text': 'Later', 'projectId': project}})
        self.assertEqual(self.call('get_project', {'id': project})['counts'], {'sessions': 6, 'drafts': 1, 'collections': 1})

    def test_a_message_makes_its_session_in_the_project_it_names(self):
        project = self.put(name='One')['id']
        for record in (CHAT, AGENT):
            with self.subTest(kind=record['kind']):
                task = self.begin([[finishing]], project, record)
                self.reach(task['id'], rec.COMPLETED)
                context_id = task['contextId']
                self.assertEqual((self.project_of(task['id']), self.session(context_id)['projectId']), (project, project))
                none = self.begin([[finishing]], record=record)
                self.reach(none['id'], rec.COMPLETED)
                self.assertEqual((self.project_of(none['id']), self.session(none['contextId'])['projectId']), (None, None))
                # The message is stored without it: a task says nothing of a project.
                self.assertNotIn(project, json.dumps([self.task(task['id']), self.changes(task['id']), self.stored(task['id'])]))
                before = self.counts()
                with self.assertRaises(InvalidParamsError) as raised:
                    self.engine.send(rec.send_params(naming(project, context_id), record))
                self.assertIn('projectId', raised.exception.message)
                self.assertEqual(self.counts(), before)
                again = self.engine.send(rec.send_params(user('On', context_id), record))
                self.reach(again['id'], rec.COMPLETED)
                self.assertEqual(self.project_of(again['id']), project)
        rows = [row for section in self.call('sessions_overview')['sections'] for row in section['items']]
        self.assertEqual(sorted(str(row['projectId']) for row in rows), sorted([project, project, 'None', 'None']))
        listed = self.call('list_sessions', {})['sessions']
        self.assertEqual({row['contextId']: row['projectId'] for row in listed},
                         {row['contextId']: row['projectId'] for row in rows})
        self.assertIsNotNone(self.call('get_project', {'id': project})['lastActiveAt'])

    def test_a_message_that_names_no_project_there_is_or_an_archived_one_makes_nothing(self):
        archived = self.put(name='Old', archived=True)['id']
        for project_id, error in (('gone', ProjectNotFoundError), (archived, ProjectRefusedError)):
            with self.subTest(error=error), self.assertRaises(error) as raised:
                self.begin([[finishing]], project_id)
            self.assertEqual(raised.exception.data['id'], project_id)
        self.assertEqual(raised.exception.message, 'The project Old is archived. Make it active again first.')
        for metadata in ({'projectId': ''}, {'projectId': 3}):
            with self.assertRaises(InvalidParamsError):
                self.engine.send(rec.send_params({**user(), 'metadata': {rec.EXT: metadata}}, AGENT))
        # A quick ask's session is in none.
        with self.assertRaises(InvalidParamsError) as raised:
            self.engine.send(rec.send_params(naming(archived), {**CHAT, 'quick': True}))
        self.assertIn('quick', raised.exception.message)
        self.assertEqual(self.counts(), [0, 0])

    def test_a_session_moved_while_its_run_works_leaves_its_runs_where_they_were(self):
        one, two = self.put(name='One')['id'], self.put(name='Two')['id']
        gate, context_id = Gate(), str(uuid.uuid4())
        first = self.begin([[gate, finishing]], one, context_id=context_id)['id']
        gate.wait_reached()
        before = self.session(context_id)
        moved = self.move(context_id, two)
        self.assertEqual(moved, {**before, 'projectId': two, 'updatedAt': moved['updatedAt']})
        self.assertEqual(self.project_of(first), one)
        gate.open()
        self.reach(first, rec.COMPLETED)
        projects = [one]
        for project in (two, None):
            self.assertEqual(self.move(context_id, project)['projectId'], project)
            self.kinds['agent'].script(context_id, [[finishing]])
            task = self.engine.send(rec.send_params(user('On', context_id), AGENT))
            self.reach(task['id'], rec.COMPLETED)
            projects.append(project)
        self.put(id=one, archived=True)
        for project_id, error in ((one, ProjectRefusedError), ('gone', ProjectNotFoundError)):
            with self.subTest(error=error), self.assertRaises(error):
                self.engine.update_session({'contextId': context_id, 'title': 'Not kept', 'projectId': project_id})
        found = self.session(context_id)
        self.assertEqual((found['projectId'], found['title']), (None, before['title']))
        with self.db._get_conn() as conn:
            self.assertEqual([row[0] for row in conn.execute('SELECT project_id FROM runs WHERE session_id=? ORDER BY ordinal',
                                                             (context_id,))], projects)

    def test_a_session_of_a_quick_ask_or_of_an_outside_client_is_put_in_no_project(self):
        project = self.put(name='One')['id']
        for origin in (history.QUICK, 'mcp'):
            context_id = str(uuid.uuid4())
            self.db.runs.create_session(context_id, 'chat', 'A chat', origin=origin)
            with self.subTest(origin=origin):
                with self.assertRaises(InvalidParamsError):
                    self.engine.update_session({'contextId': context_id, 'projectId': project})
                self.assertIsNone(self.move(context_id, None)['projectId'])

    def test_a_draft_has_a_project_until_it_becomes_a_session(self):
        project = self.put(name='One')['id']
        draft = {'id': 'd', 'mode': 'agent', 'text': 'Words', 'revision': 1, 'projectId': project}
        self.call('save_draft', {'draft': draft})
        self.assertEqual(self.call('get_draft', {'id': 'd'})['projectId'], project)
        listed, = self.call('list_drafts')['drafts']
        self.assertEqual(listed['projectId'], project)
        self.assertIn(listed, [row for section in self.call('sessions_overview')['sections'] for row in section['items']])
        with self.assertRaises(ProjectNotFoundError):
            self.engine.save_draft({'draft': {**draft, 'id': 'e', 'projectId': 'gone'}})
        context_id = str(uuid.uuid4())
        self.kinds['agent'].script(context_id, [[finishing]])
        message = {**user('Words', context_id), 'metadata': rec.start_metadata(('d', 1), project_id=project)}
        self.reach(self.engine.send(rec.send_params(message, AGENT))['id'], rec.COMPLETED)
        self.assertIsNone(self.call('get_draft', {'id': 'd'}))
        self.assertEqual(self.session(context_id)['projectId'], project)
        with self.assertRaises(InvalidParamsError) as raised:
            self.engine.save_draft({'draft': {**draft, 'contextId': context_id, 'revision': 2}})
        self.assertIn('draft/projectId', raised.exception.message)
        # The session's own draft has none of its own.
        self.call('save_draft', {'draft': {'id': 'd', 'mode': 'agent', 'text': 'More', 'revision': 2, 'contextId': context_id}})
        self.assertIsNone(self.call('get_draft', {'id': 'd'})['projectId'])
        self.assertEqual(self.db.runs.get_draft_row('d')['project_id'], None)
        # Where it is listed, its session having no run yet, it is in that session's project.
        empty = str(uuid.uuid4())
        self.db.runs.create_session(empty, 'agent', 'Not begun')
        self.move(empty, project)
        self.call('save_draft', {'draft': {'id': 'f', 'mode': 'agent', 'text': 'Yet', 'revision': 1, 'contextId': empty}})
        self.assertEqual([(row['id'], row['projectId']) for row in self.call('list_drafts')['drafts']], [('f', project)])


class DeletionTests(ProjectCase):
    def test_a_project_is_not_deleted_while_a_run_that_began_in_it_is_unfinished(self):
        project, other = self.put(name='One')['id'], self.put(name='Two')['id']
        gates = [Gate() for _n in range(engine_module.MAX_RUNNING)]
        waiting = self.begin([[asking((ev.QUESTION, 'Which?'))], [finishing]], project)['id']
        self.reach(waiting, rec.INPUT_REQUIRED)
        paused = self.begin([[gates[0], safe_point, finishing], [finishing]], project)['id']
        gates[0].wait_reached()
        self.engine.pause({'taskId': paused})
        gates[0].open()
        # A paused run is kept in the state of one that waits, told from it by what it asked.
        self.reach(paused, rec.INPUT_REQUIRED)
        self.assertEqual(self.stored(paused)[-1][1]['outcome']['interrupts'][0]['reason'], ev.PAUSED)
        gates[0] = Gate()
        working = [self.begin([[gate, finishing]], project)['id'] for gate in gates]
        for gate in gates:
            gate.wait_reached()
        queued = self.begin([[finishing]], project)['id']
        self.assertEqual(self.state(queued), rec.SUBMITTED)
        contexts = {task_id: self.task(task_id)['contextId'] for task_id in (waiting, paused, *working, queued)}
        with self.db._get_conn() as conn:  # one a command's
            conn.execute("UPDATE sessions SET origin='cli' WHERE id=?", (contexts[queued],))
            conn.commit()
        self.move(contexts[waiting], other)
        self.move(contexts[paused], None)
        with self.assertRaises(ProjectBusyError) as raised:
            self.engine.delete_project({'id': project})
        states = {waiting: rec.INPUT_REQUIRED, paused: rec.INPUT_REQUIRED, queued: rec.SUBMITTED,
                  **{task_id: rec.WORKING for task_id in working}}
        self.assertEqual({run['taskId']: run for run in raised.exception.data['runs']}, {
            task_id: {'taskId': task_id, 'contextId': contexts[task_id], 'title': self.session(contexts[task_id])['title'],
                      'kind': 'agent', 'origin': 'cli' if task_id == queued else 'window', 'state': state}
            for task_id, state in states.items()})
        self.assertIn('You can archive it instead.', raised.exception.message)
        for gate in gates:
            gate.open()
        for task_id in (*working, queued):
            self.reach(task_id, rec.COMPLETED)
        for left in ((waiting, paused), (paused,)):
            with self.assertRaises(ProjectBusyError) as raised:
                self.engine.delete_project({'id': project})
            self.assertEqual({run['taskId'] for run in raised.exception.data['runs']}, set(left))
            self.engine.cancel_task({'id': left[0]})
            self.reach(left[0], rec.CANCELED)
        self.assertEqual(self.call('delete_project', {'id': project}), {'deleted': True})
        self.assertEqual({self.project_of(task_id) for task_id in states}, {None})
        self.assertEqual(self.session(contexts[waiting])['projectId'], other)
        self.assertIsNone(self.session(contexts[queued])['projectId'])

    def test_a_project_deleted_after_a_message_was_checked_and_before_it_is_stored_refuses_it(self):
        project = self.put(name='One')['id']
        looked = self.db.projects.check_open

        def gone_since(project_id):
            looked(project_id)
            self.assertTrue(self.db.projects.delete(project_id))
        with patch.object(self.db.projects, 'check_open', gone_since):
            with self.assertRaises(ProjectNotFoundError):
                self.begin([[finishing]], project)
        self.assertEqual(self.counts(), [0, 0])

    def test_a_message_sent_as_its_project_is_deleted_is_in_it_or_nowhere(self):
        for round_ in range(8):
            project = self.put(name=f'Project {round_}')['id']
            gate, context_id, barrier = Gate(), str(uuid.uuid4()), threading.Barrier(2)
            self.kinds['agent'].script(context_id, [[gate, finishing]])
            found: dict = {}

            def attempt(name, action):
                barrier.wait(WAIT)
                try:
                    found[name] = action()
                except Exception as error:
                    found[name] = error
            threads = [threading.Thread(target=attempt, args=args, daemon=True) for args in (
                ('sent', lambda: self.engine.send(rec.send_params(naming(project, context_id), AGENT))),
                ('deleted', lambda: self.engine.delete_project({'id': project})))]
            for thread in threads:
                thread.start()
            for thread in threads:
                thread.join(WAIT)
                self.assertFalse(thread.is_alive())
            with self.subTest(round=round_):
                if isinstance(found['deleted'], Exception):
                    self.assertIsInstance(found['deleted'], ProjectBusyError)
                    self.assertEqual(self.project_of(found['sent']['id']), project)
                    self.assertIsNotNone(self.call('get_project', {'id': project}))
                    gate.wait_reached()
                    gate.open()
                    self.reach(found['sent']['id'], rec.COMPLETED)
                else:
                    self.assertEqual(found['deleted'], {'deleted': True})
                    self.assertIsInstance(found['sent'], ProjectNotFoundError)
                    self.assertIsNone(self.session(context_id))


EXCLUDED: dict = {}
engine_modes.over_socket(globals(), ProjectCase, EXCLUDED)


class WhoMayTests(DoorCase):
    """Over the socket alone: what each kind of client may do."""

    def setUp(self):
        super().setUp()
        self.window, self.command = self.client('window'), self.client('command')
        self.project = self.window.put_project({'name': 'Heronry', 'description': 'Grey ones'})['project']['id']

    def start_in(self, client, context_id):
        self.kinds['agent'].script(context_id, [[finishing]])
        return self.reach(client.send(rec.send_params(naming(self.project, context_id), AGENT))['id'], rec.COMPLETED)

    def test_the_window_may_do_all_of_it(self):
        self.assertEqual(self.window.get_project({'name': 'heronry'})['id'], self.project)
        context_id = str(uuid.uuid4())
        self.start_in(self.window, context_id)
        self.assertEqual(self.db.runs.get_session(context_id)['project_id'], self.project)
        self.assertIsNone(self.window.update_session({'contextId': context_id, 'projectId': None})['projectId'])
        self.window.save_draft({'draft': {'id': 'd', 'mode': 'agent', 'revision': 1, 'projectId': self.project}})
        self.assertEqual(self.window.delete_project({'id': self.project}), {'deleted': True})

    def test_a_command_reads_projects_and_starts_in_one_and_no_more(self):
        self.assertEqual([row['id'] for row in self.command.list_projects()['projects']], [self.project])
        self.assertEqual(self.command.get_project({'id': self.project})['name'], 'Heronry')
        context_id = str(uuid.uuid4())
        self.start_in(self.command, context_id)
        kept = self.command.get_session({'contextId': context_id})
        self.assertEqual((kept['projectId'], kept['origin']), (self.project, 'cli'))
        self.command.save_draft({'draft': {'id': 'd', 'mode': 'agent', 'revision': 1, 'projectId': self.project}})
        for call, params in (('put_project', {'name': 'Mine'}), ('put_project', {'id': self.project, 'archived': True}),
                             ('delete_project', {'id': self.project}),
                             ('update_session', {'contextId': context_id, 'projectId': None}),
                             ('update_session', {'contextId': context_id, 'title': 'T', 'projectId': self.project})):
            with self.subTest(call=call, params=params), self.assertRaises(ClientNotPermittedError):
                getattr(self.command, call)(params)
        self.assertEqual(self.command.get_session({'contextId': context_id}), kept)
        self.assertEqual(self.command.list_projects(), self.window.list_projects())

    def test_an_agent_s_own_command_changes_nothing(self):
        self.marked = True
        marked = self.client('command')
        self.marked = False
        for call, params in (('put_project', {'name': 'Mine'}), ('delete_project', {'id': self.project}),
                             ('update_session', {'contextId': 'x', 'projectId': None}),
                             ('save_draft', {'draft': {'id': 'd', 'mode': 'agent', 'revision': 1, 'projectId': self.project}})):
            with self.subTest(call=call), self.assertRaises(ClientNotPermittedError):
                getattr(marked, call)(params)
        with self.assertRaises(ClientNotPermittedError):
            marked.send(rec.send_params(naming(self.project), AGENT))

    def test_an_outside_client_is_told_of_no_project(self):
        self.start_in(self.window, str(uuid.uuid4()))
        self.kinds['tool'].scripts = collections.defaultdict(lambda: [[finishing]])
        door, told = self.door(), []

        def ask(method, params=None):
            told.append(door.ask(method, params))
            return told[-1]
        self.assertIn('result', ask('initialize', INITIALIZE))
        for method, params in (('projects/list', {}), ('projects/get', {'id': self.project}),
                               ('projects/put', {'name': 'Mine'}), ('projects/delete', {'id': self.project}),
                               ('sessions/list', {}), ('sessions/overview', {}), ('drafts/list', {}),
                               ('sessions/update', {'contextId': 'x', 'projectId': self.project}),
                               ('SendMessage', rec.send_params(naming(self.project), AGENT)),
                               ('drafts/save', {'draft': {'id': 'd', 'mode': 'agent', 'revision': 1, 'projectId': self.project}})):
            with self.subTest(method=method):
                self.assertEqual(ask(method, params)['error']['code'], -32601)
        for method, params in (('tools/list', {}), ('resources/list', {}), ('resources/templates/list', {}),
                               ('tools/call', {'name': 'list_models', 'arguments': {}}),
                               ('resources/read', {'uri': 'tureen:project/heron'})):
            ask(method, params)
        self.window.put_project({'id': self.project, 'description': 'Greyer'})  # and hears nothing of a change
        ask('tools/list', {})
        ours = json.dumps(told, ensure_ascii=False).lower()
        for word in (self.project, 'heronry', 'grey', 'projectid'):
            self.assertNotIn(word, ours)
        # The session its call was made in is in no project, and none may be named by a caller of its kind.
        with self.db._get_conn() as conn:
            made = conn.execute("SELECT s.project_id,r.project_id FROM sessions s JOIN runs r ON r.session_id=s.id "
                                "WHERE s.origin='mcp'").fetchall()
        self.assertEqual([tuple(row) for row in made], [(None, None)])
        with self.assertRaises(ClientNotPermittedError):
            self.engine.send(rec.send_params(naming(self.project), AGENT), 'mcp')


if __name__ == '__main__':
    unittest.main()
