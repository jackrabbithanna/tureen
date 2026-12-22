"""Reading a skill (step 13, WP-295, `skills.reading`): `SKILL.md` by the Agent Skills standard, leniently. The cases
of the standard's reference reader's own tests, written anew; the lenient reading its guide for clients asks for; the
forms Claude Code and Codex write; nothing of a skill's file made but plain values, by either of PyYAML's safe loaders;
a table of malformed files, each ending in a skill or a reason in bounded time; and every code with its words.
Headless: every skill is written by the test in a temporary folder."""
import ast
import dataclasses
import json
import os
import re
import socket
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

import yaml

from skill_kit import write_skill
from src.skills import places, reading, words

# What a test's own constructor records, were a skill's header ever made into anything but plain values.
PLANTED: list = []
# The most one reading may take, in seconds: every case here takes a small part of it.
BOUND = 3.0


def planted(*given):
    PLANTED.append(given)
    return 'planted'


class Case(unittest.TestCase):
    # The loader the reading uses; None for `reading.LOADER`, the C one where the build has it.
    LOADER = None

    def setUp(self):
        temp = tempfile.TemporaryDirectory(prefix='tureen-skills-')
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        if self.LOADER is not None:
            patch = mock.patch.object(reading, 'LOADER', self.LOADER)
            patch.start()
            self.addCleanup(patch.stop)

    def read(self, folder):
        start = time.monotonic()
        result = reading.read_skill(folder)
        self.assertLess(time.monotonic() - start, BOUND)
        self.assertIsInstance(result, (reading.Skill, reading.NoSkill))
        return result

    def skill(self, folder) -> reading.Skill:
        result = self.read(folder)
        self.assertIsInstance(result, reading.Skill, result)
        return result

    def refused(self, folder, code) -> reading.NoSkill:
        result = self.read(folder)
        self.assertIsInstance(result, reading.NoSkill, result)
        self.assertEqual(result.reason.code, code, result)
        return result

    def codes(self, result) -> list:
        return [note.code for note in result.warnings]

    def raw(self, name, data, file='SKILL.md') -> Path:
        folder = self.root / name
        folder.mkdir(parents=True, exist_ok=True)
        (folder / file).write_bytes(data if isinstance(data, bytes) else data.encode('utf-8'))
        return folder


class StandardParserCases(Case):
    """The cases of the reference reader's `test_parser.py`."""

    def test_a_valid_header_and_its_body(self):
        folder = write_skill(self.root, 'my-skill', 'name: my-skill\ndescription: A test skill',
                             '# My Skill\n\nInstructions here.\n')
        skill = self.skill(folder)
        self.assertEqual((skill.name, skill.description), ('my-skill', 'A test skill'))
        self.assertEqual(skill.body, '# My Skill\n\nInstructions here.\n')
        self.assertEqual((skill.folder, skill.file), (str(folder), str(folder / 'SKILL.md')))
        self.assertEqual(skill.warnings, ())
        self.assertEqual((skill.license, skill.compatibility, skill.metadata, skill.version, skill.unused),
                         ('', '', {}, '', {}))
        self.assertFalse(skill.longer)
        self.assertEqual(skill.size, (folder / 'SKILL.md').stat().st_size)

    def test_no_header(self):
        self.refused(self.raw('my-skill', '# No frontmatter here'), 'no_header')

    def test_a_header_that_is_not_closed(self):
        self.refused(self.raw('my-skill', '---\nname: my-skill\ndescription: A test skill\n'), 'header_unclosed')

    def test_a_header_that_is_not_yaml_gives_the_parser_s_line(self):
        result = self.refused(self.raw('my-skill', '---\nname: [invalid\ndescription: broken\n---\nBody here\n'),
                              'yaml_error')
        self.assertEqual(result.reason.facts['line'], 3)
        self.assertTrue(result.reason.facts['problem'])

    def test_a_header_that_is_a_list(self):
        result = self.refused(self.raw('my-skill', '---\n- just\n- a\n- list\n---\nBody\n'), 'header_not_map')
        self.assertEqual(result.reason.facts, {'kind': 'list'})

    def test_a_licence(self):
        folder = write_skill(self.root, 'my-skill', 'name: my-skill\ndescription: A test skill\nlicense: MIT',
                             '# My Skill\n')
        skill = self.skill(folder)
        self.assertEqual((skill.name, skill.license, skill.warnings), ('my-skill', 'MIT', ()))

    def test_metadata_with_a_version_that_is_a_number(self):
        folder = write_skill(self.root, 'my-skill', 'name: my-skill\ndescription: A test skill\nmetadata:\n'
                             '  author: Test Author\n  version: 1.0', 'Body\n')
        skill = self.skill(folder)
        self.assertEqual(skill.metadata, {'author': 'Test Author', 'version': '1.0'})
        self.assertEqual(skill.version, '1.0')
        self.assertEqual(skill.warnings, ())

    def test_no_skill_md(self):
        result = self.refused(self.root, 'no_file')
        self.assertEqual((result.file, result.warnings), ('', ()))

    def test_no_name_gives_way_to_the_folder_s(self):
        skill = self.skill(write_skill(self.root, 'my-skill', 'description: A test skill', 'Body\n'))
        self.assertEqual(skill.name, 'my-skill')
        self.assertEqual(skill.warnings, (reading.Note('name_missing', {'used': 'my-skill'}),))

    def test_no_description(self):
        self.refused(write_skill(self.root, 'my-skill', 'name: my-skill', 'Body\n'), 'no_description')

    def test_skill_md_is_read_before_skill_md_in_lower_case(self):
        folder = write_skill(self.root, 'my-skill', 'name: my-skill\ndescription: upper')
        write_skill(self.root, 'my-skill', 'name: my-skill\ndescription: lower', file='skill.md')
        skill = self.skill(folder)
        self.assertEqual((skill.description, skill.file, skill.warnings), ('upper', str(folder / 'SKILL.md'), ()))

    def test_skill_md_in_lower_case_is_read_with_a_warning(self):
        folder = write_skill(self.root, 'my-skill', 'name: my-skill\ndescription: A test skill', '# My Skill\n',
                             file='skill.md')
        skill = self.skill(folder)
        self.assertEqual((skill.name, skill.description, skill.file), ('my-skill', 'A test skill',
                                                                     str(folder / 'skill.md')))
        self.assertEqual(self.codes(skill), ['lowercase_file'])

    def test_lower_case_with_no_description_keeps_its_warning_with_the_reason(self):
        result = self.refused(write_skill(self.root, 'my-skill', 'name: my-skill', file='skill.md'), 'no_description')
        self.assertEqual(self.codes(result), ['lowercase_file'])
        self.assertTrue(result.file.endswith('skill.md'))

    def test_a_folder_with_neither(self):
        (self.root / 'my-skill').mkdir()
        self.refused(self.root / 'my-skill', 'no_file')

    def test_allowed_tools_is_kept_and_named_and_no_warning(self):
        folder = write_skill(self.root, 'my-skill', 'name: my-skill\ndescription: A test skill\n'
                             'allowed-tools: Bash(jq:*) Bash(git:*)', 'Body\n')
        skill = self.skill(folder)
        self.assertEqual(skill.unused, {'allowed-tools': 'Bash(jq:*) Bash(git:*)'})
        self.assertEqual(skill.warnings, ())


class StandardValidatorCases(Case):
    """The cases of the reference reader's `test_validator.py`: a valid one reads clean, a breach is the warning or the
    reason that fits."""

    def valid(self, name, header):
        skill = self.skill(write_skill(self.root, name, header, 'Body\n'))
        self.assertEqual(skill.warnings, ())
        return skill

    def test_a_valid_skill(self):
        self.valid('my-skill', 'name: my-skill\ndescription: A test skill')

    def test_a_path_that_does_not_exist(self):
        self.refused(self.root / 'nonexistent', 'no_folder')

    def test_a_file_that_is_not_a_folder(self):
        (self.root / 'file.txt').write_text('test')
        self.refused(self.root / 'file.txt', 'not_a_folder')

    def test_a_folder_with_no_skill_md(self):
        (self.root / 'my-skill').mkdir()
        self.refused(self.root / 'my-skill', 'no_file')

    def test_a_name_in_capitals_gives_way_to_the_folder_s(self):
        skill = self.skill(write_skill(self.root, 'MySkill', 'name: MySkill\ndescription: A test skill'))
        self.assertEqual(skill.name, 'MySkill')
        self.assertEqual(skill.warnings, (reading.Note('name_uppercase', {'used': 'MySkill', 'name': 'MySkill'}),))

    def test_a_name_too_long_in_a_folder_as_long_is_no_usable_name(self):
        long = 'a' * 70
        result = self.refused(write_skill(self.root, long, f'name: {long}\ndescription: A test skill'),
                              'no_usable_name')
        self.assertEqual(result.reason.facts, {'folder': long, 'name': long})

    def test_a_name_too_long_gives_way_to_a_usable_folder_s(self):
        skill = self.skill(write_skill(self.root, 'short', f'name: {"a" * 70}\ndescription: A test skill'))
        self.assertEqual((skill.name, self.codes(skill)), ('short', ['name_too_long']))

    def test_a_name_that_begins_with_a_hyphen(self):
        skill = self.skill(write_skill(self.root, '-my-skill', 'name: -my-skill\ndescription: A test skill'))
        self.assertEqual((skill.name, self.codes(skill)), ('-my-skill', ['name_hyphen_end']))

    def test_a_name_with_two_hyphens_in_a_row(self):
        skill = self.skill(write_skill(self.root, 'my--skill', 'name: my--skill\ndescription: A test skill'))
        self.assertEqual((skill.name, self.codes(skill)), ('my--skill', ['name_double_hyphen']))

    def test_a_name_with_an_underscore(self):
        skill = self.skill(write_skill(self.root, 'my_skill', 'name: my_skill\ndescription: A test skill'))
        self.assertEqual((skill.name, self.codes(skill)), ('my_skill', ['name_characters']))

    def test_a_name_that_is_not_the_folder_s_is_the_skill_s_with_a_warning(self):
        skill = self.skill(write_skill(self.root, 'wrong-name', 'name: correct-name\ndescription: A test skill'))
        self.assertEqual(skill.name, 'correct-name')
        self.assertEqual(skill.warnings, (reading.Note('name_not_folder', {'name': 'correct-name',
                                                                           'folder': 'wrong-name'}),))

    def test_a_field_the_standard_does_not_have_is_kept_and_named(self):
        skill = self.skill(write_skill(self.root, 'my-skill', 'name: my-skill\ndescription: A test skill\n'
                                       'unknown_field: should not be here'))
        self.assertEqual(skill.unused, {'unknown_field': 'should not be here'})
        self.assertEqual(skill.warnings, (reading.Note('unknown_fields', {'fields': ['unknown_field']}),))

    def test_every_field_of_the_standard(self):
        skill = self.valid('my-skill', 'name: my-skill\ndescription: A test skill\nlicense: MIT\nmetadata:\n'
                           '  author: Test')
        self.assertEqual((skill.license, skill.metadata), ('MIT', {'author': 'Test'}))

    def test_allowed_tools(self):
        self.valid('my-skill', 'name: my-skill\ndescription: A test skill\nallowed-tools: Bash(jq:*) Bash(git:*)')

    def test_names_of_other_scripts(self):
        for name in ('技能', 'мой-навык', 'навык'):
            with self.subTest(name=name):
                self.assertEqual(self.valid(name, f'name: {name}\ndescription: A skill').name, name)

    def test_a_russian_name_in_capitals(self):
        skill = self.skill(write_skill(self.root, 'НАВЫК', 'name: НАВЫК\ndescription: A skill'))
        self.assertEqual(self.codes(skill), ['name_uppercase'])

    def test_a_description_longer_than_the_standard_s_bound_is_kept_whole(self):
        skill = self.skill(write_skill(self.root, 'my-skill', f'name: my-skill\ndescription: {"x" * 1100}'))
        self.assertEqual(len(skill.description), 1100)
        self.assertEqual(skill.warnings, (reading.Note('description_too_long', {'length': 1100, 'most': 1024}),))

    def test_compatibility(self):
        skill = self.valid('my-skill', 'name: my-skill\ndescription: A test skill\ncompatibility: Requires Python 3.11+')
        self.assertEqual(skill.compatibility, 'Requires Python 3.11+')
        long = self.skill(write_skill(self.root, 'long', f'name: long\ndescription: d\ncompatibility: {"x" * 550}'))
        self.assertEqual(len(long.compatibility), 550)
        self.assertEqual(self.codes(long), ['compatibility_too_long'])

    def test_a_name_is_normalised_before_it_is_held_to_its_folder(self):
        skill = self.valid('caf\u00e9', 'name: cafe\u0301\ndescription: A test skill')
        self.assertEqual(skill.name, 'caf\u00e9')


class LenientTests(Case):
    """What the standard's guide for clients asks of a lenient reader, and the lead's choices for Tureen."""

    def test_a_description_with_a_bare_colon_reads_with_a_warning(self):
        skill = self.skill(write_skill(self.root, 'pdf', 'name: pdf\ndescription: Use this skill when: the user asks '
                                       'about PDFs\nlicense: MIT'))
        self.assertEqual(skill.description, 'Use this skill when: the user asks about PDFs')
        self.assertEqual((skill.license, skill.warnings), ('MIT', (reading.Note('header_mended', {'lines': [3]}),)))

    def test_a_header_still_unread_once_mended_gives_the_first_error_s_line(self):
        result = self.refused(write_skill(self.root, 'pdf', 'description: Use when: x\nname: [oops'), 'yaml_error')
        self.assertEqual(result.reason.facts['line'], 2)

    def test_the_description_is_one_line(self):
        skill = self.skill(write_skill(self.root, 's', 'name: s\ndescription: |\n  First line\n  second\tline  \n\n'
                                       '  third'))
        self.assertEqual((skill.description, skill.warnings), ('First line second line third', ()))

    def test_hidden_characters_are_taken_out_of_the_description(self):
        header = 'name: s\ndescription: "a\\u200Bb c\\u202Ed \\u00ADe\\U000E0041f \\ag\\uFE0Fh"'
        skill = self.skill(write_skill(self.root, 's', header))
        self.assertEqual(skill.description, 'ab cd ef gh')
        self.assertEqual(skill.warnings, (reading.Note('description_hidden', {
            'characters': ['U+200B', 'U+202E', 'U+00AD', 'U+E0041', 'U+0007', 'U+FE0F']}),))

    def test_a_description_of_hidden_characters_alone_is_empty(self):
        result = self.refused(write_skill(self.root, 's', 'name: s\ndescription: "\\u200B\\u200D"'),
                              'description_empty')
        self.assertEqual(self.codes(result), ['description_hidden'])

    def test_a_description_that_is_a_number_a_yes_or_no_or_a_date_is_taken_as_its_text(self):
        for given, text in (('42', '42'), ('true', 'true'), ('2026-01-01', '2026-01-01'), ('1.5', '1.5')):
            with self.subTest(given=given):
                skill = self.skill(write_skill(self.root, 's' + str(len(given)), f'description: {given}\nname: s'))
                self.assertEqual(skill.description, text)
                self.assertIn('description_made_text', self.codes(skill))

    def test_a_description_that_is_no_text_empty_or_nothing_is_no_skill(self):
        for given, code in (('[a, b]', 'description_not_text'), ('{a: b}', 'description_not_text'),
                            ('""', 'description_empty'), ('', 'description_empty'), ('"   "', 'description_empty'),
                            ('!!binary aGVsbG8=', 'description_not_text')):
            with self.subTest(given=given):
                self.refused(write_skill(self.root, 's', f'name: s\ndescription: {given}'), code)

    def test_a_name_with_a_character_that_cannot_be_seen_is_refused(self):
        for given, point in (('"my\\u200Bskill"', 'U+200B'), ('"my\\u202Eskill"', 'U+202E'), ('my<skill>', 'U+003C'),
                             ('"a\\tb"', 'U+0009'), ('my\uff1eskill', 'U+FF1E'), ('"tag\\U000E0041"', 'U+E0041'),
                             ('"soft\\u00ADhyphen"', 'U+00AD')):
            with self.subTest(name=given):
                result = self.refused(write_skill(self.root, 'skill', f'name: {given}\ndescription: d'),
                                      'name_refused')
                self.assertEqual(result.reason.facts['character'], point)

    def test_a_name_refused_once_normalised(self):
        # A full-width angle bracket is no angle bracket until it is normalised, as the standard's reader does.
        result = self.refused(write_skill(self.root, 'skill', 'name: a\uff1cb\ndescription: d'), 'name_refused')
        self.assertEqual(result.reason.facts, {'name': 'a\uff1cb', 'character': 'U+FF1C'})

    def test_a_folder_s_name_is_held_to_the_same(self):
        result = self.refused(write_skill(self.root, 'my\u200bskill', 'name: my-skill\ndescription: d'),
                              'folder_name_refused')
        self.assertEqual(result.reason.facts, {'folder': 'my\u200bskill', 'character': 'U+200B'})

    def test_a_name_that_is_no_text_gives_way_to_the_folder_s(self):
        for given, code in (('42', 'name_not_text'), ('2026-01-01', 'name_not_text'), ('[a, b]', 'name_not_text'),
                            ('true', 'name_not_text'), ('', 'name_empty'), ('"  "', 'name_empty')):
            with self.subTest(name=given):
                skill = self.skill(write_skill(self.root, 'folder-name', f'name: {given}\ndescription: d'))
                self.assertEqual((skill.name, self.codes(skill)), ('folder-name', [code]))

    def test_with_no_usable_name_there_is_no_skill(self):
        for folder in ('.hidden', 'has space', 'a' * 65, 'what?'):
            with self.subTest(folder=folder):
                self.refused(write_skill(self.root, folder, 'name: Not Valid\ndescription: d'), 'no_usable_name')
                self.refused(write_skill(self.root, folder, 'description: d'), 'no_usable_name')

    def test_a_usable_folder_name_may_have_capitals_underscores_and_dots(self):
        skill = self.skill(write_skill(self.root, 'My_Skill.v2', 'description: d'))
        self.assertEqual(skill.name, 'My_Skill.v2')

    def test_licence_compatibility_and_metadata_that_are_not_as_the_standard_has_them(self):
        skill = self.skill(write_skill(self.root, 's', 'name: s\ndescription: d\nlicense: 2026\ncompatibility: 3.11\n'
                                       'metadata: [a, b]'))
        self.assertEqual((skill.license, skill.compatibility, skill.metadata), ('2026', '3.11', {}))
        self.assertEqual(self.codes(skill), ['license_not_text', 'compatibility_not_text', 'metadata_not_map'])
        listed = self.skill(write_skill(self.root, 't', 'name: t\ndescription: d\ncompatibility: [a]\nlicense: {a: b}'))
        self.assertEqual((listed.license, listed.compatibility), ('', ''))

    def test_metadata_values_are_made_text(self):
        skill = self.skill(write_skill(self.root, 's', 'name: s\ndescription: d\nmetadata:\n  version: 2\n'
                                       '  tags: [a, b]\n  when: 2026-01-01\n  1: one\n  author: Me'))
        self.assertEqual(skill.metadata, {'version': '2', 'tags': '["a", "b"]', 'when': '2026-01-01', '1': 'one',
                                          'author': 'Me'})
        self.assertEqual(skill.version, '2')
        self.assertEqual(skill.warnings, (reading.Note('metadata_not_text', {'keys': ['tags']}),))

    def test_a_byte_order_mark_and_every_line_ending(self):
        skill = self.skill(self.raw('s', b'\xef\xbb\xbf---\r\nname: s\r\ndescription: d\r\n---\r\nbody\r\nmore\rend'))
        self.assertEqual((skill.description, skill.body, skill.warnings), ('d', 'body\nmore\nend', ()))

    def test_bytes_that_are_no_utf_8_are_replaced_with_a_warning(self):
        skill = self.skill(self.raw('s', b'---\nname: s\ndescription: caf\xe9\n---\nbody \xff\n'))
        self.assertEqual((skill.description, skill.body), ('caf\ufffd', 'body \ufffd\n'))
        self.assertEqual(self.codes(skill), ['not_utf8'])

    def test_the_body_is_as_written_and_nothing_in_it_is_run_or_filled_in(self):
        body = ('\n# Deploy\n\n!`git status --short`\n\nRun with $ARGUMENTS and $0 in ${CLAUDE_SKILL_DIR}.\n'
                '```!\nrm -rf /nothing\n```\n')
        skill = self.skill(write_skill(self.root, 's', 'name: s\ndescription: d', body))
        self.assertEqual(skill.body, body)

    def test_a_line_that_closes_the_header_may_have_spaces_after_it(self):
        skill = self.skill(self.raw('s', '--- \nname: s\ndescription: d\n---\t\nbody'))
        self.assertEqual(skill.body, 'body')

    def test_records_are_frozen(self):
        skill = self.skill(write_skill(self.root, 's', 'name: s\ndescription: d'))
        with self.assertRaises(dataclasses.FrozenInstanceError):
            skill.name = 'other'
        refused = self.refused(self.root / 'none', 'no_folder')
        with self.assertRaises(dataclasses.FrozenInstanceError):
            refused.reason = None


class OtherAgentsFormsTests(Case):
    """Skills as Claude Code and Codex write theirs."""

    def test_claude_code_s_further_fields_are_kept_in_the_file_s_order_and_named(self):
        header = '\n'.join((
            'name: deploy', 'description: Deploy the app. Use when the user asks to ship.',
            'allowed-tools: Bash(git:*) Read', 'hooks:', '  PreToolUse:', '    - matcher: Bash', '      hooks:',
            '        - type: command', '          command: ./scripts/check.sh', 'model: sonnet', 'context: fork',
            'agent: Explore', 'disable-model-invocation: true', 'user-invocable: false', 'argument-hint: "[target]"',
            'when_to_use: When a release is asked for.', 'paths: ["src/**", "*.toml"]', 'effort: high',
            'shell: bash', 'x-other: 3'))
        body = '\n## Steps\n\n!`git log -1`\n\nShip $ARGUMENTS to production.\n'
        skill = self.skill(write_skill(self.root, 'deploy', header, body))
        unused = ['allowed-tools', 'hooks', 'model', 'context', 'agent', 'disable-model-invocation', 'user-invocable',
                  'argument-hint', 'when_to_use', 'paths', 'effort', 'shell', 'x-other']
        self.assertEqual(list(skill.unused), unused)
        self.assertEqual(skill.unused['hooks'], {'PreToolUse': [{'matcher': 'Bash', 'hooks': [
            {'type': 'command', 'command': './scripts/check.sh'}]}]})
        self.assertEqual((skill.unused['disable-model-invocation'], skill.unused['user-invocable'],
                          skill.unused['paths'], skill.unused['x-other']), (True, False, ['src/**', '*.toml'], 3))
        self.assertEqual(skill.warnings, (reading.Note('unknown_fields', {'fields': unused[1:]}),))
        self.assertEqual(skill.body, body)
        json.dumps(skill.unused, allow_nan=False)

    def test_codex_s_agents_file_beside_skill_md_is_not_opened(self):
        folder = write_skill(self.root, 'pdf-tools', 'name: pdf-tools\ndescription: Work with PDFs.\nmetadata:\n'
                             '  short-description: PDFs', '# PDF tools\n')
        (folder / 'agents').mkdir()
        (folder / 'agents' / 'openai.yaml').write_text('interface:\n  display_name: "PDF Tools"\n'
                                                       'policy:\n  allow_implicit_invocation: false\n')
        opened = []
        real_open = os.open

        def recording(path, *given, **named):
            opened.append(os.fspath(path))
            return real_open(path, *given, **named)

        with mock.patch.object(reading.os, 'open', side_effect=recording):
            skill = self.skill(folder)
        self.assertEqual((skill.name, skill.metadata, skill.warnings), ('pdf-tools', {'short-description': 'PDFs'}, ()))
        # One folder at a time from the root, and `SKILL.md` alone of the files.
        self.assertEqual(opened, ['/', *os.path.realpath(folder / 'SKILL.md').split('/')[1:]])


class PlainValuesTests(Case):
    """Nothing of a skill's file is made but plain values."""

    def test_the_loader_is_safe_load_s_and_no_other(self):
        self.assertIs(reading.LOADER, getattr(yaml, 'CSafeLoader', yaml.SafeLoader))
        self.assertTrue(issubclass(reading.LOADER, yaml.constructor.SafeConstructor))
        for unsafe in (yaml.constructor.FullConstructor, yaml.constructor.UnsafeConstructor,
                       yaml.constructor.Constructor):
            self.assertFalse(issubclass(reading.LOADER, unsafe), unsafe)
        tree = ast.parse(Path(reading.__file__).read_text())
        used = {f'yaml.{node.attr}' for node in ast.walk(tree)
                if isinstance(node, ast.Attribute) and isinstance(node.value, ast.Name) and node.value.id == 'yaml'}
        self.assertEqual(used, {'yaml.load', 'yaml.YAMLError', 'yaml.SafeLoader'})
        loads = [node for node in ast.walk(tree) if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute)
                 and node.func.attr == 'load' and isinstance(node.func.value, ast.Name) and node.func.value.id == 'yaml']
        self.assertEqual(len(loads), 2)
        for call in loads:
            self.assertEqual([(keyword.arg, getattr(keyword.value, 'id', None)) for keyword in call.keywords],
                             [('Loader', 'LOADER')])

    def test_a_python_tag_is_a_reason_and_makes_nothing(self):
        PLANTED.clear()
        tag = f'!!python/object/apply:{__name__}.planted'
        # The probe is live: a loader that makes objects calls it.
        self.assertEqual(yaml.load(f'a: {tag} [1]', Loader=yaml.UnsafeLoader), {'a': 'planted'})
        self.assertEqual(PLANTED, [(1,)])
        PLANTED.clear()
        for header in (f'name: s\ndescription: d\nx: {tag} [1]', f'name: s\ndescription: {tag} [1]',
                       f'name: s\ndescription: d\nx: !!python/object/new:{__name__}.Case {{}}',
                       'name: s\ndescription: d\nx: !!python/name:os.system', f'{tag} [1]: d'):
            with self.subTest(header=header):
                result = self.refused(write_skill(self.root, 's', header), 'yaml_error')
                self.assertIn('python', result.reason.facts['problem'])
        self.assertEqual(PLANTED, [])

    def test_kept_values_are_plain_json(self):
        header = ('name: s\ndescription: d\nwhen: 2026-01-01\nat: 2026-01-01 10:00:00\nnan: .nan\ninf: -.inf\n'
                  f'big: 0x{"f" * 4000}\nblob: !!binary aGVsbG8=\nset: !!set {{b, a}}\nomap: !!omap [{{x: 1}}, {{y: 2}}]\n'
                  'keys: {1: one, null: none, false: no, 2026-01-01: day}\nfloat: 1.5\nnested: {a: [1, {b: null}]}')
        skill = self.skill(write_skill(self.root, 's', header))

        def plain(value):
            if isinstance(value, dict):
                return all(isinstance(key, str) and plain(item) for key, item in value.items())
            if isinstance(value, list):
                return all(plain(item) for item in value)
            return value is None or isinstance(value, (str, int, float, bool))

        self.assertTrue(plain(skill.unused), skill.unused)
        json.dumps(skill.unused, allow_nan=False)
        unused = skill.unused
        self.assertEqual((unused['when'], unused['at'], unused['nan'], unused['inf']),
                         ('2026-01-01', '2026-01-01T10:00:00', 'nan', '-inf'))
        self.assertEqual((unused['blob'], unused['set'], unused['omap']), ('aGVsbG8=', ['a', 'b'], [['x', 1], ['y', 2]]))
        self.assertEqual(unused['keys'], {'1': 'one', 'null': 'none', 'false': False, '2026-01-01': 'day'})
        self.assertTrue(unused['big'].startswith('0xfff'))
        self.assertEqual((unused['float'], unused['nested']), (1.5, {'a': [1, {'b': None}]}))

    def test_a_value_that_holds_itself_or_is_too_long_is_a_note(self):
        many = ', '.join(f'item-{number}' for number in range(600))
        header = (f'name: s\ndescription: d\nself: &x [*x]\nlist: &l [{many}]\nthrice: [*l, *l, *l]\n'
                  'metadata:\n  huge: [*l, *l, *l]\n  version: "1"')
        skill = self.skill(write_skill(self.root, 's', header))
        self.assertEqual((skill.unused['self'], skill.unused['thrice']), (reading.TOO_LONG, reading.TOO_LONG))
        self.assertEqual(len(skill.unused['list']), 600)
        self.assertEqual((skill.metadata['huge'], skill.version), (reading.TOO_LONG, '1'))
        self.assertIn(reading.Note('field_too_long', {'fields': ['metadata.huge', 'self', 'thrice'],
                                                      'most': reading.VALUE_MOST}), skill.warnings)

    def test_an_alias_bomb_is_read_in_bounded_time(self):
        lines = ['name: s', 'description: d', 'a0: &a0 [x, x, x, x, x, x, x, x, x, x]']
        lines += [f'a{level}: &a{level} [' + ', '.join([f'*a{level - 1}'] * 10) + ']' for level in range(1, 12)]
        lines += [f'f{number}: *a11' for number in range(500)]
        skill = self.skill(write_skill(self.root, 's', '\n'.join(lines)))
        self.assertEqual(skill.unused['a0'], ['x'] * 10)
        self.assertEqual((skill.unused['a11'], skill.unused['f499']), (reading.TOO_LONG, reading.TOO_LONG))
        self.assertLessEqual(len(json.dumps(skill.unused)), reading.VALUES_MOST + 64 * 1024)


class MalformedTests(Case):
    """A file of any size or shape ends in a skill or a reason, never a fault, each in bounded time (`Case.read`)."""

    def test_a_table_of_malformed_files(self):
        bomb = '\n'.join(['name: s', 'description: d', 'a0: &a0 [x, x, x, x, x, x, x, x, x, x]']
                         + [f'a{n}: &a{n} [' + ', '.join([f'*a{n - 1}'] * 10) + ']' for n in range(1, 9)])
        indented = 'name: s\ndescription: d\nk:\n' + ''.join(' ' * depth + 'k:\n' for depth in range(1, 110))
        table = (
            ('empty', b'', 'no_header'),
            ('binary', bytes(range(256)) * 64, 'no_header'),
            ('nuls', b'\0' * 4096, 'no_header'),
            ('a nul in the header', b'---\nname: s\ndescription: a\0b\n---\n', 'yaml_error'),
            ('only the first line', b'---', 'header_unclosed'),
            ('only the first line and a newline', b'---\n', 'header_unclosed'),
            ('an empty header', b'---\n---\n', 'header_not_map'),
            ('unclosed', b'---\nname: s\ndescription: d\nbody', 'header_unclosed'),
            ('a header that is a list', b'---\n- a\n- b\n---\n', 'header_not_map'),
            ('a header that is text', b'---\njust some words\n---\n', 'header_not_map'),
            ('a header that is a number', b'---\n42\n---\n', 'header_not_map'),
            ('100,000 nested brackets', ('---\ndescription: ' + '[' * 100_000 + '\n---\n').encode(), 'header_too_long'),
            ('nested brackets within the bound', ('---\ndescription: ' + '[' * 2000 + ']' * 2000 + '\n---\n').encode(),
             'header_too_deep'),
            ('nested braces within the bound', ('---\nd: ' + '{a: ' * 1500 + '\n---\n').encode(), 'header_too_deep'),
            ('nesting past the bound', ('---\nname: s\ndescription: d\nx: ' + '[' * (reading.NESTING_MOST + 1)
                                        + ']' * (reading.NESTING_MOST + 1) + '\n---\n').encode(), 'header_too_deep'),
            ('nesting at the bound', ('---\nname: s\ndescription: d\nx: ' + '[' * reading.NESTING_MOST
                                     + ']' * reading.NESTING_MOST + '\n---\n').encode(), 'skill'),
            ('a header of many keys at the bound', ('---\nname: s\ndescription: d\n' + ''.join(
                f'k{number}: v\n' for number in range(700)) + '---\n').encode(), 'skill'),
            ('a header past its bound', ('---\nname: s\ndescription: d\n' + ''.join(
                f'k{number}: v\n' for number in range(1200)) + '---\n').encode(), 'header_too_long'),
            ('an alias bomb', f'---\n{bomb}\nlol: *a8\n---\n'.encode(), 'skill'),
            ('a key that is a map', b'---\n? {a: 1}\n: x\nname: s\ndescription: d\n---\n', 'yaml_error'),
            ('a key that is a list', b'---\n[a, b]: x\nname: s\ndescription: d\n---\n', 'yaml_error'),
            ('a name that is a number', b'---\nname: 7\ndescription: d\n---\n', 'skill'),
            ('a name that is a date', b'---\nname: 2026-12-21\ndescription: d\n---\n', 'skill'),
            ('a name that is a list', b'---\nname: [a]\ndescription: d\n---\n', 'skill'),
            ('a number too long to make', ('---\nname: s\ndescription: d\nn: ' + '1' * 5000 + '\n---\n').encode(),
             'header_value'),
            ('a date that is no date', b'---\nname: s\ndescription: d\nwhen: 0000-01-01\n---\n', 'header_value'),
            ('blocks nested deeply', f'---\n{indented}---\n'.encode(), 'skill'),
            ('an anchor never defined', b'---\nname: s\ndescription: *nowhere\n---\n', 'yaml_error'),
            ('tabs for indentation', b'---\nname: s\nmetadata:\n\tversion: 1\ndescription: d\n---\n', 'yaml_error'),
        )
        for name, data, code in table:
            with self.subTest(case=name):
                folder = self.raw('s', data)
                if code == 'skill':
                    self.skill(folder)
                else:
                    self.refused(folder, code)

    def test_a_fifo_a_socket_and_a_folder_named_skill_md(self):
        fifo = self.root / 'fifo'
        fifo.mkdir()
        os.mkfifo(fifo / 'SKILL.md')
        self.assertEqual(self.refused(fifo, 'file_is_special').reason.facts, {'kind': 'pipe'})
        sock = self.root / 'sock'
        sock.mkdir()
        with socket.socket(socket.AF_UNIX) as listening:
            listening.bind(str(sock / 'SKILL.md'))
        self.assertEqual(self.refused(sock, 'file_is_special').reason.facts, {'kind': 'socket'})
        (self.root / 'folder' / 'SKILL.md').mkdir(parents=True)
        self.refused(self.root / 'folder', 'file_is_folder')

    def test_a_fifo_reached_by_a_link_inside_the_folder(self):
        folder = self.root / 'fifo'
        folder.mkdir()
        os.mkfifo(folder / 'pipe')
        os.symlink('pipe', folder / 'SKILL.md')
        self.refused(folder, 'file_is_special')

    def test_a_file_that_cannot_be_read(self):
        folder = write_skill(self.root, 's', 'name: s\ndescription: d')
        os.chmod(folder / 'SKILL.md', 0)
        self.addCleanup(os.chmod, folder / 'SKILL.md', 0o600)
        if os.geteuid() == 0:
            self.skill(folder)  # root reads it whatever its mode
        else:
            self.assertTrue(self.refused(folder, 'unreadable').reason.facts['error'])

    def test_links(self):
        outside = write_skill(self.root, 'outside', 'name: outside\ndescription: d')
        folder = self.root / 'out'
        folder.mkdir()
        os.symlink(outside / 'SKILL.md', folder / 'SKILL.md')
        result = self.refused(folder, 'link_out')
        self.assertEqual(result.reason.facts, {'target': os.path.realpath(outside / 'SKILL.md')})
        relative = self.root / 'relative'
        relative.mkdir()
        os.symlink('../outside/SKILL.md', relative / 'SKILL.md')
        self.refused(relative, 'link_out')
        itself = self.root / 'itself'
        itself.mkdir()
        os.symlink('SKILL.md', itself / 'SKILL.md')
        self.assertTrue(self.refused(itself, 'unreadable').reason.facts['error'])
        dangling = self.root / 'dangling'
        dangling.mkdir()
        os.symlink('nowhere.md', dangling / 'SKILL.md')
        self.refused(dangling, 'unreadable')
        to_folder = self.root / 'to-folder'
        to_folder.mkdir()
        os.symlink('.', to_folder / 'SKILL.md')
        self.refused(to_folder, 'link_out')

    def test_a_link_that_ends_inside_the_folder_is_read(self):
        folder = self.root / 'inside'
        (folder / 'docs').mkdir(parents=True)
        (folder / 'docs' / 'real.md').write_text('---\nname: inside\ndescription: d\n---\nbody')
        os.symlink('docs/real.md', folder / 'SKILL.md')
        skill = self.skill(folder)
        self.assertEqual((skill.name, skill.body, skill.file), ('inside', 'body', str(folder / 'SKILL.md')))
        # The folder itself may be a link (WP-296's to decide where): both ends are made real.
        os.symlink('inside', self.root / 'linked')
        self.assertEqual(self.skill(self.root / 'linked').name, 'inside')

    def test_a_folder_inside_the_link_swapped_between_the_look_and_the_open_is_not_entered(self):
        folder, outside = self.root / 'inside', self.root / 'outside'
        (folder / 'docs').mkdir(parents=True)
        outside.mkdir()
        for each, text in ((folder / 'docs', 'body'), (outside, 'OUTSIDE')):
            (each / 'real.md').write_text(f'---\nname: inside\ndescription: d\n---\n{text}')
        os.symlink('docs/real.md', folder / 'SKILL.md')
        real = reading.open_checked

        def swapped(path, *rest):
            os.rename(folder / 'docs', folder / 'kept')
            os.symlink(outside, folder / 'docs')
            return real(path, *rest)
        with mock.patch.object(reading, 'open_checked', swapped):
            skill, text = reading.read_with_text(folder)
        self.assertEqual((skill.reason.code, text), ('unreadable', ''))
        self.assertIn('changed since it was checked', skill.reason.facts['error'])

    def test_the_whole_text_is_of_the_same_read_and_the_folder_s_real_path_may_be_given(self):
        folder = write_skill(self.root, 'v2', 'description: d', 'body\r\n')
        os.symlink('v2', self.root / 'sums')
        with mock.patch.object(reading, 'open_checked', side_effect=reading.open_checked) as opened:
            skill, text = reading.read_with_text(self.root / 'sums', os.path.realpath(folder))
        opened.assert_called_once()
        self.assertEqual((skill.name, skill.folder, skill.file), ('sums', str(self.root / 'sums'),
                                                                  str(self.root / 'sums' / 'SKILL.md')))
        self.assertEqual(text, '---\ndescription: d\n---\nbody\n')
        self.assertEqual(skill, self.skill(self.root / 'sums'))
        none, text = reading.read_with_text(self.root / 'nothing')
        self.assertEqual((none.reason.code, text), ('no_folder', ''))

    def test_a_link_past_40_others_is_no_skill_and_never_a_fault(self):
        for links in (41, 1000):
            folder = self.root / f'c{links}'
            folder.mkdir()
            (folder / 'real.md').write_text('---\nname: c\ndescription: d\n---\n')
            for number in range(links):
                os.symlink(f'l{number + 1}' if number + 1 < links else 'real.md', folder / f'l{number}')
            os.symlink('l0', folder / 'SKILL.md')
            self.assertEqual(self.refused(folder, 'unreadable').reason.facts,
                             {'error': 'Too many levels of symbolic links'})

    def test_a_file_of_ten_megabytes_is_read_to_its_bound_and_said_to_be_longer(self):
        header = '---\nname: big\ndescription: A large skill\n---\n'
        pad = 'x' * ((reading.MOST_BYTES - len(header)) % 2 == 0)
        data = (header + pad).encode() + 'é'.encode() * (5 * 1024 * 1024)
        folder = self.raw('big', data)
        skill = self.skill(folder)
        self.assertTrue(skill.longer)
        self.assertEqual(skill.size, len(data))
        self.assertGreater(skill.size, 10 * 1024 * 1024)
        self.assertEqual(skill.warnings, (reading.Note('file_too_long', {'size': len(data),
                                                                         'most': reading.MOST_BYTES}),))
        # Cut at a whole character: the bound falls inside the last one, which is left out, and nothing is replaced.
        self.assertEqual(len((header + skill.body).encode()), reading.MOST_BYTES - 1)
        self.assertTrue(skill.body.endswith('é'))
        self.assertNotIn('\ufffd', skill.body)
        unclosed = self.raw('unclosed', b'---\nname: s\n' + b'description: d\n' * (700 * 1024))
        self.refused(unclosed, 'header_unclosed')


class PythonLoaderStandardParserCases(StandardParserCases):
    LOADER = yaml.SafeLoader


class PythonLoaderStandardValidatorCases(StandardValidatorCases):
    LOADER = yaml.SafeLoader


class PythonLoaderLenientTests(LenientTests):
    LOADER = yaml.SafeLoader


class PythonLoaderOtherAgentsFormsTests(OtherAgentsFormsTests):
    LOADER = yaml.SafeLoader


class PythonLoaderPlainValuesTests(PlainValuesTests):
    LOADER = yaml.SafeLoader

    def test_the_loader_is_safe_load_s_and_no_other(self):
        self.assertIs(reading.LOADER, yaml.SafeLoader)


class PythonLoaderMalformedTests(MalformedTests):
    LOADER = yaml.SafeLoader


class WordsTests(unittest.TestCase):
    FACTS = {'target': '/elsewhere/SKILL.md', 'error': 'Permission denied', 'line': 3, 'problem': 'a problem',
             'character': 'U+200B', 'folder': 'folder', 'size': 10 * 1024 * 1024, 'lines': [3, 5],
             'characters': ['U+200B', 'U+202E'], 'used': 'folder', 'name': 'name', 'keys': ['version'],
             'fields': ['hooks', 'model'], 'kind': 'list', 'length': 2000, 'most': 1024}

    def test_every_code_has_words_and_no_words_are_without_a_code(self):
        self.assertEqual(len(reading.REASONS), len(set(reading.REASONS)))
        self.assertEqual(len(reading.WARNINGS), len(set(reading.WARNINGS)))
        self.assertEqual(set(reading.REASONS) & set(reading.WARNINGS), set())
        self.assertEqual(set(words.WORDS), {*reading.REASONS, *reading.WARNINGS, places.REPLACED})
        for code in words.WORDS:
            for facts in (self.FACTS, {}):
                with self.subTest(code=code, facts=bool(facts)):
                    said = words.note_words(reading.Note(code, facts))
                    self.assertTrue(said and said[0].isupper(), said)
                    self.assertNotIn('{', said)
                    self.assertNotEqual(said, code)

    def test_every_code_the_reader_gives_is_listed_and_tested_here(self):
        # Every code the reader gives a reason or a note, every name_ code it gives way with, and the two it makes from
        # a field's name.
        tree = ast.parse(Path(reading.__file__).read_text())
        listed = {id(item) for node in ast.walk(tree) if isinstance(node, ast.Assign)
                  and any(getattr(target, 'id', None) in ('REASONS', 'WARNINGS') for target in node.targets)
                  for item in ast.walk(node.value)}
        given = {node.args[0].value for node in ast.walk(tree) if isinstance(node, ast.Call)
                 and getattr(node.func, 'id', None) in ('_Refused', 'Note') and isinstance(node.args[0], ast.Constant)}
        given |= {node.value for node in ast.walk(tree) if isinstance(node, ast.Constant) and id(node) not in listed
                  and isinstance(node.value, str) and re.fullmatch(r'name(_[a-z]+)+', node.value)}
        self.assertIn("f'{key}_not_text'", Path(reading.__file__).read_text())
        given.update(f'{key}_not_text' for key in ('license', 'compatibility'))
        self.assertEqual(given, set(reading.REASONS) | set(reading.WARNINGS))
        text = Path(__file__).read_text()
        for code in reading.REASONS + reading.WARNINGS:
            with self.subTest(code=code):
                self.assertIn(f"'{code}'", text)

    def test_the_figures_in_the_words_are_the_reader_s(self):
        self.assertIn(f'{reading.DESCRIPTION_MOST:,}', words.note_words(reading.Note('description_too_long')))
        self.assertIn(f'{reading.HEADER_MOST:,}', words.note_words(reading.Note('header_too_long')))
        self.assertIn(f'{reading.COMPATIBILITY_MOST}', words.note_words(reading.Note('compatibility_too_long')))
        self.assertIn(f'{reading.NAME_MOST}', words.note_words(reading.Note('name_too_long')))
        self.assertIn(f'{reading.MOST_BYTES // 1024} KiB', words.note_words(reading.Note('file_too_long')))

    def test_a_few_in_full(self):
        said = {code: words.note_words(reading.Note(code, self.FACTS)) for code in words.WORDS}
        self.assertEqual(said['no_file'], 'This folder has no SKILL.md.')
        self.assertEqual(said['description_too_long'], 'The description is longer than 1,024 characters.')
        self.assertEqual(said['name_refused'], 'The skill’s name holds U+200B, a character a name may not hold.')
        self.assertEqual(said['yaml_error'], 'The header of SKILL.md is not valid YAML, at line 3: a problem')
        self.assertEqual(said['unknown_fields'], 'The header has fields the standard does not have, kept to be shown '
                                                 'and acted on by nothing: hooks, model.')
        self.assertEqual(said['header_mended'], 'The header is valid YAML only once a value that holds a colon is put '
                                                'in quotes, at line 3, 5.')
        self.assertTrue(said['file_too_long'].startswith('SKILL.md is 10'))
        self.assertEqual(words.note_words(reading.Note('yaml_error', {'line': None, 'problem': 'p'})),
                         'The header of SKILL.md is not valid YAML: p')
        self.assertEqual(words.note_words(reading.Note('not_a_code')), 'not_a_code')

    def test_the_words_of_a_reading(self):
        with tempfile.TemporaryDirectory(prefix='tureen-skills-') as temp:
            result = reading.read_skill(temp)
        self.assertEqual(words.note_words(result.reason), 'This folder has no SKILL.md.')


if __name__ == '__main__':
    unittest.main()
