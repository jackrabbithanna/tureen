"""How a skill's folder leaves the library (step 13, WP-306, `skills.trash`): what is an entry of the library's own folder
and what is not, a deletion that checks it again and removes nothing of anything else, its bounds, and that a link goes as
the link it is. Everything is under a temporary folder.

**One test alone calls the desktop library's own trash,** in a child process whose home folder and every XDG folder are that
temporary folder's, which also holds what is trashed: the trash of a file on the home folder's file system is
`XDG_DATA_HOME/Trash`. In a Flatpak's sandbox, the suite's own runner among them, the library would ask a portal instead,
so it is skipped there."""
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from skill_kit import write_skill
from src.skills import trash

ROOT = Path(__file__).resolve().parents[1]
CHILD = '''
import json, sys
from src.skills import trash
entry = trash.own_entry(sys.argv[1], sys.argv[2])
try:
    trash.to_trash(entry)
    print(json.dumps({'refused': None, 'unsupported': False}))
except trash.NoTrash as exc:
    print(json.dumps({'refused': str(exc), 'unsupported': exc.unsupported}))
'''


class TrashCase(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory(prefix='tureen-skill-trash-')
        self.addCleanup(temp.cleanup)
        self.root = os.path.realpath(temp.name)
        self.library = os.path.join(self.root, 'data', 'skills')
        self.far = os.path.join(self.root, 'far')
        self.sums = str(self.skill(self.library, 'sums'))
        self.other = str(self.skill(self.far, 'other'))

    @staticmethod
    def skill(parent, name):
        return write_skill(parent, name, {'name': name, 'description': 'Adds.'}, 'Add.\n')

    def names(self):
        return sorted(str(path.relative_to(self.root)) for path in Path(self.root).rglob('*'))


class DeleteTests(TrashCase):
    def test_nothing_goes_but_an_entry_of_the_library_s_own_folder(self):
        os.symlink(self.far, os.path.join(self.library, 'out'))
        self.skill(os.path.join(self.library, 'group'), 'inner')
        before = self.names()
        # Should the check fail, what removes is not there to remove anything.
        removing = [self.enterContext(patch.object(module, name)) for module, name in (
            (trash.shutil, 'rmtree'), (trash.os, 'unlink'))]
        for entry in (self.other, self.far, self.library, os.path.dirname(self.library), '/', '', 'sums', '.',
                      os.path.join(self.library, '..', 'skills', 'sums'), os.path.join(self.library, '..'),
                      os.path.join(self.library, '.'), self.library + '/sums/', self.library + '//sums',
                      os.path.join(self.library, 'out', 'other'), os.path.join(self.library, 'group', 'inner'),
                      os.path.join(self.library, '..', '..', 'far', 'other')):
            for remove in (trash.delete, trash.unlink):
                with self.subTest(entry=entry, remove=remove), self.assertRaises(trash.NotOwn):
                    remove(self.library, entry)
        for called in removing:
            called.assert_not_called()
        self.assertEqual(self.names(), before)

    def test_an_entry_goes_whole_and_a_link_as_the_link_it_is(self):
        os.makedirs(os.path.join(self.sums, 'a', 'b'))
        os.symlink(self.far, os.path.join(self.sums, 'a', 'far'))
        os.symlink(self.far, os.path.join(self.library, 'link'))
        os.symlink('nowhere', os.path.join(self.library, 'broken'))
        for name in ('sums', 'link', 'broken'):
            trash.delete(self.library, os.path.join(self.library, name))
        self.assertEqual(self.names(), ['data', 'data/skills', 'far', 'far/other', 'far/other/SKILL.md'])

    def test_a_library_reached_by_a_link_gives_its_real_folder_s_entry(self):
        link = os.path.join(self.root, 'link')
        os.symlink(self.library, link)
        self.assertEqual(trash.own_entry(link, os.path.join(link, 'sums')), self.sums)
        self.assertIsNone(trash.own_entry(os.path.join(self.root, 'none'), os.path.join(self.root, 'none', 'sums')))
        with self.assertRaises(trash.NotOwn):
            trash.delete(link, os.path.join(link, 'sums'))  # only what `own_entry` gave
        trash.delete(link, self.sums)
        self.assertFalse(os.path.exists(self.sums))

    def test_past_a_bound_nothing_goes(self):
        folder = os.path.join(self.sums, 'a', 'b', 'c')
        os.makedirs(folder)
        before = self.names()
        for bound, most in (('NAMES_MOST', 3), ('DEEPEST', 3)):
            with self.subTest(bound=bound), patch.object(trash, bound, most), self.assertRaises(trash.TooMuch):
                trash.delete(self.library, self.sums)
            self.assertEqual(self.names(), before)
        with patch.object(trash, 'NAMES_MOST', 4), patch.object(trash, 'DEEPEST', 4):
            trash.delete(self.library, self.sums)
        self.assertFalse(os.path.exists(self.sums))


    def test_what_is_mounted_at_the_entry_or_in_it_is_refused_and_nothing_goes(self):
        inner = os.path.join(self.sums, 'a')
        os.mkdir(inner)
        before, real = self.names(), os.lstat
        for mounted in (self.sums, inner):
            def lstat(path, *args, **more):
                found = real(path, *args, **more)
                return SimpleNamespace(st_mode=found.st_mode, st_dev=found.st_dev + (path == mounted))
            with self.subTest(mounted=mounted), patch.object(trash.shutil, 'rmtree') as removed, \
                    patch.object(trash.os, 'lstat', lstat), self.assertRaises(trash.TooMuch):
                trash.delete(self.library, self.sums)
            removed.assert_not_called()
        self.assertEqual(self.names(), before)

    def test_unlink_takes_a_link_alone_and_a_failed_deletion_says_it_had_begun(self):
        link = os.path.join(self.library, 'link')
        os.symlink(self.far, link)
        self.assertEqual((trash.unlink(self.library, self.sums), trash.unlink(self.library, link)), (False, True))
        self.assertEqual((os.path.lexists(link), os.path.exists(self.other), os.path.exists(self.sums)),
                         (False, True, True))
        with patch.object(trash.shutil, 'rmtree', side_effect=PermissionError(13, 'Permission denied')), \
                self.assertRaisesRegex(trash.NotWhole, 'Permission denied'):
            trash.delete(self.library, self.sums)


class RealTests(TrashCase):
    @unittest.skipIf(os.path.exists('/.flatpak-info'), 'a sandbox, where the trash is a portal\'s')
    def test_the_desktop_s_trash_takes_the_folder(self):
        home = os.path.join(self.root, 'home')
        folders = {'HOME': home, **{name: os.path.join(home, part) for name, part in (
            ('XDG_DATA_HOME', 'data'), ('XDG_CONFIG_HOME', 'config'), ('XDG_CACHE_HOME', 'cache'),
            ('XDG_STATE_HOME', 'state'), ('XDG_RUNTIME_DIR', 'run'))}}
        for path in folders.values():
            os.makedirs(path, mode=0o700, exist_ok=True)
        library = os.path.join(folders['XDG_DATA_HOME'], 'tureen', 'skills')
        entry = str(self.skill(library, 'sums'))
        # Nothing of the desktop is named to the child: no bus, no display, no other data folder.
        given = {'PATH': os.environ.get('PATH', os.defpath), 'PYTHONPATH': os.pathsep.join(
            [str(ROOT), *filter(None, [os.environ.get('PYTHONPATH')])]), 'PYTHONDONTWRITEBYTECODE': '1',
            'DBUS_SESSION_BUS_ADDRESS': 'disabled:', 'GIO_USE_VFS': 'local', **folders}
        done = subprocess.run([sys.executable, '-c', CHILD, library, entry], cwd=ROOT, env=given, capture_output=True,
                              text=True, timeout=30)
        self.assertEqual(done.returncode, 0, done.stderr)
        answer = json.loads(done.stdout.splitlines()[-1])
        if answer['refused'] is not None:  # no trash on this file system, and nothing else: the folder is as it was
            self.assertTrue(answer['unsupported'], answer)
            self.assertTrue(os.path.exists(os.path.join(entry, 'SKILL.md')))
            return
        self.assertFalse(os.path.lexists(entry))
        self.assertTrue(os.path.exists(os.path.join(folders['XDG_DATA_HOME'], 'Trash', 'files', 'sums', 'SKILL.md')))


if __name__ == '__main__':
    unittest.main()
