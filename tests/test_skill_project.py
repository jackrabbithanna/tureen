"""The walk that finds a project's skills (step 13, WP-302, `skills.project`), on folders of the test's own: from the
working folder up to the repository's root and never above the granted folder; what a `.git` is; the nearest of one name
and the order of the three folders; no link followed out of the granted folder, at each of the places one can be, nor into
`.git`, a bare repository or Tureen's own folders; the names kept for Tureen's own skills; and the three bounds."""
import os
import time
import unittest
from unittest.mock import patch

from src.agent import skill_tools
from src.skills import places, project
from src.skills.project import Reach
from src.tools import paths
from test_skill_places import PlaceCase


class ProjectCase(PlaceCase):
    def setUp(self):
        super().setUp()
        self.granted = self.folder / 'granted'
        self.root = self.granted / 'repo'
        self.work = self.root / 'a' / 'b'
        self.work.mkdir(parents=True)
        (self.root / '.git').mkdir()

    def add(self, folder, name, kind='.agents', **header):
        return self.skill(folder / kind / 'skills', name, **header)

    def look(self, work=None, granted=None, **more):
        return project.find(str(work or self.work), Reach(str(granted or self.granted), **more))

    def folders(self, found):
        return {each.skill.name: each.skill.folder for each in found.skills}


class WhereTests(ProjectCase):
    def test_from_the_working_folder_up_to_the_root_and_no_farther(self):
        made = {name: str(self.add(folder, name)) for name, folder in (
            ('own', self.work), ('middle', self.root / 'a'), ('root', self.root))}
        self.add(self.granted, 'above')
        self.add(self.work / 'below', 'below')
        found = self.look()
        self.assertEqual(self.folders(found), made)
        self.assertEqual(self.names(found), ['own', 'middle', 'root'])  # the nearest first
        self.assertEqual({each.place.code for each in found.skills}, {places.PROJECT})
        self.assertEqual((found.hidden, found.reserved, found.above, found.cut), ((), (), 0, False))

    def test_never_above_the_granted_folder_whose_own_root_counts_for_nothing_there(self):
        self.add(self.root, 'root')
        self.add(self.root / 'a', 'middle')
        self.add(self.work, 'own')
        # The repository's root is above what was granted: the working folder alone.
        self.assertEqual(self.names(self.look(granted=self.root / 'a')), ['own'])
        self.assertEqual(self.names(self.look(granted=self.root)), ['own', 'middle', 'root'])

    def test_with_no_repository_the_working_folder_alone(self):
        (self.root / '.git').rmdir()
        self.add(self.root, 'root')
        self.add(self.work, 'own')
        self.assertEqual(self.names(self.look()), ['own'])

    def test_a_git_that_is_a_file_or_a_link_makes_a_root_and_a_pipe_none(self):
        self.add(self.root, 'root')
        self.add(self.root / 'a', 'middle')
        entry = self.root / 'a' / '.git'
        for make, names in ((lambda: entry.write_text('gitdir: /nowhere\n'), ['middle']),
                            (lambda: entry.symlink_to('/nowhere'), ['middle']),
                            (lambda: os.mkfifo(entry), ['middle', 'root'])):
            make()
            self.assertEqual(self.names(self.look()), names)
            entry.unlink()

    def test_the_nearest_of_one_name_and_the_order_of_the_three(self):
        near = self.add(self.work, 'sums', kind='.codex')
        self.add(self.root, 'sums')
        second = self.add(self.root, 'other', kind='.claude')
        self.add(self.root, 'other', kind='.codex')
        found = self.look()
        self.assertEqual(self.folders(found), {'sums': str(near), 'other': str(second)})
        self.assertEqual(found.hidden, ('other', 'sums'))

    def test_a_name_kept_for_tureen_s_own_stands_for_none(self):
        self.add(self.work, 'tureen-tools')
        self.add(self.work, 'sums')
        found = self.look()
        self.assertEqual((self.names(found), found.reserved, found.hidden), (['sums'], ('tureen-tools',), ()))


class SeenTests(ProjectCase):
    def test_a_folder_the_flatpak_sees_elsewhere_is_opened_there_and_named_by_its_real_path(self):
        self.add(self.work, 'own')
        self.add(self.root, 'root')
        far = self.skill(self.folder / 'far', 'far')
        (self.work / '.agents' / 'skills' / 'far').symlink_to(far)
        real = '/nowhere/granted'
        self.addCleanup(paths.set_views, ())
        paths.set_views([(real, str(self.granted))])
        found = self.look(f'{real}/repo/a/b', real)
        self.assertEqual(self.folders(found), {'own': f'{real}/repo/a/b/.agents/skills/own',
                                               'root': f'{real}/repo/.agents/skills/root'})
        entry = {'name': 'own', 'place': places.PROJECT, 'folder': found.skills[0].skill.folder}
        text, whole = skill_tools._text(skill_tools._find(entry, list, Reach(real).holds), 100000)
        self.assertTrue(whole)
        self.assertIn(f'Its folder is {real}/repo/a/b/.agents/skills/own,', text)
        self.assertNotIn(str(self.granted), text)


class LinkTests(ProjectCase):
    def setUp(self):
        super().setUp()
        self.far = self.folder / 'far'
        self.skill(self.far, 'sums')

    def test_no_link_out_of_the_granted_folder_is_followed(self):
        top = self.work / '.agents'
        cases = {
            'the folder that holds them': lambda: top.symlink_to(self.folder / 'whole'),
            'the folder of skills': lambda: (top.mkdir(), (top / 'skills').symlink_to(self.far)),
            'a skill': lambda: ((top / 'skills').mkdir(parents=True), (top / 'skills' / 'sums').symlink_to(self.far / 'sums')),
            'a file SKILL.md': lambda: ((top / 'skills' / 'sums').mkdir(parents=True),
                                        (top / 'skills' / 'sums' / 'SKILL.md').symlink_to(self.far / 'sums' / 'SKILL.md')),
            'a link to a link': lambda: ((top / 'skills').mkdir(parents=True), (self.work / 'hop').symlink_to(self.far),
                                         (top / 'skills' / 'x').symlink_to(self.work / 'hop')),
            'a ring': lambda: (top.mkdir(), (top / 'skills').symlink_to(top / 'skills')),
        }
        self.skill(self.folder / 'whole' / 'skills', 'sums')
        for name, make in cases.items():
            with self.subTest(link=name):
                make()
                self.assertEqual(self.look(), project.Project())
                if top.is_symlink():
                    top.unlink()
                else:
                    top.rename(self.folder / f'done-{name}')

    def test_what_a_link_out_leads_to_is_not_looked_into(self):
        (self.work / '.agents' / 'skills').mkdir(parents=True)
        (self.work / '.agents' / 'skills' / 'x').symlink_to(self.far)
        opened = []
        scandir, stat_ = os.scandir, os.stat
        with patch.object(os, 'scandir', side_effect=lambda path='.': opened.append(str(path)) or scandir(path)), \
                patch.object(os, 'stat', side_effect=lambda path, **more: opened.append(str(path)) or stat_(path, **more)):
            self.assertEqual(self.look(), project.Project())
        self.assertTrue(opened)
        self.assertEqual([path for path in opened if path.startswith(str(self.far)) or path.endswith('/x')], [])

    def test_a_link_that_ends_inside_the_granted_folder_is_followed(self):
        real = self.skill(self.granted / 'shared', 'sums')
        (self.work / '.claude').mkdir()
        (self.work / '.claude' / 'skills').symlink_to(self.granted / 'shared')
        found = self.look()
        self.assertEqual(self.folders(found), {'sums': f'{self.work}/.claude/skills/sums'})
        self.assertEqual(os.path.realpath(found.skills[0].skill.folder), str(real))

    def test_nothing_in_git_s_own_a_bare_repository_or_tureen_s_own_folders(self):
        self.skill(self.root / '.git' / 'kept', 'one')
        self.skill(self.granted / 'bare.git' / 'kept', 'two')
        self.skill(self.granted / 'data' / 'kept', 'three')
        top = self.work / '.agents' / 'skills'
        top.mkdir(parents=True)
        for name, folder in (('one', self.root / '.git'), ('two', self.granted / 'bare.git'), ('three', self.granted / 'data')):
            (top / name).symlink_to(folder / 'kept')
        own, bare = (str(self.granted / 'data'),), (str(self.granted / 'bare.git'),)
        self.assertEqual(self.names(self.look(own=own, bare=bare)), [])
        self.assertEqual(self.names(self.look()), ['three', 'two'])
        # The Flatpak's workspace, in Tureen's own folder, is no part of it.
        self.assertEqual(self.names(self.look(own=own, bare=bare, workspace=str(self.granted / 'data' / 'kept'))), ['three'])


class PlaceTests(ProjectCase):
    def test_a_place_outside_a_project_is_never_read_as_one_s_by_whatever_path(self):
        kept = self.add(self.work, 'mine').parent
        self.add(self.work, 'theirs', kind='.claude')
        (self.work / '.claude' / 'skills' / 'linked').symlink_to(kept / 'mine')
        (self.work / '.codex').mkdir()
        (self.work / '.codex' / 'skills').symlink_to(kept)
        for place in (kept, kept.parent):
            self.assertEqual(self.names(self.look(places=(str(place),))), ['theirs'])
        self.assertEqual(self.names(self.look(places=(str(kept / 'mine'), str(self.root / 'a' / 'other')))), ['theirs'])


class BoundTests(ProjectCase):
    def test_the_32_nearest_folders_are_looked_in(self):
        folder = self.root
        self.add(folder, 'level-00')
        for level in range(1, 33):  # 33 folders with the root
            folder = folder / 'd'
            self.add(folder, f'level-{level:02}')
        found = self.look(folder)
        self.assertEqual((len(found.skills), found.above, found.cut), (32, 1, False))
        self.assertNotIn('level-00', self.names(found))
        self.assertEqual(self.look(folder.parent).above, 0)

    def test_500_skills_are_read_at_most(self):
        for number in range(400):
            self.add(self.work, f's{number:03}')
        for number in range(100):
            self.add(self.root, f't{number:03}')
        found = self.look()
        self.assertEqual((len(found.skills), found.cut), (500, False))
        self.add(self.root, 't100')
        found = self.look()
        self.assertEqual((len(found.skills), found.cut), (500, True))
        self.assertNotIn('t100', self.names(found))

    def test_a_slow_folder_ends_the_reading_in_time(self):
        for name in ('one', 'two', 'three'):
            self.add(self.work, name)
        read = places.read_with_text

        def slow(*given):
            time.sleep(0.2)
            return read(*given)
        with patch.object(project, 'SECONDS', 0.3), patch.object(places, 'read_with_text', slow):
            begun = time.monotonic()
            found = self.look()
        self.assertLess(time.monotonic() - begun, 2)
        self.assertTrue(found.cut)
        self.assertIn(len(found.skills), (1, 2))
        with patch.object(project, 'SECONDS', -1):
            self.assertEqual(self.look(), project.Project(cut=True))


if __name__ == '__main__':
    unittest.main()
