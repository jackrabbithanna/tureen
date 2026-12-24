"""The places skills are kept outside a project (step 13, WP-296, `skills.places`), a skill's files and their hash
(`skills.files`) and which skills are on, hidden or changed (`skills.state`), on folders of the test's own: the places
in their order under the home folder given; a walk's depth, order and bounds, links followed once and never up, dot
folders passed over, and a place that is missing, a file, unreadable or huge ended in time and said to be, with the
time each place has for itself; the hash's bounds, and when a skill is watched for every change; and the rules of point 15, 41, 46 and 60. The suite's own home folder is a temporary one."""
import dataclasses
import os
import pwd
import tempfile
import time
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from skill_kit import write_skill
from src.engine.connection import CALL_SECONDS
from src.skills import files, places, state, words
from src.skills.places import Place
from src.skills.reading import read_skill


class PlaceCase(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory(prefix='tureen-skills-')
        self.addCleanup(temp.cleanup)
        self.folder = Path(os.path.realpath(temp.name))
        self.home = self.folder / 'home'
        self.home.mkdir()
        self.place = self.home / '.agents' / 'skills'

    def skill(self, parent, name, body='Do it.\n', **header):
        return write_skill(parent, name, {'name': name, 'description': f'What {name} does.', **header}, body)

    def find(self, *paths, code=places.FOLDER):
        return places.find([Place(code, str(path)) for path in paths or (self.place,)])

    def names(self, found):
        return [each.skill.name for each in found.skills]

    def looked(self, found):
        return [(each.state, each.cut) for each in found.places]


class OutsideTests(PlaceCase):
    def test_the_places_are_in_the_order_a_name_is_taken_from(self):
        made = places.outside('/data/skills', {'HOME': str(self.home)}, ['~/mine', '/srv/skills/', '~/mine/'],
                              '/usr/share/builtin')
        self.assertEqual([(place.code, place.path) for place in made], [
            ('library', '/data/skills'), ('agents', f'{self.home}/.agents/skills'),
            ('claude', f'{self.home}/.claude/skills'), ('codex', f'{self.home}/.codex/skills'),
            ('system', places.SYSTEM), ('folder', f'{self.home}/mine'), ('folder', '/srv/skills'),
            ('builtin', '/usr/share/builtin')])
        self.assertEqual(tuple(dict.fromkeys(place.code for place in made)), places.CODES)
        self.assertEqual([place.code for place in made if places.on_unsaid(place)], ['builtin'])
        self.assertNotIn('builtin', [place.code for place in places.outside('/data/skills', {'HOME': '/h'})])

    def test_a_further_folder_that_is_no_full_path_is_passed_over_and_said_to_be(self):
        given = ['skills', '~other/skills', './here', '', '/a\0b', '/a\ud800']
        found = places.find(places.outside(str(self.folder / 'data'), {'HOME': str(self.home)}, given))
        self.assertEqual([(each.place.path, each.state) for each in found.places if each.place.code == 'folder'],
                         [(path, 'not_absolute') for path in given])

    def test_the_suite_s_own_places_are_under_its_temporary_home(self):
        # The two entry points set it (`runner_home`): no test reads a person's skills by a default.
        home = os.path.realpath(os.environ['HOME'])
        self.assertNotEqual(home, os.path.realpath(pwd.getpwuid(os.getuid()).pw_dir))
        self.assertTrue(home.startswith(os.path.realpath(tempfile.gettempdir()) + '/'), home)
        for place in places.outside(os.path.join(home, 'data')):
            with self.subTest(place=place.code):
                self.assertTrue(os.path.realpath(place.path).startswith(home + '/'), place.path)


class WalkTests(PlaceCase):
    def test_skills_are_found_four_levels_down_the_nearest_first_and_by_name(self):
        self.skill(self.place / 'a' / 'b' / 'c', 'fourth')
        self.skill(self.place / 'a' / 'b' / 'c' / 'd', 'fifth')
        self.skill(self.place, 'zed')
        self.skill(self.place, 'beta')
        self.skill(self.place / 'a', 'second')
        # What is inside a skill is the skill's, and a file is no folder.
        self.skill(self.place / 'beta' / 'examples', 'inside')
        (self.place / 'README.md').write_text('Skills.')
        write_skill(self.place, 'lower', {'description': 'In lower case.'}, file='skill.md')
        found = self.find()
        self.assertEqual(self.names(found), ['beta', 'lower', 'zed', 'second', 'fourth'])
        self.assertEqual(self.looked(found), [('read', False)])
        self.assertEqual(found.unread, ())
        self.assertEqual({(each.skill.body, len(each.skill.metadata)) for each in found.skills}, {('', 0)})

    def test_a_folder_whose_name_begins_with_a_dot_is_not_entered(self):
        self.skill(self.place / '.system', 'bundled')
        self.skill(self.place, '.hidden')
        self.skill(self.place, 'plain')
        self.assertEqual(self.names(self.find()), ['plain'])

    def test_one_that_was_replaced_is_no_skill_of_the_library_and_is_one_anywhere_else(self):
        refused = ['sums (replaced 0a1b2c3d)', 'sums (replaced 2)', 'sums (replaced 99)', 'sums (replaced)']
        taken = ['sums (replacement)', 'sums (replaced)x', 'sums(replaced)', 'sums (replaced 1)', 'sums (replaced 100)',
                 'sums (replaced ABCDEF01)', '(replaced)']
        for name in refused + taken:
            write_skill(self.place, name, {'name': 'sums', 'description': 'Adds.'}, 'x\n')
        self.skill(self.place / 'group (replaced)', 'inner')  # not entered either
        os.symlink(self.skill(self.folder / 'far', 'far'), self.place / 'far (replaced)')
        found = self.find(code=places.LIBRARY)
        self.assertEqual({os.path.basename(each.skill.folder) for each in found.skills}, set(taken))
        self.assertEqual([(os.path.basename(each.folder.folder), each.folder.reason.code) for each in found.unread],
                         [(name, 'replaced') for name in ('far (replaced)', 'group (replaced)', *refused)])
        self.assertEqual(words.note_words(found.unread[0].folder.reason),
                         'This is a skill that was replaced. It can be moved to the trash.')
        found = self.find()
        self.assertEqual({os.path.basename(each.skill.folder) for each in found.skills},
                         {*taken, *refused, 'inner', 'far (replaced)'})
        self.assertEqual(found.unread, ())
        # A place after the library that links to one there has it still.
        other = self.folder / 'other'
        other.mkdir()
        os.symlink(self.place / 'sums (replaced)', other / 'sums')
        both = places.find([Place(places.LIBRARY, str(self.place)), Place(places.FOLDER, str(other))])
        self.assertEqual([each.skill.folder for each in both.skills if each.place.code == places.FOLDER], [str(other / 'sums')])

    def test_the_names_of_what_was_replaced_are_those_the_walk_knows(self):
        names = list(places.replaced_names('sums', '0a1b2c3d'))
        self.assertEqual((names[:3], names[-2:], len(names)), (['sums (replaced)', 'sums (replaced 2)', 'sums (replaced 3)'],
                                                              ['sums (replaced 99)', 'sums (replaced 0a1b2c3d)'], 100))
        self.assertTrue(all(map(places.replaced, names)))

    def test_a_folder_that_is_no_skill_is_kept_apart_with_its_reason(self):
        write_skill(self.place, 'mute', {'name': 'mute'})
        (self.place / 'odd' / 'SKILL.md').mkdir(parents=True)
        self.skill(self.place, 'good')
        found = self.find()
        self.assertEqual(self.names(found), ['good'])
        self.assertEqual([(os.path.basename(each.folder.folder), each.folder.reason.code) for each in found.unread],
                         [('mute', 'no_description'), ('odd', 'file_is_folder')])

    def test_a_link_is_followed_and_each_real_folder_is_one_skill(self):
        self.skill(self.folder / 'elsewhere', 'linked')
        self.place.mkdir(parents=True)
        for name in ('one', 'two'):
            (self.place / name).symlink_to(self.folder / 'elsewhere' / 'linked')
        other = self.home / '.claude' / 'skills'
        self.skill(other, 'own')
        (other / 'again').symlink_to(self.place / 'one')
        found = self.find(self.place, other)
        self.assertEqual([(each.place.path, each.skill.name, os.path.basename(each.skill.folder))
                          for each in found.skills], [(str(self.place), 'linked', 'one'), (str(other), 'own', 'own')])
        # A whole place that is a link to another has nothing of its own.
        whole = self.home / 'whole'
        whole.symlink_to(self.place)
        found = self.find(self.place, whole)
        self.assertEqual(self.names(found), ['linked'])
        self.assertEqual(self.looked(found), [('read', False)] * 2)

    def test_a_link_takes_no_built_in_skill_from_its_place(self):
        built = self.skill(self.folder / 'built', 'tureen-tools')
        self.place.mkdir(parents=True)
        (self.place / 'mine').symlink_to(built)
        found = places.find([Place('agents', str(self.place)), Place('builtin', str(self.folder / 'built'))])
        self.assertEqual([(each.found.place.code, each.on, each.reserved) for each in state.states(found.skills, [])],
                         [('agents', False, True), ('builtin', True, False)])

    def test_a_link_that_leads_back_up_or_round_ends_there(self):
        self.skill(self.place / 'group', 'sums')
        self.skill(self.home / 'projects', 'private')
        (self.place / 'group' / 'up').symlink_to(self.place)
        (self.place / 'home').symlink_to(self.home)
        (self.place / 'root').symlink_to('/')
        (self.place / 'self').symlink_to('self')
        (self.place / 'gone').symlink_to(self.folder / 'nothing')
        # Back to the place's own top, and above it, through a folder outside it.
        tools = self.folder / 'tools'
        self.skill(tools, 'outer')
        (tools / 'place').symlink_to(self.place)
        (tools / 'home').symlink_to(self.home)
        (self.place / 'ext').symlink_to(tools)
        found = self.find()
        self.assertEqual(self.names(found), ['outer', 'sums'])
        self.assertEqual(self.looked(found), [('read', False)])

    def test_a_place_that_is_missing_or_a_file_has_nothing_in_it(self):
        (self.home / 'file').write_text('x')
        found = self.find(self.home / 'nothing', self.home / 'file', self.home / 'file' / 'under')
        self.assertEqual(self.looked(found), [('missing', False), ('not_a_folder', False), ('missing', False)])
        self.assertEqual((found.skills, found.unread), ((), ()))

    @unittest.skipIf(os.geteuid() == 0, 'root reads every folder')
    def test_a_place_and_a_folder_that_cannot_be_read_are_said_to_be(self):
        self.skill(self.place, 'good')
        for name, mode in (('shut', 0o000), ('unlisted', 0o300)):
            (self.place / name / 'inner').mkdir(parents=True)
            (self.place / name).chmod(mode)
            self.addCleanup((self.place / name).chmod, 0o700)
        shut = self.home / 'shut'
        shut.mkdir(mode=0o000)
        self.addCleanup(shut.chmod, 0o700)
        found = self.find(self.place, shut)
        self.assertEqual(self.names(found), ['good'])
        self.assertEqual(self.looked(found), [('read', False), ('unreadable', False)])
        self.assertEqual(sorted((os.path.basename(each.folder.folder), each.folder.reason.code)
                                for each in found.unread), [('shut', 'unreadable'), ('unlisted', 'unreadable')])

    def test_a_place_of_3000_folders_is_cut_at_2000_and_said_to_be(self):
        self.place.mkdir(parents=True)
        for number in range(3000):
            (self.place / f'{number:04d}').mkdir()
        self.skill(self.place, '1998')
        self.skill(self.place, '2500')
        begun = time.monotonic()
        found = self.find()
        self.assertLess(time.monotonic() - begun, places.SECONDS_MOST)
        self.assertEqual(self.names(found), ['1998'])
        self.assertEqual(self.looked(found), [('read', True)])

    def test_a_walk_ends_at_its_names_and_at_its_seconds(self):
        for name in ('a', 'b', 'c'):
            self.skill(self.place, name)
        for number in range(20):
            (self.place / f'file{number}').write_text('x')
        with patch.object(places, 'ENTRIES_MOST', 10):
            found = self.find()
        self.assertEqual(self.looked(found), [('read', True)])
        with patch.object(places, 'SECONDS_MOST', -1.0):
            found = self.find(self.place, self.home / 'nothing')
        self.assertEqual((self.names(found), self.looked(found)), ([], [('read', True), ('missing', False)]))
        self.assertEqual(self.names(self.find()), ['a', 'b', 'c'])

    def test_a_place_that_spends_its_time_takes_none_of_a_later_one_s_or_of_the_built_in_skills(self):
        # Each header of the first place takes a second, by a clock of the test's own.
        now = [0.0]
        for number in range(40):
            self.skill(self.place, f's{number:02d}')
        later, built = self.home / '.claude' / 'skills', self.folder / 'built'
        self.skill(later, 'later')
        self.skill(built, 'tureen-tools')

        def slowly(path):
            now[0] += 1.0 if path.startswith(str(self.place)) else 0.0
            return read_skill(path)
        given = [Place('agents', str(self.place)), Place('codex', str(self.home / 'nothing')),
                 Place('claude', str(later)), Place('builtin', str(built))]
        with (patch.object(places, 'read_skill', slowly), patch.object(places, 'SECONDS_MOST', 16.0),
              patch.object(places, 'time', SimpleNamespace(monotonic=lambda: now[0]))):
            found = places.find(given)
            # Half of the time, two of the three places being there: nine seconds are past eight.
            self.assertEqual(self.names(found), [f's{number:02d}' for number in range(9)] + ['later', 'tureen-tools'])
            self.assertEqual(self.looked(found), [('read', True), ('missing', False), ('read', False),
                                                  ('read', False)])
            # With no time left for any other place, the built-in skills are found.
            with patch.object(places, 'SECONDS_MOST', -1.0):
                self.assertEqual(self.names(places.find(given)), ['tureen-tools'])

    def test_a_call_s_deadline_is_past_all_of_the_time_given(self):
        self.assertLess(places.BUILTIN_SECONDS + places.SECONDS_MOST + state.SECONDS_MOST, CALL_SECONDS)


class FileTests(PlaceCase):
    def digest(self, folder):
        return files.digest(files.look(str(folder)))

    def test_the_hash_is_of_every_file_s_name_and_content(self):
        folder = self.skill(self.place, 'sums')
        (folder / 'scripts').mkdir()
        (folder / 'scripts' / 'run.py').write_text('print(1)\n')
        (folder / '.hidden').write_text('x')
        first = self.digest(folder)
        self.assertEqual((len(first.hash), first.whole), (64, True))
        # The same files elsewhere, at another time, have the same hash.
        copy = self.skill(self.folder / 'copy', 'sums')
        (copy / '.hidden').write_text('x')
        (copy / 'scripts').mkdir()
        (copy / 'scripts' / 'run.py').write_text('print(1)\n')
        self.assertEqual(self.digest(copy), first)
        seen = {first.hash}
        for change in (lambda: (folder / 'scripts' / 'run.py').write_text('print(2)\n'),
                       lambda: (folder / '.hidden').rename(folder / '.other'),
                       lambda: (folder / 'new').write_text(''),
                       lambda: (folder / 'link').symlink_to('new'),
                       lambda: ((folder / 'link').unlink(), (folder / 'link').symlink_to('SKILL.md')),
                       lambda: os.mkfifo(folder / 'pipe')):
            change()
            made = self.digest(folder)
            self.assertTrue(made.whole)
            self.assertNotIn(made.hash, seen)
            seen.add(made.hash)
        self.assertEqual([file.name for file in files.look(str(folder)).files],
                         ['.other', 'SKILL.md', 'link', 'new', 'pipe', 'scripts/run.py'])

    def test_past_its_bounds_the_rest_is_hashed_by_name_size_and_time(self):
        folder = self.skill(self.place, 'large')
        with open(folder / 'data.bin', 'wb') as file:
            os.truncate(file.fileno(), files.BYTES_MOST + 1)  # sparse
        (folder / 'z.txt').write_text('one')
        first = self.digest(folder)
        self.assertFalse(first.whole)
        self.assertEqual(self.digest(folder), first)
        time.sleep(0.02)
        (folder / 'z.txt').write_text('two')
        os.utime(folder / 'z.txt', (1, 1))
        self.assertNotEqual(self.digest(folder).hash, first.hash)
        many = self.skill(self.place, 'many')
        for number in range(files.FILES_MOST - 1):
            (many / f'{number:03d}').write_text('x')
        self.assertTrue(self.digest(many).whole)
        (many / 'zz').write_text('x')
        self.assertFalse(self.digest(many).whole)
        looked = files.look(str(many), 100)
        self.assertEqual((looked.more, len(looked.files)), (True, 100))
        self.assertFalse(files.digest(looked).whole)

    @unittest.skipIf(os.geteuid() == 0, 'root reads every file')
    def test_a_file_that_cannot_be_read_is_not_watched_whole(self):
        folder = self.skill(self.place, 'shut')
        (folder / 'notes').write_text('x')
        (folder / 'notes').chmod(0)
        self.assertFalse(self.digest(folder).whole)

    def test_a_skill_is_watched_where_every_name_is_seen_and_no_link_leads_out(self):
        folder = self.skill(self.place, 'sums')
        (folder / 'scripts').mkdir()
        (folder / 'a.md').write_text('x')

        def watched():
            looked = files.look(str(folder))
            return looked.watched, files.digest(looked).whole
        (self.folder / 'round').symlink_to(folder / 'a.md')
        (self.folder / 'sums-beside').mkdir()
        for target in ('a.md', 'scripts', '.', str(folder / 'a.md'), str(self.folder / 'round')):
            with self.subTest(target=target):
                (folder / 'link').symlink_to(target)
                self.assertEqual(watched(), (True, True))
                (folder / 'link').unlink()
        for target in ('/etc/hostname', '..', '../../../../sums-beside', 'nothing', 'link'):
            with self.subTest(target=target):
                (folder / 'link').symlink_to(target)
                self.assertEqual(watched(), (False, False))
                (folder / 'link').unlink()
        # Past the hash's bounds on content it is still watched: the rest is in it by its time of change.
        with patch.object(files, 'FILES_MOST', 1):
            self.assertEqual(watched(), (True, False))
        # The skill's own folder may itself be a link, as other programs install.
        (self.place / 'linked').symlink_to(folder)
        self.assertTrue(files.look(str(self.place / 'linked')).watched)

    def test_links_that_go_on_past_the_bound_lead_out_and_never_fault(self):
        folder = self.skill(self.place, 'sums')
        for links, end, holds in ((40, 'SKILL.md', True), (41, 'SKILL.md', False), (1000, 'SKILL.md', False),
                                  (2, 'l0', False)):
            with self.subTest(links=links):
                for number in range(links):
                    (folder / f'l{number}').symlink_to(f'l{number + 1}' if number + 1 < links else end)
                begin = time.monotonic()
                looked = files.look(str(folder))
                self.assertLess(time.monotonic() - begin, 5.0)
                self.assertEqual((looked.watched, len(looked.files)), (holds, links + 1))
                begin = time.monotonic()
                self.assertEqual(files._leads_out(str(folder / 'l0'), os.path.realpath(folder), None), not holds)
                self.assertLess(time.monotonic() - begin, 1.0)
                for number in range(links):
                    (folder / f'l{number}').unlink()
        # The look's own clock holds within one link too.
        (folder / 'link').symlink_to('SKILL.md')
        with patch.object(files, '_leads_out', side_effect=lambda *_given: time.sleep(0.3) or True):
            with self.assertRaises(files.Late):
                files.look(str(folder), end=time.monotonic() + 0.2)

    def test_past_its_time_the_work_on_files_ends(self):
        looked = files.look(str(self.skill(self.place, 'sums')))
        past = time.monotonic() - 1
        for work in (lambda: files.look(looked.folder, end=past), lambda: files.digest(looked, past)):
            with self.assertRaises(files.Late):
                work()

    def test_what_is_a_script(self):
        def made(name, text='x', mode=0o644):
            folder = self.skill(self.folder / 'scripts-tests', f's{next(numbers)}')
            path = folder / name
            path.parent.mkdir(exist_ok=True)
            path.write_text(text)
            path.chmod(mode)
            return files.has_scripts(files.look(str(folder)))
        numbers = iter(range(100))
        for name, text, mode in (('scripts/notes', 'x', 0o644), ('run.py', 'x', 0o644), ('Run.SH', 'x', 0o644),
                                 ('tool', 'x', 0o755), ('tool', '#!/bin/sh\n', 0o644), ('bin/tool', '#!x', 0o644)):
            with self.subTest(name=name, mode=mode):
                self.assertTrue(made(name, text, mode))
        for name, text in (('references/notes.md', '# Notes'), ('empty', ''), ('data.json', '{}')):
            with self.subTest(name=name):
                self.assertFalse(made(name, text))
        for name, target, script in (('scripts', '/srv', True), ('scripts/run', '/srv/run', True),
                                     ('go.sh', 'nothing', True), ('notes', '/srv', False)):
            with self.subTest(link=name):
                folder = self.skill(self.folder / 'links', f's{next(numbers)}')
                (folder / name).parent.mkdir(exist_ok=True)
                (folder / name).symlink_to(target)
                self.assertEqual(files.has_scripts(files.look(str(folder))), script)
        folder = self.skill(self.place, 'piped')
        os.mkfifo(folder / 'pipe')
        self.assertFalse(files.has_scripts(files.look(str(folder))))
        # More files than are looked at: one may be.
        self.assertTrue(files.has_scripts(files.look(str(folder), 1)))


class StateTests(PlaceCase):
    def row(self, found, is_on=True, scripts=False, hashed=True):
        place, path, name = found.key
        return {'place': place, 'path': path, 'name': name, 'is_on': is_on, 'scripts': scripts,
                'hash': files.digest(files.look(found.skill.folder)).hash if hashed else ''}

    def two(self):
        self.skill(self.place, 'sums')
        self.skill(self.home / '.claude' / 'skills', 'sums')
        return places.find([Place('agents', str(self.place)),
                            Place('claude', str(self.home / '.claude' / 'skills'))]).skills

    def test_a_skill_is_on_by_its_row_else_by_its_place(self):
        first, second = found = self.two()
        self.assertEqual([each.on for each in state.states(found, [])], [False, False])
        self.assertEqual([each.on for each in state.states(found, [self.row(second)])], [False, True])
        built = places.Found(Place('builtin', '/b'), first.skill)
        self.assertEqual([each.on for each in state.states([built], [])], [True])
        self.assertEqual([each.on for each in state.states([built], [self.row(built, False, hashed=False)])], [False])

    def test_the_first_that_is_on_hides_the_others_and_one_that_is_off_hides_nothing(self):
        first, second = found = self.two()
        both = state.states(found, [self.row(first), self.row(second)])
        self.assertEqual([each.hidden_by for each in both], [None, first.place])
        one = state.states(found, [self.row(first, False), self.row(second)])
        self.assertEqual([(each.on, each.hidden_by) for each in one], [(False, None), (True, None)])

    def test_a_change_marks_a_skill_leaves_it_on_and_takes_its_scripts_away(self):
        folder = self.skill(self.place, 'sums')
        (folder / 'run.sh').write_text('echo 1\n')
        found = places.find([Place('agents', str(self.place))]).skills
        rows = [self.row(found[0], scripts=True)]
        made, = state.states(found, rows)
        self.assertEqual((made.on, made.changed, made.has_scripts, made.scripts_allowed), (True, False, True, True))
        (folder / 'run.sh').write_text('echo 2\n')
        made, = state.states(found, rows)
        self.assertEqual((made.on, made.changed, made.has_scripts, made.scripts_allowed), (True, True, True, False))

    def allowed(self, folder, change):
        """Whether a skill's scripts may run by a row of its hash today: before and after `change`, which the hash does
        not see."""
        found = places.find([Place('agents', str(folder.parent))]).skills
        rows = [self.row(found[0], scripts=True)]
        before, = state.states(found, rows)
        change()
        after, = state.states(found, rows)
        self.assertEqual((before.changed, after.changed), (False, False))  # what makes it unsafe
        for made in (before, after):
            self.assertTrue(made.on and made.has_scripts)
            one = state.named(found, rows, found[0].key)
            self.assertFalse(one.look.watched or one.scripts_allowed)
        return before.scripts_allowed, after.scripts_allowed

    def test_no_script_may_run_past_the_names_looked_at(self):
        folder = self.skill(self.place, 'sums')
        for name in ('a', 'scripts'):
            (folder / name).mkdir()
        for number in range(10):
            (folder / 'a' / f'{number}').write_text('x')
        script = folder / 'scripts' / 'run.sh'
        script.write_text('echo 1\n')
        with patch.object(files, 'NAMES_MOST', 8):
            self.assertEqual(self.allowed(folder, lambda: script.write_text('echo 2\n')), (False, False))

    @unittest.skipIf(os.geteuid() == 0, 'root lists every folder')
    def test_no_script_may_run_beside_a_folder_that_cannot_be_listed(self):
        folder = self.skill(self.place, 'sums')
        shut = folder / 'scripts'
        shut.mkdir()
        (shut / 'run.sh').write_text('echo 1\n')
        shut.chmod(0o300)
        self.addCleanup(shut.chmod, 0o700)
        self.assertEqual(self.allowed(folder, lambda: (shut / 'run.sh').write_text('echo 2\n')), (False, False))

    def test_no_script_may_run_with_a_link_that_leads_out(self):
        folder = self.skill(self.place, 'sums')
        real = self.folder / 'run.sh'
        real.write_text('echo 1\n')
        (folder / 'run.sh').symlink_to(real)
        self.assertEqual(self.allowed(folder, lambda: real.write_text('echo 2\n')), (False, False))

    def test_a_skill_there_was_no_time_to_look_at_is_neither_changed_nor_unchanged_and_runs_nothing(self):
        for name in ('first', 'second', 'said'):
            (self.skill(self.place, name) / 'run.sh').write_text('echo 1\n')
        built = self.skill(self.folder / 'built', 'tureen-tools')
        found = places.find([Place('agents', str(self.place)), Place('builtin', str(built.parent))]).skills
        rows = [self.row(found[1], scripts=True)]  # `said`
        fields = ('on', 'changed', 'has_scripts', 'scripts_allowed')

        def made():
            return [tuple(getattr(each, field) for field in fields) for each in state.states(found, rows)]
        self.assertEqual(made(), [(False, False, True, False), (True, False, True, True), (False, False, True, False),
                                  (True, False, False, True)])
        with patch.object(state, 'SECONDS_MOST', -1.0):
            self.assertEqual(made(), [(False, False, None, False), (True, None, None, False),
                                      (False, False, None, False), (True, False, None, True)])
        # Those the person said something of come first.
        order = []
        with patch.object(state, '_look', lambda each, *_more: order.append(each.skill.name) or state.Look(
                False, '', True, True)):
            state.states(found, rows)
        self.assertEqual(order, ['said', 'first', 'second', 'tureen-tools'])

    def test_a_name_kept_for_tureen_is_never_on_elsewhere_and_hides_nothing(self):
        self.skill(self.place, 'tureen-tools')
        # A folder's name that stands in for one is held to it, whatever its case.
        write_skill(self.place, 'Tureen-Other', {'description': 'Another.'})
        built = self.skill(self.folder / 'built', 'tureen-tools')
        found = places.find([Place('agents', str(self.place)), Place('builtin', str(built.parent))]).skills
        made = state.states(found, [self.row(each) for each in found[:2]])
        self.assertEqual([(each.found.skill.name, each.reserved, each.on, each.hidden_by) for each in made],
                         [('Tureen-Other', True, False, None), ('tureen-tools', True, False, None),
                          ('tureen-tools', False, True, None)])

    def test_of_two_of_one_name_in_one_place_the_row_is_the_one_s_whose_hash_it_has_else_the_first_s(self):
        for group in ('a', 'b'):
            (self.skill(self.place / group, 'sums') / 'run.sh').write_text(f'echo {group}\n')
        first, second = found = places.find([Place('agents', str(self.place))]).skills
        place = first.place

        def made(rows):
            each_one = state.states(found, rows)
            one = state.named(found, rows, first.key)
            self.assertIn(dataclasses.replace(one, look=None),
                          [dataclasses.replace(each, look=None) for each in each_one if not each.hidden_by])
            return [(each.on, each.hidden_by, each.changed, each.scripts_allowed) for each in each_one]
        hidden = (False, place, False, False)
        self.assertEqual(made([]), [(False, None, False, False), hidden])
        self.assertEqual(made([self.row(first, scripts=True)]), [(True, None, False, True), hidden])
        # `a/sums` appeared before the one the person said it of.
        rows = [self.row(second, scripts=True)]
        self.assertEqual(made(rows), [hidden, (True, None, False, True)])
        self.assertEqual(made([{**rows[0], 'is_on': False}]), [hidden, (False, None, False, True)])
        # Neither has the row's hash any more.
        (self.place / 'b' / 'sums' / 'run.sh').write_text('echo c\n')
        self.assertEqual(made(rows), [(True, None, True, False), hidden])


if __name__ == '__main__':
    unittest.main()
