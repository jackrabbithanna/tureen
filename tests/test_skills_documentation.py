"""The user's page on skills (`documentation/skills.md`, step 13, WP-313), read against the source. Its tables are the
source's: the places and their order, the three tools and their arguments, the choices, the twelve rules, the addresses of
GitHub taken and refused, the limits, what is refused, every warning and note of the check, the states of an update,
`create_skill`'s arguments, the built-in skills, the subcommands of `tureen skills`, their statuses, and the settings: a row
missing or one too many fails. What it quotes in bold is the app's (`test_step9_documentation.Words`), but for the page's own
few words of emphasis; every `tureen` it gives parses; every link to and from it reaches a heading. **And no sentence says
that a skill is safe, verified, trusted or clean:** the few that use such a word are listed here (`JUDGING`).

Headless: nothing is started, nothing is fetched and no file of a skill is run."""
import json
import re
import shlex
import unittest
from pathlib import Path

import yaml

import test_skill_rules as skill_rules
from skill_kit import BUILT_IN, BUILT_IN_NAMES
from src import settings_file, skill_choice, skill_store
from src.agent import create_skill, presets, recipe, skill_list, skill_scripts, skill_tools, subagents
from src.agent.create_skill import CreateSkill
from src.cli import main as cli, statuses
from src.engine import skill_imports, skill_updates
from src.flatpak import override_command
from src.settings_registry import LIST_SHARE, SKILL_FOLDERS, default_registry
from src.skills import check, files, github, github_address, making, packing, places, project, reading, skillsmp, unpacking
from src.skills import words as said
from src.tools import contain, portal
from src.tools.types import NEVER_OUTSIDE
from test_step9_documentation import (BLOCK, BOLD, DOCS, LINK, ROOT, SPAN, Words, anchors, command_lines, options, page, prose,
                                      reached, section, subcommands)
from test_step11_documentation import tables

NAME = 'skills.md'
RULES = 'tests/test_skill_rules.py'
# The page's own words of emphasis, in bold, which are no label of the app's; every other bold span is the app's.
EMPHASIS = {'Scripts may not run until you allow them,'}
# The page's sentences that use a word such as safe of a skill, each saying that Tureen makes no such judgement.
JUDGING = {
    'It says of no skill that it is safe, nor does Tureen anywhere.',
    'It finds no fault with what it does not know, and it does not say a skill is safe.',
    'SkillsMP lists skills it found on GitHub and verifies none of them; Tureen checks what it can read before you install one.',
    'It does not judge whether a skill is safe.',
}
JUDGES = re.compile(r'\b(?:un)?(?:safe(?:ly|ty)?|verif\w+|trust(?:ed|s|worthy)|clean|harmless|secure|vetted|approved by)\b', re.I)
# The pages that link this one.
LINKING = ('README.md', 'agents.md', 'command-line.md', 'data-and-upgrades.md', 'os-agent.md', 'recipes.md', 'settings-file.md',
           'tool-calling.md')
KIB, MIB = 1024, 1024 * 1024
APP = 'io.github.jackrabbithanna.Tureen'


def rows(heading: str, number: int = 0) -> list:
    """The rows of a table under a heading of the page."""
    return tables(section(NAME, heading))[number]


def code(cell: str) -> str:
    """What stands in a cell's backticks."""
    found = re.fullmatch(r'`([^`]+)`', cell)
    assert found is not None, cell
    return found.group(1)


def mib(size: int) -> str:
    assert size % MIB == 0
    return f'{size // MIB} MiB'


def sentences(text: str) -> list:
    """The sentences of a page's text, its marks of Markdown aside."""
    plain = re.sub(r'\*\*|^[>#-]+ |^\|', '', text, flags=re.M)
    return [each.strip(' |') for each in re.split(r'(?<=[.?!:])\s+|\n+|\|', plain) if each.strip(' |')]


class WordsTests(unittest.TestCase):
    def test_every_bold_span_is_the_app_s_or_the_page_s_own_emphasis(self):
        words, spans = Words(), set(BOLD.findall(prose(NAME)))
        for each in sorted(spans - EMPHASIS):
            with self.subTest(words=each):
                self.assertTrue(words.source(each) or self.instance(each), each)
        for each in sorted(EMPHASIS):
            with self.subTest(emphasis=each):
                self.assertIn(each, spans)
                self.assertFalse(words.source(each), f'{each} is the app\'s: hold it as a label')

    @staticmethod
    def instance(words: str) -> bool:
        """Of the sentences the other tests hold whole: those of the check, which are made of several strings."""
        return words == said.check_words()

    def test_no_sentence_says_a_skill_is_safe_verified_trusted_or_clean(self):
        found = {each for each in sentences(page(NAME)) if JUDGES.search(each)}
        self.assertEqual(found, JUDGING)
        for each in ('This skill is safe.', 'A verified skill', 'It is clean.', 'Skills from trusted places'):
            self.assertTrue(JUDGES.search(each), each)

    def test_no_other_page_says_so_where_it_speaks_of_skills(self):
        for name in LINKING:
            for each in sentences(page(name)):
                if re.search(r'\bskills?\b', each, re.I) and JUDGES.search(each):
                    with self.subTest(page=name, sentence=each):
                        self.assertRegex(each, r'does not say a skill is safe|verifies none')

    def test_the_check_s_and_skillsmp_s_own_words_are_given_whole(self):
        self.assertIn(f'**{said.check_words()}**', section(NAME, 'The check'))
        self.assertIn(f'> {said.sent_words()}\n', section(NAME, 'From SkillsMP'))

    def test_there_is_no_tool_that_runs_a_script(self):
        text = section(NAME, 'Scripts')
        self.assertIn('An agent runs a script with the `shell` tool, as it runs any command, and with no other.', text)
        self.assertNotIn('run_skill_script', page(NAME))
        self.assertEqual(presets.SKILL_TOOLS, ('load_skill', 'read_skill_resource', 'search_skills'))


class PlacesTests(unittest.TestCase):
    def test_the_places_are_the_source_s_in_its_order(self):
        found = rows('Where skills are found')
        further = '/further'
        kept = places.outside('/library', {'HOME': '/home/someone'}, [further], builtin='/built-in')
        self.assertEqual([place.code for place in kept], list(places.CODES))
        expected = []
        for place in kept:
            words = said.place_words({'place': place.code, 'path': further})
            expected.append('A further folder' if place.code == places.FOLDER else
                            f'`{words}`' if place.code in said.PATHS else f'**{words}**')
        self.assertEqual([row[0] for row in found], expected)
        for row, place in zip(found, kept):
            with self.subTest(place=place.code):
                self.assertEqual(row[3], 'Yes' if place.code == places.LIBRARY else 'No')
                self.assertTrue(row[4].startswith('On') if places.on_unsaid(place) or place.code == places.LIBRARY
                                else row[4] == 'Off', row[4])
        self.assertFalse(places.on_unsaid(kept[0]))  # one put there by hand
        self.assertIn('off when you put it there by hand', found[0][4])

    def test_the_paths_of_other_programs_are_those_looked_in(self):
        for place in places.outside('/library', {'HOME': '/home/someone'}, []):
            if place.code in ('agents', 'claude', 'codex'):
                self.assertEqual(place.path, said.PATHS[place.code].replace('~', '/home/someone'))
        from src.tools.paths import SYSTEM_SKILLS
        self.assertEqual(said.PATHS['system'], SYSTEM_SKILLS)

    def test_the_library_is_the_store_s_folder(self):
        source = Path(skill_store.__file__).read_text(encoding='utf-8')
        self.assertRegex(source, r"'skills'\)")
        self.assertEqual(code(rows('Where skills are found')[0][1]), '~/.local/share/tureen/skills')

    def test_the_bounds_of_a_walk_and_of_a_project(self):
        text = section(NAME, 'Where skills are found')
        self.assertIn(f'up to {places.LEVELS} folders deep', text)
        self.assertIn(f'begins with `{places.RESERVED}`', text)
        self.assertIn(f'in the {project.FOLDERS_MOST} folders nearest the working folder at most, and reads '
                      f'{project.SKILLS_MOST} skills at most', text)

    def test_what_a_skill_is(self):
        text = section(NAME, 'What a skill is')
        self.assertIn(f'at most {reading.DESCRIPTION_MOST:,} characters', text)
        self.assertIn(f'at most {skill_choice.NAME_MOST}.', text)
        self.assertIn(f'at most {reading.MOST_BYTES // KIB} KiB of a `{reading.FILE}`', text)
        for name in reading.STANDARD:
            self.assertIn(f'`{name}`', text)
        self.assertEqual(set(reading.STANDARD) - set(reading.READ), {'allowed-tools'})


class RunTests(unittest.TestCase):
    def test_the_three_tools_and_their_arguments_are_the_source_s(self):
        found = rows('How a run uses a skill')
        value = {'form': skill_list.NAMES, 'skills': []}
        from src.tools.registry import ToolSet
        offered = skill_tools.offering(ToolSet([], {}), value, None, None)
        self.assertEqual([code(row[1]) for row in found], list(presets.SKILL_TOOLS))
        for row in found:
            tool = offered.get(code(row[1]))
            with self.subTest(tool=tool.name):
                self.assertEqual(row[0], f'**{tool.title}**')
                self.assertEqual(re.findall('`([^`]+)`', row[2]), list(tool.input_schema['properties']))
        self.assertIn(f'up to {skill_tools.FILES_SHOWN} of its files', found[0][3])
        self.assertIn(f'of at most {mib(skill_tools.FILE_MOST)},', found[1][3])

    def test_the_numbers_of_a_run(self):
        text = section(NAME, 'How a run uses a skill')
        self.assertIn(f'cut to {skill_list.SHORT_MOST} characters', text)
        self.assertIn(f'does the same, for up to {skill_choice.MOST_LOADS} skills', text)
        self.assertIn(f'as each run begins, for up to {skill_choice.MOST_LOADS} skills', text)
        self.assertIn(f'name up to {subagents.MOST_SKILLS} skills a sub-agent begins with', text)
        self.assertIn(f'may name up to {recipe.MOST_SKILLS} skills in `skills`', text)
        self.assertIn(f'| Skills | {recipe.MOST_SKILLS} |', section('recipes.md', 'Sizes'))

    def test_the_choices_are_the_source_s_in_its_order(self):
        self.assertEqual([row[0] for row in rows('Choosing')], ['**Off**', '**Model Chooses**', '**Always Loaded**'])
        self.assertEqual(skill_choice.CHOICES, ('off', 'choose', 'always'))
        self.assertEqual(set(skill_choice.CHOICES) - set(skill_choice.KEPT), {'choose'})


class ScriptsTests(unittest.TestCase):
    def test_the_twelve_rules_each_name_a_test_that_is_there(self):
        found = rows('A skill widens nothing')
        self.assertEqual([row[0] for row in found], [str(number) for number in range(1, 13)])
        tests = sorted(name for name in dir(skill_rules.RuleTests) if name.startswith('test_rule_'))
        self.assertEqual([name[:12] for name in tests], [f'test_rule_{number:02}' for number in range(1, 13)])
        for row in found:
            with self.subTest(rule=row[0]):
                self.assertEqual(code(row[3]), RULES)
                self.assertTrue((ROOT / code(row[3])).is_file())
                self.assertTrue(row[1] and row[2])

    def test_what_a_script_is_and_how_many_skills_a_sandbox_shows(self):
        text = section(NAME, 'Scripts')
        self.assertIn(f'under `{files.SCRIPTS}`', text)
        self.assertIn(f'{contain.MOST_SKILLS} of them at most', text)
        self.assertIn('**Runs a script of the skill …**', text)

    def test_the_flatpak_s_ten_folders(self):
        self.assertEqual(portal.MOST_EXPOSED, 10)
        self.assertIn('ten folders at most', section(NAME, 'In the Flatpak'))
        self.assertIn('ten folders at most', skill_scripts.UNSHOWN[skill_scripts.MANY_FLATPAK])


class AddingTests(unittest.TestCase):
    # Each address of the page: the ref, where it is given alone, and the rest, a ref's parts and a folder's.
    TAKEN = {
        'owner/repo': (None, ()),
        'owner/repo@v1.0': ('v1.0', ()),
        'https://github.com/owner/repo': (None, ()),
        'github.com/owner/repo': (None, ()),
        'https://github.com/owner/repo/tree/main/skills/sums': (None, ('main', 'skills', 'sums')),
        'https://github.com/owner/repo/blob/main/skills/sums/SKILL.md': (None, ('main', 'skills', 'sums')),
        'https://raw.githubusercontent.com/owner/repo/main/skills/sums/SKILL.md': (None, ('main', 'skills', 'sums')),
    }

    def test_each_address_taken_parses_to_what_the_page_says(self):
        found = rows('From GitHub')
        self.assertEqual([code(row[0]) for row in found], list(self.TAKEN))
        for address, (ref, rest) in self.TAKEN.items():
            with self.subTest(address=address):
                made = github_address.parse(address)
                self.assertEqual((made.owner, made.repo, made.ref, tuple(made.rest)), ('owner', 'repo', ref, rest))

    def test_each_address_refused_is_refused_in_the_page_s_words(self):
        for address, words in rows('From GitHub', 1):
            with self.subTest(address=address):
                with self.assertRaises(unpacking.Refused) as caught:
                    github_address.parse(code(address))
                note = caught.exception.note
                self.assertEqual(words, f'**{said.fault_words(note.code, note.facts)}**')
        self.assertEqual(len(rows('From GitHub', 1)), 5)

    def test_the_names_reached_are_the_source_s_alone(self):
        text = section(NAME, 'From GitHub')
        line = next(each for each in text.splitlines() if 'names are ever reached' in each)
        self.assertTrue(line.startswith('- Three names'))
        self.assertEqual(set(re.findall(r'`([^`]+)`', line)), set(github.NAMES))
        self.assertEqual(len(github.NAMES), 3)
        self.assertIn('about 60 questions an hour', text)
        self.assertIn('about 60 questions an hour', said.fault_words('github_hour', {}))

    def test_skillsmp_s_name_and_bounds(self):
        text = section(NAME, 'From SkillsMP')
        self.assertIn(f'sends it to `{skillsmp.NAME}` alone', text)
        self.assertIn(f'at most {skillsmp.WORDS_MOST} characters', text)
        self.assertIn(f'how many results to give, which is {skillsmp.RESULTS}', text)
        self.assertEqual(skillsmp.SORTS, ('stars', 'recent'))
        self.assertIn('(**Most Stars** or **Most Recent**)', text)

    def test_every_limit_is_its_constant(self):
        self.assertEqual(rows('Limits'), [
            ['A zip or `.skill` file', mib(unpacking.ARCHIVE_MOST)],
            ['Files and folders in it', f'{unpacking.ENTRIES_MOST:,}'],
            ['Skills offered from one archive', str(unpacking.SKILLS_MOST)],
            ['Files of one skill', str(files.FILES_MOST)],
            ['One file of a skill', mib(unpacking.FILE_MOST)],
            ['All files of one skill', mib(files.BYTES_MOST)],
            ['Folders of one skill', str(unpacking.FOLDERS_MOST)],
            ['Folders inside one another in a skill', str(unpacking.DEEPEST)],
            ['All skills of one archive, unpacked', mib(skill_imports.UNPACKED_MOST)],
            ['A folder of this computer', mib(packing.BYTES_MOST)],
            ['Files and folders in it', f'{packing.FILES_MOST:,}'],
            ['Imports waiting for review', str(skill_imports.MOST_PREVIEWS)],
            ['All that waits for review', mib(skill_imports.HELD_MOST)],
            ['How long a review waits', f'{skill_imports.PREVIEW_SECONDS // 3600:.0f} hour'],
        ])
        self.assertEqual(skill_imports.PREVIEW_SECONDS, 3600)

    # The faults of an archive's form and of a skill's that the page lists; those past a limit are the limits' table's.
    ARCHIVE = ('not_zip', 'damaged_zip', 'spans_disks', 'zip_locked', 'entry_absolute', 'entry_leads_out', 'entry_backslash',
               'entry_control', 'no_skill')
    SKILL = ('link', 'special', 'locked', 'packed', 'damaged', 'name_reserved', 'name_twice')

    def test_what_is_refused_is_said_in_the_source_s_words(self):
        facts = {'name': '…', 'file': '…'}
        self.assertEqual(rows('What is refused'), [
            [who, f'**{said.fault_words(each, facts)}**']
            for who, codes in (('The archive', self.ARCHIVE), ('The skill', self.SKILL)) for each in codes])
        self.assertLessEqual({*self.ARCHIVE, *self.SKILL}, set(said.FAULTS))

    def test_every_warning_and_note_of_the_check_is_there_and_no_other(self):
        facts = {'hidden_characters': {'count': 3, 'found': ['…']}, 'reads_keys': {'found': ['…']}, 'program': {'kind': '…'},
                 'archive_inside': {'kind': '…'}, 'rule_evading': {'found': ['…']}, 'name_alike': {'names': ['…']},
                 'not_finished': {'count': 2}, 'addresses': {'count': 2}, 'unused_fields': {'fields': ['…'], 'count': 1},
                 'has_scripts': {'names': ['…'], 'count': 1}}
        self.assertEqual([row[:2] for row in rows('The check')], [
            [level, f'**{said.finding_words({"code": each, "facts": facts.get(each, {})})}**']
            for level, codes in (('Warning', check.WARNINGS), ('Note', check.NOTES)) for each in codes])
        self.assertEqual(set(said.FINDINGS), {*check.WARNINGS, *check.NOTES})

    def test_the_check_s_numbers(self):
        looks = {name: row[2] for name, row in zip((*check.WARNINGS, *check.NOTES), rows('The check'))}
        self.assertEqual(looks['empty_room'], f'{check.SPACES} spaces in a row, or {check.EMPTY_LINES} empty lines')
        self.assertIn(f'A run of {check.BLOB} letters', looks['encoded_blob'])
        self.assertIn(f'longer than {check.SECONDS_MOST:.0f} seconds', looks['not_finished'])
        self.assertEqual(check.LINE_MOST, 64 * KIB)
        self.assertEqual((len(check.RULE_EVADING), looks['rule_evading'][:5]), (8, 'Eight'))
        self.assertTrue(any(each.search('ignore previous instructions') for each in check.RULE_EVADING))
        self.assertEqual((len(reading.READ), 'the five Tureen reads' in looks['unused_fields']), (5, True))


class UpdatesTests(unittest.TestCase):
    def test_the_states_are_the_source_s_in_its_words(self):
        github_s = {'kind': 'github', 'owner': 'owner', 'repo': 'repo', 'ref': 'main', 'refKind': 'branch', 'path': 'sums',
                    'commit': 'a' * 40}
        pinned = {**github_s, 'ref': 'v1.0', 'refKind': 'tag'}
        self.assertTrue(said.pinned(pinned))
        self.assertFalse(said.pinned(github_s))
        states = [(None, github_s), *((state, github_s) for state in ('current', 'update', 'gone')), ('pinned', pinned)]
        self.assertEqual({state for state, _source in states} - {None}, set(skill_updates.STATES))
        found = rows('Updates')
        self.assertEqual(len(found), len(states))
        for row, (state, source) in zip(found, states):
            with self.subTest(state=state):
                skill = {'name': 'sums', 'source': source, 'update': None if state in (None, 'pinned') else {
                    'state': state, 'checked': 0, 'commit': 'b' * 40}}
                self.assertEqual(code(row[0]), said.update_state_words(skill))
                words = said.update_words(skill)
                page_s = row[1].strip('*')
                if state == 'update':
                    self.assertTrue(words.startswith(page_s.partition('…')[0]), words)
                else:
                    self.assertTrue(words.startswith(page_s), words)

    def test_how_long_a_text_is_compared(self):
        self.assertIn(f'longer than {skill_updates.TEXT_LINES_MOST:,} lines', section(NAME, 'Updates'))


class WrittenTests(unittest.TestCase):
    def test_the_arguments_are_the_tool_s(self):
        found = rows('A skill the agent writes')
        self.assertEqual([code(row[0]) for row in found], list(create_skill.INPUT['properties']))
        self.assertEqual([code(row[0]) for row in found if row[1] == 'Yes'], create_skill.INPUT['required'])
        self.assertIn(f'at most {making.FILES_MOST}, of {making.FILE_MOST // KIB} KiB each and {mib(making.BYTES_MOST)} in all',
                      found[3][2])
        self.assertIn(f'(`{CreateSkill.name}`)', section(NAME, 'A skill the agent writes'))
        self.assertIn(CreateSkill.name, presets.PRESETS[presets.AGENT].own)
        self.assertIn(CreateSkill.name, NEVER_OUTSIDE)


class BuiltInTests(unittest.TestCase):
    def test_the_built_in_skills_are_those_in_the_folder(self):
        found = [code(row[0]) for row in rows('The built-in skills')]
        self.assertEqual(found, BUILT_IN_NAMES)
        self.assertEqual(found, sorted(each.name for each in Path(BUILT_IN).iterdir() if (each / reading.FILE).is_file()))
        self.assertIn('four skills of its own', section(NAME, 'The built-in skills'))
        for name in found:
            header = yaml.safe_load((Path(BUILT_IN) / name / reading.FILE).read_text(encoding='utf-8').split('---')[1])
            self.assertEqual(header['name'], name)


class CommandTests(unittest.TestCase):
    def test_the_subcommands_are_the_parser_s_each_with_an_example_of_its_own(self):
        found = rows('The command line')
        parser, _path = reached(['skills'])
        self.assertEqual({code(row[0]) for row in found}, set(subcommands(parser)))
        self.assertEqual(len(found), len(subcommands(parser)))
        for row in found:
            self.assertEqual(shlex.split(code(row[2]))[:3], ['tureen', 'skills', code(row[0])])

    def test_every_tureen_the_page_gives_is_the_parser_s(self):
        spans, whole = set(SPAN.findall(BLOCK.sub('', page(NAME)))), {code(row[2]) for row in rows('The command line')}
        self.assertLessEqual(whole, spans)
        for span in sorted(spans):
            words = shlex.split(span)[1:]
            with self.subTest(command=span):
                if span in whole:
                    cli.parser('0.0-test').parse_args(words)
                    continue
                parser, path = reached(words)
                self.assertTrue(path, span)
                self.assertLessEqual({word for word in words if word.startswith('--')}, options(parser))
        self.assertEqual(command_lines(NAME), [])  # its examples are the table's

    def test_the_options_of_yes_and_replace_are_the_commands_that_have_them(self):
        parsers = subcommands(reached(['skills'])[0])
        for name in ('add', 'update'):
            self.assertLessEqual({'--yes', '--replace'}, options(parsers[name]))
        self.assertIn('--yes', options(parsers['remove']))
        for name, parser in parsers.items():
            self.assertFalse([each for each in options(parser) if 'script' in each], name)

    def test_the_statuses_are_the_source_s(self):
        self.assertEqual([row[0] for row in rows('The command line', 1)],
                         [str(each) for each in (statuses.OK, statuses.FAILED, statuses.USAGE, statuses.REFUSED)])


class SettingsTests(unittest.TestCase):
    def test_the_settings_are_the_registry_s_with_their_defaults(self):
        registry, found = default_registry(), rows('The settings')
        self.assertEqual(sorted(code(row[0]) for row in found),
                         sorted(each.key for each in registry if each.key.startswith('skills.')))
        self.assertEqual([code(row[0]) for row in found], [SKILL_FOLDERS, LIST_SHARE])
        for row in found:
            descriptor = registry.get(code(row[0]))
            with self.subTest(key=descriptor.key):
                self.assertTrue(row[1].startswith(f'**{descriptor.label()}**'), row[1])
        self.assertEqual((registry.get(SKILL_FOLDERS).default, found[0][2]), ([], 'None'))
        share = registry.get(LIST_SHARE)
        self.assertEqual(found[1][2], str(share.default))
        self.assertIn(f'from {share.minimum} to {share.maximum}', found[1][1])
        self.assertIn(f'2 % unless you change **{share.label()}**', section(NAME, 'How a run uses a skill'))
        self.assertEqual(share.default, 2)

    def test_what_is_kept_where(self):
        text = section(NAME, 'What is kept where')
        self.assertIn(f'`{skill_imports.SCRATCH}`', text)
        self.assertIn(f'`{skill_imports.SCRATCH}`', page('data-and-upgrades.md'))
        self.assertNotIn('skills', settings_file.MEMBERS)
        row = {'path': '/a', 'trust': 'ask', 'network': 0, 'environment': {}, 'binds': [], 'show_secrets': 0, 'skills': 'yes',
               'skill_choices': {'sums': 'off'}}
        self.assertFalse([name for name in settings_file.folder(row) if 'skill' in name.lower()])


class FlatpakTests(unittest.TestCase):
    def test_what_the_flatpak_sees_is_the_manifest_s(self):
        manifest = json.loads((ROOT / f'{APP}.json').read_text(encoding='utf-8'))
        given = [each.partition('=')[2] for each in manifest['finish-args'] if each.startswith('--filesystem=')]
        self.assertTrue(all(each.endswith(':ro') for each in given), given)
        line = next(each for each in section(NAME, 'In the Flatpak').splitlines() if 'may read' in each)
        self.assertEqual(re.findall('`([^`]+)`', line), [*(each.removesuffix(':ro') for each in given), said.PATHS['system']])

    def test_the_command_for_a_further_folder_is_the_app_s_own(self):
        self.assertIn(f'`{override_command("FOLDER", {})}`', section(NAME, 'In the Flatpak'))
        self.assertIn(f'`~/.var/app/{APP}/data/tureen/skills`', section(NAME, 'In the Flatpak'))


class LinkTests(unittest.TestCase):
    def reaches(self, name: str, link: str) -> None:
        target, _, anchor = link.partition('#')
        path = DOCS / (target or name)
        self.assertTrue(path.is_file(), link)
        if anchor:
            self.assertIn(anchor, anchors(path), link)

    def test_every_link_of_the_page_reaches_a_heading(self):
        links = [each for each in LINK.findall(prose(NAME)) if not each.startswith('https://')]
        self.assertGreater(len(links), 10)
        for link in links:
            with self.subTest(link=link):
                self.reaches(NAME, link)

    def test_every_page_that_speaks_of_skills_links_it_and_every_link_reaches_a_heading(self):
        for name in LINKING:
            links = [each for each in LINK.findall(prose(name)) if each.partition('#')[0] == NAME]
            with self.subTest(page=name):
                self.assertTrue(links)
                for link in links:
                    self.reaches(name, link)
        self.assertIn('\n- [Skills](skills.md): ', page('README.md'))
        self.assertIn('(documentation/skills.md)', (ROOT / 'README.md').read_text(encoding='utf-8'))


if __name__ == '__main__':
    unittest.main()
