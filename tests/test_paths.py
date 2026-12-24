"""Where a path an OS tool is given lies (step 7, WP-171, `tools.paths`), in folders the test made under a temporary
folder: a path inside, outside, through `..`, through a link out and a link in, one that does not exist yet, a protected
one (`.git` at any depth, Tureen's own folders under a folder granted whole), the deepest of nested folders; a run's
folders from its request and the granted folders; Tureen's own folders from an environment of the test's own; and
opening what was checked, refused where a part became a link since; and following another's links within a bound."""
import errno
import os
import tempfile
import time
import unittest

from src.tools import paths
from src.tools.paths import GIT, TUREEN, Folders, Grant, PathChanged, PathError


class PathCase(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory(prefix='tureen-paths-')
        self.addCleanup(temp.cleanup)
        self.root = os.path.realpath(temp.name)
        self.work = self.make('work')
        self.docs = self.make('work', 'docs')
        self.outside = self.make('outside')
        with open(os.path.join(self.outside, 'secret.txt'), 'w') as file:
            file.write('outside')
        with open(os.path.join(self.work, 'notes.txt'), 'w') as file:
            file.write('inside')
        self.folders = Folders(self.work, (Grant(self.work, 'ask', 1), Grant(self.docs, 'read_only', 2)))

    def make(self, *parts):
        path = os.path.join(self.root, *parts)
        os.makedirs(path, exist_ok=True)
        return path


class FollowTests(PathCase):
    def test_a_path_ends_where_realpath_says(self):
        for name, target in (('out', self.outside), ('up', '..'), ('stays', 'docs'), ('twice', 'stays/../notes.txt'),
                             ('gone', 'nowhere/../x'), ('dots', './docs//.'), ('root', '/')):
            os.symlink(target, os.path.join(self.work, name))
        for given in ('', 'notes.txt', 'docs/', 'out/secret.txt', 'up/work/stays', 'twice', 'gone', 'gone/y', 'dots/./z',
                      'root/etc', 'stays/../../outside', 'none/../../a', '../../../../../../..'):
            path = os.path.join(self.work, given)
            with self.subTest(given=given):
                self.assertEqual(paths.follow(path), os.path.realpath(path))
                if os.path.exists(path):
                    self.assertEqual(paths.follow(path, strict=True), os.path.realpath(path, strict=True))
                elif '..' not in given:
                    with self.assertRaises(FileNotFoundError):
                        paths.follow(path, strict=True)
        self.assertEqual(paths.follow('some/x'), os.path.realpath('some/x'))
        self.assertEqual(paths.follow('//etc'), '/etc')

    def test_40_links_are_followed_and_no_more_and_a_time_bounds_it(self):
        for number in range(1000):
            os.symlink(f'l{number + 1}' if number < 999 else 'notes.txt', os.path.join(self.work, f'l{number}'))
        os.symlink('b', os.path.join(self.work, 'a'))
        os.symlink('a', os.path.join(self.work, 'b'))
        self.assertEqual(paths.follow(os.path.join(self.work, 'l960')), os.path.join(self.work, 'notes.txt'))
        for name in ('l959', 'l0', 'a'):
            for strict in (True, False):
                with self.subTest(name=name, strict=strict):
                    begin = time.monotonic()
                    with self.assertRaises(OSError) as raised:
                        paths.follow(os.path.join(self.work, name), strict)
                    self.assertEqual(raised.exception.errno, errno.ELOOP)
                    self.assertLess(time.monotonic() - begin, 1.0)
        with self.assertRaises(TimeoutError):
            paths.follow(self.work, end=time.monotonic() - 1)
        with self.assertRaises(OSError) as raised:
            paths.follow('/' + 'a/' * 2048)
        self.assertEqual(raised.exception.errno, errno.ENAMETOOLONG)


class WhereTests(PathCase):
    def test_a_path_inside_and_one_outside(self):
        found = self.folders.where('notes.txt')
        self.assertEqual((found.path, found.inside, found.trust, found.grant.folder_id, found.protected),
                         (os.path.join(self.work, 'notes.txt'), True, 'ask', 1, None))
        self.assertEqual(self.folders.where(self.work).trust, 'ask')
        found = self.folders.where(os.path.join(self.outside, 'secret.txt'))
        self.assertEqual((found.inside, found.grant, found.trust), (False, None, None))
        # A neighbour whose name begins with the folder's is not inside it.
        self.make('work-other')
        self.assertFalse(self.folders.where(os.path.join(self.root, 'work-other', 'x')).inside)

    def test_the_deepest_of_nested_folders_holds_a_path(self):
        self.assertEqual(self.folders.where('docs/plan.md').trust, 'read_only')
        self.assertEqual(self.folders.where('docs/../plan.md').trust, 'ask')

    def test_a_path_through_dot_dot(self):
        self.assertEqual(self.folders.where('docs/../notes.txt').path, os.path.join(self.work, 'notes.txt'))
        found = self.folders.where('../outside/secret.txt')
        self.assertEqual((found.path, found.inside), (os.path.join(self.outside, 'secret.txt'), False))
        self.assertFalse(self.folders.where('docs/../../outside').inside)

    def test_a_link_out_is_outside_and_a_link_in_is_where_it_ends(self):
        os.symlink(self.outside, os.path.join(self.work, 'out'))
        os.symlink(os.path.join(self.outside, 'secret.txt'), os.path.join(self.work, 'secret-link'))
        for given in ('out/secret.txt', 'secret-link', 'out', 'out/new-file'):
            with self.subTest(given=given):
                found = self.folders.where(given)
                self.assertFalse(found.inside)
                self.assertTrue(paths.within(found.path, self.outside))
        # A link outside that points in: inside, by where it ends; a link that stays in: inside too.
        os.symlink(self.docs, os.path.join(self.outside, 'in'))
        found = self.folders.where(os.path.join(self.outside, 'in', 'plan.md'))
        self.assertEqual((found.path, found.trust), (os.path.join(self.docs, 'plan.md'), 'read_only'))
        os.symlink('docs', os.path.join(self.work, 'stays'))
        self.assertEqual(self.folders.where('stays/plan.md').trust, 'read_only')
        # A link that ends nowhere yet is where a write through it would create the file.
        os.symlink(os.path.join(self.outside, 'later.txt'), os.path.join(self.work, 'dangling'))
        self.assertFalse(self.folders.where('dangling').inside)

    def test_a_path_that_does_not_exist_yet(self):
        found = self.folders.where('new/deeper/file.txt')
        self.assertEqual((found.path, found.trust), (os.path.join(self.work, 'new', 'deeper', 'file.txt'), 'ask'))
        os.symlink(self.outside, os.path.join(self.work, 'out'))
        found = self.folders.where('out/new/file.txt')
        self.assertEqual((found.path, found.inside), (os.path.join(self.outside, 'new', 'file.txt'), False))

    def test_git_is_protected_at_any_depth_the_entry_and_what_is_under_it(self):
        self.make('work', '.git', 'hooks')
        self.make('work', 'sub', 'module', '.git')
        for given in ('.git', '.git/config', '.git/hooks/pre-commit', 'sub/module/.git', 'sub/module/.git/HEAD',
                      '.GIT/config', 'new/.git'):
            with self.subTest(given=given):
                found = self.folders.where(given)
                self.assertEqual((found.inside, found.protected), (True, GIT))
        for given in ('.gitignore', 'git/x', 'sub/module/.github/workflow.yml'):
            with self.subTest(given=given):
                self.assertIsNone(self.folders.where(given).protected)
        # Through a link, by where it ends.
        os.symlink('.git', os.path.join(self.work, 'repository'))
        self.assertEqual(self.folders.where('repository/config').protected, GIT)
        with open(os.path.join(self.work, 'worktree-git'), 'w') as file:
            file.write('gitdir: ../.git')
        os.symlink('worktree-git', os.path.join(self.work, 'sub', '.git-link'))
        self.assertIsNone(self.folders.where('sub/.git-link').protected)

    def test_tureen_s_own_folders_are_outside_and_protected_even_under_a_folder_granted_whole(self):
        share = self.make('home', '.local', 'share')
        own = self.make('home', '.local', 'share', 'tureen')
        folders = Folders(share, (Grant(share, 'trusted'),), (own,))
        found = folders.where('tureen/tureen.db')
        self.assertEqual((found.inside, found.protected), (False, TUREEN))
        self.assertEqual(folders.where('tureen').protected, TUREEN)
        os.symlink(own, os.path.join(share, 'other-name'))
        self.assertEqual(folders.where('other-name/tureen.db').protected, TUREEN)
        self.assertEqual(folders.where('notes/a.txt').trust, 'trusted')
        self.assertEqual(folders.where('tureen-notes/a.txt').trust, 'trusted')

    def test_a_relative_path_needs_a_working_folder(self):
        with self.assertRaises(PathError) as raised:
            Folders(None, (Grant(self.work, 'ask'),)).where('notes.txt')
        self.assertIn('working folder', str(raised.exception))
        self.assertTrue(Folders(None, (Grant(self.work, 'ask'),)).where(os.path.join(self.work, 'notes.txt')).inside)
        for given in ('', 'a\0b', None, 3):
            with self.subTest(given=given), self.assertRaises(PathError):
                self.folders.where(given)


class RunFolderTests(PathCase):
    def test_a_run_reaches_its_folders_at_the_trust_of_the_granted_folders_that_hold_them(self):
        grants = [Grant(self.root, 'ask', 1), Grant(self.docs, 'read_only', 2, True), Grant(self.outside, 'trusted', 3)]
        os.symlink(self.work, os.path.join(self.root, 'work-link'))
        folders = paths.run_folders(os.path.join(self.root, 'work-link'), [self.outside, 'relative/folder'], grants,
                                    ['/own'])
        self.assertEqual(folders.working, self.work)
        self.assertEqual(folders.own, ('/own',))
        self.assertEqual(set(folders.granted), {Grant(self.work, 'ask', 1), Grant(self.docs, 'read_only', 2, True),
                                                Grant(self.outside, 'trusted', 3)})
        # The run reaches its own folders, not all of the granted one that holds them.
        self.assertFalse(folders.where(os.path.join(self.root, 'elsewhere')).inside)
        self.assertEqual(folders.where('docs/a').grant.network, True)

    def test_a_folder_no_grant_holds_is_not_inside_and_no_working_folder_reaches_nothing(self):
        folders = paths.run_folders(self.work, [], [Grant(self.docs, 'trusted', 2)])
        self.assertEqual((folders.working, folders.granted), (self.work, (Grant(self.docs, 'trusted', 2),)))
        self.assertFalse(folders.where('notes.txt').inside)
        self.assertTrue(folders.where('docs/x').inside)
        for working in (None, 'relative', '~/work'):
            with self.subTest(working=working):
                folders = paths.run_folders(working, [], [Grant(self.root, 'ask', 1)])
                self.assertEqual((folders.working, folders.granted), (None, ()))


class OwnFolderTests(unittest.TestCase):
    def test_tureen_s_own_folders_come_from_the_environment_given(self):
        temp = tempfile.TemporaryDirectory(prefix='tureen-own-')
        self.addCleanup(temp.cleanup)
        home = os.path.join(os.path.realpath(temp.name), 'home')
        found = paths.own_folders({'HOME': home}, data='/srv/data')
        self.assertEqual(found, (os.path.join(home, '.local', 'share', 'tureen'), os.path.join(home, '.config', 'tureen'),
                                 os.path.join(home, '.local', 'state', 'tureen'), os.path.join(home, '.cache', 'tureen'),
                                 '/srv/data'))
        found = paths.own_folders({'HOME': home, 'XDG_DATA_HOME': '/x/data', 'XDG_CONFIG_HOME': 'relative',
                                   'XDG_RUNTIME_DIR': '/run/user/7'})
        self.assertIn('/x/data/tureen', found)
        self.assertIn(os.path.join(home, '.config', 'tureen'), found)
        self.assertIn('/run/user/7/tureen', found)
        app = 'io.github.jackrabbithanna.Tureen'
        found = paths.own_folders({'HOME': home, 'XDG_RUNTIME_DIR': '/run/user/7', 'FLATPAK_ID': app})
        self.assertIn(f'/run/user/7/app/{app}', found)
        self.assertIn(os.path.join(home, '.var', 'app', app), found)
        self.assertEqual(paths.home_folder({'HOME': home}), home)


class OpenTests(PathCase):
    def test_what_was_checked_is_opened_and_a_part_made_a_link_since_is_refused(self):
        checked = self.folders.where('notes.txt').path
        fd = paths.open_checked(checked)
        with os.fdopen(fd) as file:
            self.assertEqual(file.read(), 'inside')
        # Between the check and the open, the folder is swapped for a link out: nothing is opened through it.
        target = self.folders.where('docs/plan.md').path
        with open(target, 'w') as file:
            file.write('plan')
        os.rename(self.docs, os.path.join(self.root, 'docs-moved'))
        os.symlink(self.outside, self.docs)
        with self.assertRaises(PathChanged):
            paths.open_checked(target)
        # The file itself swapped for a link out.
        os.remove(checked)
        os.symlink(os.path.join(self.outside, 'secret.txt'), checked)
        with self.assertRaises(PathChanged):
            paths.open_checked(checked)
        with self.assertRaises(PathChanged):
            paths.open_parent(os.path.join(self.docs, 'new.txt'), make=True)
        self.assertEqual(os.listdir(self.outside), ['secret.txt'])

    def test_a_new_file_is_made_with_its_folders(self):
        where = self.folders.where('made/deeper/new.txt')
        fd = paths.open_checked(where.path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600, make=True)
        with os.fdopen(fd, 'w') as file:
            file.write('new')
        with open(os.path.join(self.work, 'made', 'deeper', 'new.txt')) as file:
            self.assertEqual(file.read(), 'new')
        with self.assertRaises(FileNotFoundError):
            paths.open_checked(os.path.join(self.work, 'missing', 'file.txt'))
        parent, name = paths.open_parent(where.path)
        try:
            self.assertEqual(name, 'new.txt')
            self.assertEqual(os.stat(name, dir_fd=parent).st_size, 3)
        finally:
            os.close(parent)
        for given in ('relative/x', self.work + '/../work/x', '/'):
            with self.subTest(given=given), self.assertRaises(PathError):
                paths.open_parent(given)


class SkillFolderTests(unittest.TestCase):
    def test_a_folder_of_skills_is_told_by_two_parts_one_after_the_other_or_by_its_place(self):
        from src.skills import places
        self.assertEqual(paths.SKILLS, tuple(places.HOME.values()))
        for path in ('/w/.agents/skills', '/w/.agents/skills/a/SKILL.md', '/w/x/.claude/skills/a', '/.codex/skills',
                     '/w/.Agents/SKILLS/a', '/etc/codex/skills/a', '/etc/codex/skills'):
            with self.subTest(path=path):
                self.assertTrue(paths.in_skills(path, ('/etc/codex/skills',)))
        for path in ('/w/agents/skills/a', '/w/.agents/a/skills', '/w/.agents', '/w/.agentsx/skills', '/w/skills',
                     '/w/.agents/skillsx', '/etc/codex/skillsx', '/etc/codex', '/'):
            with self.subTest(path=path):
                self.assertFalse(paths.in_skills(path, ('/etc/codex/skills',)))


if __name__ == '__main__':
    unittest.main()
