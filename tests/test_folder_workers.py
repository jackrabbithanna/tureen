"""Who works in a folder (step 23, WP-440, `folders/workers`): the other sessions with a run of an agent that is not
finished whose working folder is the one asked, one inside it or one that holds it, by real paths, whoever started it. A
scripted run held at a gate, in folders the test made, with a real engine. That only a window may ask is in
`test_own_calls`; the line a window draws is in `test_other_sessions`. Headless."""
import os
import unittest
import uuid

from engine_kind import Gate
from src.engine import own
from src.engine import records as rec
from src.engine.errors import InvalidParamsError
from test_engine import user
from test_os_write import WriteCase


class FolderWorkersTests(WriteCase):
    def setUp(self):
        super().setUp()
        self.outer = self.place('outer')
        self.inner = os.path.join(self.outer, 'inner')
        self.beside = self.place('outer-too')  # its name begins as the other's does
        os.makedirs(self.inner)
        for folder in (self.outer, self.beside):
            self.db.folders.add(folder, trust='trusted')

    def at_work(self, folder, profile='tab'):
        """A run held at a gate in `folder`: its session and what lets it go."""
        session, gate = str(uuid.uuid4()), Gate()
        self.addCleanup(gate.open)
        record = {**self.record(), 'folder': folder}
        self.kinds[record['kind']].script(session, [[gate]])
        engine = self.engine if profile == 'tab' else getattr(self.engine, 'inner', self.engine)
        task = engine.send(rec.send_params(user('Go', session), record), profile=profile)
        gate.wait_reached()

        def end():
            gate.open()
            self.reach(task['id'], rec.COMPLETED)
        return session, task['id'], end

    def workers(self, folder, session=None):
        params = {'folder': folder, **({'contextId': session} if session else {})}
        found = self.engine.folder_workers(params)
        own.result('folders/workers', found)
        return found

    def sessions(self, folder, session=None):
        return [each['contextId'] for each in self.workers(folder, session)['sessions']]

    def test_a_run_in_the_folder_inside_it_or_that_holds_it_is_told_while_it_works(self):
        outer, _task, end_outer = self.at_work(self.outer)
        inner, _task, end_inner = self.at_work(self.inner, 'cli')  # a command's
        beside, _task, end_beside = self.at_work(self.beside)
        found = self.workers(self.outer)
        self.assertEqual(found['folder'], self.outer)
        self.assertEqual([(each['contextId'], each['folder'], each['state']) for each in found['sessions']],
                         [(outer, self.outer, rec.WORKING), (inner, self.inner, rec.WORKING)])
        self.assertEqual(found['sessions'][0]['title'], self.engine.get_session({'contextId': outer})['title'])
        self.assertEqual(self.sessions(self.inner), [outer, inner])
        self.assertEqual(self.sessions(self.beside), [beside])
        self.assertEqual(self.sessions(self.outer, outer), [inner])  # the one that asks is left out
        self.assertEqual(self.sessions(self.place('elsewhere')), [])
        end_outer()
        self.assertEqual(self.sessions(self.outer), [inner])
        end_inner()
        end_beside()
        self.assertEqual(self.sessions(self.outer), [])

    def test_a_link_to_the_folder_is_the_folder(self):
        link = os.path.join(os.path.dirname(self.outer), 'link')
        os.symlink(self.outer, link)
        session, _task, end = self.at_work(self.outer)
        found = self.workers(link)
        self.assertEqual((found['folder'], [each['contextId'] for each in found['sessions']]), (self.outer, [session]))
        self.assertEqual(self.sessions(os.path.join(link, 'inner')), [session])
        end()

    def test_each_state_of_a_run_not_finished_is_told_and_a_run_with_no_folder_is_not(self):
        session, task, end = self.at_work(self.outer)

        def put(column, value):
            with self.db._get_conn() as conn:
                conn.execute(f'UPDATE runs SET {column}=? WHERE id=?', (value, task))
                conn.commit()
        with self.db._get_conn() as conn:
            request = conn.execute('SELECT request FROM runs WHERE id=?', (task,)).fetchone()[0]
        self.assertEqual(len(rec.OPEN), 4)
        for state in rec.OPEN:
            with self.subTest(state=state):
                put('state', state)
                self.assertEqual([(each['contextId'], each['state']) for each in self.workers(self.outer)['sessions']],
                                 [(session, state)])
        for state in rec.TERMINAL:
            with self.subTest(state=state):
                put('state', state)
                self.assertEqual(self.sessions(self.outer), [])
        put('state', rec.WORKING)
        put('request', '{"kind": "agent"}')
        self.assertEqual(self.sessions(self.outer), [])
        put('request', request)
        end()

    def test_a_folder_that_is_no_full_path_is_refused(self):
        for params in ({}, {'folder': 'outer'}, {'folder': self.outer, 'more': 1}):
            with self.subTest(params=params), self.assertRaises(InvalidParamsError):
                self.engine.folder_workers(params)


if __name__ == '__main__':
    unittest.main()
