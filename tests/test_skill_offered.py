"""Which skills outside a project a run is offered (step 13, WP-298, `skills.offered`), on folders of the test's own:
those that are on, hidden by none and not reserved, by name; none of their files looked at; the most of them and how
many were left out; of folders of one name in one place the one switched on, told by those folders' files alone and in a
bounded time; and what is left out because it cannot be told or kept."""
import os
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from skill_kit import built_in
from src.settings_registry import SKILL_FOLDERS
from src.skills import files, offered, places, state
from src.skills.places import Found, Place
from test_skill_places import PlaceCase

LIBRARY, AGENTS = Place(places.LIBRARY, '/data/skills'), Place('agents', '/h/.agents/skills')
BUILTIN = Place(places.BUILTIN, '/usr/share/builtin')


def found(place: Place, name: str, folder: str = '', description: str = 'What it does.') -> Found:
    return Found(place, SimpleNamespace(name=name, description=description, folder=folder or f'{place.path}/{name}'))


def row(each: Found, on: bool = True, hash: str = 'h') -> dict:
    place, path, name = each.key
    return {'place': place, 'path': path, 'name': name, 'is_on': on, 'switched_at': 1.0, 'scripts': False, 'hash': hash}


def names(made) -> list:
    return [each.skill.name for each in made.skills]


class OfferedTests(unittest.TestCase):
    def test_those_on_and_hidden_by_none_by_name(self):
        skills = [found(LIBRARY, 'zed'), found(LIBRARY, 'off'), found(LIBRARY, 'unsaid'), found(LIBRARY, 'Upper'),
                  found(AGENTS, 'zed'), found(AGENTS, 'off'), found(AGENTS, 'tureen-tools'), found(AGENTS, 'élan'),
                  found(BUILTIN, 'tureen-tools'), found(BUILTIN, 'tureen-quiet')]
        rows = [row(each, on=each.key[2] != 'off' or each.place is AGENTS) for each in skills
                if each.skill.name != 'unsaid' and each.place is not BUILTIN]
        rows.append(row(skills[-1], on=False, hash=''))
        made = offered.offered(skills, rows)
        # By code point; a name is the first's in the places' order, and one that is off hides nothing.
        self.assertEqual(names(made), ['Upper', 'off', 'tureen-tools', 'zed', 'élan'])
        self.assertEqual([each.place.code for each in made.skills],
                         ['library', 'agents', 'builtin', 'library', 'agents'])
        self.assertEqual(made.left, 0)
        self.assertEqual(offered.offered([], rows), offered.Offered((), 0))

    def test_past_the_most_the_first_by_the_places_order_and_how_many_were_left(self):
        skills = [found(LIBRARY, f'z{n:04}') for n in range(offered.MOST - 1)] \
            + [found(AGENTS, 'b'), found(AGENTS, 'c'), found(AGENTS, 'off'), found(BUILTIN, 'a')]
        made = offered.offered(skills, [row(each, on=each.skill.name != 'off') for each in skills[:-1]])
        self.assertEqual((offered.MOST, len(made.skills), made.left), (2000, 2000, 2))
        self.assertEqual(names(made)[:2], ['b', 'z0000'])

    def test_a_folder_whose_path_no_log_can_keep_is_left_out(self):
        skills = [found(LIBRARY, 'sums', '/data/skills/\udcff/sums'), found(LIBRARY, 'other')]
        with self.assertLogs(offered.log, 'WARNING') as logged:
            made = offered.offered(skills, [row(each) for each in skills])
        self.assertEqual((names(made), len(logged.output)), (['other'], 1))


class FindingTests(PlaceCase):
    def test_the_places_are_the_settings_and_no_file_of_a_skill_is_looked_at(self):
        library, further = self.folder / 'data' / 'skills', self.folder / 'further'
        self.skill(library, 'one')
        self.skill(self.place, 'two')
        self.skill(further, 'three')
        self.skill(self.folder / 'builtin', 'tureen-four')
        store = SimpleNamespace(library=str(library), environ={'HOME': str(self.home)})
        asked = []

        def resolve(key, profile):
            asked.append(key)
            return SimpleNamespace(value=[str(further)])
        with built_in(str(self.folder / 'builtin')), patch.object(files, 'look') as looked, \
                patch.object(files, 'digest') as hashed:
            everything = offered.everything(SimpleNamespace(resolve_global=resolve), store)
            made = offered.offered(everything.skills, [row(each) for each in everything.skills])
        self.assertEqual(asked, [SKILL_FOLDERS])
        self.assertEqual(names(made), ['one', 'three', 'tureen-four', 'two'])
        looked.assert_not_called()
        hashed.assert_not_called()

    def test_a_skill_changed_since_it_was_switched_on_is_offered(self):
        self.skill(self.place, 'sums')
        skills = self.find(code='agents').skills
        rows = [row(skills[0], hash='another')]
        self.assertTrue(state.states(skills, rows)[0].changed)
        (unlooked,), late = state.settled(skills, rows)
        self.assertEqual(late, frozenset())
        self.assertEqual((unlooked.on, unlooked.changed, unlooked.has_scripts, unlooked.look), (True, None, None, None))
        self.assertEqual(names(offered.offered(skills, rows)), ['sums'])

    def test_the_folder_is_the_one_found(self):
        folder = self.skill(self.place / 'deep', 'sums')
        skills = self.find(code='agents').skills
        self.assertEqual(Path(offered.offered(skills, [row(skills[0])]).skills[0].skill.folder),
                         Path(os.path.realpath(folder)))


class SameNameTests(PlaceCase):
    """Folders of one name in one place, which have one row between them."""

    def setUp(self):
        super().setUp()
        self.first = self.skill(self.place / 'a', 'sums', 'First.\n')
        self.second = self.skill(self.place / 'b', 'sums', 'Second.\n')
        self.skill(self.place, 'other')
        self.skill(self.folder / 'low', 'sums')
        self.skills = places.find([Place('agents', str(self.place)),
                                   Place(places.FOLDER, str(self.folder / 'low'))]).skills
        self.assertEqual([each.skill.name for each in self.skills], ['other', 'sums', 'sums', 'sums'])

    def rows(self, hash, on=True):
        """Every skill's row, `other`'s with a hash its files have not."""
        return [row(self.skills[0]), row(self.skills[1], on=on, hash=hash), row(self.skills[3])]

    def made(self, rows):
        """(the folders of the `sums` offered, the folders whose files were looked at)."""
        with patch.object(files, 'look', side_effect=files.look) as looked:
            made = offered.offered(self.skills, rows)
        self.assertIn('other', names(made))
        return ([each.skill.folder for each in made.skills if each.skill.name == 'sums'],
                [call.args[0] for call in looked.call_args_list])

    def hash(self, folder):
        return files.digest(files.look(str(folder))).hash

    def test_the_one_switched_on_is_offered_though_another_is_before_it(self):
        first, second = str(self.first), str(self.second)
        self.assertEqual(self.made(self.rows(self.hash(second))), ([second], [first, second]))
        self.assertEqual(self.made(self.rows(self.hash(first))), ([first], [first]))

    def test_with_the_hash_of_neither_or_none_the_first(self):
        first, second = str(self.first), str(self.second)
        self.assertEqual(self.made(self.rows('0' * 64)), ([first], [first, second]))
        self.assertEqual(self.made(self.rows('')), ([first], []))

    def test_off_or_hidden_none_of_their_files_is_looked_at(self):
        low = str(self.folder / 'low' / 'sums')
        self.assertEqual(self.made(self.rows(self.hash(self.second), on=False)), ([low], []))
        library = found(LIBRARY, 'sums')
        self.skills = (library, *self.skills)
        rows = [row(library), row(self.skills[1]), row(self.skills[2]), row(self.skills[4])]
        self.assertEqual(self.made(rows), ([library.skill.folder], []))

    def test_what_is_not_told_in_time_is_offered_to_no_run_and_logged_and_still_hides(self):
        for name in ('late', 'zeal'):
            for parent in ('a', 'b'):
                self.skill(self.place / parent, name)
        skills = self.find(code='agents').skills
        rows = [row(each) for each in skills]
        now = [100.0]
        looked = []
        real = files.look

        def slow(folder, *given, **named):
            looked.append(folder)
            now[0] += state.SECONDS_MOST * 0.4
            return real(folder, *given, **named)
        # The first name is told in the time for them all; the second's is over in its second folder.
        with patch.object(files, 'look', slow), patch.object(state.time, 'monotonic', lambda: now[0]), \
                self.assertLogs(offered.log, 'WARNING') as logged:
            made = offered.offered(skills, rows)
        self.assertEqual(names(made), ['late', 'other'])
        self.assertEqual(len(logged.output), 2)
        self.assertEqual([os.path.basename(folder) for folder in looked], ['late', 'late', 'sums', 'zeal'])


if __name__ == '__main__':
    unittest.main()
