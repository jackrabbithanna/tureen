"""`tureen skills` (step 13, WP-296, `cli.skills`): the skills outside a project listed, shown and switched from a
terminal.

The tests call `cli.main(argv)` in this process against an engine in this process, reached over a socket by a client
of kind `command` (`test_cli_agent.Case`). Every place a skill is looked for in is under a temporary home folder of
the test's own (`SkillCase` of `test_skill_calls` does the same)."""
import io
import json
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import test_cli_agent
import test_cli_chat
import test_tool_run
from archive_kit import archive
from archive_kit import skill as packed_skill
from skill_kit import BUILT_IN_NAMES, built_in, write_skill
from src.cli import skills, statuses
from src.cli.output import width_of
from src.cli.service import Service, marked_words
from src.engine.artifacts import write_whole
from src.settings_registry import SKILL_FOLDERS
from src.skills import places
from src.skills.words import place_words
from test_cli_chat import VERSION, Piped, setUpModule, tearDownModule  # noqa: F401
from test_cli_run import Terminal
from test_chat_run import done, piece
from test_cli_agent import MODEL

GIVES = 'tureen skills list gives the skills.'


class Case(test_cli_agent.Case):
    def setUp(self):
        super().setUp()
        self.home = os.path.join(self.folder_of_files, 'person')
        self.agents = os.path.join(self.home, '.agents', 'skills')
        self.claude = os.path.join(self.home, '.claude', 'skills')
        self.library = self.db.skills.library
        os.mkdir(self.home)
        self.db.skills.environ = {'HOME': self.home}
        # And no built-in skill, as anywhere in the suite: a case that wants them says so (`built_in`).
        named = patch.object(places, 'SYSTEM', os.path.join(self.folder_of_files, 'etc'))
        named.start()
        self.addCleanup(named.stop)

    def skill(self, parent, name, body='Do it.\n', **header) -> Path:
        return write_skill(parent, name, {'name': name, 'description': f'What {name} does.', **header}, body)

    def three(self):
        """Skills in three places: sums in two of them, one with a script, and a folder that is none."""
        self.skill(self.library, 'poems')
        (self.skill(self.agents, 'sums') / 'run.sh').write_text('echo 1\n')
        self.skill(self.claude, 'sums')
        write_skill(self.claude, 'mute', {'name': 'mute'})

    def said(self, *argv, status=statuses.OK, err=''):
        """What `tureen skills ARGV` prints on standard output."""
        made = self.tureen('skills', *argv)
        self.assertEqual((made[0], made[2]), (status, err))
        return made[1]

    def cells(self, *argv, err=''):
        return [line.split('\t') for line in self.said('list', *argv, err=err).splitlines()]

    def on_a_terminal(self, *argv, columns=80):
        out = Terminal()
        with patch.dict(os.environ, {'COLUMNS': str(columns)}):
            status, text, _err = self.tureen('skills', *argv, out=out)
        self.assertEqual(status, statuses.OK)
        return text


class ListTests(Case):
    def mute(self) -> str:
        return f'tureen: {self.claude}/mute holds no skill: The skill has no description.\n'

    def test_each_skill_is_listed_under_its_place_with_its_marks(self):
        self.three()
        self.assertEqual(self.cells(err=self.mute()), [
            ['Tureen’s library', 'poems', 'Off', '', 'What poems does.'],
            ['~/.agents/skills', 'sums', 'Off', 'has scripts, which may not run', 'What sums does.'],
            ['~/.claude/skills', 'sums', 'Off', '', 'What sums does.']])
        for place in ('agents', 'claude'):
            self.said('on', 'sums', '--place', place)
        text = self.on_a_terminal('list')
        self.assertEqual(text, f'Tureen’s library ({self.library})\n'
                               '  poems  Off  What poems does.\n'
                               '\n'
                               '~/.agents/skills\n'
                               '  sums  On   has scripts, which may not run  What sums does.\n'
                               '\n'
                               '~/.claude/skills\n'
                               '  sums  On   hidden by ~/.agents/skills  What sums does.\n')
        self.said('off', 'sums', '--place', 'agents')
        self.assertEqual([row[1:4] for row in self.cells(err=self.mute())], [
            ['poems', 'Off', ''], ['sums', 'Off', 'has scripts, which may not run'], ['sums', 'On', '']])

    def test_one_place_alone_by_its_code_or_a_further_folder_s_path(self):
        self.three()
        mine, yours = os.path.join(self.home, 'mine'), os.path.join(self.home, 'yours')
        self.db.settings.set(SKILL_FOLDERS, [mine, yours])
        self.skill(mine, 'verse')
        self.skill(yours, 'verse')
        self.assertEqual([row[:2] for row in self.cells('--place', 'agents')], [['~/.agents/skills', 'sums']])
        self.assertEqual([row[:2] for row in self.cells('--place', 'folder')], [[mine, 'verse'], [yours, 'verse']])
        self.assertEqual([row[:2] for row in self.cells('--place', yours + '/')], [[yours, 'verse']])
        self.said('list', '--place', 'codex', err='tureen: No skill was found. Skills are looked for in: '
                                                  '~/.codex/skills\n')
        for command in (('list',), ('show', 'verse'), ('on', 'verse')):
            self.said(*command, '--place', '/nowhere', status=statuses.USAGE, err=(
                'tureen: No skills are kept in /nowhere. Give one of these places, or the path of a further folder: '
                'library, agents, claude, codex, system, folder, builtin\n'))
        # Two further folders are two places.
        self.said('on', 'verse', '--place', 'folder', status=statuses.USAGE, err=(
            f'tureen: verse is in more than one place. Give --place with one of these: {mine}, {yours}\n'))
        self.assertEqual(self.said('on', 'verse', '--place', yours), f'verse in {yours} is on.\n')

    def test_with_nothing_found_it_says_where_skills_are_looked_for(self):
        self.said('list', err=(f'tureen: No skill was found. Skills are looked for in: Tureen’s library '
                               f'({self.library}), ~/.agents/skills, ~/.claude/skills, ~/.codex/skills, '
                               '/etc/codex/skills\n'))
        self.said('list', '--place', 'builtin', err='tureen: No skill was found.\n')

    def test_tureen_s_own_are_listed_under_built_in_and_one_is_shown_and_switched(self):
        with built_in():
            self.assertEqual([row[:4] for row in self.cells()], [['Built in', name, 'On', ''] for name in BUILT_IN_NAMES])
            lines = self.on_a_terminal('list').splitlines()
            self.assertEqual(lines[0], 'Built in')
            self.assertEqual([line.split()[:2] for line in lines[1:]], [[name, 'On'] for name in BUILT_IN_NAMES])
            self.assertIn('License: GPL-3.0-or-later\n', self.said('show', 'tureen-tools', '--no-text'))
            self.assertEqual(self.said('off', 'tureen-tools'), 'tureen-tools in Built in is off.\n')
            self.assertEqual([row[2] for row in self.cells('--place', 'builtin')],
                             ['Off' if name == 'tureen-tools' else 'On' for name in BUILT_IN_NAMES])
            self.assertEqual(self.said('on', 'tureen-tools'), 'tureen-tools in Built in is on.\n')

    def test_a_place_whose_walk_was_cut_is_said(self):
        for name in ('one', 'three', 'two'):
            self.skill(self.agents, name)
        with patch.object(places, 'FOLDERS_MOST', 2):
            _status, _out, err = self.tureen('skills', 'list')
        self.assertIn('tureen: Not all of ~/.agents/skills was looked through', err)

    def test_what_was_not_looked_at_is_not_said(self):
        self.three()
        with patch('src.skills.state.SECONDS_MOST', -1.0):
            found = self.command_client.list_skills()['skills']
            self.assertEqual({skill['hasScripts'] for skill in found}, {None})
            self.assertEqual({row[3] for row in self.cells(err=self.mute())}, {''})

    def test_a_reserved_name_a_changed_skill_and_two_of_a_name_in_one_place_are_marked(self):
        self.skill(self.agents, 'tureen-tools')
        folder = self.skill(self.agents, 'sums')
        self.skill(os.path.join(self.agents, 'zoo'), 'sums', 'Do another thing.\n')
        self.said('on', 'sums')
        (folder / 'more.md').write_text('More.\n')
        self.assertEqual([row[1:4] for row in self.cells()], [
            ['sums', 'On', 'changed'], ['tureen-tools', 'Off', 'name kept for Tureen’s built-in skills'],
            ['sums', 'Off', 'hidden by another folder of this name in the same place']])
        self.assertIn(f'Another folder of this name in the same place: {self.agents}/zoo/sums\n',
                      self.said('show', 'sums'))

    def test_a_line_is_cut_to_the_terminal_s_width_and_no_mark_is(self):
        self.three()
        self.skill(self.agents, 'long', description='word ' * 60)
        self.said('on', 'sums', '--place', 'agents')
        for columns in (30, 50, 80, 120):
            with self.subTest(columns=columns):
                text = self.on_a_terminal('list', '--place', 'agents', columns=columns)
                self.assertLessEqual(max(width_of(line) for line in text.splitlines()), columns)
                self.assertIn('has scripts, which may not run', ' '.join(text.split()))
                self.assertIn('…', text)
        self.assertEqual(len(self.on_a_terminal('list', '--place', 'agents').splitlines()), 3)

    def test_json_is_the_call_s_result(self):
        self.three()
        found = self.command_client.list_skills()
        self.assertEqual(json.loads(self.said('list', '--json')), found)
        one = json.loads(self.said('list', '--place', 'claude', '--json'))
        self.assertEqual(one, {part: [each for each in found[part] if each['place'] == 'claude'] for part in found})
        self.assertEqual((len(one['skills']), len(one['unread']), len(one['places'])), (1, 1, 1))


class ShowTests(Case):
    def test_a_skill_is_shown_whole_with_its_warnings_in_words_and_its_text(self):
        folder = self.skill(self.agents, 'sums', '# Sums\n\nAdd them.\n', license='MIT', metadata={'version': '1.2'},
                            compatibility='Needs python3', model='large', hooks={'run': ['x']})
        (folder / 'scripts').mkdir()
        (folder / 'scripts' / 'add.py').write_text('print(1)\n')
        shown = self.said('show', 'sums')
        text = (folder / 'SKILL.md').read_text()
        self.assertEqual(shown, (
            f'Name: sums\nPlace: ~/.agents/skills\nFolder: {folder}\nDescription: What sums does.\n'
            'State: Off · has scripts, which may not run\nVersion: 1.2\nLicense: MIT\nCompatibility: Needs python3\n\n'
            'Other fields\n  Tureen acts on none of these.\n  model: large\n  hooks: {"run": ["x"]}\n\n'
            f'Files\n  SKILL.md ({len(text)} bytes)\n  scripts/add.py (9 bytes)\n\n'
            'Warnings\n  The header has fields the standard does not have, kept to be shown and acted on by nothing: '
            'model, hooks.\n\nSKILL.md:\n') + text)
        without = self.said('show', 'sums', '--no-text')
        self.assertEqual(without, shown[:shown.index('\nSKILL.md:')])
        self.assertEqual(json.loads(self.said('show', 'sums', '--json')),
                         self.command_client.get_skill({'place': 'agents', 'name': 'sums'}))

    def test_of_an_installed_skill_it_says_where_it_came_from_and_what_the_check_found(self):
        notes = b'a\n<!-- x -->\nyou are\x1b now \xe2\x80\x8b\n'
        packed = write_whole(self.engine, archive(*packed_skill('sums', more={'notes.md': notes, 'run.sh': b'id\n'})), 'application/zip')
        held = self.engine.unpack_skills({'artifact': packed['artifactId'], 'name': 'sums.zip'})
        self.engine.install_skills({'id': held['id'], 'skills': [{'name': 'sums'}]})
        shown = self.said('show', 'sums', '--no-text')
        self.assertIn('\nInstalled from: The zip sums.zip\n', shown)
        self.assertNotIn('have changed since', shown)
        self.assertTrue(shown.endswith(
            '\n\nFound when it was installed\n'
            '  notes.md, line 2: It holds 2 characters that cannot be seen: U+001B, U+200B.\n'.replace('line 2', 'line 3')
            + '  notes.md, line 2: It holds a comment that is not shown when the text is displayed, and that a model reads.\n'
              '  It has scripts: run.sh.\n'), shown)
        (Path(self.db.skills.library) / 'sums' / 'run.sh').write_text('ls\n')
        self.assertIn('Its files have changed since it was installed.\n', self.said('show', 'sums', '--no-text'))
        commit = 'c0ffee' + '0' * 34
        self.db.skills.installed('sums', files='0' * 64, scripts=False, findings=[], check_version=1, replaced=True, source={
            'kind': 'github', 'owner': 'owner', 'repo': 'repo', 'ref': 'main', 'refKind': 'branch', 'commit': commit,
            'path': 'skills/sums', 'at': 1.5})
        self.assertIn(f'\nInstalled from: github.com/owner/repo, skills/sums, at {commit} (branch main)\n',
                      self.said('show', 'sums', '--no-text'))

    def test_of_several_the_one_offered_is_shown_else_the_first_and_the_others_named(self):
        self.three()
        shown = self.said('show', 'sums')
        self.assertIn('Place: ~/.agents/skills\n', shown)
        self.assertIn('Also in: ~/.claude/skills (Off)\n', shown)
        self.said('on', 'sums', '--place', 'claude')
        shown = self.said('show', 'sums')
        self.assertIn('Place: ~/.claude/skills\n', shown)
        self.assertIn('Also in: ~/.agents/skills (Off · has scripts, which may not run)\n', shown)
        shown = self.said('show', 'sums', '--place', 'agents')
        self.assertIn('Place: ~/.agents/skills\n', shown)

    def test_a_name_no_skill_has_is_bad_arguments(self):
        self.three()
        for command in ('show', 'on', 'off'):
            with self.subTest(command=command):
                self.said(command, 'nothing', status=statuses.USAGE,
                          err=f'tureen: There is no skill named nothing. {GIVES}\n')
                self.said(command, 'poems', '--place', 'claude', status=statuses.USAGE,
                          err=f'tureen: There is no skill named poems in claude. {GIVES}\n')

    def test_what_works_a_terminal_reaches_none(self):
        folder = write_skill(self.agents, 'sums', 'name: sums\ndescription: "Adds \\e[31mred"\nlicense: "\\e]0;x\\a"\n'
                             'model: "\\e[2J"\n"\\e[1mkey": "a\\u202Eb"\n', 'Text \x1b[31mred\x07\n')
        (folder / 'evil\x1b[2J\n.md').write_text('x')
        for argv in (('list',), ('show', 'sums')):
            with self.subTest(argv=argv):
                text = self.on_a_terminal(*argv, columns=200)
                for mark in ('\x1b', '\x07', '\u202e'):
                    self.assertNotIn(mark, text)
        for words in ('License: ⟨U+001B⟩]0;x⟨U+0007⟩\n', 'model: ⟨U+001B⟩[2J\n', '⟨U+001B⟩[1mkey: a⟨U+202E⟩b\n',
                      'evil⟨U+001B⟩[2J⟨U+000A⟩.md (1 bytes)\n', 'Text ⟨U+001B⟩[31mred⟨U+0007⟩\n'):
            self.assertIn(words, text)
        # To a pipe the text goes as it is on disk, and nothing else does.
        shown = self.said('show', 'sums')
        self.assertTrue(shown.endswith('Text \x1b[31mred\x07\n'))
        self.assertNotIn('\x1b', shown[:shown.index('\nSKILL.md:')])
        # What no terminal acts on and no eye sees is shown too (WP-304), its lines and tabs as they are.
        self.skill(self.agents, 'unseen', 'One\u200b\ttwo\u2060\nthree\ufeff\n', license='M\u00adIT')
        text = self.on_a_terminal('show', 'unseen', columns=200)
        self.assertIn('License: M⟨U+00AD⟩IT\n', text)
        self.assertTrue(text.replace('\r\n', '\n').endswith('One⟨U+200B⟩\ttwo⟨U+2060⟩\nthree⟨U+FEFF⟩\n'), text)
        # A description, from a daemon that let one through.
        found = self.command_client.list_skills()
        found['skills'][0]['description'] = 'Adds \x1b[31mred'
        with patch.object(self.command_client, 'list_skills', lambda: found):
            self.assertIn('Adds ⟨U+001B⟩[31mred\n', self.on_a_terminal('list'))
            self.assertEqual(self.cells()[0][-1], 'Adds ⟨U+001B⟩[31mred')


class ProjectTests(Case):
    """A project's skills (WP-304), with `--folder`."""

    def setUp(self):
        super().setUp()
        temp = tempfile.TemporaryDirectory(prefix='tureen-cli-project-')
        self.addCleanup(temp.cleanup)
        self.work = os.path.join(os.path.realpath(temp.name), 'work')
        self.inner = os.path.join(self.work, 'inner')
        os.makedirs(self.inner)
        os.mkdir(os.path.join(self.work, '.git'))
        self.db.folders.environ = {'HOME': self.home}
        self.db.folders.add(self.work, trust='ask')
        self.kept = os.path.join(self.work, '.agents', 'skills')
        (self.skill(self.kept, 'lint') / 'run.sh').write_text('echo 1\n')
        self.skill(self.kept, 'sums')
        self.skill(os.path.join(self.inner, '.claude', 'skills'), 'sums', body='The nearer one.\n')

    def says(self, value):
        self.runtime.engine.update_folder({'id': str(self.db.folders.folders()[0]['id']), 'skills': value})

    def test_they_are_listed_last_with_what_the_folder_s_switch_says(self):
        self.skill(self.library, 'poems')
        poems = ['Tureen’s library', 'poems', 'Off', '', 'What poems does.']
        hidden = 'tureen: Hidden by a skill of the same name nearer the working folder: sums.\n'
        for value, state, said in (('ask', 'Ask', f'A run in {self.work} asks first whether to read the skills of its project.'),
                                   ('yes', 'On', f'Runs in {self.work} are offered the skills of its project.')):
            with self.subTest(switch=value):
                self.says(value)
                self.assertEqual(self.cells('--folder', self.inner, err=f'tureen: {said}\n{hidden}'), [
                    poems, ['The project', 'sums', state, '', 'What sums does.'],
                    ['The project', 'lint', state, 'has scripts, which may run', 'What lint does.']])
                text = self.on_a_terminal('list', '--folder', self.inner, columns=200)
                self.assertTrue(text.endswith(f'\n\nThe project ({self.work})\n  {said}\n'
                                              f'  sums  {state.ljust(3)}  What sums does.\n'
                                              f'  lint  {state.ljust(3)}  has scripts, which may run  What lint does.\n'), text)
        self.says('no')
        said = f'tureen: Runs in {self.work} do not read the skills of its project.\n'
        self.assertEqual(self.cells('--folder', self.inner, err=said), [poems])
        self.said('list', '--place', 'project', '--folder', self.work, err=said)
        self.says('yes')
        self.assertEqual([row[1] for row in self.cells('--place', 'library', '--folder', self.work)], ['poems'])
        made = json.loads(self.said('list', '--place', 'project', '--folder', self.work, '--json'))
        self.assertEqual((made['skills'], [row['name'] for row in made['project']['skills']]), ([], ['lint', 'sums']))

    def test_what_the_folder_keeps_of_skills_is_one_line_beside_its_switch_s(self):
        """WP-305: nothing where nothing is kept, and never another folder's."""
        self.says('yes')
        other = os.path.join(os.path.dirname(self.work), 'other')
        os.mkdir(other)
        rows = self.db.folders
        rows.update(rows.add(other)['id'], {'skill_choices': {'more': 'off'}})
        switch = f'Runs in {self.work} are offered the skills of its project.'
        hidden = 'tureen: Hidden by a skill of the same name nearer the working folder: sums.\n'
        self.assertEqual(len(self.cells('--folder', self.inner, err=f'tureen: {switch}\n{hidden}')), 2)
        self.runtime.engine.update_folder({'id': str(rows.holding(self.work)['id']), 'skillChoices': {
            'poems': 'always', 'lint': 'off', 'sums': 'off'}})
        said = f'Runs in {self.work} start with these choices. Off: lint, sums. Always loaded: poems.'
        self.assertEqual(len(self.cells('--folder', self.inner, err=f'tureen: {switch}\ntureen: {said}\n{hidden}')), 2)
        self.assertIn(f'\nThe project ({self.work})\n  {switch}\n  {said}\n',
                      '\n' + self.on_a_terminal('list', '--folder', self.inner, columns=250))
        made = json.loads(self.said('list', '--folder', self.inner, '--json'))
        self.assertNotIn('skillChoices', json.dumps(made))

    def test_a_folder_no_grant_holds_is_said_and_a_place_with_no_folder_is_refused(self):
        outside = os.path.dirname(self.work)
        said = f'tureen: No granted folder holds {outside}, so no project’s skills are looked for there.\n'
        self.skill(self.library, 'poems')
        self.assertEqual(len(self.cells('--folder', outside, err=said)), 1)
        for argv in (('list',), ('show', 'sums')):
            self.said(*argv, '--place', 'project', status=statuses.USAGE,
                      err='tureen: --place project needs --folder: a folder of the project.\n')
            self.said(*argv, '--folder', '', status=statuses.USAGE, err='tureen: A folder is a path that is not empty.\n')

    def test_one_is_shown_and_none_is_switched(self):
        text = self.said('show', 'sums', '--place', 'project', '--folder', self.inner)
        self.assertIn('Place: The project\n', text)
        self.assertIn('State: Ask\n', text)
        self.assertTrue(text.endswith('The nearer one.\n'))
        self.skill(self.library, 'sums')
        self.said('on', 'sums')
        self.says('yes')
        text = self.said('show', 'sums', '--folder', self.inner)
        self.assertIn('Place: The project\n', text)
        self.assertIn('Also in: Tureen’s library (On)\n', text)
        self.said('show', 'poems', '--place', 'project', '--folder', self.work, status=statuses.USAGE,
                  err=f'tureen: There is no skill named poems in project. {GIVES}\n')
        rows = self.db.skills.rows()
        for command in ('on', 'off'):
            self.said(command, 'lint', '--place', 'project', status=statuses.REFUSED, err='tureen: A project’s skills are '
                      'switched together, by the switch of their folder: in Preferences, on the Folders page.\n')
        self.assertEqual(self.db.skills.rows(), rows)

    def test_a_run_in_the_folder_loads_one_by_its_name_where_the_switch_lets_it(self):
        self.replies([piece('Done.'), done()])
        self.says('yes')
        argv = (*MODEL, '--tools', 'none', '--folder', self.inner, '--skill', 'lint', 'Do it.')
        status, _out, err = self.ask(*argv)
        self.assertEqual((status, self.request()['loadSkills']), (statuses.OK, ['lint']), err)
        self.assertIn('Loaded the skill lint.', err)
        self.says('no')
        self.assertEqual(self.ask(*argv)[0], statuses.USAGE)
        self.assertEqual(self.ask(*MODEL, '--skill', 'lint', 'Do it.')[0], statuses.USAGE)
        self.assertEqual(len(self.calls), 1)


class RunTests(Case):
    """`tureen run --skill` (WP-304): what `/NAME` does, its names looked for before anything is sent."""

    def setUp(self):
        super().setUp()
        self.skill(self.library, 'sums', body='BODY-OF-sums\n')
        self.skill(self.library, 'more', body='BODY-OF-more\n')
        self.skill(self.library, 'quiet')
        for name in ('sums', 'more'):
            self.db.skills.say(places.LIBRARY, name, on=True, files='0' * 64)

    def test_it_loads_each_as_a_name_at_the_prompt_s_head_does(self):
        self.replies(*[[piece('Done.'), done()]] * 2)
        for argv in (('--skill', 'sums', '--skill', 'more', '--skill', 'sums', 'Do it.'),
                     ('--skill', 'more', '/sums Do it.')):
            with self.subTest(argv=argv):
                status, out, err = self.ask(*MODEL, *argv)
                self.assertEqual((status, out), (statuses.OK, 'Done.\n'), err)
                self.assertIn('Loaded the skills sums, more.', err)
                self.assertEqual(self.request()['loadSkills'], ['sums', 'more'])
                self.assertIn('BODY-OF-more', json.dumps(self.calls[-1]['messages']))
        first, second = (call['messages'][1:] for call in self.calls)
        self.assertEqual(first, second)

    def test_what_is_refused_before_anything_is_sent(self):
        nine = [part for n in range(9) for part in ('--skill', f'a{n}')]
        unknown = f'There is no skill named {{0}} that is on. {GIVES}'
        for argv, said in ((('--skill', 'quiet'), unknown.format('quiet')), (('--skill', 'none'), unknown.format('none')),
                           (('--skill', 'Sums'), unknown.format('Sums')), (('--skill', ''), '--skill cannot be empty.'),
                           (('--skill', 'sums', '--no-skills'), '--skill cannot be given with --no-skills.'),
                           (nine, '--skill takes at most 8 skills for one run.')):
            with self.subTest(argv=argv):
                self.assertEqual(self.ask(*MODEL, *argv, 'Do it.'), (statuses.USAGE, '', f'tureen: {said}\n'))
        self.assertEqual(self.calls, [])


class SwitchTests(Case):
    def test_on_and_off_say_what_is_now_so(self):
        self.three()
        self.assertEqual(self.said('on', 'poems'), 'poems in Tureen’s library is on.\n')
        self.assertEqual(self.said('off', 'poems'), 'poems in Tureen’s library is off.\n')
        self.assertEqual(self.said('on', 'sums', '--place', 'agents'),
                         'sums in ~/.agents/skills is on.\nIt has scripts, and they may not run.\n')
        self.assertEqual(self.said('on', 'sums', '--place', 'claude'),
                         'sums in ~/.claude/skills is on.\nIt is hidden by the skill of the same name in '
                         '~/.agents/skills.\n')
        self.assertEqual(self.said('off', 'sums', '--place', 'agents'), 'sums in ~/.agents/skills is off.\n')
        made = json.loads(self.said('on', 'poems', '--json'))
        self.assertEqual(made, {'skill': self.command_client.list_skills()['skills'][0]})
        self.assertTrue(made['skill']['on'])

    def test_a_name_in_two_places_is_refused_until_one_is_given(self):
        self.three()
        for command in ('on', 'off'):
            self.said(command, 'sums', status=statuses.USAGE, err=(
                'tureen: sums is in more than one place. Give --place with one of these: agents (~/.agents/skills), '
                'claude (~/.claude/skills)\n'))
        self.assertEqual(self.db.skills.rows(), [])
        self.said('on', 'sums', '--place', 'claude')
        self.assertEqual([(row['place'], row['name']) for row in self.db.skills.rows()], [('claude', 'sums')])

    def test_a_name_kept_for_tureen_is_refused_in_the_engine_s_words(self):
        self.skill(self.agents, 'tureen-tools')
        self.said('on', 'tureen-tools', status=statuses.REFUSED, err=(
            'tureen: Names that begin with tureen- are kept for Tureen’s built-in skills, so this skill cannot be '
            'used.\n'))
        self.assertEqual(self.db.skills.rows(), [])

    def test_a_command_tureen_s_agent_started_reads_and_switches_nothing(self):
        self.skill(self.agents, 'sums')
        client = test_tool_run.ToolCase.client_of(self, 'command', marked=True)
        for argv, status in ((('list',), statuses.OK), (('show', 'sums'), statuses.OK),
                             (('on', 'sums'), statuses.REFUSED), (('off', 'sums'), statuses.REFUSED)):
            with self.subTest(argv=argv), patch.object(Service, 'engine', lambda _self: client), \
                    patch.object(sys, 'stdin', Piped(b'')), patch.object(sys, 'stdout', io.StringIO()), \
                    patch.object(sys, 'stderr', io.StringIO()) as err:
                self.assertEqual(test_cli_chat.cli.main(['skills', *argv], VERSION), status)
                self.assertEqual(err.getvalue(), '' if status == statuses.OK else f'tureen: {marked_words()}\n')
        self.assertEqual(self.db.skills.rows(), [])


class PlaceTests(unittest.TestCase):
    def test_the_places_are_the_engine_s_and_each_has_words(self):
        self.assertEqual(skills.PLACES, places.CODES)
        self.assertEqual([place_words({'place': code, 'path': '/x'}) for code in places.CODES],
                         ['Tureen’s library', '~/.agents/skills', '~/.claude/skills', '~/.codex/skills',
                          '/etc/codex/skills', '/x', 'Built in'])


if __name__ == '__main__':
    unittest.main()
