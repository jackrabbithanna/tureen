"""The folders the user grants the agent (step 7, WP-171), in folders the test made under a temporary folder, with a
home folder and Tureen's own folders of the test's own (never the real ones). The repository (`agent_folders`): a
folder granted resolved, changed, listed, its binds kept and listed, forgotten, and the folder that holds a path; each
kind of refused grant, the home folder granted after the second confirmation, and a folder that holds Tureen's own
granted while those stay outside. The engine's calls (`folders/*`) in both forms of the engine (`engine_modes`); over
the socket only, a command and a marked connection may list and are refused every write. The list gives the mode
commands are in once the daemon decided it (WP-176). A session's folders reach
its run's record and the tool's context in a scripted run, and the request's own `folder` comes before them."""
import os
import shutil
import tempfile
import unittest

import engine_modes
import test_engine
from host_kit import MemoryKeys
from src import agent_folders
from src.agent_folders import FolderNotFound, FolderRefused
from src.agent.loop import KIND, send_params
from src.database import DatabaseManager
from src.engine import records as rec
from src.engine.calls import EngineService
from src.engine.client import EngineClient
from src.engine.connection import Connection, hello
from src.engine.errors import (ClientNotPermittedError, FolderNotFoundError, FolderRefusedError,
                               InvalidParamsError)
from src.engine.server import Server
from src.runtime import Runtime
from src.tools import contain
from src.tools.paths import TUREEN, Folders, Grant
from test_agent_loop import TARGET, AgentCase
from test_chat_run import answering, call, done, piece
from test_socket import Checker


class Places:
    """Folders of the test's own under a temporary one: a fake home (with `.local/share` holding Tureen's data
    folder), a work folder, another folder outside, and the store's own folder; `environ` names the fake home."""

    def make_places(self):
        temp = tempfile.TemporaryDirectory(prefix='tureen-folders-')
        self.addCleanup(temp.cleanup)
        self.root = os.path.realpath(temp.name)
        self.home = self.place('home')
        self.share = self.place('home', '.local', 'share')
        self.own = self.place('home', '.local', 'share', 'tureen')
        self.config = self.place('home', '.config', 'tureen')
        self.work = self.place('work')
        self.docs = self.place('work', 'docs')
        self.other = self.place('other')
        self.environ = {'HOME': self.home}

    def place(self, *parts):
        path = os.path.join(self.root, *parts)
        os.makedirs(path, exist_ok=True)
        return path


class StoreCase(Places, unittest.TestCase):
    def setUp(self):
        self.make_places()
        self.data = self.place('data')
        self.db = DatabaseManager(os.path.join(self.data, 'tureen.db'))
        self.addCleanup(self.db.close)
        self.store = self.db.folders
        self.store.environ = self.environ

    def refused(self, path, reason, **given):
        with self.assertRaises(FolderRefused) as raised:
            self.store.add(path, **given)
        self.assertEqual(raised.exception.reason, reason)
        words = str(raised.exception)
        if reason != agent_folders.UNFIT or 'trust' in given:  # a field's own check is in English, for a caller
            self.assertTrue(not words[0].islower() and words.endswith('.'), words)
        return words


class FolderStoreTests(StoreCase):
    def test_a_folder_is_granted_changed_listed_and_forgotten_with_its_binds(self):
        os.symlink(self.work, os.path.join(self.root, 'work-link'))
        work = self.store.add(os.path.join(self.root, 'work-link', '.'), at=10.0)
        self.assertEqual((work['path'], work['trust'], work['network'], work['environment'], work['binds'],
                          work['added_by'], work['added_ref'], work['added_at']),
                         (self.work, 'ask', False, {}, [], 'preferences', None, 10.0))
        docs = self.store.add(self.docs, trust='read_only', network=True, environment={'LANG': 'C'},
                              binds=[os.path.join(self.home, '.cargo'), os.path.join(self.home, '.cargo')],
                              added_by='approval', added_ref='run-1')
        self.assertEqual((docs['trust'], docs['network'], docs['environment'], docs['binds'], docs['added_by']),
                         ('read_only', True, {'LANG': 'C'}, [os.path.join(self.home, '.cargo')], 'approval'))
        self.assertEqual([row['path'] for row in self.store.folders()], [self.work, self.docs])
        self.assertEqual(self.store.get(docs['id']), docs)
        changed = self.store.update(work['id'], {'trust': 'trusted', 'network': True,
                                                 'environment': {'MODE': 'x', 'TOKEN': {'secret': True}},
                                                 'binds': [os.path.join(self.home, '.rustup')]})
        self.assertEqual((changed['trust'], changed['network'], changed['environment'], changed['binds']),
                         ('trusted', True, {'MODE': 'x', 'TOKEN': {'secret': True}},
                          [os.path.join(self.home, '.rustup')]))
        self.assertEqual(self.store.update(work['id'], {'binds': []})['binds'], [])
        # The folder that holds a path: the deepest; a path through a link by where it ends; none outside.
        self.assertEqual(self.store.holding(os.path.join(self.docs, 'a', 'b.txt'))['id'], docs['id'])
        self.assertEqual(self.store.holding(os.path.join(self.root, 'work-link', 'notes.txt'))['id'], work['id'])
        self.assertIsNone(self.store.holding(os.path.join(self.other, 'x')))
        self.assertEqual(self.store.grants(), [Grant(self.work, 'trusted', work['id'], True),
                                               Grant(self.docs, 'read_only', docs['id'], True)])
        self.assertTrue(self.store.remove(docs['id']))
        self.assertFalse(self.store.remove(docs['id']))
        with self.db._get_conn() as conn:
            self.assertEqual(conn.execute('SELECT count(*) FROM agent_folder_binds').fetchone()[0], 0)
        self.assertEqual(self.store.holding(os.path.join(self.docs, 'a'))['id'], work['id'])
        with self.assertRaises(FolderNotFound):
            self.store.update(docs['id'], {'trust': 'ask'})

    def test_each_kind_of_refused_grant(self):
        self.refused('relative/work', agent_folders.NOT_ABSOLUTE)
        self.refused(os.path.join(self.root, 'missing'), agent_folders.MISSING)
        with open(os.path.join(self.root, 'file.txt'), 'w') as file:
            file.write('x')
        self.refused(os.path.join(self.root, 'file.txt'), agent_folders.MISSING)
        self.refused('/', agent_folders.ROOT)
        os.symlink('/', os.path.join(self.root, 'to-root'))
        self.refused(os.path.join(self.root, 'to-root'), agent_folders.ROOT)
        # Tureen's own: its data folder from the environment, its configuration, the store's folder, inside them.
        for path in (self.own, self.place('home', '.local', 'share', 'tureen', 'artifacts'), self.config, self.data,
                     self.place('data', 'artifacts')):
            with self.subTest(path=path):
                self.assertIn(path, self.refused(path, agent_folders.OWN))
        os.symlink(self.own, os.path.join(self.work, 'own-link'))
        self.refused(os.path.join(self.work, 'own-link'), agent_folders.OWN)
        # The home folder, and a folder that holds it, only with the second confirmation.
        for path in (self.home, self.root):
            with self.subTest(path=path):
                self.assertIn('home folder', self.refused(path, agent_folders.HOME))
        self.assertEqual(self.store.add(self.home, home_confirmed=True)['path'], self.home)
        self.refused(os.path.join(self.home, '.'), agent_folders.TAKEN, home_confirmed=True)
        self.refused(self.work, agent_folders.UNFIT, trust='never_ask')
        self.refused(self.work, agent_folders.UNFIT, network=1)
        self.refused(self.work, agent_folders.UNFIT, environment={'1BAD': 'x'})
        self.refused(self.work, agent_folders.UNFIT, environment={'GOOD': 3})
        self.assertEqual([row['path'] for row in self.store.folders()], [self.home])
        with self.assertRaises(ValueError):
            self.store.add(self.work, added_by='nobody')

    def test_a_folder_that_holds_tureen_s_own_is_granted_and_they_stay_outside_it(self):
        share = self.store.add(self.share, trust='trusted')
        self.assertEqual(self.store.holding(os.path.join(self.share, 'notes', 'a.txt'))['id'], share['id'])
        self.assertIsNone(self.store.holding(os.path.join(self.own, 'tureen.db')))
        folders = Folders(self.share, tuple(self.store.grants()), self.store.own())
        found = folders.where('tureen/tureen.db')
        self.assertEqual((found.inside, found.protected), (False, TUREEN))
        self.assertTrue(folders.where('other/x').inside)


class BindTests(StoreCase):
    """A folder bound back (C32, WP-176): a full path as normpath leaves it, strictly inside the home folder, and not
    one of Tureen's own folders, nor holding nor inside one; refused in words otherwise, on add and on update."""

    def test_a_bind_outside_the_home_folder_or_near_tureens_own_or_not_normal_is_refused(self):
        work = self.store.add(self.work)
        for bind, words in (('relative', 'give a full path'), (self.home + '/.cargo/', 'give a full path'),
                            (self.home + '/./.cargo', 'give a full path'), (self.home + '/a/../.cargo', 'full path'),
                            ('/opt/tools', 'inside your home folder'), (self.home, 'inside your home folder'),
                            (self.root, 'inside your home folder'), (self.own, 'Tureen’s own'),
                            (self.share, 'Tureen’s own'), (os.path.join(self.own, 'x'), 'Tureen’s own'),
                            (self.config, 'Tureen’s own')):
            for write in (lambda: self.store.add(self.docs, binds=[bind]),
                          lambda: self.store.update(work['id'], {'binds': [bind]})):
                with self.subTest(bind=bind), self.assertRaises(FolderRefused) as raised:
                    write()
                self.assertEqual((raised.exception.reason, raised.exception.field), (agent_folders.UNFIT, 'binds'))
                self.assertIn(words, str(raised.exception))
        made = self.store.update(work['id'], {'binds': [os.path.join(self.home, '.rustup')]})
        self.assertEqual(made['binds'], [os.path.join(self.home, '.rustup')])


class FolderCase(Places, test_engine.EngineCase):
    def setUp(self):
        super().setUp()
        self.make_places()
        self.db.folders.environ = self.environ

    def open(self):
        """The runtime with keys in memory: no call here can reach the desktop's keyring."""
        if not hasattr(self, 'keys'):
            self.keys = MemoryKeys()
        runtime = Runtime(self.folder, credentials=self.keys, kinds=self.kinds.values()).start()
        self.addCleanup(runtime.stop)
        self.engine = runtime.engine
        self.db = runtime.context.storage.db
        for host_id, name in test_engine.HOSTS:
            if self.db.hosts.get_host(host_id) is None:
                self.db.hosts.add_host(host_id, name, 'http://127.0.0.1:9', False)
        return runtime


class FolderCallTests(FolderCase):
    def test_a_folder_is_granted_changed_listed_and_forgotten(self):
        made = self.engine.add_folder({'path': self.work, 'trust': 'trusted', 'environment': {'LANG': 'C'}})
        self.assertEqual((made['path'], made['trust'], made['network'], made['environment'], made['binds'],
                          made['addedBy'], made['addedRef']),
                         (self.work, 'trusted', False, {'LANG': 'C'}, [], 'preferences', None))
        self.assertEqual(self.engine.list_folders(), {'folders': [made]})
        changed = self.engine.update_folder({'id': made['id'], 'network': True,
                                             'binds': [os.path.join(self.home, '.cargo')]})
        self.assertEqual((changed['network'], changed['binds'], changed['trust']),
                         (True, [os.path.join(self.home, '.cargo')], 'trusted'))
        self.assertEqual(self.engine.remove_folder({'id': made['id']}), {'removed': True})
        self.assertEqual(self.engine.remove_folder({'id': made['id']}), {'removed': False})
        self.assertEqual(self.engine.remove_folder({'id': 'x'}), {'removed': False})
        self.assertEqual(self.engine.list_folders(), {'folders': []})
        for folder_id in (made['id'], 'x'):
            with self.subTest(id=folder_id), self.assertRaises(FolderNotFoundError) as raised:
                self.engine.update_folder({'id': folder_id, 'trust': 'ask'})
            self.assertEqual(raised.exception.data, {'id': folder_id})

    def test_a_refused_grant_says_why_and_the_home_folder_needs_its_confirmation(self):
        for path, reason in (('/', 'root'), (self.own, 'own'), (self.home, 'home'), (os.path.join(self.root, 'no'),
                                                                                        'missing')):
            with self.subTest(path=path), self.assertRaises(FolderRefusedError) as raised:
                self.engine.add_folder({'path': path})
            self.assertEqual(raised.exception.data, {'reason': reason})
        made = self.engine.add_folder({'path': self.home, 'homeConfirmed': True})
        self.assertEqual(made['path'], self.home)
        with self.assertRaises(FolderRefusedError) as raised:
            self.engine.add_folder({'path': self.home, 'homeConfirmed': True})
        self.assertEqual(raised.exception.data, {'reason': 'taken'})
        for params in ({'path': 'relative'}, {'path': self.work, 'trust': 'never_ask'},
                       {'path': self.work, 'environment': {'A': {'secret': ''}}},
                       {'path': self.work, 'binds': ['relative']}, {'id': made['id']}):
            with self.subTest(params=params), self.assertRaises(InvalidParamsError):
                (self.engine.update_folder if 'id' in params else self.engine.add_folder)(params)
        with self.assertRaises(InvalidParamsError) as raised:
            self.engine.update_folder({'id': made['id'], 'environment': {'1A': 'x'}})
        self.assertEqual(raised.exception.data, {'path': ['environment']})
        self.assertEqual([folder['path'] for folder in self.engine.list_folders()['folders']], [self.home])

    def test_the_list_gives_the_mode_commands_are_in_once_the_daemon_decided_it(self):
        self.assertNotIn('containment', self.engine.list_folders())
        self.engine.containment = contain.Check(contain.ASK_BY_RULE, contain.SWITCHED_OFF, 'Switched off.', '', 8)
        self.assertEqual(self.engine.list_folders(), {'folders': [], 'containment': {
            'mode': 'ask_by_rule', 'cause': 'switched_off', 'sentence': 'Switched off.', 'landlock': 8}})
        self.engine.containment = contain.Check(contain.CONTAINED)
        self.assertEqual(self.engine.list_folders()['containment'],
                         {'mode': 'contained', 'cause': None, 'sentence': '', 'landlock': 0})


EXCLUDED: dict = {}
engine_modes.over_socket(globals(), FolderCase, EXCLUDED)


class FolderAccessTests(FolderCase):
    """Over the socket alone: what a command and a marked connection may do."""

    def connect(self, marked, kind):
        folder = tempfile.mkdtemp(prefix='tc')
        self.addCleanup(shutil.rmtree, folder, True)
        path = os.path.join(folder, 's')
        server = Server(path, EngineService(self.engine, f'unix:{path}', '0.0-test'),
                        marks=lambda _sock: marked).start()
        self.addCleanup(server.stop)
        checker = Checker()
        made = EngineClient(Connection.open(path, hello('test', '0', kind), tap=checker))
        self.addCleanup(made.close)
        return made, checker

    def test_a_command_and_a_marked_connection_may_list_and_are_refused_every_write(self):
        made = self.engine.add_folder({'path': self.work})
        for marked, kind, data in ((False, 'command', None), (True, 'command', {'reason': 'marked'}),
                                   (True, 'window', {'reason': 'marked'})):
            with self.subTest(marked=marked, kind=kind):
                client, checker = self.connect(marked, kind)
                self.assertEqual([folder['id'] for folder in client.list_folders()['folders']], [made['id']])
                for call_name, params in (('add_folder', {'path': self.other}),
                                          ('update_folder', {'id': made['id'], 'trust': 'trusted'}),
                                          ('remove_folder', {'id': made['id']})):
                    with self.assertRaises(ClientNotPermittedError) as raised:
                        getattr(client, call_name)(params)
                    self.assertEqual(raised.exception.data, data)
                checker.assertClean(self)
        self.assertEqual([(folder['path'], folder['trust']) for folder in self.engine.list_folders()['folders']],
                         [(self.work, 'ask')])


class RunFolderTests(Places, AgentCase):
    """A session's folders reach its run and the tool's context; the request's own come before them."""

    def setUp(self):
        super().setUp()
        self.make_places()
        self.db.folders.environ = self.environ
        self.contexts: list = []
        tool = self.kit['kit_read']
        ran = tool.run

        def run(args, ctx, cancel):
            self.contexts.append(ctx)
            return ran(args, ctx, cancel)
        tool.run = run

    def reading(self, **fields):
        return self.run_agent([piece(calls=[call('kit_read', key='a')]), done()], [piece('Read.'), done()], **fields)

    def test_the_session_s_folders_and_the_request_s_folder_reach_the_tool(self):
        first = self.reading()
        self.assertEqual(first['status']['state'], rec.COMPLETED)
        context_id = first['contextId']
        self.assertEqual((self.contexts[0].folders.working, self.contexts[0].folders.granted),
                         (None, ()))
        self.assertIn(self.own, self.contexts[0].folders.own)
        work = self.db.folders.add(self.work)
        docs = self.db.folders.add(self.docs, trust='read_only')
        self.engine.update_session({'contextId': context_id, 'settings': {'request': {
            'kind': KIND, 'folder': self.work, 'allowedFolders': [self.other]}}})
        self.assertEqual(self.engine.get_session({'contextId': context_id})['settings']['request']['folder'],
                         self.work)
        second = self.reading(context_id=context_id)
        record = self.db.runs.get_run(second['id'])['request']
        self.assertEqual((record['folder'], record['allowedFolders']), (self.work, [self.other]))
        folders = self.contexts[1].folders
        self.assertEqual(folders.working, self.work)
        self.assertEqual(set(folders.granted), {Grant(self.work, 'ask', work['id']),
                                                Grant(self.docs, 'read_only', docs['id'])})
        self.assertEqual(folders.where('docs/plan.md').trust, 'read_only')
        self.assertFalse(folders.where(os.path.join(self.other, 'x')).inside)  # allowed, but granted nowhere
        # The request's own folder: the session's are not used.
        params = send_params('Do it.', TARGET, context_id=context_id)
        params['metadata'][rec.EXT]['folder'] = self.docs
        self.script += [answering(piece(calls=[call('kit_read', key='b')]), done()), answering(piece('Read.'), done())]
        third = self.reach(self.engine.send(params)['id'], *rec.TERMINAL)
        self.assertEqual(third['status']['state'], rec.COMPLETED)
        record = self.db.runs.get_run(third['id'])['request']
        self.assertEqual((record['folder'], 'allowedFolders' in record), (self.docs, False))
        folders = self.contexts[2].folders
        self.assertEqual((folders.working, folders.granted), (self.docs, (Grant(self.docs, 'read_only', docs['id']),)))
        self.assertEqual(folders.where('plan.md').trust, 'read_only')


engine_modes.over_socket(globals(), RunFolderTests, {})


if __name__ == '__main__':
    unittest.main()
