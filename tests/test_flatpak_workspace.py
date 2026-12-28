"""The Flatpak's workspace (step 7, WP-185, `tools.workspace` and the engine's `workspace/*`), in folders the test made
under a temporary folder: its list bounded, links neither listed nor followed; the export of its regular files into a
chosen folder, its folders made, links and other entries left out and named, nothing written through a link, and each
refusal in words before anything is copied (a file there already unless asked to replace, a file where a folder is,
too many, too large, no folder, the workspace itself); and through the engine, with `flatpak.FLATPAK_INFO` faked:
`folders/list` names it, `folders/add` makes and grants it, `workspace/files` and `workspace/export` work, and
natively there is none and both are refused."""
import os
import tempfile
import unittest
from unittest import mock

from src import flatpak
from src.engine.errors import FolderRefusedError, UnsupportedOperationError
from src.tools import paths, workspace
from test_agent_folders import FolderCase


def write(path, text='x'):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, 'w', encoding='utf-8') as file:
        file.write(text)


class Made(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory(prefix='tureen-workspace-')
        self.addCleanup(temp.cleanup)
        self.root = os.path.realpath(temp.name)
        self.data = os.path.join(self.root, 'data')
        self.space = workspace.make(self.data)
        self.target = os.path.join(self.root, 'chosen')
        os.makedirs(self.target)
        self.outside = os.path.join(self.root, 'outside.txt')
        write(self.outside, 'not to be read')
        write(os.path.join(self.space, 'a.txt'), 'one')
        write(os.path.join(self.space, 'src', 'b.py'), 'two two')
        os.symlink(self.outside, os.path.join(self.space, 'link.txt'))
        os.symlink(self.root, os.path.join(self.space, 'up'))


class ListTests(Made):
    def test_it_is_made_in_the_data_folder_private_and_kept(self):
        self.assertEqual(self.space, os.path.join(self.data, 'workspaces', 'default'))
        self.assertEqual(os.stat(self.space).st_mode & 0o777, 0o700)
        self.assertEqual(workspace.make(self.data), self.space)

    def test_its_files_by_path_with_sizes_links_left_out(self):
        self.assertEqual(workspace.files(self.space), {'files': [{'path': 'a.txt', 'size': 3},
                                                                 {'path': 'src/b.py', 'size': 7}], 'more': False})

    def test_the_list_is_bounded_and_shows_the_first_paths_in_order(self):
        for number in range(6):
            write(os.path.join(self.space, 'many', f'{number}.txt'))
        write(os.path.join(self.space, 'zz.txt'))
        found = workspace.files(self.space, most=3)
        self.assertEqual(([item['path'] for item in found['files']], found['more']),
                         (['a.txt', 'many/0.txt', 'many/1.txt'], True))
        self.assertEqual(workspace.files(os.path.join(self.root, 'none')), {'files': [], 'more': False})


class ExportTests(Made):
    def test_its_files_are_copied_its_folders_made_and_links_left_out_and_named(self):
        found = workspace.export(self.space, self.target)
        self.assertEqual(found, {'copied': ['a.txt', 'src/b.py'], 'leftOut': ['link.txt', 'up'], 'bytes': 10,
                                 'cut': []})
        with open(os.path.join(self.target, 'src', 'b.py'), encoding='utf-8') as file:
            self.assertEqual(file.read(), 'two two')
        self.assertEqual(sorted(os.listdir(self.target)), ['a.txt', 'src'])
        self.assertEqual(workspace.exported_words(found, self.target),
                         f'Files exported to {self.target}: 2. Left out, as they are not files: link.txt, up.')

    def test_a_file_there_already_is_refused_unless_asked_and_then_replaced(self):
        write(os.path.join(self.target, 'a.txt'), 'mine')
        with self.assertRaises(workspace.Refused) as refused:
            workspace.export(self.space, self.target)
        self.assertEqual((refused.exception.reason, refused.exception.named), (workspace.EXISTS, ('a.txt',)))
        self.assertEqual(str(refused.exception),
                         'Nothing was exported: the folder chosen has these files already: a.txt.')
        self.assertFalse(os.path.exists(os.path.join(self.target, 'src')))
        workspace.export(self.space, self.target, overwrite=True)
        with open(os.path.join(self.target, 'a.txt'), encoding='utf-8') as file:
            self.assertEqual(file.read(), 'one')

    def test_nothing_is_written_through_a_link_in_the_chosen_folder_whatever_overwrite_says(self):
        elsewhere = os.path.join(self.root, 'elsewhere')
        os.makedirs(elsewhere)
        os.symlink(elsewhere, os.path.join(self.target, 'src'))
        os.symlink(self.outside, os.path.join(self.target, 'a.txt'))
        for overwrite in (False, True):
            with self.subTest(overwrite=overwrite), self.assertRaises(workspace.Refused) as refused:
                workspace.export(self.space, self.target, overwrite=overwrite)
            self.assertEqual(refused.exception.reason, workspace.UNFIT)
            self.assertEqual(set(refused.exception.named), {'a.txt', 'src'})
        self.assertEqual(os.listdir(elsewhere), [])
        with open(self.outside, encoding='utf-8') as file:
            self.assertEqual(file.read(), 'not to be read')

    def test_a_copy_that_fails_part_way_is_removed_but_never_a_file_that_was_there(self):
        real = os.write

        def failing(fd, data):
            if os.readlink(f'/proc/self/fd/{fd}').endswith('b.py'):
                raise OSError(28, 'No space left on device')
            return real(fd, data)
        with mock.patch.object(workspace.os, 'write', failing), self.assertRaises(OSError):
            workspace.export(self.space, self.target)
        self.assertEqual(sorted(os.listdir(os.path.join(self.target, 'src'))), [])
        write(os.path.join(self.target, 'src', 'b.py'), 'mine')
        with mock.patch.object(workspace.os, 'write', failing), self.assertRaises(OSError):
            workspace.export(self.space, self.target, overwrite=True)
        self.assertTrue(os.path.exists(os.path.join(self.target, 'src', 'b.py')))

    def test_too_many_too_large_no_folder_and_the_workspace_itself_are_refused(self):
        cases = (({'files_most': 1}, workspace.TOO_MANY, 'more files than the 1 exported at once: 2'),
                 ({'bytes_most': 5}, workspace.TOO_LARGE, 'more than the 0 MB exported at once'),
                 ({'target': os.path.join(self.root, 'none')}, workspace.MISSING, 'There is no folder at'),
                 ({'target': self.space}, workspace.UNFIT, 'cannot be exported into itself'),
                 ({'target': os.path.join(self.space, 'src')}, workspace.UNFIT, 'cannot be exported into itself'),
                 ({'target': self.data}, workspace.UNFIT, 'nor into a folder that holds it'))
        for given, reason, words in cases:
            given = {'target': self.target, **given}
            with self.subTest(given=given), self.assertRaises(workspace.Refused) as refused:
                workspace.export(self.space, **given)
            self.assertEqual(refused.exception.reason, reason)
            self.assertIn(words, str(refused.exception))
        self.assertEqual(os.listdir(self.target), [])


class EngineTests(FolderCase):
    """The engine's calls, in the Flatpak and natively."""

    def setUp(self):
        super().setUp()
        info = os.path.join(self.root, 'flatpak-info')
        write(info, '[Application]\nname=io.github.jackrabbithanna.Tureen\n')
        faked = mock.patch.object(flatpak, 'FLATPAK_INFO', info)
        faked.start()
        self.addCleanup(faked.stop)
        self.space = paths.workspace_of(self.db.folders.data)

    def test_it_is_named_made_as_it_is_granted_listed_and_exported(self):
        self.assertEqual(self.engine.list_folders(), {'folders': [], 'newTrust': 'trusted', 'workspace': self.space})
        self.assertFalse(os.path.exists(self.space))
        self.assertEqual(self.engine.workspace_files(), {'path': self.space, 'files': [], 'more': False})
        made = self.engine.add_folder({'path': self.space, 'trust': 'ask'})
        self.assertEqual(made['path'], self.space)
        self.assertTrue(os.path.isdir(self.space))
        write(os.path.join(self.space, 'out.txt'), 'made')
        self.assertEqual(self.engine.workspace_files()['files'], [{'path': 'out.txt', 'size': 4}])
        target = os.path.join(self.root, 'chosen')
        os.makedirs(target)
        found = self.engine.export_workspace({'folder': target})
        self.assertEqual(found['copied'], ['out.txt'])
        self.assertEqual(found['words'], f'Files exported to {target}: 1.')
        with self.assertRaises(FolderRefusedError) as refused:
            self.engine.export_workspace({'folder': target})
        self.assertEqual(refused.exception.data, {'reason': 'exists', 'paths': ['out.txt']})
        self.assertEqual(self.engine.export_workspace({'folder': target, 'overwrite': True})['copied'], ['out.txt'])

    def test_an_export_into_tureen_s_own_folders_is_refused(self):
        workspace.make(self.db.folders.data)
        write(os.path.join(self.space, 'out.txt'), 'made')
        logs = os.path.join(self.db.folders.data, 'logs')
        other = os.path.join(os.path.dirname(self.space), 'other')
        config = os.path.join(self.config, 'inner')
        for folder in (logs, other, config, self.db.folders.data):
            os.makedirs(folder, exist_ok=True)
            with self.subTest(folder=folder), self.assertRaises(FolderRefusedError) as refused:
                self.engine.export_workspace({'folder': folder})
            self.assertEqual(refused.exception.data['reason'], 'own')
            self.assertIn('among Tureen’s own folders', str(refused.exception))
            self.assertEqual(os.listdir(folder) if folder != self.db.folders.data else [], [])

    def test_nothing_else_of_the_data_folder_may_be_granted(self):
        workspace.make(self.db.folders.data)
        for path in (self.db.folders.data, os.path.dirname(self.space)):
            with self.subTest(path=path), self.assertRaises(FolderRefusedError) as refused:
                self.engine.add_folder({'path': path})
            self.assertEqual(refused.exception.data['reason'], 'own')
        inside = os.path.join(self.space, 'inner')
        os.makedirs(inside)
        with self.assertRaises(FolderRefusedError):
            self.engine.add_folder({'path': inside})

    def test_natively_there_is_none_and_its_calls_are_refused(self):
        with mock.patch.object(flatpak, 'FLATPAK_INFO', os.path.join(self.root, 'none')):
            self.assertNotIn('workspace', self.engine.list_folders())
            for call in (lambda: self.engine.workspace_files(), lambda: self.engine.export_workspace({'folder': '/'})):
                with self.assertRaises(UnsupportedOperationError):
                    call()
            workspace.make(self.db.folders.data)
            with self.assertRaises(FolderRefusedError) as refused:
                self.engine.add_folder({'path': self.space})
            self.assertEqual(refused.exception.data['reason'], 'own')


if __name__ == '__main__':
    unittest.main()
