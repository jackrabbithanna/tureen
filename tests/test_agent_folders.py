"""The folders the user grants the agent (step 7, WP-171), in folders the test made under a temporary folder, with a
home folder and Tureen's own folders of the test's own (never the real ones). The repository (`agent_folders`): a
folder granted resolved, changed, listed, its binds kept and listed, forgotten, and the folder that holds a path; each
kind of refused grant, the home folder granted after the second confirmation, and a folder that holds Tureen's own
granted while those stay outside. The engine's calls (`folders/*`) in both forms of the engine (`engine_modes`); over
the socket only, a command and a marked connection may list and are refused every write. The list gives the mode
commands are in once the daemon decided it (WP-176). A session's folders reach
its run's record and the tool's context in a scripted run, and the request's own `folder` comes before them. A
record gives the bind-backs suggested for its folder and whether it holds Tureen's own (WP-183)."""
import os
import shlex
import shutil
import tempfile
import unittest
from unittest.mock import patch

import engine_modes
import test_engine
from host_kit import MemoryKeys
from src import agent_folders
from src.agent_folders import FolderNotFound, FolderRefused
from src.agent.loop import KIND, send_params
from src.database import DatabaseManager
from engine_kind import WAIT, until
from src.engine import own
from src.engine import records as rec
from src.engine.calls import EngineService
from src.engine.client import EngineClient
from src.engine.connection import Connection, hello
from src.engine.errors import (ClientNotPermittedError, FolderNotFoundError, FolderRefusedError,
                               InvalidParamsError)
from src.engine.server import Server
from src.runtime import Runtime
from src.tools import contain
from src.tools import git as git_tool
from src.tools.paths import TUREEN, Folders, Grant, run_folders, with_run_grants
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

    def test_a_folder_s_switch_for_files_that_may_hold_secrets_is_off_unless_set_and_reaches_its_grant(self):
        """WP-191: `show_secrets`, off as a folder is granted, given to `add` and `update`, and carried by the grant
        and a run's folder inside it."""
        work = self.store.add(self.work)
        self.assertFalse(work['show_secrets'])
        docs = self.store.add(self.docs, show_secrets=True)
        self.assertTrue(docs['show_secrets'])
        self.assertTrue(self.store.update(work['id'], {'show_secrets': True})['show_secrets'])
        self.assertFalse(self.store.update(work['id'], {'show_secrets': False, 'trust': 'trusted'})['show_secrets'])
        self.assertEqual([grant.show_secrets for grant in self.store.grants()], [False, True])
        inner = self.place('work', 'docs', 'inner')
        folders = run_folders(inner, (), self.store.grants())
        self.assertEqual(folders.granted[0].show_secrets, True)
        for bad in (1, 'yes', None):
            with self.subTest(value=bad), self.assertRaises(FolderRefused) as raised:
                self.store.update(work['id'], {'show_secrets': bad})
            self.assertEqual((raised.exception.reason, raised.exception.field), (agent_folders.UNFIT, 'show_secrets'))
        # A folder granted for one run alone has no row, so its files are covered.
        self.assertFalse(with_run_grants([], [{'path': self.other}])[0].show_secrets)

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
        self.assertEqual(self.engine.list_folders(), {'folders': [made], 'newTrust': 'trusted'})
        changed = self.engine.update_folder({'id': made['id'], 'network': True,
                                             'binds': [os.path.join(self.home, '.cargo')]})
        self.assertEqual((changed['network'], changed['binds'], changed['trust']),
                         (True, [os.path.join(self.home, '.cargo')], 'trusted'))
        self.assertEqual(self.engine.remove_folder({'id': made['id']}), {'removed': True})
        self.assertEqual(self.engine.remove_folder({'id': made['id']}), {'removed': False})
        self.assertEqual(self.engine.remove_folder({'id': 'x'}), {'removed': False})
        self.assertEqual(self.engine.list_folders(), {'folders': [], 'newTrust': 'trusted'})
        for folder_id in (made['id'], 'x'):
            with self.subTest(id=folder_id), self.assertRaises(FolderNotFoundError) as raised:
                self.engine.update_folder({'id': folder_id, 'trust': 'ask'})
            self.assertEqual(raised.exception.data, {'id': folder_id})

    def test_show_secrets_is_given_changed_and_shown(self):
        made = self.engine.add_folder({'path': self.work})
        self.assertFalse(made['showSecrets'])
        changed = self.engine.update_folder({'id': made['id'], 'showSecrets': True})
        self.assertTrue(changed['showSecrets'])
        self.assertTrue(self.engine.list_folders()['folders'][0]['showSecrets'])
        self.assertFalse(self.engine.update_folder({'id': made['id'], 'showSecrets': False})['showSecrets'])
        other = self.engine.add_folder({'path': self.other, 'showSecrets': True})
        self.assertTrue(other['showSecrets'])
        with self.assertRaises(InvalidParamsError):
            self.engine.update_folder({'id': made['id'], 'showSecrets': 'yes'})

    def test_a_refused_grant_says_why_and_the_home_folder_needs_its_confirmation(self):
        for path, reason in (('/', 'root'), (self.own, 'own'), (self.home, 'home'), (os.path.join(self.root, 'no'),
                                                                                        'missing')):
            with self.subTest(path=path), self.assertRaises(FolderRefusedError) as raised:
                self.engine.add_folder({'path': path})
            # The home folder's refusal names the folder the second confirmation is for (WP-183).
            self.assertEqual(raised.exception.data, {'reason': reason, **({'path': path} if reason == 'home' else {})})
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

    def test_a_record_gives_the_bind_backs_suggested_and_whether_it_holds_tureen_s_own(self):
        # WP-183's page: a toolchain's marker in the folder and its folder in the home folder make a suggestion,
        # which a confirmed bind-back no longer is; a folder that holds Tureen's own says so.
        cargo = self.place('home', '.cargo', 'bin')
        with open(os.path.join(self.work, 'Cargo.toml'), 'w', encoding='utf-8') as stream:
            stream.write('[package]\n')
        made = self.engine.add_folder({'path': self.work})
        self.assertEqual((made['suggestedBinds'], made['holdsOwn']), ([cargo], False))
        changed = self.engine.update_folder({'id': made['id'], 'binds': [cargo]})
        self.assertEqual((changed['binds'], changed['suggestedBinds']), ([cargo], []))
        share = self.engine.add_folder({'path': self.share})
        self.assertEqual((share['suggestedBinds'], share['holdsOwn']), ([], True))
        self.assertEqual({folder['path']: (folder['suggestedBinds'], folder['holdsOwn'])
                          for folder in self.engine.list_folders()['folders']},
                         {self.work: ([], False), self.share: ([], True)})

    def test_whoever_shows_the_mode_is_told_where_the_daemon_decided_another(self):
        told = []
        subscription = self.engine.listen_changes(told.append)
        self.addCleanup(self.engine.unsubscribe, subscription)
        off = contain.Check(contain.ASK_BY_RULE, contain.SWITCHED_OFF, 'Switched off.')
        for number, (found, count) in enumerate(((contain.Check(contain.CONTAINED), 1), (contain.Check(contain.CONTAINED), 1), (off, 2), (off._replace(), 2), (contain.Check(contain.CONTAINED), 3))):
            self.engine.mode_decided(found)
            self.engine.set_setting({'key': 'agent.hide_home', 'value': bool(number % 2)})  # told after it
            until(lambda: told and told[-1]['method'] == 'notifications/settings/changed', WAIT)
            self.assertEqual((sum(each['method'] == 'notifications/folders/list_changed' for each in told), self.engine.containment), (count, found))
            told.append({'method': 'read'})

    def test_the_list_gives_the_mode_commands_are_in_once_the_daemon_decided_it(self):
        self.assertNotIn('containment', self.engine.list_folders())
        self.engine.containment = contain.Check(contain.ASK_BY_RULE, contain.SWITCHED_OFF, 'Switched off.', '', 8)
        self.assertEqual(self.engine.list_folders(), {'folders': [], 'newTrust': 'trusted', 'containment': {
            'mode': 'ask_by_rule', 'cause': 'switched_off', 'sentence': 'Switched off.', 'landlock': 8,
            'network': {'scoped': False, 'ports': None, 'why': None}}})
        # The contained mode's sentence is the engine's, as `agent.hide_home` is set (WP-183).
        self.engine.containment = contain.Check(contain.CONTAINED)
        self.assertEqual(self.engine.list_folders()['containment'],
                         {'mode': 'contained', 'cause': None, 'sentence': contain.contained_sentence(True),
                          'landlock': 0, 'network': {'scoped': False, 'ports': None,
                                                     'why': contain.network_rules(0).why}})
        self.engine.set_setting({'key': 'agent.hide_home', 'value': False})
        self.assertEqual(self.engine.list_folders()['containment']['sentence'], contain.contained_sentence(False))
        self.assertIn('can read the rest of your home folder', contain.contained_sentence(False))
        self.assertIn('see neither your home folder', contain.contained_sentence(True))

    def test_a_path_that_resolves_elsewhere_than_the_folder_shown_is_refused(self):
        # WP-183: the window sends the folder it showed; a link re-pointed meanwhile grants nothing.
        link = os.path.join(self.root, 'link')
        os.symlink(self.work, link)
        made = self.engine.add_folder({'path': link, 'shown': self.work})
        self.assertEqual(made['path'], self.work)
        self.engine.remove_folder({'id': made['id']})
        os.remove(link)
        os.symlink(self.other, link)
        with self.assertRaises(FolderRefusedError) as raised:
            self.engine.add_folder({'path': link, 'shown': self.work})
        self.assertEqual(raised.exception.data, {'reason': 'moved'})
        self.assertIn(self.other, str(raised.exception))
        self.assertEqual(self.engine.list_folders()['folders'], [])
        # The home folder's second confirmation sends the path its refusal named, and is held to it as well.
        with self.assertRaises(FolderRefusedError) as raised:
            self.engine.add_folder({'path': self.home})
        named = raised.exception.data['path']
        with self.assertRaises(FolderRefusedError) as raised:
            self.engine.add_folder({'path': named, 'shown': self.other, 'homeConfirmed': True})
        self.assertEqual(raised.exception.data, {'reason': 'moved'})
        made = self.engine.add_folder({'path': named, 'shown': named, 'homeConfirmed': True})
        self.assertEqual(made['path'], self.home)

    def test_a_record_says_what_the_network_reaches_when_it_is_on(self):
        made = self.engine.add_folder({'path': self.work})
        self.assertEqual(made['networkSentence'], contain.local_services())
        self.assertEqual(self.engine.list_folders()['folders'][0]['networkSentence'], contain.local_services())

    def test_the_landlock_rules_by_abi_and_setting_in_the_record_and_its_sentence(self):
        """WP-192: `containment.network` and each record's `networkSentence` are made from the ABI the daemon found,
        the global `agent.network_ports` and an interpreter outside the folders and the home folder."""
        self.engine.add_folder({'path': self.work, 'network': True})
        python = contain.interpreter((self.work, self.home))
        self.assertIsNotNone(python)
        cases = ((8, None, {'scoped': True, 'ports': [22, 53, 80, 443], 'why': None}),
                 (6, [8443, 443], {'scoped': True, 'ports': [443, 8443], 'why': None}),
                 (8, [], {'scoped': True, 'ports': None, 'why': None}),
                 (5, None, {'scoped': False, 'ports': [22, 53, 80, 443],
                            'why': contain.network_rules(5, None, (), contain.System()).why}),
                 (4, [], {'scoped': False, 'ports': None, 'why': contain.network_rules(4, []).why}),
                 (3, None, {'scoped': False, 'ports': None, 'why': contain.network_rules(3).why}))
        for abi, ports, network in cases:
            with self.subTest(abi=abi, ports=ports):
                if ports is None:
                    self.engine.clear_setting({'key': 'agent.network_ports'})
                else:
                    self.engine.set_setting({'key': 'agent.network_ports', 'value': ports})
                self.engine.containment = contain.Check(contain.CONTAINED, landlock=abi)
                found = self.engine.list_folders()
                self.assertEqual(found['containment']['network'], network)
                rules = contain.network_rules(abi, ports, (self.work, self.home))
                self.assertEqual(found['folders'][0]['networkSentence'], contain.local_services(rules))
        self.assertIn('The list of ports is empty', contain.local_services(contain.network_rules(4, [])))
        # Not contained: no rules, and today's sentence.
        self.engine.containment = contain.Check(contain.ASK_BY_RULE, contain.SWITCHED_OFF, 'Off.', '', 8)
        found = self.engine.list_folders()
        self.assertEqual(found['containment']['network'], {'scoped': False, 'ports': None, 'why': None})
        self.assertEqual(found['folders'][0]['networkSentence'], contain.local_services())

    def test_each_change_of_the_granted_folders_is_told_once_with_no_path(self):
        found: list = []
        self.engine.listen_changes(found.append)

        def told():
            return [item for item in found if item['method'] == own.FOLDERS_CHANGED]
        made = self.engine.add_folder({'path': self.work})
        until(lambda: len(told()) == 1, WAIT)
        self.engine.update_folder({'id': made['id'], 'trust': 'trusted'})
        until(lambda: len(told()) == 2, WAIT)
        self.engine.update_folder({'id': made['id'], 'repositories': 'rescan'})
        until(lambda: len(told()) == 3, WAIT)
        # What a check after a command keeps with the folder, as the shell tool keeps it (`hold_git`).
        self.db.folders.hold_git(int(made['id']), ['Found.'])
        until(lambda: len(told()) == 4, WAIT)
        self.engine.remove_folder({'id': made['id']})
        until(lambda: len(told()) == 5, WAIT)
        # A call that changes nothing tells nothing.
        self.engine.remove_folder({'id': made['id']})
        with self.assertRaises(FolderRefusedError):
            self.engine.add_folder({'path': '/'})
        self.engine.list_folders()
        self.assertEqual([item['params'] for item in told()], [{}] * 5)

    def test_the_list_looks_again_at_eight_changed_repositories_in_all_whatever_folder_holds_them(self):
        """`folders/list` reads changed configurations once for every folder (`tools.git.looked_again`), with a
        `git` of the test's own that prints one remote and notes each start."""
        log = os.path.join(self.root, 'started')
        git = os.path.join(self.place('bin'), 'git')
        with open(git, 'w', encoding='utf-8') as stream:
            stream.write(f'#!/bin/sh\necho started >> {shlex.quote(log)}\n'
                         "printf 'remote.origin.url\\nhttps://example.invalid/now.git\\000'\n")
        os.chmod(git, 0o755)
        for folder in (self.work, self.other):
            made = self.engine.add_folder({'path': folder, 'trust': 'trusted'})
            kept = {}
            for number in range(5):
                dot = os.path.join(folder, f'r{number}', '.git')
                os.makedirs(dot)
                with open(os.path.join(dot, 'config'), 'w', encoding='utf-8') as config:
                    config.write('[core]\n')
                kept[dot] = {'keys': [], 'shown': [], 'config': 'as it was'}
            self.db.folders.set_repositories(int(made['id']), sorted(kept), kept)
        with patch.object(git_tool, 'program', return_value=git):
            listed = self.engine.list_folders()['folders']
        with open(log, encoding='utf-8') as stream:
            self.assertEqual(len(stream.read().splitlines()), git_tool.LOOK_MOST)
        found = [entry for folder in listed for entry in folder['remotes']]
        self.assertEqual(len(found), 10)
        self.assertEqual(sum(1 for entry in found if entry.get('notLooked')), 2)
        self.assertEqual([entry['now'] for entry in found if 'now' in entry],
                         [[{'name': 'origin', 'address': 'https://example.invalid/now.git'}]] * 8)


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
