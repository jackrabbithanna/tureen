"""Tureen's own calls on projects (step 23, WP-432), in both forms of the engine (`engine_modes`): a project put, listed, read
and deleted, each change told and none that is refused; its folders checked as paths, kept by their real paths and granted to
nobody; a session moved, which leaves its earlier runs, and the one at work, where they were, and what a move is between; a message that makes its session
in a project, and a draft in one; and a project not deleted while a run that began in it is unfinished, also where a message is
sent as it is deleted. Over the socket only: the window may do all of it, a command may read projects and start a session in one,
and an outside MCP client is told of none. And projects made of the folders used already: the agents' sessions in no project by
their working folder's real path, and those moved, each folder by itself. And the projects' groups of a section's sidebar
(WP-434): which there are, what each has, and that they are one read. No host and no display; every wait has a deadline."""
import collections
import json
import os
import shutil
import tempfile
import threading
import unittest
import uuid
from unittest.mock import patch

from gi.repository import GLib

import engine_modes
import test_engine
from engine_kind import WAIT, Gate, safe_point, until
from src import history
from src.engine import engine as engine_module
from src.engine import events as ev
from src.engine import own
from src.engine import records as rec
from src.engine.errors import (ClientNotPermittedError, FolderRefusedError, InvalidParamsError, KnowledgeNotFoundError,
                               ProjectBusyError, ProjectNotFoundError, ProjectRefusedError, SessionNotFoundError)
from src.engine.projects import MOST_DESCRIPTION, MOST_FOLDERS, MOST_NAME, MOST_USED, name_of
from src.tools.paths import there
from test_engine import asking, finishing, user
from test_mcp_door import INITIALIZE, DoorCase
from test_project_store import add_collection

AGENT, CHAT = ({'kind': kind, 'target': rec.target('a41d', 'one')} for kind in ('agent', 'chat'))
ROW = {'id', 'name', 'description', 'folder', 'folders', 'archivedAt', 'createdAt', 'updatedAt', 'lastActiveAt',
       'collectionIds', 'waiting', 'working'}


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
        self.assertEqual((put['created'], set(made)), (True, ROW | {'defaults', 'counts'}))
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
        for fields in ({'name': 'x', 'defaults': 3}, {'name': 3}, {'name': 'x', 'folders': [3]}):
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

    def test_what_is_added_and_taken_out_is_put_in_a_new_project_too_and_not_beside_the_whole_list(self):
        root = os.path.realpath(tempfile.mkdtemp(prefix='tureen-folders-'))
        self.addCleanup(shutil.rmtree, root, True)
        first, second, link = (os.path.join(root, name) for name in ('first', 'second', 'link'))
        for path in (first, second):
            os.mkdir(path)
        os.symlink(second, link)
        for name in ('Atlas', 'Manuals'):
            add_collection(self.db, name)
        made = self.put(name='One', addFolders=[first, link, first], removeFolders=['/gone'],
                        addCollectionIds=['Atlas', 'Atlas'], removeCollectionIds=['gone'])
        self.assertEqual((made['folders'], made['collectionIds']), ([first, second], ['Atlas']))
        for fields in ({'folders': [], 'addFolders': [first]}, {'folders': [first], 'removeFolders': []},
                       {'collectionIds': [], 'addCollectionIds': ['Manuals']}, {'collectionIds': [], 'removeCollectionIds': ['Atlas']}):
            with self.subTest(fields=fields), self.assertRaises(InvalidParamsError):
                self.engine.put_project({'id': made['id'], **fields})
        with self.assertRaises(FolderRefusedError):
            self.engine.put_project({'id': made['id'], 'addFolders': [os.path.join(root, 'no')], 'addCollectionIds': ['Manuals']})
        self.assertEqual(self.call('get_project', {'id': made['id']}), made)
        # The whole of the one goes beside a part of the other. One there already that is gone since is added again all the same.
        os.rmdir(second)
        changed = self.put(id=made['id'], addFolders=[second], collectionIds=['Manuals'])
        self.assertEqual((changed['folders'], changed['collectionIds']), ([first, second], ['Manuals']))
        # Taken out and added in one put, it is in the project.
        self.assertEqual(self.put(id=made['id'], removeCollectionIds=['Manuals'], addCollectionIds=['Manuals'])['collectionIds'], ['Manuals'])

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
        self.assertEqual(self.call('get_project', {'id': project})['counts'], {'sessions': 6, 'drafts': 1, 'collections': 1, 'notes': 0, 'rules': 0, 'plans': 0, 'diagrams': 0})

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
        overview = self.call('sessions_overview')
        rows = [row for section in overview['sections'] for row in section['items']]
        self.assertEqual({row['projectId'] for row in rows}, {None})
        rows += [row for group in overview['projects'] for row in group['sessions']]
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

    def effects(self, project_id, **named):
        return self.call('move_effects', {**named, 'projectId': project_id})

    def test_what_a_move_is_between_is_read_with_each_project_s_collections_and_whether_a_run_is_unfinished(self):
        for name in ('Manuals', 'Papers'):
            add_collection(self.db, name)
        full = self.put(name='Full', collectionIds=['Manuals', 'Papers'])['id']
        bare = self.put(name='Bare')['id']
        self.db.rules.add('tool', 'deny', tool='kit_network', project_id=full)
        self.db.rules.add('tool', tool='kit_read', project_id=full)  # an allowance and a Never are counted together
        self.db.rules.add('tool', tool='kit_network')  # one for everywhere counts for none
        self.db.project_plans.change(self.db.project_plans.make(full, 'Done'), finished=True)
        self.db.project_plans.make(full, 'Release 1.0')  # the one of the two that a run is told of
        two, none = {'id': full, 'name': 'Full', 'collections': 2, 'notes': 0, 'rules': 2, 'plans': 1}, {'id': bare, 'name': 'Bare', 'collections': 0, 'notes': 0,
                                                                                                          'rules': 0, 'plans': 0}
        gate, agent, chat = Gate(), str(uuid.uuid4()), str(uuid.uuid4())
        task = self.begin([[gate, finishing]], full, context_id=agent)['id']
        gate.wait_reached()
        self.assertEqual(self.effects(bare, contextId=agent), {'kind': 'agent', 'searches': True, 'remembers': True, 'toldOfPlans': True, 'planWasGiven': False, 'from': two, 'to': none, 'unfinished': True})
        gate.open()
        self.reach(task, rec.COMPLETED)
        before = self.session(agent)
        self.assertEqual(self.effects(None, contextId=agent), {'kind': 'agent', 'searches': True, 'remembers': True, 'toldOfPlans': True, 'planWasGiven': False, 'from': two, 'to': None, 'unfinished': False})
        self.assertEqual(self.session(agent), before)  # nothing is moved by asking
        self.move(agent, None)
        self.assertEqual(self.effects(full, contextId=agent), {'kind': 'agent', 'searches': True, 'remembers': True, 'toldOfPlans': True, 'planWasGiven': False, 'from': None, 'to': two, 'unfinished': False})
        self.db.runs.create_session(chat, 'chat', 'A chat')
        self.assertEqual(self.effects(full, contextId=chat), {'kind': 'chat', 'searches': False, 'remembers': False, 'toldOfPlans': False, 'planWasGiven': False, 'from': None, 'to': two, 'unfinished': False})
        # A draft in no session by its own id, and a session's by either.
        self.call('save_draft', {'draft': {'id': 'd', 'mode': 'agent', 'text': 'Words', 'revision': 1, 'projectId': bare}})
        self.assertEqual(self.effects(full, draftId='d'), {'kind': 'agent', 'searches': True, 'remembers': True, 'toldOfPlans': True, 'planWasGiven': False, 'from': none, 'to': two, 'unfinished': False})
        self.move(agent, bare)
        self.call('save_draft', {'draft': {'id': 'e', 'mode': 'agent', 'text': 'More', 'revision': 1, 'contextId': agent}})
        self.assertEqual(self.effects(full, draftId='e'), self.effects(full, contextId=agent))

    def test_a_move_that_would_be_refused_is_refused_as_its_effects_are_asked(self):
        project, chat, outside = self.put(name='One')['id'], str(uuid.uuid4()), str(uuid.uuid4())
        other = self.put(name='Two')['id']
        self.db.runs.create_session(chat, 'chat', 'A chat')
        self.db.runs.create_session(outside, 'chat', 'Another', origin='mcp')
        self.put(id=project, archived=True)
        for params, error in (({'contextId': chat, 'projectId': project}, ProjectRefusedError),
                              ({'contextId': chat, 'projectId': 'gone'}, ProjectNotFoundError),
                              ({'contextId': 'gone', 'projectId': None}, SessionNotFoundError),
                              ({'draftId': 'gone', 'projectId': None}, SessionNotFoundError),
                              ({'contextId': outside, 'projectId': other}, InvalidParamsError),
                              ({'contextId': chat, 'draftId': 'd', 'projectId': None}, InvalidParamsError),
                              ({'projectId': None}, InvalidParamsError)):
            with self.subTest(params=params), self.assertRaises(error):
                self.engine.move_effects(params)
        # Out of none, as `sessions/update` takes it.
        self.assertEqual(self.effects(None, contextId=outside), {'kind': 'chat', 'searches': False, 'remembers': False, 'toldOfPlans': False, 'planWasGiven': False, 'from': None, 'to': None, 'unfinished': False})
        # Deleted between the check and the read: refused too, and not said to be no project.
        with patch.object(self.engine.project_store, 'get', return_value=None), self.assertRaises(ProjectNotFoundError) as raised:
            self.engine.move_effects({'contextId': chat, 'projectId': other})
        self.assertEqual(raised.exception.data, {'id': other})

    def test_a_draft_no_tab_has_open_is_moved_as_it_is_and_one_saved_in_a_project_deleted_since_stays_in_none(self):
        from src.drafts import DraftController, move_draft
        one, two = self.put(name='One')['id'], self.put(name='Two')['id']
        self.call('save_draft', {'draft': {'id': 'd', 'mode': 'agent', 'text': 'Words', 'revision': 3, 'projectId': one,
                                           'settings': {'tools': ['read']}, 'targets': [{'model': 'one'}]}})
        before = self.call('get_draft', {'id': 'd'})
        self.assertTrue(move_draft(self.engine, 'd', two))
        after = self.call('get_draft', {'id': 'd'})
        self.assertEqual(after, {**before, 'projectId': two, 'revision': 4, 'updatedAt': after['updatedAt']})
        self.assertFalse(move_draft(self.engine, 'gone', two))
        tab = DraftController(self.engine, 'chat', lambda: {'text': 'Mine'}, id='t')
        tab.project_id = two
        tab._store(tab.snapshot())
        self.assertEqual(self.call('get_draft', {'id': 't'})['projectId'], two)
        self.call('delete_project', {'id': two})
        tab.revision = 1
        tab._store(tab.snapshot())
        self.assertEqual(self.call('get_draft', {'id': 't'})['revision'], 1)
        until(lambda: GLib.MainContext.default().iteration(False) and False or tab.project_id is None, WAIT)  # told on the main loop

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
                      'kind': 'agent', 'origin': 'cli' if task_id == queued else 'window', 'state': state,
                      'paused': task_id == paused}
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


class FoldersUsedTests(ProjectCase):
    """Projects made of the folders used already (WP-433): `projects/usedFolders` and `projects/fromFolders`."""

    def setUp(self):
        super().setUp()
        self.root = os.path.realpath(tempfile.mkdtemp(prefix='tureen-folders-'))  # the engine's holds Tureen's own data
        self.addCleanup(shutil.rmtree, self.root, True)
        self.at = 100.0

    def place(self, *parts):
        path = os.path.join(self.root, *parts)
        os.makedirs(path, exist_ok=True)
        return path

    def worked(self, name, folder, kind='agent', origin='window'):
        """A session as a tab leaves it, each last active after the one before."""
        self.at += 1
        settings = {'request': {'kind': 'agent', **({'folder': folder} if folder is not None else {})}}
        self.db.runs.create_session(name, kind, name, origin=origin, settings=settings, at=self.at)

    def used(self):
        """(folder, sessions, name) of each line, and whether there are more."""
        found = self.call('used_folders')
        return [(line['folder'], line['sessions'], line['name']) for line in found['folders']], found['more']

    def make(self, *lines, **more):
        return self.call('projects_from_folders', {'folders': [{'folder': folder, 'name': name, **more}
                                                               for folder, name in lines]})['folders']

    def in_projects(self, *names):
        return [self.db.runs.get_session(name)['project_id'] for name in names]

    def test_each_folder_is_a_line_with_its_sessions_and_only_an_agent_s_in_no_project_count(self):
        notes = self.place('notes')
        inner = self.place('notes', 'inner')
        link = os.path.join(self.root, 'link')
        os.symlink(notes, link)
        project = self.put(name='Other')['id']
        self.worked('one', notes)
        self.worked('inside', inner)
        self.worked('two', link)  # the same folder, written another way
        self.worked('taken', notes)
        self.move('taken', project)
        self.assertEqual(self.used(), ([(notes, 2, 'notes'), (inner, 1, 'inner')], False))
        # None of these is counted: no folder, no full path, no agent's, and two no project takes.
        self.worked('none', None)
        self.worked('relative', 'notes')
        self.worked('recipe', notes, kind='recipe')
        self.worked('chat', notes, kind='chat')
        self.worked('image', notes, kind='image')
        self.worked('outside', notes, origin='mcp')
        self.worked('quick', notes, origin='quick')
        self.assertEqual(self.used()[0], [(notes, 2, 'notes'), (inner, 1, 'inner')])
        self.worked('command', inner, origin='cli')  # a command's may be in a project
        self.assertEqual(self.used()[0], [(inner, 2, 'inner'), (notes, 2, 'notes')])  # the one used last first

    def test_the_folder_is_the_one_the_session_s_agent_works_in_next_and_not_an_earlier_run_s(self):
        before, now = self.place('before'), self.place('now')
        task = self.begin([[finishing]], record={**AGENT, 'folder': before})
        self.reach(task['id'], rec.COMPLETED)
        self.assertEqual(self.used()[0], [])
        self.call('update_session', {'contextId': task['contextId'],
                                     'settingsChange': {'request': {'kind': 'agent', 'folder': now}}})
        self.assertEqual(self.used()[0], [(now, 1, 'now')])

    def test_the_name_proposed_is_no_project_s_and_no_other_line_s(self):
        self.put(name='NOTES')
        self.put(id=self.put(name='notes 3')['id'], archived=True)
        folders = [self.place(parent, 'notes') for parent in 'abc']
        for number, folder in enumerate(folders):
            self.worked(str(number), folder)
        self.assertEqual([name for _folder, _count, name in self.used()[0]], ['notes 2', 'notes 4', 'notes 5'])
        taken = set()
        self.assertEqual([name_of('/a/' + 'x' * 150, taken) for _ in range(2)], ['x' * 100, 'x' * 98 + ' 2'])
        self.assertEqual([name_of(path, taken) for path in ('/a/ two\nlines ', '/', '/a/e\u0301')], ['two lines', '/', '\xe9'])

    def test_the_folders_are_made_projects_and_their_sessions_moved_but_those_that_have_one(self):
        notes, inner = self.place('notes'), self.place('notes', 'inner')
        for name, folder in (('one', notes), ('two', notes), ('inside', inner), ('late', notes)):
            self.worked(name, folder)
        gate = Gate()
        self.addCleanup(gate.open)
        self.kinds['agent'].script('two', [[gate]])  # it works as it is moved
        task = self.engine.send(rec.send_params(user('Go', 'two'), AGENT))
        gate.wait_reached()
        link = os.path.join(self.root, 'link')
        os.symlink(notes, link)
        self.worked('linked', link)
        self.worked('beside', self.place('notesbeside'))  # its path begins as the other's does
        for name, more in (('chat', {'kind': 'chat'}), ('image', {'kind': 'image'}), ('quick', {'origin': 'quick'}),
                           ('outside', {'origin': 'mcp'})):
            self.worked(name, notes, **more)
        self.assertEqual({(line[0], line[1]) for line in self.used()[0]}, {(notes, 4), (inner, 1), (notes + 'beside', 1)})
        other = self.put(name='Other')['id']
        self.move('late', other)  # since the list was read
        changes: list = []
        sessions: list = []
        self.engine.listen_changes(changes.append)
        self.engine.listen_sessions(sessions.append)
        first, = self.make((notes, 'Notes'))
        self.assertEqual((first['folder'], first['sessions'], first['project']['name'], first['project']['folder'],
                          first['project']['folders'], first['project']['counts']['sessions']), (notes, 3, 'Notes', notes, [], 3))
        made = first['project']['id']
        self.assertEqual(self.in_projects('one', 'two', 'linked', 'inside', 'late', 'beside'), [made, made, made, None, other, None])
        self.assertEqual(self.in_projects('chat', 'image', 'quick', 'outside'), [None] * 4)
        until(lambda: any(item.get('method') == own.PROJECTS_CHANGED and item['params'] == {'projectIds': [made]}
                          for item in changes) and any({'one', 'two', 'linked'} == set(item.get('contextIds', ())) for item in sessions), WAIT)
        self.assertIsNone(self.project_of(task['id']))  # the run keeps what it began in
        gate.open()
        self.reach(task['id'], rec.COMPLETED)
        self.assertEqual({line[0] for line in self.used()[0]}, {inner, notes + 'beside'})
        self.assertEqual(self.call('list_folders')['folders'], [])

    def test_a_project_deleted_tells_the_sessions_that_were_in_it_as_changed(self):
        self.worked('one', self.place('notes'))
        self.worked('two', self.place('notes'))
        self.worked('apart', self.place('notes'))
        full, empty = self.put(name='Full')['id'], self.put(name='Empty')['id']
        for session in ('one', 'two'):
            self.move(session, full)
        sessions: list = []
        self.engine.listen_sessions(sessions.append)
        self.engine._sessions_changed(['before'])
        for project in (empty, full):
            self.assertEqual(self.call('delete_project', {'id': project}), {'deleted': True})
        self.engine._sessions_changed(['after'])
        until(lambda: {'contextIds': ['after']} in sessions, WAIT)
        told = [item['contextIds'] for item in sessions]
        self.assertEqual([sorted(each) for each in told[told.index(['before']) + 1:told.index(['after'])]], [['one', 'two']])
        self.assertEqual(self.in_projects('one', 'two'), [None, None])

    def test_a_session_put_in_a_project_as_the_others_are_moved_stays_where_it_is(self):
        notes, store = self.place('notes'), self.db.projects
        self.worked('one', notes)
        self.worked('late', notes)
        other = self.put(name='Other')['id']
        look = store.folders_used

        def looked():
            found = look()
            store.move('late', other)  # after the call's own look, before its transaction
            return found
        with patch.object(store, 'folders_used', looked):
            line, = self.make((notes, 'Notes'))
        self.assertEqual(line['sessions'], 1)
        self.assertEqual(self.in_projects('one', 'late'), [line['project']['id'], other])

    def test_a_folder_that_leads_elsewhere_since_it_was_shown_is_refused(self):
        shown, elsewhere, third = (self.place(name) for name in 'abc')
        for folder in (shown, elsewhere, third):
            self.worked(os.path.basename(folder), folder)
        self.assertEqual(len(self.used()[0]), 3)
        os.rmdir(shown)
        os.symlink(elsewhere, shown)
        refused, made = self.make((shown, 'A'), (third, 'C'))
        self.assertEqual(refused['refused']['data'], {'reason': 'moved', 'path': shown})
        self.assertEqual([row['name'] for row in self.call('list_projects')['projects']], ['C'])
        self.assertEqual(self.in_projects('a', 'b', 'c'), [None, None, made['project']['id']])

    def test_a_line_that_is_refused_leaves_the_others_made(self):
        folders = [self.place(name) for name in ('a', 'b', 'c')]
        for folder in folders:
            self.worked(os.path.basename(folder), folder)
        self.put(name='Heron')
        found = self.make((folders[0], 'heron'), (folders[1], 'Auk'), (folders[2], 'AUK'), (folders[2], ' x'), ('/', 'Root'),
                          (self.folder, 'Own'))
        self.assertEqual(['project' in line for line in found], [False, True, False, False, False, False])
        self.assertEqual([line['refused']['data'] for line in found if 'refused' in line], [
            {'field': 'name', 'reason': 'taken', 'name': 'Heron'}, {'field': 'name', 'reason': 'taken', 'name': 'Auk'},
            {'field': 'name'}, {'reason': 'root', 'path': '/'}, {'reason': 'own', 'path': self.folder}])
        self.assertEqual(self.in_projects('a', 'b', 'c'), [None, found[1]['project']['id'], None])
        self.assertEqual({row['name'] for row in self.call('list_projects')['projects']}, {'Auk', 'Heron'})
        for params in ({}, {'folders': []}, {'folders': [{'folder': folders[0]}]},
                       {'folders': [{'folder': folders[0], 'name': 'x'}] * (MOST_USED + 1)}):
            with self.assertRaises(InvalidParamsError):
                self.engine.projects_from_folders(params)

    def test_a_folder_that_is_gone_is_said_to_be_and_made_and_the_home_folder_is_confirmed(self):
        gone, home = self.place('gone'), self.place('home')
        self.worked('one', gone)
        self.worked('two', home)
        os.rmdir(gone)
        self.assertEqual([(line['folder'], line['gone']) for line in self.call('used_folders')['folders']],
                         [(home, False), (gone, True)])
        with patch.object(self.db.folders, 'environ', {**os.environ, 'HOME': home}):
            made, refused = self.make((gone, 'Gone'), (home, 'Home'))
            self.assertEqual((made['project']['folder'], made['sessions']), (gone, 1))
            self.assertEqual(refused['refused']['data'], {'reason': 'home', 'path': home})
            self.assertEqual(self.in_projects('two'), [None])
            confirmed, = self.make((home, 'Home'), homeConfirmed=True)
        self.assertEqual((confirmed['project']['folder'], confirmed['sessions']), (home, 1))

    def test_a_folder_that_may_not_be_looked_at_is_not_said_to_be_gone(self):
        self.worked('one', self.place('closed', 'in'))
        with patch('src.tools.paths.os.stat', side_effect=PermissionError):
            self.assertTrue(there('/closed/in'))
        self.assertFalse(there(os.path.join(self.root, 'no')))
        with patch('src.engine.projects.there', return_value=True) as asked:
            self.assertFalse(self.call('used_folders')['folders'][0]['gone'])
        asked.assert_called_once_with(os.path.join(self.root, 'closed', 'in'))

    def test_the_folders_used_last_are_listed_and_that_there_are_more(self):
        with patch('src.engine.projects.MOST_USED', 2):
            for name in 'ab':
                self.worked(name, self.place(name))
            self.assertEqual([[line[2] for line in self.used()[0]], self.used()[1]], [['b', 'a'], False])
            link = os.path.join(self.root, 'link')
            os.symlink(self.place('a'), link)
            self.worked('linked', link)  # the oldest folder written another way is no folder more
            self.assertEqual(self.used(), ([(self.place('a'), 2, 'a'), (self.place('b'), 1, 'b')], False))
            self.worked('b again', self.place('b'))
            self.worked('c', self.place('c'))
            self.assertEqual([[line[2] for line in self.used()[0]], self.used()[1]], [['c', 'b'], True])


class SidebarGroupTests(ProjectCase):
    """`sessions/overview`'s groups of projects, over sessions written as they stand."""
    CHATS = ('chat', 'comparison', 'conversation')

    def setUp(self):
        super().setUp()
        self.addCleanup(self.forget)

    def forget(self):
        """No run written here is left for the engine to end."""
        with self.db._get_conn() as conn:
            conn.execute("DELETE FROM runs WHERE request='{}'")
            conn.commit()

    def add(self, session_id, kind, project=None, updated=1.0, waits=False, pinned=False):
        with self.db._get_conn() as conn:
            conn.execute('INSERT INTO sessions(id,kind,title,created_at,updated_at,is_pinned,project_id) VALUES (?,?,?,1,?,?,?)',
                         (session_id, kind, f'Lantern {session_id}', updated, pinned, project))
            conn.execute('INSERT INTO title_search(session_id,title) VALUES (?,?)', (session_id, f'Lantern {session_id}'))
            if waits:
                conn.execute("INSERT INTO runs(id,session_id,ordinal,kind,state,request,created_at,updated_at,last_sequence) "
                             "VALUES (?,?,1,?,?,'{}',1,1,1)", (f'run-{session_id}', session_id, kind, rec.INPUT_REQUIRED))
            conn.commit()

    def overview(self, kinds, **params):
        return self.call('sessions_overview', {'kinds': list(kinds), 'modes': [], **params})

    def groups(self, kinds):
        return [(group['projectId'], [row['contextId'] for row in group['sessions']], group['more'], group['waiting'])
                for group in self.overview(kinds)['projects']]

    def sections(self, kinds, **params):
        return {section['name']: [row['contextId'] for row in section['items']]
                for section in self.overview(kinds, **params)['sections'] if section['items']}

    def test_a_section_has_the_groups_of_its_own_kinds_the_project_used_last_there_first(self):
        one, two = (self.put(name=name)['id'] for name in ('One', 'Two'))
        for at, (session_id, kind, project) in enumerate((
                ('chat', 'chat', one), ('comparison', 'comparison', one), ('conversation', 'conversation', two), ('decision', 'decision', one),
                ('image', 'image', two), ('agent', 'agent', one), ('loose', 'chat', None), ('late', 'agent', None))):
            self.add(session_id, kind, project, updated=10.0 + at)
        self.assertEqual(self.groups(self.CHATS), [(two, ['conversation'], False, 0), (one, ['comparison', 'chat'], False, 0)])
        self.assertEqual(self.sections(self.CHATS), {'chat': ['loose']})
        self.assertEqual(self.groups(('decision',)), [(one, ['decision'], False, 0)])
        self.assertEqual(self.groups(('image',)), [(two, ['image'], False, 0)])
        self.assertEqual(self.groups(('agent',)), [(one, ['agent'], False, 0)])
        self.assertEqual(self.sections(('agent',)), {'agent': ['late']})

    def test_a_recipe_s_session_is_an_agent_s_and_a_command_s_is_in_no_group(self):
        one = self.put(name='One')['id']
        self.add('recipe', 'agent', one)
        self.add('command', 'agent', one, updated=2.0)
        with self.db._get_conn() as conn:
            conn.execute("UPDATE sessions SET settings='{\"request\":{\"kind\":\"recipe\"}}' WHERE id='recipe'")
            conn.execute("UPDATE sessions SET origin='cli' WHERE id='command'")
            conn.commit()
        self.assertEqual(self.groups(('agent',)), [(one, ['recipe'], False, 0)])

    def test_five_projects_have_a_group_and_every_other_one_that_waits_there(self):
        projects = [self.put(name=f'P{number}')['id'] for number in range(7)]
        for at, project in enumerate(projects):
            self.add(f'c{at}', 'chat', project, updated=10.0 + at)
            self.add(f'a{at}', 'agent', project, updated=30.0 - at)
        newest = list(reversed(projects))
        self.assertEqual([group[0] for group in self.groups(self.CHATS)], newest[:5])
        self.assertEqual([group[0] for group in self.groups(('agent',))], projects[:5])
        self.add('waits', 'chat', projects[0], updated=2.0, waits=True)
        self.assertEqual([group[0] for group in self.groups(self.CHATS)], [*newest[:5], projects[0]])
        self.assertEqual(self.groups(self.CHATS)[-1], (projects[0], ['c0', 'waits'], False, 1))
        self.assertEqual([group[0] for group in self.groups(('agent',))], projects[:5])
        self.assertEqual({group[3] for group in self.groups(('agent',))}, {0})  # it waits in Chats, not here

    def test_a_group_has_five_rows_and_says_whether_there_are_more_and_how_many_wait_beyond_them_too(self):
        one, two = (self.put(name=name)['id'] for name in ('One', 'Two'))
        for at in range(7):
            self.add(f's{at}', 'chat', one, updated=10.0 + at, waits=at < 2)
        for at in range(5):
            self.add(f't{at}', 'chat', two, updated=1.0 + at)
        self.add('pinned', 'chat', two, updated=5.5, pinned=True, waits=True)
        self.assertEqual(self.groups(self.CHATS), [(one, ['s6', 's5', 's4', 's3', 's2'], True, 2),
                                                   (two, ['t4', 't3', 't2', 't1', 't0'], False, 1)])
        overview = self.overview(self.CHATS)
        pinned, = next(section['items'] for section in overview['sections'] if section['name'] == 'pinned')
        self.assertEqual((pinned['contextId'], pinned['projectId'], pinned['state']), ('pinned', two, 'waiting'))
        self.assertEqual({row['projectId'] for row in overview['projects'][0]['sessions']}, {one})
        listed = self.call('list_sessions', {'projectId': one, 'kinds': list(self.CHATS), 'pinned': False, 'limit': 6})
        self.assertEqual([row['contextId'] for row in listed['sessions']], ['s6', 's5', 's4', 's3', 's2', 's1'])

    def test_a_project_whose_sessions_there_are_all_pinned_has_no_group_and_takes_no_place(self):
        projects = [self.put(name=f'P{number}')['id'] for number in range(6)]
        for at, project in enumerate(projects):
            self.add(f'c{at}', 'chat', project, updated=10.0 + at, pinned=at == 5, waits=at == 5)
        self.assertEqual([group[:2] for group in self.groups(self.CHATS)], [(projects[at], [f'c{at}']) for at in range(4, -1, -1)])
        self.assertEqual(self.sections(self.CHATS), {'pinned': ['c5']})

    def test_an_archived_project_has_no_group_and_its_sessions_are_found_by_a_search_alone(self):
        old, kept = (self.put(name=name)['id'] for name in ('Old', 'Kept'))
        self.add('old', 'chat', old, updated=9.0, waits=True)
        self.add('kept', 'chat', kept)
        self.add('loose', 'chat')
        self.call('put_project', {'id': old, 'archived': True})
        self.assertEqual(self.groups(self.CHATS), [(kept, ['kept'], False, 0)])
        self.assertEqual(self.sections(self.CHATS), {'chat': ['loose']})
        found = self.overview(self.CHATS, query='lantern')
        self.assertEqual(found['projects'], [])
        rows, = [section['items'] for section in found['sections'] if section['items']]
        self.assertEqual({row['contextId']: row['projectId'] for row in rows}, {'old': old, 'kept': kept, 'loose': None})
        hits = self.call('search_sessions', {'query': 'lantern'})['hits']
        self.assertEqual({hit['contextId']: hit['projectId'] for hit in hits}, {'old': old, 'kept': kept, 'loose': None})

    def test_the_groups_are_as_many_statements_with_fifty_projects_as_with_three_and_walk_no_session(self):
        def statements():
            with self.db.connections.connection() as conn:
                said = []
                conn.set_trace_callback(said.append)
                try:
                    found = history.sidebar_snapshot(self.db.connections, '', (), self.CHATS, ('chat',))
                finally:
                    conn.set_trace_callback(None)
                return found, [each for each in said if not each.startswith('--')]

        def fill(start, count):
            for number in range(start, count):
                project = self.put(name=f'P{number}')['id']
                for at in range(2):
                    self.add(f'{number}-{at}', 'chat', project, updated=10.0 + number, waits=number % 10 == 0 and not at)
        fill(0, 3)
        self.add('loose', 'chat')
        found, few = statements()
        self.assertEqual(len(found['projects']), 3)
        fill(3, 50)
        found, many = statements()
        self.assertEqual(len(found['projects']), 10)
        self.assertEqual(len(many), len(few))
        self.assertLessEqual(len(many), 10)
        with self.db.connections.connection() as conn:
            for statement in many:
                if ' sessions s' in statement:
                    plan = [row[3] for row in conn.execute('EXPLAIN QUERY PLAN ' + statement)]
                    self.assertFalse([step for step in plan if step.startswith('SCAN s')], plan)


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
                             ('delete_project', {'id': self.project}), ('used_folders', {}),
                             ('projects_from_folders', {'folders': [{'folder': '/nowhere', 'name': 'Mine'}]}),
                             ('update_session', {'contextId': context_id, 'projectId': None}),
                             ('move_effects', {'contextId': context_id, 'projectId': None}),
                             ('add_never', {'project': self.project, 'from': {'command': ['make']}}),
                             ('update_session', {'contextId': context_id, 'title': 'T', 'projectId': self.project})):
            with self.subTest(call=call, params=params), self.assertRaises(ClientNotPermittedError):
                getattr(self.command, call)(params)
        self.assertEqual(self.command.get_session({'contextId': context_id}), kept)
        self.assertEqual(self.command.list_projects(), self.window.list_projects())
        self.assertEqual((self.db.rules.rules(), self.db.rules.of_projects()), ([], []))

    def test_an_agent_s_own_command_changes_nothing(self):
        self.marked = True
        marked = self.client('command')
        self.marked = False
        for call, params in (('put_project', {'name': 'Mine'}), ('delete_project', {'id': self.project}), ('used_folders', {}),
                             ('add_never', {'project': self.project, 'from': {'command': ['make']}}),
                             ('projects_from_folders', {'folders': [{'folder': '/nowhere', 'name': 'Mine'}]}),
                             ('update_session', {'contextId': 'x', 'projectId': None}),
                             ('save_draft', {'draft': {'id': 'd', 'mode': 'agent', 'revision': 1, 'projectId': self.project}})):
            with self.subTest(call=call), self.assertRaises(ClientNotPermittedError):
                getattr(marked, call)(params)
        with self.assertRaises(ClientNotPermittedError):
            marked.send(rec.send_params(naming(self.project), AGENT))

    def test_the_window_alone_adds_to_a_project_and_takes_out(self):
        add_collection(self.db, 'Atlas')
        kept = self.window.get_project({'id': self.project})
        self.marked = True
        marked = self.client('command')
        self.marked = False
        door = self.door()
        self.assertIn('result', door.ask('initialize', INITIALIZE))
        for fields in ({'addCollectionIds': ['Atlas']}, {'removeCollectionIds': ['Atlas']}, {'addFolders': ['/x']}, {'removeFolders': ['/x']}):
            for client in (self.command, marked):
                with self.subTest(fields=fields), self.assertRaises(ClientNotPermittedError):
                    client.put_project({'id': self.project, **fields})
            self.assertEqual(door.ask('projects/put', {'id': self.project, **fields})['error']['code'], -32601)
        self.assertEqual(self.window.get_project({'id': self.project}), kept)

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
                               ('projects/usedFolders', {}), ('rules/list', {'ofProjects': True}),
                               ('rules/addNever', {'project': self.project, 'from': {'command': ['make']}}),
                               ('projects/fromFolders', {'folders': [{'folder': '/nowhere', 'name': 'Mine'}]}),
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


class TwoWindowsTests(DoorCase):
    """Two windows that change one project's collections and folders (WP-449). Each reads the project before the other writes, as a
    window has when its person presses."""

    def setUp(self):
        super().setUp()
        self.one, self.two = self.client('window'), self.client('window')
        for name in ('Atlas', 'Manuals', 'Papers'):
            add_collection(self.db, name)
        # A folder of its own: the engine's holds Tureen's own data, which no folder may.
        self.root = os.path.realpath(tempfile.mkdtemp(prefix='tureen-folders-'))
        self.addCleanup(shutil.rmtree, self.root, True)

    def made(self, name):
        path = os.path.join(self.root, name)
        os.mkdir(path)
        return path

    def begin(self, **fields):
        """A project that both windows have read."""
        project = self.one.put_project({'name': 'Heron', **fields})['project']
        self.assertEqual([window.get_project({'id': project['id']}) for window in (self.one, self.two)], [project] * 2)
        return project['id']

    def now(self, project, field):
        return self.one.get_project({'id': project})[field]

    def test_each_adds_another_collection_and_both_are_in_the_project(self):
        project = self.begin(collectionIds=['Papers'])
        self.one.put_project({'id': project, 'addCollectionIds': ['Atlas']})
        self.two.put_project({'id': project, 'addCollectionIds': ['Manuals']})
        self.assertEqual(self.now(project, 'collectionIds'), ['Atlas', 'Manuals', 'Papers'])
        self.one.put_project({'id': project, 'removeCollectionIds': ['Atlas']})
        self.two.put_project({'id': project, 'removeCollectionIds': ['Papers']})
        self.assertEqual(self.now(project, 'collectionIds'), ['Manuals'])

    def test_both_add_and_take_out_the_same_and_neither_is_refused(self):
        folder = self.made('a')
        project = self.begin()
        for part, kept in (('add', True), ('remove', False)):
            for window in (self.one, self.two):
                window.put_project({'id': project, f'{part}CollectionIds': ['Atlas'], f'{part}Folders': [folder]})
                self.assertEqual((self.now(project, 'collectionIds'), self.now(project, 'folders')),
                                 (['Atlas'], [folder]) if kept else ([], []))

    def test_a_collection_deleted_meanwhile_is_refused_only_where_it_is_added(self):
        project = self.begin(collectionIds=['Atlas'])
        for name in ('Manuals', 'Atlas'):
            self.one.delete_collection({'id': name})
        with self.assertRaises(KnowledgeNotFoundError) as raised:
            self.two.put_project({'id': project, 'name': 'Egret', 'addCollectionIds': ['Papers', 'Manuals']})
        self.assertEqual(raised.exception.data, {'collectionId': 'Manuals'})
        self.assertEqual((self.now(project, 'name'), self.now(project, 'collectionIds')), ('Heron', []))
        self.two.put_project({'id': project, 'addCollectionIds': ['Papers'], 'removeCollectionIds': ['Atlas']})
        self.assertEqual(self.now(project, 'collectionIds'), ['Papers'])

    def test_each_adds_another_folder_and_one_takes_out_a_third(self):
        first, second, third = (self.made(name) for name in 'abc')
        project = self.begin(folders=[first])
        self.one.put_project({'id': project, 'addFolders': [second], 'removeFolders': [first]})
        self.two.put_project({'id': project, 'addFolders': [third]})
        self.assertEqual(self.now(project, 'folders'), [second, third])

    def test_the_last_folder_there_is_room_for_goes_to_the_first_and_the_next_is_refused(self):
        held = [self.made(f'f{n}') for n in range(MOST_FOLDERS - 1)]
        last, over = self.made('last'), self.made('over')
        project = self.begin(folders=held)
        self.one.put_project({'id': project, 'addFolders': [last]})
        with self.assertRaises(ProjectRefusedError) as raised:
            self.two.put_project({'id': project, 'name': 'Egret', 'addFolders': [over]})
        self.assertEqual((raised.exception.message, raised.exception.data),
                         ('folders: may hold at most 32 items.', {'field': 'folders'}))
        self.assertEqual((self.now(project, 'name'), self.now(project, 'folders')), ('Heron', [*held, last]))
        self.two.put_project({'id': project, 'addFolders': [last]})  # one that is there takes no room
        self.two.put_project({'id': project, 'addFolders': [over], 'removeFolders': [held[0]]})  # nor one in another's place
        self.assertEqual(self.now(project, 'folders'), [*held[1:], last, over])

    def test_a_folder_added_as_the_main_one_goes_or_is_that_very_folder(self):
        main, other = self.made('main'), self.made('other')

        def kept(project):
            return self.now(project, 'folder'), self.now(project, 'folders')
        # The main one is taken out: the one added stays a further one, and none is made the main one in its place.
        project = self.begin(folder=main)
        self.one.put_project({'id': project, 'folder': None})
        self.two.put_project({'id': project, 'addFolders': [other]})
        self.assertEqual(kept(project), (None, [other]))
        # The very folder that is no longer the main one: it was, as this window read it, and is a further one now.
        self.two.put_project({'id': project, 'addFolders': [main]})
        self.assertEqual(kept(project), (None, [other, main]))
        # Another window makes the folder the main one before it is added, and after: it is the project's once, as that.
        for order in ((self.one, self.two), (self.two, self.one)):
            project = self.begin(name=f'Order {order[0] is self.one}')
            for window in order:
                window.put_project({'id': project, **({'folder': other} if window is self.one else {'addFolders': [other]})})
            self.assertEqual(kept(project), (other, []))
        # Taken out of the further ones by a window that has not heard that it is the main one: it stays that.
        self.two.put_project({'id': project, 'removeFolders': [other]})
        self.assertEqual(kept(project), (other, []))
        # Room is counted with the main one there is as it is written.
        many = [self.made(f'f{n}') for n in range(MOST_FOLDERS)]
        project = self.begin(name='Full', folder=main, folders=many)
        self.two.put_project({'id': project, 'addFolders': [main]})
        self.assertEqual(kept(project), (main, many))
        self.one.put_project({'id': project, 'folder': None})
        with self.assertRaises(ProjectRefusedError):
            self.two.put_project({'id': project, 'addFolders': [main]})
        self.assertEqual(kept(project), (None, many))


if __name__ == '__main__':
    unittest.main()
