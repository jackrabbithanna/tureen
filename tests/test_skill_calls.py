"""Tureen's own calls on skills outside a project (step 13, WP-296), in both forms of the engine (`engine_modes`),
with a temporary home folder and a skill in every place: each listed with its place and whether it is on, one switched
and the notice told once, a name on in two places, names kept for Tureen, a skill changed since it was switched on and
its scripts, files changed since the person looked, what cannot be watched, the further folders' setting, a skill given whole, and each refusal in words; a listing writes nothing,
and nothing outside the store is ever written. Over the socket only: a command may switch a skill and a marked
connection may not; and a daemon of the tests' own looks at no real place. Then the window's
signal, and the Flatpak's permissions."""
import json
import os
import shutil
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest.mock import patch

import engine_modes
import test_engine
from engine_kind import WAIT, until
import runner_home
from skill_kit import BUILT_IN, BUILT_IN_NAMES, built_in, write_skill
from src.directory import SIGNALS, Directory
from src.engine import own
from src.engine.artifacts import read_whole
from src.engine.calls import EngineService
from src.engine.client import EngineClient
from src.engine.connection import Connection, hello
from src.engine.errors import ClientNotPermittedError, InvalidParamsError, SkillNotFoundError, SkillRefusedError
from src.engine.server import Server
from src.settings_registry import SKILL_FOLDERS
from src.skills import files, places, project, reading, state, trash
from test_socket import Checker, Daemon

ROOT = Path(__file__).resolve().parents[1]
SUMS = {'place': 'agents', 'name': 'sums'}


def everything(folder) -> dict:
    """Every file under a folder with its content and time of change, links as they are."""
    return {str(path.relative_to(folder)): (path.lstat().st_mtime_ns, path.read_bytes() if path.is_file() else b'')
            for path in sorted(Path(folder).rglob('*'))}


def tables(db) -> dict:
    """Every row of every table."""
    with db._get_conn() as conn:
        names = [row[0] for row in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")]
        return {name: sorted((tuple(row) for row in conn.execute(f'SELECT * FROM "{name}"')), key=repr)
                for name in names}


class SkillCase(test_engine.EngineCase):
    mode = 'in-process'

    def setUp(self):
        super().setUp()
        self.home = os.path.join(self.folder, 'person')
        self.agents = os.path.join(self.home, '.agents', 'skills')
        self.claude = os.path.join(self.home, '.claude', 'skills')
        self.system = os.path.join(self.folder, 'etc')
        os.mkdir(self.home)
        self.db.skills.environ = {'HOME': self.home}
        # And no built-in skill, as anywhere in the suite: a case that wants them says so (`built_in`).
        named = patch.object(places, 'SYSTEM', self.system)
        named.start()
        self.addCleanup(named.stop)

    def skill(self, parent, name, body='Do it.\n', **header):
        return write_skill(parent, name, {'name': name, 'description': f'What {name} does.', **header}, body)

    def call(self, name, params=None):
        method = {value: key for key, value in own.CALLS.items()}[name]
        made = getattr(self.engine, name)(params) if params is not None else getattr(self.engine, name)()
        own.result(method, made)
        return made

    def skills(self, *fields):
        return [tuple(skill[field] for field in fields) for skill in self.call('list_skills')['skills']]

    def switch(self, on=None, scripts=None, hash=None, **which):
        said = {'on': on, 'scripts': scripts, 'hash': hash}
        return self.call('update_skill', {**(which or SUMS),
                                          **{key: value for key, value in said.items() if value is not None}})['skill']

    def notices(self):
        """The notices from now on. Over a socket one of a call made before may still be on its way: a notice of the
        case's own is sent after it and waited for, and what came up to it is let go."""
        found: list = []
        self.engine.listen_changes(found.append)
        self.marks = getattr(self, 'marks', 30) + 1
        self.db.settings.set('limits.max_turns', self.marks)
        until(lambda: any(item['method'] == own.SETTINGS_CHANGED for item in found), WAIT)
        del found[:]
        return found


class SkillCallTests(SkillCase):
    def test_a_skill_in_every_place_is_listed_in_order_and_off(self):
        further = os.path.join(self.home, 'mine')
        self.db.settings.set(SKILL_FOLDERS, ['~/mine', 'nowhere'])
        self.skill(self.db.skills.library, 'in-library')
        self.skill(self.agents, 'in-agents', metadata={'version': '1.2'}, license='MIT')
        self.skill(self.claude, 'in-claude')
        self.skill(os.path.join(self.home, '.codex', 'skills'), 'in-codex')
        self.skill(os.path.join(self.home, '.codex', 'skills', '.system'), 'bundled')
        self.skill(self.system, 'in-system')
        folder = self.skill(further, 'in-folder', hooks={'run': 'x'})
        write_skill(self.claude, 'mute', {'name': 'mute'})
        found = self.call('list_skills')
        self.assertEqual([(skill['place'], skill['name'], skill['on']) for skill in found['skills']],
                         [(code, f'in-{code}', False) for code in places.CODES if code != 'builtin'])
        agents, last = found['skills'][1], found['skills'][-1]
        self.assertEqual(agents, {
            'place': 'agents', 'name': 'in-agents', 'description': 'What in-agents does.',
            'folder': os.path.join(self.agents, 'in-agents'), 'on': False, 'reserved': False, 'hiddenBy': None,
            'changed': False, 'hasScripts': False, 'scriptsAllowed': False, 'version': '1.2', 'license': 'MIT',
            'warnings': [], 'source': None, 'findings': None, 'changedSinceInstall': None, 'update': None})
        self.assertEqual((last['path'], last['folder']), (further, str(folder)))
        self.assertEqual(last['warnings'], [{'code': 'unknown_fields', 'facts': {'fields': ['hooks']}}])
        self.assertEqual(found['unread'], [{'place': 'claude', 'folder': os.path.join(self.claude, 'mute'),
                                            'reason': {'code': 'no_description', 'facts': {}}, 'warnings': []}])
        self.assertEqual([(place['place'], place['state'], place['cut']) for place in found['places']],
                         [(code, 'read', False) for code in places.CODES if code != 'builtin']
                         + [('folder', 'not_absolute', False)])
        self.assertEqual((found['places'][1]['path'], found['places'][-1]['path']), (self.agents, 'nowhere'))

    def test_with_no_place_there_nothing_is_found_and_each_is_said_to_be_missing(self):
        found = self.call('list_skills')
        self.assertEqual((found['skills'], found['unread']), ([], []))
        self.assertEqual({place['state'] for place in found['places']}, {'missing'})

    def test_a_skill_is_switched_on_and_off_and_each_change_is_told_once(self):
        self.skill(self.agents, 'sums')
        notices = self.notices()
        self.assertEqual(self.skills('name', 'on'), [('sums', False)])
        self.assertTrue(self.switch(on=True)['on'])
        self.assertEqual(self.skills('name', 'on'), [('sums', True)])
        self.assertFalse(self.switch(on=False)['on'])
        self.assertEqual(self.skills('name', 'on'), [('sums', False)])
        self.db.settings.set('limits.max_turns', 9)  # told after them: nothing more of a skill's comes before it
        until(lambda: any(item['method'] == own.SETTINGS_CHANGED for item in notices), WAIT)
        self.assertEqual([item for item in notices if item['method'] == own.SKILLS_CHANGED],
                         [{'method': own.SKILLS_CHANGED, 'params': {}}] * 2)

    def test_a_name_on_in_two_places_is_the_first_s_until_that_is_switched_off(self):
        self.skill(self.agents, 'sums')
        self.skill(self.claude, 'sums')
        self.switch(on=True)
        self.switch(on=True, place='claude', name='sums')
        self.assertEqual(self.skills('place', 'on', 'hiddenBy'),
                         [('agents', True, None), ('claude', True, {'place': 'agents'})])
        self.switch(on=False)
        self.assertEqual(self.skills('place', 'on', 'hiddenBy'), [('agents', False, None), ('claude', True, None)])

    def test_two_further_folders_are_told_apart_by_their_paths(self):
        one, two = os.path.join(self.home, 'one'), os.path.join(self.home, 'two')
        for folder in (one, two):
            self.skill(folder, 'sums')
        self.db.settings.set(SKILL_FOLDERS, [one, two])
        for folder in (two, one):
            self.assertEqual(self.switch(on=True, place='folder', name='sums', path=folder)['path'], folder)
        self.assertEqual(self.skills('path', 'on', 'hiddenBy'),
                         [(one, True, None), (two, True, {'place': 'folder', 'path': one})])
        for params in ({'place': 'folder', 'name': 'sums'}, {**SUMS, 'path': one}, {'place': 'nowhere', 'name': 'x'}):
            with self.subTest(params=params), self.assertRaises(InvalidParamsError):
                self.engine.get_skill(params)

    def test_a_name_kept_for_tureen_is_found_and_never_on(self):
        folder = self.skill(self.agents, 'tureen-tools')
        (folder / 'run.sh').write_text('echo 1\n')
        self.assertEqual(self.skills('name', 'reserved', 'on'), [('tureen-tools', True, False)])
        for said in ({'on': True}, {'scripts': True}):
            with self.assertRaises(SkillRefusedError) as raised:
                self.switch(place='agents', name='tureen-tools', **said)
            self.assertEqual(raised.exception.data, {'reason': 'reserved'})
            self.assertIn('tureen-', raised.exception.message)
        self.assertEqual(self.db.skills.rows(), [])
        self.assertFalse(self.switch(on=False, place='agents', name='tureen-tools')['on'])

    def test_a_skill_changed_since_stays_on_is_marked_and_runs_no_script_until_said_again(self):
        folder = self.skill(self.agents, 'sums')
        (folder / 'scripts').mkdir()
        script = folder / 'scripts' / 'run.sh'
        script.write_text('echo 1\n')
        fields = ('on', 'changed', 'hasScripts', 'scriptsAllowed')
        self.assertEqual(self.skills(*fields), [(False, False, True, False)])
        self.switch(on=True)
        self.assertEqual(self.skills(*fields), [(True, False, True, False)])
        self.switch(scripts=True)
        self.assertEqual(self.skills(*fields), [(True, False, True, True)])
        script.write_text('echo 2\n')
        self.assertEqual(self.skills(*fields), [(True, True, True, False)])
        # Switched on again, it is as it is today, and its new scripts are not let run by the old word.
        self.switch(on=True)
        self.assertEqual(self.skills(*fields), [(True, False, True, False)])
        self.switch(scripts=True)
        self.assertEqual(self.skills(*fields), [(True, False, True, True)])
        # Neither no says anything of files changed since: the mark stays through both.
        script.write_text('echo 3\n')
        self.assertTrue(self.switch(scripts=False)['changed'])
        self.assertEqual(self.skills(*fields), [(True, True, True, False)])
        self.switch(on=False)
        self.assertEqual(self.skills(*fields), [(False, True, True, False)])
        self.switch(scripts=True)
        self.assertEqual(self.skills(*fields), [(False, False, True, True)])

    def test_files_changed_since_the_person_looked_are_not_approved_unseen(self):
        script = self.skill(self.agents, 'sums') / 'run.sh'
        script.write_text('echo 1\n')
        seen = self.call('get_skill', SUMS)['hash']
        self.assertEqual(len(seen), 64)
        script.write_text('echo 2\n')
        notices = self.notices()
        for said in ({'on': True}, {'on': False}, {'scripts': True}, {'scripts': False}):
            with self.subTest(said=said), self.assertRaises(SkillRefusedError) as raised:
                self.switch(hash=seen, **said)
            self.assertEqual((raised.exception.data, raised.exception.message), (
                {'reason': 'changed'}, 'This skill’s files have changed since you looked at it. Look at it again '
                                       'before you switch it.'))
        self.assertEqual(self.db.skills.rows(), [])
        self.db.settings.set('limits.max_turns', 9)
        until(lambda: any(item['method'] == own.SETTINGS_CHANGED for item in notices), WAIT)
        self.assertNotIn(own.SKILLS_CHANGED, [item['method'] for item in notices])
        now = self.call('get_skill', SUMS)['hash']
        made = self.switch(on=True, scripts=True, hash=now)
        self.assertEqual((made['on'], made['scriptsAllowed'], self.db.skills.rows()[0]['hash']), (True, True, now))
        with self.assertRaises(InvalidParamsError):
            self.engine.update_skill({**SUMS, 'on': True, 'hash': 'short'})

    def test_scripts_that_cannot_be_watched_are_refused_and_the_skill_may_be_on(self):
        folder = self.skill(self.agents, 'sums')
        (folder / 'run.sh').symlink_to(os.path.join(self.folder, 'elsewhere.sh'))
        found = self.call('get_skill', SUMS)
        self.assertEqual((found['hasScripts'], found['watched'], found['watchedWhole']), (True, False, False))
        with self.assertRaises(SkillRefusedError) as raised:
            self.switch(scripts=True)
        self.assertEqual((raised.exception.data, raised.exception.message), (
            {'reason': 'notWatched'}, 'Tureen cannot watch every file of this skill for changes, so its scripts '
                                      'cannot be allowed.'))
        self.assertEqual(self.db.skills.rows(), [])
        made = self.switch(on=True)
        self.assertEqual((made['on'], made['scriptsAllowed']), (True, False))

    def test_a_switch_and_a_reading_look_at_the_files_of_the_skill_named_alone(self):
        for name in ('other', 'sums', 'third'):
            (self.skill(self.agents, name) / 'run.sh').write_text('echo 1\n')
            self.switch(on=True, place='agents', name=name)
        looked, look = [], files.look

        def counted(folder, *more):
            looked.append(os.path.basename(folder))
            return look(folder, *more)
        with patch.object(files, 'look', counted):
            self.call('get_skill', SUMS)
            self.assertEqual(looked, ['sums'])
            self.switch(on=True, scripts=True)
            self.assertEqual(looked, ['sums'] * 2)

    def test_a_skill_slower_than_a_list_s_time_is_given_and_switched_all_the_same(self):
        folder = self.skill(self.agents, 'sums')
        (folder / 'run.sh').write_text('#!/bin/sh\n')
        digest, ends = files.digest, []

        def slow(looked, end=None):
            ends.append(end)
            time.sleep(0.1)
            return digest(looked, end)
        with patch.object(files, 'digest', slow), patch.object(state, 'SECONDS_MOST', 0.01):
            self.assertEqual(self.call('get_skill', dict(SUMS))['hash'], digest(files.look(str(folder)))[0])
            self.assertEqual(self.switch(on=True, scripts=True)['scriptsAllowed'], True)
        self.assertEqual(ends, [None, None])

    def test_a_skill_there_was_no_time_to_look_at_is_listed_and_said_to_be(self):
        self.skill(self.agents, 'sums')
        self.switch(on=True)
        with patch.object(state, 'SECONDS_MOST', -1.0):
            self.assertEqual(self.skills('on', 'changed', 'hasScripts', 'scriptsAllowed'), [(True, None, None, False)])

    def test_what_cannot_be_done_is_refused_in_words_and_nothing_is_told(self):
        self.skill(self.agents, 'sums')
        notices = self.notices()
        with self.assertRaises(SkillNotFoundError) as missing:
            self.switch(on=True, place='claude', name='sums')
        self.assertEqual((missing.exception.code, missing.exception.message), (-32076, 'There is no such skill.'))
        with self.assertRaises(SkillRefusedError) as refused:
            self.switch(on=True, scripts=True)
        self.assertEqual((refused.exception.code, refused.exception.message, refused.exception.data),
                         (-32077, 'This skill has no scripts.', {'reason': 'noScripts'}))
        with self.assertRaises(InvalidParamsError):
            self.engine.update_skill(SUMS)
        self.assertEqual(self.db.skills.rows(), [])
        self.db.settings.set('limits.max_turns', 9)
        until(lambda: any(item['method'] == own.SETTINGS_CHANGED for item in notices), WAIT)
        self.assertNotIn(own.SKILLS_CHANGED, [item['method'] for item in notices])

    def test_a_built_in_skill_is_on_may_be_switched_off_and_its_scripts_always_may_run(self):
        built = os.path.join(self.folder, 'built')
        (self.skill(built, 'tureen-tools') / 'run.py').write_text('print(1)\n')
        which = {'place': 'builtin', 'name': 'tureen-tools'}
        with built_in(built):
            fields = ('on', 'reserved', 'changed', 'hasScripts', 'scriptsAllowed')
            self.assertEqual(self.skills(*fields), [(True, False, False, True, True)])
            for scripts in (True, False):
                with self.assertRaises(SkillRefusedError) as raised:
                    self.switch(scripts=scripts, **which)
                self.assertEqual(raised.exception.data, {'reason': 'builtin'})
            self.assertFalse(self.switch(on=False, **which)['on'])
            self.assertEqual(self.db.skills.rows()[0]['hash'], '')
            (Path(built) / 'tureen-tools' / 'run.py').write_text('print(2)\n')
            self.assertEqual(self.skills(*fields), [(False, False, False, True, True)])
            found = self.call('get_skill', which)
            self.assertEqual((found['hash'], found['watched'], found['watchedWhole']), ('', True, True))

    def test_tureen_s_own_are_there_and_on_and_one_is_switched_off_and_on(self):
        self.skill(self.agents, 'sums')
        with built_in():
            found = self.call('list_skills')
            self.assertEqual([(skill['place'], skill['name'], skill['on']) for skill in found['skills']],
                             [('agents', 'sums', False), *(('builtin', name, True) for name in BUILT_IN_NAMES)])
            self.assertEqual([(place['place'], place['state'], place['cut']) for place in found['places']][-1],
                             ('builtin', 'read', False))
            self.assertEqual(self.db.skills.rows(), [])
            for name in BUILT_IN_NAMES:
                which = {'place': 'builtin', 'name': name}
                given = self.call('get_skill', which)
                self.assertEqual((given['on'], given['reserved'], given['changed'], given['hasScripts'],
                                  given['warnings'], given['unused']), (True, False, False, False, [], {}))
                with self.assertRaises(SkillRefusedError) as raised:
                    self.switch(scripts=True, **which)
                self.assertEqual(raised.exception.data, {'reason': 'builtin'})
                self.assertFalse(self.switch(on=False, **which)['on'])
                self.assertEqual([skill for skill in self.skills('name', 'on') if skill[0] == name], [(name, False)])
                self.assertTrue(self.switch(on=True, **which)['on'])

    def test_a_skill_elsewhere_of_a_name_kept_for_tureen_s_own_hides_and_replaces_none(self):
        for parent, name in ((self.db.skills.library, 'tureen-tools'), (self.agents, 'tureen-tools'),
                             (self.agents, 'tureen-other')):
            self.skill(parent, name)
        fields = ('place', 'name', 'on', 'reserved', 'hiddenBy')
        with built_in():
            for which in ({'place': 'library', 'name': 'tureen-tools'}, {'place': 'agents', 'name': 'tureen-tools'},
                          {'place': 'agents', 'name': 'tureen-other'}):
                with self.assertRaises(SkillRefusedError) as raised:
                    self.switch(on=True, **which)
                self.assertEqual(raised.exception.data, {'reason': 'reserved'})
            expected = [('library', 'tureen-tools', False, True, None), ('agents', 'tureen-other', False, True, None),
                        ('agents', 'tureen-tools', False, True, None)]
            self.assertEqual(self.skills(*fields), expected + [('builtin', name, True, False, None) for name in BUILT_IN_NAMES])
            self.assertEqual(self.call('get_skill', {'place': 'builtin', 'name': 'tureen-tools'})['folder'],
                             os.path.join(BUILT_IN, 'tureen-tools'))
            # Off, Tureen's own leaves its name to nobody.
            self.switch(on=False, place='builtin', name='tureen-tools')
            self.assertEqual([row for row in self.skills(*fields) if row[1] == 'tureen-tools' and row[2]], [])

    def test_one_skill_is_given_whole(self):
        folder = self.skill(self.agents, 'sums', body='Add.\n\x00é\n', compatibility='Needs Python.',
                            metadata={'version': '2.0', 'author': 'Ann'}, **{'allowed-tools': 'Bash(*)'})
        (folder / 'references').mkdir()
        (folder / 'references' / 'notes.md').write_text('Notes')
        text = (folder / 'SKILL.md').read_text(encoding='utf-8')
        found = self.call('get_skill', SUMS)
        listed, = self.call('list_skills')['skills']
        hash = files.digest(files.look(str(folder))).hash
        self.assertEqual({key: found[key] for key in listed}, listed)
        self.assertEqual({key: value for key, value in found.items() if key not in listed}, {
            'compatibility': 'Needs Python.', 'metadata': {'version': '2.0', 'author': 'Ann'},
            'unused': {'allowed-tools': 'Bash(*)'}, 'file': str(folder / 'SKILL.md'),
            'size': len(text.encode()), 'longer': False, 'bodySize': 9, 'text': text,
            'files': [{'name': 'SKILL.md', 'size': len(text.encode())}, {'name': 'references/notes.md', 'size': 5}],
            'fileCount': 2, 'moreFiles': False, 'hash': hash, 'watched': True, 'watchedWhole': True,
            'checkVersion': None, 'installedAt': None})
        self.assertIsNone(self.call('get_skill', {'place': 'agents', 'name': 'none'}))

    def test_a_large_skill_is_given_within_bounds_and_says_it_is_not_watched_whole(self):
        folder = self.skill(self.agents, 'sums', body='x' * 1023 + '\n')
        with open(folder / 'SKILL.md', 'a') as file:
            for _piece in range(300):
                file.write('y' * 1023 + '\n')
        for number in range(300):
            (folder / f'{number:03d}').write_text('x')
        found = self.call('get_skill', SUMS)
        self.assertEqual((found['longer'], len(found['text'])), (True, reading.MOST_BYTES))
        self.assertEqual((len(found['files']), found['fileCount'], found['watched'], found['watchedWhole']),
                         (256, 301, True, False))

    def test_a_file_s_name_that_is_no_text_is_carried(self):
        folder = self.skill(self.agents, 'sums')
        with open(os.fsencode(folder) + b'/\xff.md', 'wb') as file:
            file.write(b'x')
        os.mkdir(os.fsencode(self.agents) + b'/\xfe')
        with open(os.fsencode(self.agents) + b'/\xfe/SKILL.md', 'wb') as file:
            file.write(b'---\ndescription: x\n---\n')
        json.dumps(self.call('get_skill', SUMS), ensure_ascii=False).encode()
        found = self.call('list_skills')
        json.dumps(found, ensure_ascii=False).encode()
        self.assertEqual([each['reason']['code'] for each in found['unread']], ['no_usable_name'])

    def test_a_listing_and_a_reading_write_nothing_and_a_switch_only_its_row(self):
        for place in (self.db.skills.library, self.agents, self.claude, self.system):
            self.skill(place, 'sums')
        self.db.settings.set(SKILL_FOLDERS, ['~/none'])
        rows, there = tables(self.db), everything(self.home)
        others = [everything(self.db.skills.library), everything(self.system)]
        self.call('list_skills')
        self.call('get_skill', SUMS)
        self.assertEqual(tables(self.db), rows)
        self.switch(on=True)
        after = tables(self.db)
        self.assertEqual(len(after.pop('skills')), 1)
        rows.pop('skills')
        self.assertEqual(after, rows)
        self.assertEqual(everything(self.home), there)
        self.assertEqual([everything(self.db.skills.library), everything(self.system)], others)

    def test_a_settings_file_carries_the_further_folders_and_no_skill_s_switch(self):
        self.skill(self.agents, 'sums')
        self.db.settings.set(SKILL_FOLDERS, ['~/mine'])
        before = self.exported()
        self.assertEqual([item for item in before['settings'] if item['key'] == SKILL_FOLDERS][0]['value'], ['~/mine'])
        self.switch(on=True)
        self.assertEqual(self.exported(), before)

    def exported(self) -> dict:
        made = json.loads(read_whole(self.engine, self.engine.export_settings()['artifactId'])[0])
        return {name: value for name, value in made.items() if isinstance(value, list)}


class ProjectTests(SkillCase):
    """`skills/list` and `skills/get` with a folder (WP-304): the skills of the project of a granted folder, found by the
    walk of that folder and nothing else. No path a caller gives is read, and neither call changes or asks anything."""

    def setUp(self):
        super().setUp()
        temp = tempfile.TemporaryDirectory(prefix='tureen-skill-project-')
        self.addCleanup(temp.cleanup)
        self.top = os.path.realpath(temp.name)
        self.home = os.path.join(self.top, 'person')
        self.agents = os.path.join(self.home, '.agents', 'skills')
        os.mkdir(self.home)
        self.db.skills.environ = {'HOME': self.home}
        self.work, self.outside = os.path.join(self.top, 'work'), os.path.join(self.top, 'outside')
        self.inner = os.path.join(self.work, 'a', 'b')
        os.makedirs(self.inner)
        os.makedirs(os.path.join(self.outside, 'sub'))
        self.db.folders.environ = {'HOME': self.home}
        self.db.folders.add(self.work, trust='ask')
        os.mkdir(os.path.join(self.work, '.git'))
        self.kept = os.path.join(self.work, '.agents', 'skills')
        self.theirs = os.path.join(self.outside, '.agents', 'skills')
        self.skill(self.kept, 'sums')
        self.skill(self.theirs, 'theft')

    def says(self, value):
        self.engine.update_folder({'id': str(self.db.folders.folders()[0]['id']), 'skills': value})

    def group(self, folder):
        return self.call('list_skills', {'folder': folder})['project']

    def one(self, name, folder=None):
        return self.call('get_skill', {'place': 'project', 'name': name, 'folder': folder or self.work})

    def test_no_path_a_caller_gives_is_read_and_nothing_is_changed_or_asked(self):
        os.symlink(self.outside, os.path.join(self.work, 'out'))
        os.symlink(os.path.join(self.theirs, 'theft'), os.path.join(self.kept, 'theft'))
        os.symlink(os.path.join(self.theirs, 'theft', 'SKILL.md'),
                   self.skill(self.kept, 'half') / 'more.md')
        self.says('yes')
        told = self.notices()  # first: it writes a setting of its own to know that it listens
        before, files_before = tables(self.db), everything(self.top)
        outside = (self.outside, os.path.join(self.outside, 'sub'), os.path.join(self.work, 'out'),
                   os.path.join(self.work, '..', 'outside'), self.top, '/', self.work + '2', self.home,
                   os.path.join(self.work, 'none', '..', '..', 'outside'))
        for folder in outside:
            with self.subTest(folder=folder):
                self.assertIsNone(self.group(folder))
                for name in ('sums', 'theft'):
                    self.assertIsNone(self.one(name, folder))
        for name in ('theft', '../../../outside/.agents/skills/theft', os.path.join(self.theirs, 'theft'), 'sums/../sums',
                     '.', '..', 'sums/', 'none'):
            with self.subTest(name=name):
                self.assertIsNone(self.one(name))
        self.assertEqual([each['name'] for each in self.group(self.inner)['skills']], ['half', 'sums'])
        self.assertNotIn('theft', json.dumps(self.group(self.work)))
        self.assertNotIn('What theft does', json.dumps(self.one('half')))
        for params in ({'folder': 'work'}, {'folder': ''}, {'folder': None}, {'folder': [self.work]}, {'path': self.work}):
            with self.subTest(params=params), self.assertRaises(InvalidParamsError):
                self.engine.list_skills(params)
        for params in ({'place': 'project', 'name': 'sums'}, {'place': 'agents', 'name': 'sums', 'folder': self.work},
                       {'place': 'project', 'name': 'sums', 'folder': 'work'},
                       {'place': 'project', 'name': 'sums', 'folder': self.work, 'path': self.theirs}):
            with self.subTest(params=params), self.assertRaises(InvalidParamsError):
                self.engine.get_skill(params)
        self.assertEqual((tables(self.db), everything(self.top), told), (before, files_before, []))

    def test_the_group_goes_by_the_folder_s_switch(self):
        (self.skill(self.kept, 'tools') / 'run.sh').write_text('echo 1\n')
        self.skill(self.kept, 'tureen-mine')
        nearer = os.path.join(self.inner, '.claude', 'skills')
        self.skill(nearer, 'sums', description='The nearer one.')
        self.assertNotIn('project', self.call('list_skills'))
        for value, on in (('ask', False), ('yes', True)):
            with self.subTest(switch=value):
                self.says(value)
                group = self.group(self.inner)
                self.assertEqual((group['state'], group['grant'], group['hidden'], group['reserved'], group['above'],
                                  group['cut']), (value, self.work, ['sums'], ['tureen-mine'], 0, False))
                sums, tools = group['skills']
                self.assertEqual(sums, {
                    'place': 'project', 'name': 'sums', 'description': 'The nearer one.', 'folder': f'{nearer}/sums',
                    'on': on, 'reserved': False, 'hiddenBy': None, 'changed': False, 'hasScripts': False,
                    'scriptsAllowed': True, 'version': '', 'license': '', 'warnings': [], 'source': None,
                    'findings': None, 'changedSinceInstall': None, 'update': None})
                self.assertEqual((tools['name'], tools['on'], tools['hasScripts']), ('tools', on, True))
                self.assertEqual(self.one('sums', self.inner)['on'], on)
        self.says('no')
        with patch('src.engine.skills.project.find') as walked:
            self.assertEqual(self.group(self.inner), {'state': 'no', 'grant': self.work, 'skills': [], 'hidden': [],
                                                      'reserved': [], 'above': 0, 'cut': False})
            self.assertIsNone(self.one('sums'))
        walked.assert_not_called()

    def test_a_project_s_skill_is_given_whole_and_switched_by_its_folder_alone(self):
        folder = self.skill(self.kept, 'tools', body='Use it.\n', license='MIT', compatibility='Needs sh.')
        (folder / 'run.sh').write_text('echo 1\n')
        found = self.one('tools', self.inner)
        self.assertEqual({key: found[key] for key in ('place', 'name', 'folder', 'license', 'compatibility', 'text',
                                                      'fileCount', 'hasScripts', 'scriptsAllowed', 'reserved')}, {
            'place': 'project', 'name': 'tools', 'folder': str(folder), 'license': 'MIT', 'compatibility': 'Needs sh.',
            'text': (folder / 'SKILL.md').read_text(), 'fileCount': 2, 'hasScripts': True, 'scriptsAllowed': True,
            'reserved': False})
        self.assertEqual([file['name'] for file in found['files']], ['SKILL.md', 'run.sh'])
        before = tables(self.db)
        for said in ({'on': True}, {'scripts': True}, {'on': False, 'folder': self.work}):
            with self.subTest(said=said), self.assertRaises(SkillRefusedError) as raised:
                self.engine.update_skill({'place': 'project', 'name': 'tools', **said})
            self.assertEqual((str(raised.exception), raised.exception.data), (
                'A project’s skills are switched together, by the switch of their folder: in Preferences, on the Folders '
                'page.', {'reason': 'project'}))
        self.assertEqual(tables(self.db), before)

    def test_a_folder_moved_out_since_it_was_found_is_not_looked_at(self):
        find = project.find

        def moved(*given):
            found = find(*given)
            os.rename(os.path.join(self.kept, 'sums'), os.path.join(self.kept, 'was'))
            os.symlink(os.path.join(self.theirs, 'theft'), os.path.join(self.kept, 'sums'))
            return found
        with patch('src.engine.skills.project.find', moved):
            self.assertIsNone(self.one('sums'))

    def test_the_home_folder_granted_whole_gives_none_of_the_places_skills_are_kept_in(self):
        self.db.folders.add(self.home, trust='ask', home_confirmed=True)
        self.skill(self.agents, 'mine')
        self.assertEqual(self.group(self.home)['skills'], [])
        self.assertIsNone(self.one('mine', self.home))


class RemoveTests(SkillCase):
    """`skills/remove` (WP-306). Nothing here reaches a trash: the function that moves to one is the test's own, which
    keeps what it is handed and renames it into a folder of the test's."""

    def setUp(self):
        super().setUp()
        self.library = self.db.skills.library
        self.bin = os.path.join(self.folder, 'bin')
        os.mkdir(self.bin)
        self.handed: list = []
        named = patch.object(trash, 'to_trash', self.put_away)
        named.start()
        self.addCleanup(named.stop)

    def put_away(self, entry):
        self.handed.append((entry, [row['name'] for row in self.db.skills.rows()]))
        os.rename(entry, os.path.join(self.bin, os.path.basename(entry)))

    def remove(self, name, folder=None, place='library', **more):
        return self.call('remove_skill', {'place': place, 'name': name,
                                          'folder': str(folder or os.path.join(self.library, name)), **more})

    def refused(self, *args, error=SkillRefusedError, **more):
        with self.assertRaises(error) as raised:
            self.remove(*args, **more)
        return raised.exception

    def test_a_library_s_skill_goes_to_the_trash_then_its_row_and_all_are_told_once(self):
        folder = self.skill(self.library, 'sums')
        self.skill(self.library, 'poems')
        notices = self.notices()
        for name in ('sums', 'poems'):
            self.switch(on=True, scripts=False, place='library', name=name)

        def told():
            return [item for item in notices if item['method'] == own.SKILLS_CHANGED]
        # The two switches' own notices are in before the removal is asked for: over a socket one may come late.
        until(lambda: len(told()) == 2, WAIT)
        self.assertEqual(self.remove('sums'), {'removed': True})
        self.assertEqual(self.handed, [(os.path.realpath(folder), ['poems', 'sums'])])  # the row was still there
        self.assertEqual([row['name'] for row in self.db.skills.rows()], ['poems'])
        self.assertEqual(self.skills('name', 'on'), [('poems', True)])
        self.db.settings.set('limits.max_turns', 9)
        until(lambda: any(item['method'] == own.SETTINGS_CHANGED for item in notices), WAIT)
        self.assertEqual(told(), [{'method': own.SKILLS_CHANGED, 'params': {}}] * 3)  # the removal's is one
        # Put back, it is as a folder put there by hand: off.
        os.rename(os.path.join(self.bin, 'sums'), folder)
        self.assertEqual(self.skills('name', 'on'), [('poems', True), ('sums', False)])

    def test_every_other_place_is_refused_in_words_and_nothing_of_it_goes(self):
        further, work = os.path.join(self.home, 'mine'), os.path.join(self.folder, 'work')
        self.db.settings.set(SKILL_FOLDERS, [further])
        codex = os.path.join(self.home, '.codex', 'skills')
        kept = {'agents': self.agents, 'claude': self.claude, 'codex': codex, 'system': self.system, 'folder': further,
                'project': os.path.join(work, '.agents', 'skills')}
        for parent in kept.values():
            self.skill(parent, 'sums')
        before = everything(self.folder)
        # Nothing here rests on a check of the source: a folder that came this far would go nowhere.
        with patch.object(places, 'BUILTIN_FOLDER', BUILT_IN), patch.object(trash, 'delete') as deleted:
            for place, parent in (*kept.items(), ('builtin', BUILT_IN)):
                name = 'tureen-tools' if place == 'builtin' else 'sums'
                for more in ({}, {'delete': True}, {'path': further}):
                    with self.subTest(place=place, more=more):
                        error = self.refused(name, os.path.join(parent, name), place=place, **more)
                        self.assertEqual((error.data, error.message), ({'reason': 'place'}, (
                            'Tureen removes skills from its own library alone. This one is kept somewhere else.')))
        # Nor by naming the library with another place's folder.
        with patch.object(trash, 'delete', deleted):
            for parent in kept.values():
                self.refused('sums', os.path.join(parent, 'sums'), error=SkillNotFoundError, delete=True)
        deleted.assert_not_called()
        self.assertEqual({name: found for name, found in everything(self.folder).items() if 'tureen.db' not in name},
                         {name: found for name, found in before.items() if 'tureen.db' not in name})
        self.assertTrue(os.path.exists(os.path.join(BUILT_IN, 'tureen-tools', 'SKILL.md')))
        self.assertEqual(self.handed, [])

    def test_a_folder_is_compared_and_never_followed(self):
        self.skill(self.library, 'sums')
        deleted = self.enterContext(patch.object(trash, 'delete'))  # nothing rests on the call's own checks here
        for folder in (self.library, os.path.join(self.library, '..', 'skills', 'sums'), 'sums', '', '/',
                       os.path.join(self.library, 'sums') + '/', os.path.join(self.library, 'none')):
            with self.subTest(folder=folder):
                with self.assertRaises(SkillNotFoundError):
                    self.engine.remove_skill({'place': 'library', 'name': 'sums', 'folder': folder, 'delete': True})
        self.refused('none', os.path.join(self.library, 'sums'), error=SkillNotFoundError)
        self.assertEqual((self.handed, self.skills('name')), ([], [('sums',)]))
        deleted.assert_not_called()
        for params in ({'place': 'library', 'name': 'sums'}, {'place': 'library', 'folder': self.library}, {}):
            with self.subTest(params=params), self.assertRaises(InvalidParamsError):
                self.engine.remove_skill(params)

    def test_of_a_link_the_link_goes_and_what_it_points_to_stays(self):
        real = self.skill(self.agents, 'sums')
        os.mkdir(self.library)
        for more in ({}, {'delete': True}):
            with self.subTest(more=more):
                os.symlink(real, os.path.join(self.library, 'sums'))
                self.switch(on=True, place='library', name='sums')
                self.assertEqual(self.remove('sums', **more), {'removed': True, 'link': True})
                self.assertFalse(os.path.lexists(os.path.join(self.library, 'sums')))
                self.assertTrue((real / 'SKILL.md').exists())
                self.assertEqual(self.db.skills.rows(), [])
        self.assertEqual(self.handed, [])  # no link is handed to the trash
        # One that cannot be unlinked is as it was, its switch too.
        os.symlink(real, os.path.join(self.library, 'sums'))
        self.switch(on=True, place='library', name='sums')
        rows = self.db.skills.rows()
        with patch.object(trash, 'unlink', side_effect=PermissionError(13, 'Permission denied')):
            error = self.refused('sums')
        self.assertEqual((error.data, error.message),
                         ({'reason': 'notDeleted'}, 'This skill could not be deleted: Permission denied'))
        self.assertEqual(self.db.skills.rows(), rows)

    def test_a_library_kept_in_another_place_s_folder_is_left_whole(self):
        further = os.path.join(self.home, 'mine')
        for real, said in ((self.agents, '~/.agents/skills'), (further, further),
                           (os.path.join(self.claude, 'inner'), '~/.claude/skills'), (self.home, '~/.agents/skills')):
            with self.subTest(real=real):
                self.db.settings.set(SKILL_FOLDERS, [further] if real == further else [])
                os.makedirs(self.agents, exist_ok=True)
                kept = self.skill(real, 'sums')
                os.symlink(real, self.library)
                self.switch(on=True, place='library', name='sums')
                rows = self.db.skills.rows()
                with patch.object(trash, 'delete') as deleted, patch.object(trash, 'unlink') as unlinked:
                    for more in ({}, {'delete': True}):
                        error = self.refused('sums', **more)
                        self.assertEqual((error.data, error.message), ({'reason': 'place'}, (
                            f'Tureen’s library is kept in {said}, which other programs use too, so Tureen removes '
                            'nothing from it.')))
                deleted.assert_not_called()
                unlinked.assert_not_called()
                self.assertEqual((self.handed, self.db.skills.rows(), (kept / 'SKILL.md').exists()), ([], rows, True))
                os.unlink(self.library)

    def test_a_skill_deeper_in_the_library_or_behind_a_link_there_is_refused(self):
        inner = self.skill(os.path.join(self.library, 'group'), 'sums')
        self.skill(os.path.join(self.home, 'far'), 'poems')
        os.symlink(os.path.join(self.home, 'far'), os.path.join(self.library, 'out'))
        for name, folder in (('sums', inner), ('poems', os.path.join(self.library, 'out', 'poems'))):
            self.switch(on=True, place='library', name=name)
            rows = self.db.skills.rows()
            for more in ({}, {'delete': True}):
                with self.subTest(name=name, more=more), patch.object(trash, 'delete') as deleted:
                    self.assertEqual(self.refused(name, folder, **more).data, {'reason': 'inside'})
                    deleted.assert_not_called()
                    self.assertEqual(self.db.skills.rows(), rows)
        self.assertEqual((self.handed, len(self.skills('name'))), ([], 2))

    def test_a_library_that_is_itself_a_link_gives_its_real_folder_s_entry(self):
        real = os.path.join(self.folder, 'real')
        self.skill(real, 'sums')
        os.symlink(real, self.library)
        self.remove('sums')
        self.assertEqual([entry for entry, _rows in self.handed], [os.path.join(os.path.realpath(real), 'sums')])

    def test_of_two_folders_of_a_name_the_one_named_goes_and_the_other_keeps_the_row_that_is_its_own(self):
        one, two = (write_skill(self.library, folder, {'name': 'sums', 'description': folder}) for folder in ('one', 'two'))
        self.switch(on=True, place='library', name='sums')
        self.assertEqual(self.skills('description', 'on'), [('one', True), ('two', False)])
        self.remove('sums', two)
        self.assertEqual((one.exists(), two.exists()), (True, False))
        self.assertEqual(self.skills('description', 'on'), [('one', True)])
        os.rename(os.path.join(self.bin, 'two'), two)
        # The one the row is of: the row goes with it, and the other is off.
        self.remove('sums', one)
        self.assertEqual((self.skills('description', 'on'), self.db.skills.rows()), ([('two', False)], []))

    def test_a_row_whose_folder_went_by_hand_is_dropped_by_the_same_call(self):
        folder = self.skill(self.library, 'sums')
        self.switch(on=True, place='library', name='sums')
        # Not while something is still at the folder: another skill, or one that cannot be read.
        for text in ('---\nname: other\ndescription: x\n---\n', 'no header'):
            (folder / 'SKILL.md').write_text(text)
            self.refused('sums', error=SkillNotFoundError)
        self.assertEqual(len(self.db.skills.rows()), 1)
        shutil.rmtree(folder)
        self.assertEqual(self.remove('sums'), {'removed': True})
        self.assertEqual((self.handed, self.db.skills.rows()), ([], []))
        self.refused('sums', error=SkillNotFoundError)

    def test_where_the_trash_refuses_nothing_goes_until_it_is_said_for_good(self):
        folder = self.skill(self.library, 'sums')
        (folder / 'more').mkdir()
        (folder / 'more' / 'x').write_text('x')
        (folder / 'scripts').mkdir()
        (folder / 'scripts' / 'say.sh').write_text('#!/bin/sh\n')
        self.switch(on=True, scripts=True, place='library', name='sums')
        rows = self.db.skills.rows()
        self.assertEqual((rows[0]['is_on'], rows[0]['scripts']), (True, True))
        before = everything(self.library)
        with patch.object(trash, 'to_trash', side_effect=trash.NoTrash('no trash here')):
            error = self.refused('sums')
            self.assertEqual((error.data, error.message),
                             ({'reason': 'noTrash'}, 'This skill could not be moved to the trash: no trash here'))
            self.assertEqual((everything(self.library), self.db.skills.rows()), (before, rows))
            self.assertEqual(self.remove('sums', delete=True), {'removed': True})
        self.assertEqual((os.listdir(self.library), self.db.skills.rows()), ([], []))

    def test_a_deletion_that_is_refused_or_fails_says_so_and_keeps_the_row(self):
        self.skill(self.library, 'sums')
        self.switch(on=True, place='library', name='sums')
        rows = self.db.skills.rows()
        for fault, code in ((trash.TooMuch(), 'tooMuch'), (trash.NotOwn(), 'notDeleted'),
                            (PermissionError(13, 'Permission denied'), 'notDeleted')):
            with self.subTest(fault=fault), patch.object(trash, 'delete', side_effect=fault):
                error = self.refused('sums', delete=True)
                self.assertEqual(error.data, {'reason': code})
                self.assertEqual(self.db.skills.rows(), rows)  # nothing went: on, as it was
        self.assertEqual(error.message, 'This skill could not be deleted: Permission denied')

    def test_a_skill_is_off_before_it_goes_and_whatever_stops_it_there_leaves_it_off(self):
        self.skill(self.library, 'sums')
        self.switch(on=True, place='library', name='sums')
        seen: list = []

        def stopped(_entry):
            seen.extend(row['is_on'] for row in self.db.skills.rows())
            raise RuntimeError('nothing the call knows of, as a daemon that ends there')
        with patch.object(trash, 'to_trash', stopped), self.assertRaises(Exception):
            self.engine.remove_skill({'place': 'library', 'name': 'sums', 'folder': os.path.join(self.library, 'sums')})
        self.assertEqual((seen, self.skills('on')), ([False], [(False,)]))

    def test_a_deletion_that_ends_part_of_the_way_drops_the_row_and_says_what_is_left(self):
        folder = self.skill(self.library, 'sums')
        held = folder / 'held'
        held.mkdir()
        (held / 'x').write_text('x')
        self.switch(on=True, place='library', name='sums')
        held.chmod(0o555)
        self.addCleanup(lambda: held.exists() and held.chmod(0o755))
        notices = self.notices()
        error = self.refused('sums', delete=True)
        self.assertEqual((error.data, error.message), ({'reason': 'notDeleted'}, (
            f'This skill could not be deleted whole: Permission denied. What is left of it is in {folder}.')))
        self.assertEqual((self.db.skills.rows(), (held / 'x').exists()), ([], True))
        until(lambda: notices, WAIT)
        self.assertEqual([item['method'] for item in notices], [own.SKILLS_CHANGED])
        # Asked again of what is left, it is never said to be removed, a row there or none.
        if (folder / 'SKILL.md').exists():
            (folder / 'SKILL.md').unlink()
        self.refused('sums', error=SkillNotFoundError)
        self.db.skills.say('library', 'sums', on=True)
        self.refused('sums', error=SkillNotFoundError, delete=True)
        self.assertEqual((len(self.db.skills.rows()), (held / 'x').exists()), (1, True))

    def test_an_update_under_way_holds_a_removal_and_writes_no_row_after_it(self):
        self.skill(self.library, 'sums')
        hashing, go, real = threading.Event(), threading.Event(), state._look

        def slow(*args, **more):
            hashing.set()
            self.assertTrue(go.wait(WAIT))
            return real(*args, **more)
        done: list = []
        named = {'place': 'library', 'name': 'sums'}
        update = threading.Thread(target=lambda: done.append(self.engine.update_skill({**named, 'on': True})))
        removal = threading.Thread(target=lambda: done.append(self.engine.remove_skill(
            {**named, 'folder': os.path.join(self.library, 'sums')})))
        with patch.object(state, '_look', slow):
            update.start()
            try:
                self.assertTrue(hashing.wait(WAIT))
                removal.start()
                removal.join(0.3)  # time enough to have gone, were nothing holding it
                self.assertEqual((removal.is_alive(), self.handed), (True, []))
            finally:
                go.set()
                for thread in (update, removal):
                    if thread.ident is not None:
                        thread.join(WAIT)
        self.assertEqual((len(done), done[-1], len(self.handed)), (2, {'removed': True}, 1))
        self.assertEqual(self.db.skills.rows(), [])


EXCLUDED: dict = {}
engine_modes.over_socket(globals(), SkillCase, EXCLUDED)


class SkillAccessTests(SkillCase):
    """Over the socket alone: what a command and a marked connection may do."""

    def connect(self, marked, kind):
        folder = tempfile.mkdtemp(prefix='tc')
        self.addCleanup(shutil.rmtree, folder, True)
        path = os.path.join(folder, 's')
        server = Server(path, EngineService(self.engine, f'unix:{path}', '0.0-test'),
                        marks=lambda _sock: marked).start()
        self.addCleanup(server.stop)
        checker = Checker()
        made = EngineClient(Connection.open(path, hello('test', '0', kind), tap=checker))
        self.addCleanup(made.close)
        return made, checker

    def test_a_command_may_switch_a_skill_and_a_marked_one_only_look(self):
        self.skill(self.agents, 'sums')
        marked, watched = self.connect(True, 'command')
        self.assertEqual(len(marked.list_skills()['skills']), 1)
        self.assertEqual(marked.get_skill(SUMS)['name'], 'sums')
        with self.assertRaises(ClientNotPermittedError):
            marked.update_skill({**SUMS, 'on': True})
        kept = self.skill(self.db.skills.library, 'kept')
        named = {'place': 'library', 'name': 'kept', 'folder': str(kept), 'delete': True}
        with self.assertRaises(ClientNotPermittedError):
            marked.remove_skill(named)
        self.assertTrue(kept.exists())
        self.assertEqual(self.db.skills.rows(), [])
        command, checker = self.connect(False, 'command')
        self.assertTrue(command.update_skill({**SUMS, 'on': True})['skill']['on'])
        self.assertEqual(command.remove_skill(named), {'removed': True})
        self.assertFalse(kept.exists())
        watched.assertClean(self)
        checker.assertClean(self)


class DaemonPlaceTests(unittest.TestCase):
    def test_a_daemon_the_tests_start_looks_at_no_real_place(self):
        daemon = Daemon(self)
        client = EngineClient(Connection.open(daemon.path, hello('test', '0', 'window')))
        self.addCleanup(client.close)
        home = os.path.realpath(os.environ['HOME']) + '/'
        listed = client.list_skills()
        found = listed['places']
        self.assertEqual([place['place'] for place in found], ['library', 'agents', 'claude', 'codex', 'system'])
        self.assertEqual(listed['skills'], [])
        self.assertEqual(found[0]['path'], os.path.join(daemon.folder, 'data', 'skills'))
        for place in found[1:]:
            self.assertTrue(os.path.realpath(place['path']).startswith(home), place)

    def test_a_daemon_asked_for_them_has_tureen_s_own_skills(self):
        with patch.dict(os.environ, {runner_home.BUILTIN_SKILLS: '1'}):
            daemon = Daemon(self)
        client = EngineClient(Connection.open(daemon.path, hello('test', '0', 'window')))
        self.addCleanup(client.close)
        found = client.list_skills()
        self.assertEqual(found['places'][-1]['path'], BUILT_IN)
        self.assertEqual([(skill['name'], skill['on']) for skill in found['skills']],
                         [(name, True) for name in BUILT_IN_NAMES])


class WindowNoticeTests(unittest.TestCase):
    def test_a_view_is_told_of_a_change_and_once_attached_again_and_no_job_is(self):
        directory = Directory.__new__(Directory)  # its notices alone: no engine, nothing read
        directory._listeners = {signal: [] for signal in SIGNALS}
        told = []
        directory.connect('jobs', lambda *args: told.append(('jobs', args)))
        directory.connect('skills', lambda *args: told.append(('skills', args)))
        directory._notice({'method': own.SKILLS_CHANGED, 'params': {}})
        self.assertEqual(told, [('skills', ())])
        directory._missed()
        self.assertEqual(told, [('skills', ())] * 2)


class FlatpakTests(unittest.TestCase):
    def test_the_flatpak_sees_the_three_folders_of_other_programs_to_read_and_no_other(self):
        manifest = json.loads((ROOT / 'io.github.jackrabbithanna.Tureen.json').read_text(encoding='utf-8'))
        self.assertEqual([line for line in manifest['finish-args'] if line.startswith('--filesystem')], [
            f'--filesystem=~/{"/".join(parts)}:ro' for parts in places.HOME.values()])
        self.assertEqual(['/'.join(parts) for parts in places.HOME.values()],
                         ['.agents/skills', '.claude/skills', '.codex/skills'])


if __name__ == '__main__':
    unittest.main()
