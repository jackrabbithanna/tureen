"""A granted folder in the Flatpak (step 7, WP-186), in folders the test made under a temporary folder, with
`flatpak.FLATPAK_INFO` faked. A folder of the test's own stands for the document portal's mount (`flatpak.doc_mounts`
faked): a folder "chosen in the file dialog" lies in it, and its real path is a path elsewhere that does not exist for
the process, as in the Flatpak (`flatpak.host_path` faked to give it). The portal's attribute and the bus are never
touched.

As data: the mapping between a real path and the path opened, both ways, by whole parts, with the escapes refused (a
`..` out, a link inside pointing out, another document's path, a real path no grant maps), two grants and one inside
another, and natively nothing; the three places a folder can be (`flatpak.place`) with the facts faked, the portal's
mount from the environment and the mounts, the real path from the attribute, a read-only mount; each place's words
(the record's, the picker's, the question's, the refusal's, the prompt's within its limit).

Through the engine: `folders/add` given the dialog's path keeps both paths and answers the real one, a folder whose
real path cannot be read is kept under the path as seen with words that say so, a folder seen through a permission
and one whose permission is read-only; natively a record is as it was. Through a New Agent's scripted run in a folder
of the file dialog: the file tools read, write and edit through the mapping, and nothing the model, the record or the
history holds names the path opened; `shell` is refused in words before the portal is asked. In a folder seen
through a permission a command runs through the portal (faked), read-only where the permission is. `tureen run
--folder` takes the real path and the path seen the same way (`cli.folders.read` here; the whole command in
`test_cli_agent`). Every command is harmless and ends by itself."""
import json
import os
import tempfile
import unittest
from unittest import mock

from src import flatpak
from src.agent import loop
from src.agent.loop import folder_rules
from src.cli import folders as cli_folders
from src.context import estimate_tokens
from src.diagrams import files as pictures
from src.engine import records as rec
from src.engine.errors import FolderRefusedError
from src.tools import os_shell, os_write, paths, portal, runner
from test_agent_folders import FolderCase
from test_chat_run import answering, call, done, piece
from test_new_agent import FLATPAK_MODE, NewAgentCase

APP = 'io.github.jackrabbithanna.Tureen'


def write(path, text='x'):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, 'w', encoding='utf-8') as file:
        file.write(text)


class Portal:
    """The document portal faked for one test (see the module): `doc`, the folder that stands for its mount; `real`,
    the folder that stands for the real places, never made; `hosts`, each document's path and its real one."""

    def __init__(self, case, root):
        self.doc = os.path.join(root, 'doc')
        self.real = os.path.join(root, 'host')
        os.makedirs(self.doc)
        self.hosts: dict = {}
        info = os.path.join(root, 'flatpak-info')
        write(info, f'[Application]\nname={APP}\n')
        for patcher in (mock.patch.object(flatpak, 'FLATPAK_INFO', info),
                        mock.patch.object(flatpak, 'doc_mounts', return_value=(self.doc,)),
                        mock.patch.object(flatpak, 'host_path', side_effect=self.host_path)):
            patcher.start()
            case.addCleanup(patcher.stop)
        case.addCleanup(paths.set_views, ())

    def document(self, doc_id, name, known=True):
        """A folder chosen in the file dialog: (its path opened, its real path), the real one not made."""
        seen, real = os.path.join(self.doc, doc_id, name), os.path.join(self.real, name)
        os.makedirs(seen)
        if known:
            self.hosts[seen] = real
        return seen, real

    def host_path(self, opened):
        for seen, real in self.hosts.items():
            if paths.within(opened, seen):
                return real + opened[len(seen):]
        return None


class MappingTests(unittest.TestCase):
    """`flatpak.to_seen`, `flatpak.to_real` and `tools.paths` with the table set."""

    VIEWS = (('/home/u/proj', '/run/flatpak/doc/AB/proj'), ('/home/u/proj/sub', '/run/flatpak/doc/CD/sub'),
             ('/srv/data', '/run/flatpak/doc/EF/data'))

    def setUp(self):
        self.addCleanup(paths.set_views, ())

    def test_both_ways_by_whole_parts_the_deepest_grant_first(self):
        for real, seen in (('/home/u/proj', '/run/flatpak/doc/AB/proj'),
                           ('/home/u/proj/a/b.txt', '/run/flatpak/doc/AB/proj/a/b.txt'),
                           ('/home/u/proj/sub', '/run/flatpak/doc/CD/sub'),
                           ('/home/u/proj/sub/x', '/run/flatpak/doc/CD/sub/x'),
                           ('/srv/data/y', '/run/flatpak/doc/EF/data/y')):
            with self.subTest(real=real):
                self.assertEqual(flatpak.to_seen(real, self.VIEWS), seen)
                self.assertEqual(flatpak.to_real(seen, self.VIEWS), real)
        # Normalised, then by parts: never by the text's prefix.
        self.assertEqual(flatpak.to_seen('/home/u//proj/./c', self.VIEWS), '/run/flatpak/doc/AB/proj/c')
        for given in ('/home/u/projx/a', '/home/u/pro', '/home/u', '/home/u/proj/../x', 'proj/a', '/srv/database'):
            with self.subTest(given=given):
                self.assertEqual(flatpak.to_seen(given, self.VIEWS), given)
        for given in ('/run/flatpak/doc/AB', '/run/flatpak/doc/ABC/proj', '/run/flatpak/doc/GH/other/z'):
            with self.subTest(given=given):
                self.assertEqual(flatpak.to_real(given, self.VIEWS), given)

    def test_natively_nothing_is_mapped(self):
        for given in ('/home/u/proj', '/home/u//proj/./a/../b', 'relative', '/run/flatpak/doc/AB/proj'):
            with self.subTest(given=given):
                self.assertEqual(flatpak.to_seen(given, ()), given)
                self.assertEqual(flatpak.to_real(given, ()), given)
                self.assertEqual((paths.seen(given), paths.real(given)), (given, given))
        self.assertEqual(paths.resolve('a/../b', '/w'), os.path.realpath('/w/b'))

    def test_a_path_given_real_or_seen_is_the_same_real_one_and_nothing_escapes(self):
        temp = tempfile.TemporaryDirectory(prefix='tureen-flatpak-folders-')
        self.addCleanup(temp.cleanup)
        root = os.path.realpath(temp.name)
        seen, real = os.path.join(root, 'doc', 'AB', 'proj'), os.path.join(root, 'host', 'proj')
        write(os.path.join(seen, 'a.txt'), 'inside')
        write(os.path.join(root, 'secret', 'f'), 'outside')
        write(os.path.join(root, 'doc', 'CD', 'other', 'y'), 'another document')
        os.symlink(os.path.join(root, 'secret'), os.path.join(seen, 'out'))
        os.symlink(os.path.join(root, 'doc', 'CD', 'other'), os.path.join(seen, 'other'))
        os.symlink('a.txt', os.path.join(seen, 'same'))
        paths.set_views([(real, seen)])
        folders = paths.Folders(real, (paths.Grant(real, 'ask', 1),), ())
        for given in ('a.txt', os.path.join(real, 'a.txt'), os.path.join(seen, 'a.txt'), 'same', './x/../a.txt'):
            with self.subTest(given=given):
                found = folders.where(given)
                self.assertEqual((found.path, found.inside), (os.path.join(real, 'a.txt'), True))
        for given, path in (('../x', os.path.join(root, 'host', 'x')),
                            (os.path.join(real, '..', '..', 'secret', 'f'), os.path.join(root, 'secret', 'f')),
                            ('out/f', os.path.join(root, 'secret', 'f')),
                            ('other/y', os.path.join(root, 'doc', 'CD', 'other', 'y')),
                            (os.path.join(root, 'doc', 'CD', 'other', 'y'), os.path.join(root, 'doc', 'CD', 'other', 'y')),
                            (os.path.join(root, 'host', 'projx', 'a'), os.path.join(root, 'host', 'projx', 'a'))):
            with self.subTest(given=given):
                found = folders.where(given)
                self.assertEqual((found.path, found.inside), (path, False))
        self.assertFalse(os.path.exists(real))
        fd = paths.open_checked(os.path.join(real, 'a.txt'))
        try:
            self.assertEqual(os.read(fd, 100), b'inside')
        finally:
            os.close(fd)
        with self.assertRaises(paths.PathChanged):
            paths.open_checked(os.path.join(real, 'same'))  # a link in the folder is never opened through

    def test_two_grants_and_one_inside_another_each_by_its_own_document(self):
        temp = tempfile.TemporaryDirectory(prefix='tureen-flatpak-folders-')
        self.addCleanup(temp.cleanup)
        root = os.path.realpath(temp.name)
        outer, inner, other = (os.path.join(root, 'doc', doc, name) for doc, name in
                               (('AB', 'proj'), ('CD', 'sub'), ('EF', 'docs')))
        for folder in (outer, inner, other):
            os.makedirs(folder)
        real = os.path.join(root, 'host', 'proj')
        paths.set_views([(real, outer), (os.path.join(real, 'sub'), inner), ('/elsewhere/docs', other)])
        grants = (paths.Grant(real, 'ask', 1), paths.Grant(os.path.join(real, 'sub'), 'read_only', 2),
                  paths.Grant('/elsewhere/docs', 'trusted', 3))
        folders = paths.run_folders(os.path.join(outer), ['/elsewhere/docs'], grants)
        self.assertEqual(folders.working, real)
        self.assertEqual([grant.path for grant in folders.granted], [real, os.path.join(real, 'sub'), '/elsewhere/docs'])
        self.assertEqual(folders.where('sub/n.txt').trust, 'read_only')
        self.assertEqual(folders.where('m.txt').trust, 'ask')
        self.assertEqual(folders.where(os.path.join(other, 'z')).path, '/elsewhere/docs/z')
        self.assertEqual(paths.seen(os.path.join(real, 'sub', 'n.txt')), os.path.join(inner, 'n.txt'))


class PlaceTests(unittest.TestCase):
    """Where a folder lies, and the facts it is told by, faked."""

    def test_the_portal_s_mount_from_the_environment_and_the_mounts(self):
        info = ('36 35 0:40 / /run/flatpak/doc rw,nosuid,nodev,relatime - fuse.portal portal rw,user_id=1000\n'
                '37 35 0:41 / /tmp/granted rw,nosuid,nodev shared:4 - tmpfs tmpfs rw\n'
                '38 35 0:42 / /media/my\\040disk rw - fuse.portal portal rw\n')
        found = flatpak.doc_mounts({'XDG_RUNTIME_DIR': '/run/user/1000'}, info)
        self.assertEqual(found[0], '/run/user/1000/doc')
        self.assertIn('/run/flatpak/doc', found)
        self.assertIn('/media/my disk', found)
        self.assertNotIn('/tmp/granted', found)
        self.assertEqual(flatpak.doc_mounts({}, ''), ())

    def test_the_three_places(self):
        mounts = ('/run/user/1000/doc', '/run/flatpak/doc')
        space = '/home/u/.var/app/x/data/tureen/workspaces/default'
        self.assertEqual(flatpak.place(space, space, mounts), flatpak.WORKSPACE)
        self.assertEqual(flatpak.place(space + '/in', space, mounts), flatpak.WORKSPACE)
        self.assertEqual(flatpak.place('/run/flatpak/doc/AB/proj', space, mounts), flatpak.DIALOG)
        self.assertEqual(flatpak.place('/run/user/1000/doc/AB/proj', None, mounts), flatpak.DIALOG)
        self.assertEqual(flatpak.place('/run/flatpak/docs/x', None, mounts), flatpak.PERMISSION)
        self.assertEqual(flatpak.place('/home/u/project', space, mounts), flatpak.PERMISSION)

    def test_the_real_path_from_the_portal_s_attribute(self):
        for raw, found in ((b'/home/u/proj\0', '/home/u/proj'), (b'/home/u/a b/c', '/home/u/a b/c'),
                           (b'relative', None), (b'', None)):
            with self.subTest(raw=raw), mock.patch.object(os, 'getxattr', return_value=raw) as asked:
                self.assertEqual(flatpak.host_path('/run/flatpak/doc/AB/proj'), found)
            self.assertEqual(asked.call_args.args, ('/run/flatpak/doc/AB/proj', flatpak.HOST_PATH))
        with mock.patch.object(os, 'getxattr', side_effect=OSError(61, 'No data available')):
            self.assertIsNone(flatpak.host_path('/run/flatpak/doc/AB/proj'))

    def test_a_read_only_mount(self):
        class Found:
            def __init__(self, flag):
                self.f_flag = flag
        with mock.patch.object(os, 'statvfs', return_value=Found(os.ST_RDONLY | os.ST_NOSUID)):
            self.assertTrue(flatpak.read_only('/granted'))
        with mock.patch.object(os, 'statvfs', return_value=Found(os.ST_NOSUID)):
            self.assertFalse(flatpak.read_only('/granted'))
        with mock.patch.object(os, 'statvfs', side_effect=FileNotFoundError()):
            self.assertFalse(flatpak.read_only('/gone'))


class WordsTests(unittest.TestCase):
    """Each place's words."""

    def setUp(self):
        temp = tempfile.TemporaryDirectory(prefix='tureen-flatpak-folders-')
        self.addCleanup(temp.cleanup)
        self.root = os.path.realpath(temp.name)
        self.portal = Portal(self, self.root)
        self.seen, self.real = self.portal.document('AB', 'proj')
        paths.set_views([(self.real, self.seen)])

    def test_a_folder_of_the_file_dialog_says_there_is_no_shell_and_what_would_give_one(self):
        said = flatpak.dialog_words(self.real, {'FLATPAK_ID': APP})
        print('\nThe file dialog\'s folder:', said)
        self.assertIn('it was chosen in the file dialog', said)
        self.assertIn('The file tools work here.', said)
        self.assertIn(f'flatpak override --user --filesystem={self.real} {APP}', said)
        self.assertIn('Or work in the workspace.', said)
        unknown = flatpak.dialog_words(None, {})
        self.assertIn('Its real place on this computer is not known', unknown)
        self.assertIn(f'flatpak override --user --filesystem=FOLDER {APP}', unknown)
        self.assertEqual(flatpak.override_command('/home/u/my proj', {'FLATPAK_ID': 'x.y'}),
                         "flatpak override --user --filesystem='/home/u/my proj' x.y")
        refused = os_shell.dialog_refused(self.real)
        self.assertIn(f'Commands cannot run in {self.real}: it was chosen in the file dialog', refused)
        self.assertIn(f'--filesystem={self.real} ', refused)
        self.assertNotIn(self.seen, refused)
        self.assertIn('--filesystem=FOLDER', os_shell.dialog_refused(os.path.join(self.portal.doc, 'ZZ', 'q')))

    def test_a_folder_seen_through_a_permission_says_where_commands_run_and_a_read_only_one_says_so(self):
        self.assertIn('Commands here run in the Flatpak’s sandbox', flatpak.permission_words(False))
        self.assertNotIn('read-only', flatpak.permission_words(False))
        self.assertIn('Tureen’s permission for this folder is read-only', flatpak.permission_words(True))
        self.assertIn('In a folder chosen in the file dialog there is no shell.', portal.contained_words())
        self.assertIn('Nothing of the command ran', portal.dropped_words('/srv/x'))

    def test_the_prompt_says_there_is_no_shell_in_a_working_folder_of_the_file_dialog_within_its_limit(self):
        other = os.path.join(self.root, 'other')
        os.makedirs(other)
        for network in (False, True):
            folders = paths.Folders(self.real, (paths.Grant(self.real, 'ask', 1, network),
                                                paths.Grant(other, 'read_only', 2)), ())
            made = folder_rules(folders, FLATPAK_MODE)
            print(f'\nThe Flatpak\'s rules in a folder of the file dialog, network {network}: '
                  f'{estimate_tokens(made)} tokens')
            self.assertLess(estimate_tokens(made), 330)
            self.assertIn(loop.NO_SHELL_DIALOG, made)
            self.assertIn(f'Your working folder is {self.real};', made)
            self.assertNotIn(self.seen, made)
            self.assertNotIn('shell runs', made)
            self.assertIn(loop.GUARDED, made)
            self.assertIn(loop.NO_GIT, made)
            for word in ('secret', 'credential', 'api_key', 'hostname', 'http://'):
                self.assertNotIn(word, made.lower())
        permitted = folder_rules(paths.Folders(other, (paths.Grant(other, 'ask', 2),), ()), FLATPAK_MODE)
        print(f'\nThe Flatpak\'s rules in a folder of a permission: {estimate_tokens(permitted)} tokens')
        self.assertNotIn(loop.NO_SHELL_DIALOG, permitted)
        self.assertIn('in the Flatpak\'s sandbox, which has only sh', permitted)


class StoreTests(FolderCase):
    """`folders/add` and the record, through the engine."""

    def setUp(self):
        super().setUp()
        self.portal = Portal(self, self.root)
        self.seen, self.real = self.portal.document('AB', 'proj')

    def test_the_dialog_s_path_is_kept_with_its_real_one_and_every_answer_names_the_real_one(self):
        made = self.engine.add_folder({'path': self.seen, 'shown': self.real, 'trust': 'ask'})
        self.assertEqual((made['path'], made['seen'], made['place']), (self.real, self.seen, flatpak.DIALOG))
        self.assertEqual(made['placeSentence'], flatpak.dialog_words(self.real))
        self.assertEqual(self.engine.list_folders()['folders'], [made])
        self.assertEqual(paths.views(), ((self.real, self.seen),))
        row = self.db.folders.get(int(made['id']))
        self.assertEqual((row['path'], row['seen']), (self.real, self.seen))
        for given in (self.seen, self.real):
            with self.subTest(given=given), self.assertRaises(FolderRefusedError) as refused:
                self.engine.add_folder({'path': given})
            self.assertEqual(refused.exception.data['reason'], 'taken')
            self.assertIn(f'{self.real} is already granted.', str(refused.exception))
        with self.assertRaises(FolderRefusedError) as refused:  # shown a path it does not lead to
            other, _real = self.portal.document('CD', 'other')
            self.engine.add_folder({'path': other, 'shown': self.real})
        self.assertEqual(refused.exception.data['reason'], 'moved')
        self.assertEqual(self.engine.remove_folder({'id': made['id']}), {'removed': True})
        self.assertEqual(paths.views(), ())

    def test_with_host_access_the_list_fits_its_schema_and_each_dialog_folder_says_where_commands_run(self):
        from src.engine import own
        from src.tools import contain, host
        facts = host.Facts(snap=True, python=True, git=(2, 43, 0), landlock=6, documents=5)
        made = self.engine.add_folder({'path': self.seen, 'shown': self.real, 'trust': 'ask'})
        unknown, _real = self.portal.document('EF', 'unknown', known=False)
        self.engine.add_folder({'path': unknown, 'shown': unknown})
        for documents in (5, 4):
            with self.subTest(documents=documents):
                self.runtime.engine.containment = contain.Check(
                    contain.CONTAINED, sentence=host.sentence(facts), landlock=6, kind=contain.HOST,
                    facts=facts._replace(documents=documents))
                listed = self.engine.list_folders()
                self.assertIsNone(own.violation('folders/list#result', listed))
                own.result('folders/list', listed)
                self.assertEqual(listed['containment']['kind'], 'host')
                said = {folder['path']: folder['placeSentence'] for folder in listed['folders']}
                if documents == 5:
                    self.assertIn('commands run in it at its real place', said[made['path']])
                else:
                    self.assertIn('document portal is too old', said[made['path']])
                self.assertIn('its real place on this computer is not known' if documents == 5
                              else 'document portal is too old', said[unknown])
        self.runtime.engine.containment = None

    def test_a_folder_whose_real_path_cannot_be_read_is_kept_under_the_path_seen_and_says_so(self):
        seen, _real = self.portal.document('EF', 'unknown', known=False)
        made = self.engine.add_folder({'path': seen, 'shown': seen})
        self.assertEqual((made['path'], made['place']), (seen, flatpak.DIALOG))
        self.assertNotIn('seen', made)
        self.assertIn('Its real place on this computer is not known', made['placeSentence'])
        self.assertEqual(paths.views(), ())

    def test_a_folder_seen_through_a_permission_and_one_given_read_only(self):
        self.runtime.engine.containment = FLATPAK_MODE
        made = self.engine.add_folder({'path': self.work})
        self.assertEqual((made['path'], made['place'], made['placeSentence']),
                         (self.work, flatpak.PERMISSION, flatpak.permission_words(False)))
        self.assertNotIn('seen', made)
        with mock.patch.object(flatpak, 'read_only', side_effect=lambda path: path == self.work):
            self.assertEqual(self.engine.list_folders()['folders'][0]['placeSentence'],
                             flatpak.permission_words(True))
            self.assertEqual([grant.trust for grant in self.db.folders.grants()], ['read_only'])
            self.assertEqual(self.db.folders.get(int(made['id']))['trust'], 'ask')  # the row is as granted
        self.runtime.engine.containment = None
        self.assertEqual(self.engine.list_folders()['folders'][0]['placeSentence'], '')

    def test_natively_a_record_and_a_row_are_as_they_were(self):
        with mock.patch.object(flatpak, 'FLATPAK_INFO', os.path.join(self.root, 'none')):
            made = self.engine.add_folder({'path': self.work})
            for key in ('seen', 'place', 'placeSentence'):
                self.assertNotIn(key, made)
            self.assertNotIn('seen', self.db.folders.get(int(made['id'])))
            self.assertEqual(paths.views(), ())


class RunTests(NewAgentCase):
    """A New Agent's scripted run in the Flatpak (see the module), the portal's `run` faked to run the command here."""

    def setUp(self):
        super().setUp()
        self.portal = Portal(self, self.root)
        self.seen, self.real = self.portal.document('AB', 'proj')
        write(os.path.join(self.seen, 'notes.txt'), 'one\ntwo\nthree\n')
        self.db.folders.add(self.seen, trust='trusted', shown=self.real)
        self.ported: list = []

        def ported(command, folder, **given):
            self.ported.append({'command': command, 'folder': folder, 'writable': list(given['writable']),
                                'read_only': list(given['read_only'])})
            return runner.run(command, folder, cwd=given['cwd'], form=runner.Form(('/bin/sh', '-c'), given['where']),
                              seconds=given['seconds'], variables=given['variables'], hidden=given['hidden'],
                              cancel=given['cancel'], progress=given['progress'], store=given['store'],
                              started=given['started'])
        patcher = mock.patch.object(portal, 'run', side_effect=ported)
        patcher.start()
        self.addCleanup(patcher.stop)
        self.mode(FLATPAK_MODE)

    def everything(self, task_id) -> str:
        """All the run's events and every request the model was sent, as text."""
        return json.dumps([event for _seq, event in self.stored(task_id)], ensure_ascii=False, default=str) \
            + json.dumps(self.calls, ensure_ascii=False, default=str)

    def test_the_file_tools_work_through_the_mapping_and_nothing_names_the_path_opened(self):
        task = self.new_agent(
            [piece(calls=[call('read', path='notes.txt'), call('ls', path='.'),
                          call('write', path='made/new.txt', content='fresh\n'),
                          call('edit', path=os.path.join(self.real, 'notes.txt'), old_text='two', new_text='TWO'),
                          call('grep', pattern='TWO', paths=[self.real]),
                          call('read', path='note.txt'),
                          call('read', path=os.path.join(self.seen, 'notes.txt')),
                          call('shell', command='cat notes.txt')]), done()],
            [piece('Done.'), done()], folder=self.real)
        self.assertEqual(task['status']['state'], rec.COMPLETED, self.results(task['id']))
        ended = self.ended(task['id'])
        self.assertEqual([found[1] for found in ended], ['ok'] * 5 + ['error', 'ok', 'error'], self.results(task['id']))
        found = self.results(task['id'])
        self.assertIn('one\ntwo\nthree', found[0])
        self.assertIn(f'{self.real}: 1 entry:\nnotes.txt', found[1])
        self.assertIn(f'{self.real}/notes.txt:2: TWO', found[4])
        self.assertIn(f'There is no file or folder {self.real}/note.txt. Close by: {self.real}/notes.txt', found[5])
        self.assertIn('one\nTWO\nthree', found[6])
        self.assertIn(f'Commands cannot run in {self.real}: it was chosen in the file dialog', found[7])
        self.assertEqual(self.ported, [])
        self.assertEqual(ended[7][2], 'risk')
        with open(os.path.join(self.seen, 'made', 'new.txt'), encoding='utf-8') as stream:
            self.assertEqual(stream.read(), 'fresh\n')
        with open(os.path.join(self.seen, 'notes.txt'), encoding='utf-8') as stream:
            self.assertEqual(stream.read(), 'one\nTWO\nthree\n')
        self.assertFalse(os.path.exists(self.portal.real))
        # The path opened is only where the model itself gave it, in its own call.
        self.assertNotIn(self.portal.doc, self.everything(task['id']).replace(os.path.join(self.seen, 'notes.txt'), ''))
        self.assertIn(loop.NO_SHELL_DIALOG, self.system())
        self.assertEqual(self.db.runs.get_run(task['id'])['request']['folder'], self.real)
        changes = self.engine.list_changes({'runId': task['id']})['changes']
        self.assertEqual(sorted(change['path'] for change in changes),
                         [os.path.join(self.real, 'made', 'new.txt'), os.path.join(self.real, 'notes.txt')])
        self.assertTrue(all(change['canRevert'] for change in changes))
        reverted = self.engine.revert_changes({'runId': task['id']})
        self.assertEqual(len(reverted['reverted']), 2, reverted)
        with open(os.path.join(self.seen, 'notes.txt'), encoding='utf-8') as stream:
            self.assertEqual(stream.read(), 'one\ntwo\nthree\n')
        self.assertFalse(os.path.exists(os.path.join(self.seen, 'made', 'new.txt')))

    def test_a_file_read_there_is_written_and_one_changed_since_is_refused_as_changed(self):
        picture = pictures.File(b'<svg/>', 10, 10)
        self.script += [answering(piece(calls=[each]), done()) for each in (
            call('read', path='notes.txt'), call('write', path='notes.txt', content='mine\n'),
            call('write', path='made/new.txt', content='a\n'), call('write', path='made/new.txt', content='b\n'),
            call('export_diagram', path='a.svg', source='flowchart TD\n  A --> B'),
            call('export_diagram', path='a.svg', source='flowchart TD\n  A --> B'))]

        def by_hand(_kwargs):
            write(os.path.join(self.seen, 'notes.txt'), 'by hand\n')
            return iter([piece(calls=[call('write', path='notes.txt', content='again\n')]), done()])

        def deleted(_kwargs):
            os.unlink(os.path.join(self.seen, 'made', 'new.txt'))
            return iter([piece(calls=[call('write', path='made/new.txt', content='c\n')]), done()])
        self.script += [by_hand, deleted]
        with mock.patch.object(os_write.ExportDiagram, '_drawn', return_value={'title': 'A'}), \
                mock.patch.object(pictures, 'made', return_value=picture):
            task = self.new_agent([piece('Done.'), done()], folder=self.real)
        self.assertEqual([ending for _name, ending, _code in self.ended(task['id'])], ['ok'] * 6 + ['error'] * 2,
                         self.results(task['id']))
        self.assertEqual(self.results(task['id'])[6:], [
            os_write.STALE_WORDS[why].format(path=os.path.join(self.real, *name))
            for why, name in ((os_write.CHANGED, ['notes.txt']), (os_write.DELETED, ['made', 'new.txt']))])
        with open(os.path.join(self.seen, 'notes.txt'), encoding='utf-8') as stream:
            self.assertEqual(stream.read(), 'by hand\n')

    def test_a_run_given_the_path_seen_works_under_the_real_one(self):
        task = self.new_agent([piece(calls=[call('read', path='notes.txt')]), done()], [piece('Read.'), done()],
                              folder=self.seen)
        self.assertEqual(self.ended(task['id']), [('read', 'ok', None)])
        self.assertIn(f'Your working folder is {self.real};', self.system())

    def test_a_folder_seen_through_a_permission_runs_commands_through_the_portal_read_only_where_it_is_given_so(self):
        self.write('notes.txt', 'one\ntwo\nthree\n')
        os.makedirs(os.path.join(self.work, '.git'))
        task = self.new_agent([piece(calls=[call('shell', command='cat notes.txt')]), done()],
                              [piece('Ran.'), done()], allowed_folders=[self.real])
        self.assertEqual(self.ended(task['id']), [('shell', 'ok', None)], self.results(task['id']))
        self.assertEqual(self.ported, [{'command': 'cat notes.txt', 'folder': self.work, 'writable': [self.work],
                                        'read_only': [os.path.join(self.work, '.git')]}])
        self.assertIn('in the Flatpak\'s sandbox, which has only sh', self.system())
        with mock.patch.object(flatpak, 'read_only', side_effect=lambda path: path == self.work):
            task = self.new_agent([piece(calls=[call('write', path='w.txt', content='no'),
                                                call('shell', command='cat notes.txt')]), done()],
                                  [piece('Ran.'), done()])
        found = self.results(task['id'])
        self.assertIn('is in a folder the user made read-only', found[0])
        self.assertFalse(os.path.exists(os.path.join(self.work, 'w.txt')))
        self.assertEqual(self.ported[-1]['writable'], [])
        self.assertEqual(self.ported[-1]['read_only'][0], self.work)


class CommandTests(unittest.TestCase):
    """`tureen run --folder` and `tools call --folder` take the real path and the path seen the same way."""

    def setUp(self):
        temp = tempfile.TemporaryDirectory(prefix='tureen-flatpak-folders-')
        self.addCleanup(temp.cleanup)
        self.root = os.path.realpath(temp.name)
        self.portal = Portal(self, self.root)
        self.seen, self.real = self.portal.document('AB', 'proj')

    def read(self, *given, listed=True):
        class Arguments:
            folder, allow_folder = given[0], list(given[1:])

        class Service:
            calls = 0

            def call(service, action):
                service.calls += 1
                return {'folders': [{'path': self.real, 'seen': self.seen, 'trust': 'ask'}] if listed else []}
        said: list = []

        class Output:
            def say(self, words):
                said.append(words)
        service = Service()
        return cli_folders.read(Arguments, Output(), service), said, service.calls

    def test_the_real_path_and_the_path_seen_are_one_folder(self):
        for given in (self.real, self.seen, os.path.join(self.seen, '.'), os.path.join(self.real, 'x', '..')):
            with self.subTest(given=given):
                chosen, said, calls = self.read(given)
                self.assertEqual((chosen, said, calls), (cli_folders.Chosen(self.real), [], 1))
        os.makedirs(os.path.join(self.seen, 'sub'))
        chosen, _said, _calls = self.read(os.path.join(self.real, 'sub'), self.seen)
        self.assertEqual(chosen, cli_folders.Chosen(os.path.join(self.real, 'sub'), (self.real,)))
        chosen, said, _calls = self.read(os.path.join(self.real, 'gone'))
        self.assertEqual((chosen, said), (None, [f'There is no folder at {os.path.join(self.real, "gone")}.']))
        # Not granted in Tureen, the real path is not there to see.
        chosen, said, _calls = self.read(self.real, listed=False)
        self.assertIsNone(chosen)

    def test_natively_the_list_is_not_read(self):
        with mock.patch.object(flatpak, 'FLATPAK_INFO', os.path.join(self.root, 'none')):
            chosen, said, calls = self.read(self.seen)
        self.assertEqual((chosen, calls), (cli_folders.Chosen(self.seen), 0))


if __name__ == '__main__':
    unittest.main()
