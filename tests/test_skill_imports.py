"""Skills brought into Tureen's library from an archive (step 13, WP-307), in both forms of the engine (`engine_modes`):
unpacked, looked at, held as a preview, installed, replaced and let go. First what must hold above all: nothing of an archive
is anywhere but in the scratch folder before an install, which is empty after every ending, and nothing is ever written in
another program's folder; and each fault of form is refused in words. Then what an install keeps, a replacement that is
stopped at each of its points, and what is told of an installed skill after.

Every archive is the tests' own (`archive_kit`), small, and no file of one is run. Nothing here reaches a trash or deletes a
folder outside the case's own: `trash.to_trash` is the test's."""
import contextlib
import os
import shutil
import stat
import threading
import time
import unittest
import uuid
from pathlib import Path
from unittest.mock import patch

import engine_modes
from archive_kit import Entry, archive, bomb, header, link, patched, skill
from engine_kind import WAIT, until
from src.engine import own, skill_imports
from src.engine.artifacts import write_whole
from src.engine.engine import Engine
from src.engine.errors import ArtifactNotFoundError, ClientNotPermittedError, SkillNotFoundError, SkillRefusedError
from src.settings_registry import SKILL_FOLDERS
from src.skills import check, files, installing, packing, trash, unpacking, words
from test_skill_calls import SkillAccessTests, SkillCase, everything

SCRIPT = {'scripts/add.py': b'print(1 + 1)\n'}


class ImportCase(SkillCase):
    def setUp(self):
        super().setUp()
        self.library = self.db.skills.library
        self.scratch = os.path.join(self.folder, skill_imports.SCRATCH)
        self.bin = os.path.join(self.folder, 'bin')
        os.mkdir(self.bin)
        self.handed: list = []
        named = patch.object(trash, 'to_trash', self.put_away)
        named.start()
        self.addCleanup(named.stop)
        # Another program's folders are there, each with a skill, and are as they were after every test.
        for parts in ('.agents', '.claude', '.codex'):
            self.skill(os.path.join(self.home, parts, 'skills'), 'theirs')
        before = everything(self.home)
        self.addCleanup(lambda: self.assertEqual(everything(self.home), before))

    def put_away(self, entry):
        self.handed.append(entry)
        os.rename(entry, os.path.join(self.bin, f'{len(self.handed)}-{os.path.basename(entry)}'))

    def artifact(self, data):
        return write_whole(self.engine, data, 'application/zip')['artifactId']

    def unpack(self, *entries, name='skills.zip', **more):
        """The preview of an archive of `entries`, or of one given as bytes."""
        data = entries[0] if entries and isinstance(entries[0], bytes) else archive(*entries)
        return self.call('unpack_skills', {'artifact': self.artifact(data), 'name': name, **more})

    def install(self, preview, *names, **more):
        return self.call('install_skills', {'id': preview['id'], 'skills': [
            {'name': name, **more} for name in names or [each['name'] for each in preview['skills']]]})

    def installed(self, *entries, **more):
        made = self.install(self.unpack(*entries), **more)
        self.assertEqual(made['failed'], [])
        return made['installed']

    def refused(self, call, *args, error=SkillRefusedError, **more):
        with self.assertRaises(error) as raised:
            call(*args, **more)
        return raised.exception

    def unpacked(self):
        """What the scratch folder holds."""
        return os.listdir(self.scratch) if os.path.isdir(self.scratch) else []

    def outside(self):
        """Every file of the case's folder but the database's, the artifacts' and the scratch folder's."""
        own_files = ('tureen.db', 'artifacts', skill_imports.SCRATCH)
        return {name: found for name, found in everything(self.folder).items() if not name.startswith(own_files)}

    def artifacts(self):
        with self.db._get_conn() as conn:
            return conn.execute('SELECT count(*) FROM artifacts').fetchone()[0]


class ScratchTests(ImportCase):
    """Nothing of an archive is outside the scratch folder before an install, and that is empty after every ending."""

    def test_before_an_install_nothing_is_anywhere_else_and_a_discard_empties_it(self):
        before, tables = self.outside(), self.db.skills.rows()
        made = self.unpack(*skill('skills/sums', more=SCRIPT), Entry('README.md', b'x'))
        self.assertEqual(self.unpacked(), [made['id']])
        self.assertEqual(stat.S_IMODE(os.stat(self.scratch).st_mode), 0o700)
        self.assertEqual((self.outside(), self.db.skills.rows()), (before, tables))
        self.assertFalse(os.path.exists(self.library))
        self.assertEqual(self.artifacts(), 0)  # the archive was let go once it was read
        self.assertEqual(self.call('discard_skills', {'id': made['id']}), {'discarded': True})
        self.assertEqual(self.unpacked(), [])
        self.assertEqual(self.call('discard_skills', {'id': made['id']}), {'discarded': False})
        self.refused(self.install, made, 'sums', error=SkillNotFoundError)
        self.assertEqual(self.outside(), before)

    def test_an_install_empties_it_once_its_last_skill_is_in(self):
        made = self.unpack(*skill('one', 'one'), *skill('two', 'two'))
        self.assertTrue(self.install(made, 'one')['held'])
        self.assertEqual(self.unpacked(), [made['id']])
        self.assertFalse(self.install(made, 'two')['held'])
        self.assertEqual(self.unpacked(), [])

    def test_a_refusal_whole_or_part_way_empties_it(self):
        before = self.outside()
        for data in (b'no zip', archive(*skill('sums'), Entry('../out', b'x')), archive(*skill('sums'), Entry('/out', b'x')),
                     archive(*skill('sums'), Entry('a\\b', b'x'))):
            self.refused(self.unpack, data)
            self.assertEqual((self.unpacked(), self.outside(), self.artifacts()), ([], before, 0))
        for data in (bomb('sums/data'), archive(*skill('sums'), link('sums/way', '../../../../x'))):
            self.assertEqual(self.unpack(data)['skills'], [])
            self.assertEqual((self.unpacked(), self.outside(), self.artifacts()), ([], before, 0))
        for fault, reason in ((OSError(28, 'No space left on device'), 'notUnpacked'), (unpacking.Late(), 'late'),
                              (unpacking.Stopped(), 'stopped')):
            with patch.object(check, 'check', side_effect=fault):
                found = self.refused(self.unpack, *skill('sums'))
            self.assertEqual(found.data['reason'], reason)
            self.assertEqual((self.unpacked(), self.outside(), self.artifacts()), ([], before, 0))
        with patch.object(skill_imports, 'UNPACK_SECONDS', -1):
            self.assertEqual(self.refused(self.unpack, *skill('sums')).data['reason'], 'late')
        self.assertEqual((self.unpacked(), self.artifacts()), ([], 0))
        self.assertEqual(skill_imports.UNPACK_SECONDS, 60)

    def test_an_hour_and_the_engine_s_stop_and_start_empty_it(self):
        self.assertEqual(skill_imports.PREVIEW_SECONDS, 3600)
        made = self.unpack(*skill('sums'))
        with patch.object(skill_imports, 'PREVIEW_SECONDS', -1):
            self.refused(self.call, 'preview_skill', {'id': made['id'], 'name': 'sums'}, error=SkillNotFoundError)
            self.engine._sweep_imports_due()
        self.assertEqual(self.unpacked(), [])
        self.unpack(*skill('sums'))
        os.mkdir(os.path.join(self.scratch, 'left by a crash'))
        starting = Engine.__new__(Engine)  # another engine of this data folder, as it starts
        starting.storage, starting.skill_store = self.engine.storage, self.db.skills
        starting._init_skill_imports()
        self.assertFalse(os.path.exists(self.scratch))

    def test_a_stop_removes_it(self):
        self.unpack(*skill('sums'))
        self.engine.stop()
        self.assertFalse(os.path.exists(self.scratch))

    def test_the_scratch_folder_of_a_preview_at_work_goes_as_the_work_ends(self):
        made = self.unpack(*skill('sums'))
        inner = getattr(self.engine, 'inner', self.engine)
        held = inner._skill_imports[made['id']]
        with inner._import_held(made['id'], held.owner):
            self.assertEqual(self.call('discard_skills', {'id': made['id']}), {'discarded': True})
            self.assertEqual(self.unpacked(), [made['id']])
        self.assertEqual(self.unpacked(), [])

    def test_so_many_are_held_and_no_more(self):
        self.assertEqual((skill_imports.MOST_PREVIEWS, skill_imports.OWNER_MOST), (8, 4))
        made = [self.unpack(*skill('sums')) for _number in range(4)]
        self.assertEqual(self.refused(self.unpack, *skill('sums')).data, {'reason': 'tooMany'})
        self.assertEqual((len(self.unpacked()), self.artifacts()), (4, 0))
        self.call('discard_skills', {'id': made[0]['id']})
        self.unpack(*skill('sums'))
        with patch.object(skill_imports, 'OWNER_MOST', 9), patch.object(skill_imports, 'MOST_PREVIEWS', 4):
            self.refused(self.unpack, *skill('sums'))

    def test_what_is_unpacked_is_bounded_in_all(self):
        self.assertEqual((skill_imports.UNPACKED_MOST, skill_imports.HELD_MOST, skill_imports.ROOM_LEAST),
                         (64 * 1024 * 1024, 128 * 1024 * 1024, 256 * 1024 * 1024))
        inner = getattr(self.engine, 'inner', self.engine)
        five = [entry for name in 'abcde' for entry in skill(name, name, more={'data': bytes(3000)})]
        for bound, code in (('UNPACKED_MOST', 'unpacks_too_large'), ('HELD_MOST', 'held_too_large')):
            with self.subTest(bound=bound), patch.object(skill_imports, bound, 8000):
                made = self.unpack(*five)
                self.assertEqual([each['name'] for each in made['skills']], ['a', 'b'])
                self.assertEqual([(each['folder'], each['reason']) for each in made['refused']],
                                 [(name, {'code': code, 'facts': {}}) for name in 'cde'])
                self.assertNotEqual(words.fault_words(code, {}), code)
                self.assertEqual(sorted(os.listdir(os.path.join(self.scratch, made['id']))), ['0', '1'])
                self.assertEqual(inner._skill_imports_size, sum(each['size'] for each in made['skills']))
                if bound == 'HELD_MOST':  # what one holds counts against the next, until it is let go
                    other = self.unpack(*five[:2])
                    self.assertEqual((other['skills'], len(other['refused'])), ([], 1))
                    self.install(made, 'a')
                    self.assertEqual(len(self.unpack(*five[:2])['skills']), 1)
                    shutil.rmtree(self.library)
                self.engine._sweep_imports(every=True)
                self.assertEqual((inner._skill_imports_size, self.unpacked()), (0, []))
        with patch.object(skill_imports, 'UNPACKED_MOST', 1100 * 1024):  # what was unpacked of one refused counts too
            made = self.unpack(*skill('a', 'a', more={'data': bytes(1024 * 1024 + 1)}), *skill('b', 'b', more={'data': bytes(90000)}))
            self.assertEqual([each['reason']['code'] for each in made['refused']], ['file_too_large', 'unpacks_too_large'])
        self.assertEqual((inner._skill_imports_size, self.unpacked()), (0, []))

    def test_with_little_room_on_the_disk_nothing_is_unpacked(self):
        with patch.object(skill_imports, 'ROOM_LEAST', 1 << 60):
            found = self.refused(self.unpack, *skill('sums'))
            self.assertEqual((found.data['reason'], self.unpacked(), self.artifacts()), ('noRoom', [], 0))
            with patch.object(skill_imports.os, 'statvfs', side_effect=OSError(38, 'not here')):
                self.assertEqual(len(self.unpack(*skill('sums'))['skills']), 1)

    def test_a_scratch_folder_left_with_another_mode_is_closed_and_a_link_in_its_place_is_not_taken(self):
        os.mkdir(self.scratch, 0o755)
        self.unpack(*skill('sums'))
        self.assertEqual(stat.S_IMODE(os.stat(self.scratch).st_mode), 0o700)
        self.engine._sweep_imports(every=True)
        inner = getattr(self.engine, 'inner', self.engine)
        inner._remove_scratch()
        far = os.path.join(self.folder, 'far')
        os.mkdir(far)
        os.symlink(far, self.scratch)
        self.assertEqual(self.refused(self.unpack, *skill('sums')).data['reason'], 'notUnpacked')
        self.assertEqual(os.listdir(far), [])
        os.unlink(self.scratch)

    def test_an_install_and_a_discard_at_once_and_two_installs(self):
        """The second call comes while the first is about to move a skill: a skill is installed once, and the folder goes."""
        inner, real = getattr(self.engine, 'inner', self.engine), installing.put
        for second in ('discard', 'install'):
            with self.subTest(second=second):
                made, said = self.unpack(*skill('one', 'one'), *skill('two', 'two')), []
                begun = threading.Event()

                def other():
                    begun.set()
                    try:
                        said.append(self.call('discard_skills', {'id': made['id']}) if second == 'discard'
                                    else self.install(made, 'one', 'two', replace=True))
                    except Exception as exc:
                        said.append(exc)
                thread = threading.Thread(target=other, daemon=True)

                def putting(*args):
                    if not begun.is_set():
                        thread.start()
                        begun.wait(WAIT)
                        if second == 'discard':
                            thread.join(WAIT)
                            self.assertEqual(self.unpacked(), [made['id']])  # it stays while an install is at work
                    return real(*args)
                with patch.object(installing, 'put', putting):
                    answer = self.install(made, 'one', 'two')
                thread.join(WAIT)
                self.assertFalse(thread.is_alive())
                self.assertEqual(([each['skill']['name'] for each in answer['installed']], answer['failed']), (['one', 'two'], []))
                self.assertEqual((sorted(os.listdir(self.library)), self.unpacked(), inner._skill_imports_size),
                                 (['one', 'two'], [], 0))
                if second == 'discard':
                    self.assertEqual(said, [{'discarded': True}])
                else:  # it waited, and found nothing left, or no preview at all
                    self.assertTrue(isinstance(said[0], SkillNotFoundError)
                                    or [each['reason'] for each in said[0]['failed']] == ['notHeld', 'notHeld'], said)
                self.assertEqual(self.handed, [])
                shutil.rmtree(self.library)

    def test_they_are_held_apart_from_the_settings_files_waiting_to_be_confirmed(self):
        made = self.unpack(*skill('sums'))
        self.assertEqual(self.call('waiting_imports')['imports'], [])
        self.assertEqual(self.unpacked(), [made['id']])
        held = [name for name in vars(skill_imports.SkillImportCalls) if not name.startswith('__')]
        others = [part for part in Engine.__mro__ if part not in (skill_imports.SkillImportCalls, object)]
        self.assertEqual([name for name in held for part in others if name in vars(part)], [])


class FaultTests(ImportCase):
    """Each fault of form is refused, in words that name it."""

    def test_an_archive_is_refused_whole_in_words(self):
        good = skill('sums')
        for data, code, said in (
                (b'text', 'not_zip', 'This is not a zip archive.'),
                (archive(*good, Entry('../out.txt', b'x')), 'entry_leads_out', '../out.txt'),
                (archive(*good, Entry('/out.txt', b'x')), 'entry_absolute', '/out.txt'),
                (archive(*good, Entry('a\\out.txt', b'x')), 'entry_backslash', 'a\\out.txt'),
                (archive(*good, Entry('a\nb', b'x')), 'entry_control', 'a⟨U+000A⟩b'),
                (patched(archive(*good), 'sums/SKILL.md', flags=1), 'zip_locked', 'locked with a password'),
                (archive(Entry('README.md', b'x')), 'no_skill', 'holds no skill')):
            with self.subTest(code=code):
                found = self.refused(self.unpack, data)
                self.assertEqual((found.data['reason'], found.data['code']), ('archive', code))
                self.assertIn(said, str(found))
        with patch.object(unpacking, 'ARCHIVE_MOST', 100):
            self.assertIn('50 MiB', str(self.refused(self.unpack, *good)))
        with patch.object(unpacking, 'ENTRIES_MOST', 1):
            self.assertIn('10,000', str(self.refused(self.unpack, *good, Entry('a', b''))))
        for artifact in ('f' * 32, str(uuid.uuid4())):
            self.refused(self.call, 'unpack_skills', {'artifact': artifact, 'name': 'x.zip'}, error=ArtifactNotFoundError)

    def test_a_skill_is_refused_beside_those_that_stand(self):
        """An archive of five skills or more offers those that stand, and says of each other why it does not."""
        cases = {
            'link': ([*skill('skills/a'), link('skills/a/way')], 'link', 'way'),
            'bomb': ([*skill('skills/a'), Entry('skills/a/zeros', bytes(9 * 1024 * 1024))], 'file_too_large', 'zeros'),
            'many': ([*skill('skills/a'), *(Entry(f'skills/a/{number:03}', b'') for number in range(300))], 'too_many_files', '256'),
            'special': ([*skill('skills/a'), Entry('skills/a/pipe', b'', stat.S_IFIFO | 0o644)], 'special', 'pipe'),
            'case': ([*skill('skills/a'), Entry('skills/a/x', b''), Entry('skills/a/X', b'')], 'same_name', 'X'),
            'header': ([Entry('skills/a/SKILL.md', b'no header')], 'no_header', 'SKILL.md'),
            'name': ([Entry('skills/a b/SKILL.md', header(None))], 'no_usable_name', 'a b'),
            'reserved': (skill('skills/a', 'tureen-tools'), 'name_reserved', 'tureen-tools'),
            'twice': (skill('.claude/skills/b', 'b'), 'name_twice', 'b')}
        four = [entry for name in 'bcde' for entry in skill(f'skills/{name}', name)]
        for case, (entries, code, said) in cases.items():
            with self.subTest(case=case):
                made = self.unpack(*entries, *four)
                self.assertEqual([each['name'] for each in made['skills']], ['b', 'c', 'd', 'e'])
                refused, = made['refused']
                self.assertEqual(refused['reason']['code'], code)
                self.assertIn(said, words.fault_words(refused['reason']['code'], refused['reason']['facts']))
                self.assertIn(refused['folder'], {'skills/a', 'skills/a b', '.claude/skills/b'})
                self.assertEqual(len(os.listdir(os.path.join(self.scratch, made['id']))), 4)
                self.call('discard_skills', {'id': made['id']})

    def test_a_name_of_an_archive_is_shown_whole_and_cut(self):
        long, turned = 'n' * 300, 'a\u202eb'
        for name, said in ((f'../{long}', '../' + 'n' * 196 + '…'), (f'../{turned}', '../a⟨U+202E⟩b')):
            found = self.refused(self.unpack, archive(*skill('sums'), Entry(name, b'x')))
            self.assertEqual(found.data['facts'], {'name': said})
            self.assertTrue(str(found).endswith(said), str(found))
        made = self.unpack(*skill('sums'), link(f'sums/{turned}'), *skill('b', 'b', more={
            f'scripts/{turned}.sh': b'x', turned + '.md': b'<!-- x -->', '.git/x': b''}), *skill(f'{turned}/c', 'c'))
        self.assertEqual([each['reason'] for each in made['refused']], [{'code': 'link', 'facts': {'file': 'a⟨U+202E⟩b'}}])
        self.assertEqual([each['folder'] for each in made['skills']], ['b', 'a⟨U+202E⟩b/c'])
        found = self.call('preview_skill', {'id': made['id'], 'name': 'b'})['findings']
        self.assertEqual([(each['code'], each['file'], each['facts'].get('names')) for each in found], [
            ('hidden_characters', 'a⟨U+202E⟩b.md', None), ('hidden_characters', 'scripts/a⟨U+202E⟩b.sh', None),
            ('html_comment', 'a⟨U+202E⟩b.md', None), ('has_scripts', '', ['scripts/a⟨U+202E⟩b.sh'])])

    def test_a_file_with_no_skill_file_beside_five_skills_is_nothing_of_theirs(self):
        made = self.unpack(*(entry for name in 'abcde' for entry in skill(f'skills/{name}', name)), Entry('skills/f/x.md', b'x'))
        self.assertEqual(([each['name'] for each in made['skills']], made['refused'], made['more']), (list('abcde'), [], 0))


class PreviewTests(ImportCase):
    def test_what_a_preview_says_of_a_skill(self):
        made = self.unpack(*skill('repo-main/skills/sums', more={**SCRIPT, 'notes.md': b'<!-- x -->\nSee https://a.example/x',
                                                               '.DS_Store': b'x'},
                                  license='MIT', metadata={'version': '2'}, hooks={'x': 1}), name='/tmp/repo.zip')
        self.assertEqual((made['name'], made['refused'], made['more'], made['left']),
                         ('repo.zip', [], 0, ['repo-main/skills/sums/.DS_Store']))
        self.assertEqual(made['moreLeft'], 0)
        row, = made['skills']
        size = row.pop('size')
        self.assertGreater(size, 60)
        self.assertEqual(row, {
            'place': 'library', 'name': 'sums', 'description': 'Adds numbers.', 'folder': 'repo-main/skills/sums', 'on': True,
            'reserved': False, 'hiddenBy': None, 'changed': False, 'hasScripts': True, 'scriptsAllowed': False, 'version': '2',
            'license': 'MIT', 'warnings': [{'code': 'unknown_fields', 'facts': {'fields': ['hooks']}}],
            'source': {'kind': 'zip', 'name': 'repo.zip'}, 'findings': {'warnings': 1, 'notes': 3},
            'changedSinceInstall': None, 'update': None, 'fileCount': 3, 'replaces': None, 'hides': []})
        whole = self.call('preview_skill', {'id': made['id'], 'name': 'sums'})
        self.assertEqual([(finding['level'], finding['code'], finding['file']) for finding in whole['findings']], [
            ('warning', 'html_comment', 'notes.md'), ('note', 'addresses', ''), ('note', 'unused_fields', 'SKILL.md'),
            ('note', 'has_scripts', '')])
        self.assertEqual(whole['addresses'], [{'address': 'https://a.example/x', 'file': 'notes.md'}])
        self.assertEqual((whole['text'], [file['name'] for file in whole['files']], whole['checkVersion'], whole['moreFindings']),
                         (skill('', license='MIT', metadata={'version': '2'}, hooks={'x': 1})[0].data.decode(),
                          ['SKILL.md', 'notes.md', 'scripts/add.py'], 1, 0))
        self.assertEqual((whole['unused'], len(whole['hash']), whole['watched']), ({'hooks': {'x': 1}}, 64, True))
        self.refused(self.call, 'preview_skill', {'id': made['id'], 'name': 'poems'}, error=SkillNotFoundError)
        self.assertNotIn(self.folder, str(whole) + str(made))  # no path of the daemon's own

    def test_a_skill_at_the_top_goes_by_its_header_or_the_archive_s_name(self):
        named = skill('')
        nameless = [Entry('SKILL.md', header(None))]
        for entries, name, expected in ((named, 'Other Name.zip', 'sums'), (nameless, 'poems.zip', 'poems'),
                                        (nameless, 'poems.SKILL', 'poems'), (named, 'a\u200bb.zip', 'sums'),
                                        ([Entry('poems/SKILL.md', header(None))], 'poems (1).zip', 'poems'),
                                        ([Entry('x-main/SKILL.md', header(None))], 'sums.zip', 'sums')):
            with self.subTest(name=ascii(name)):
                made = self.unpack(*entries, name=name)
                row, = made['skills']
                self.assertEqual(row['name'], expected)
                self.assertNotIn('name_not_folder', [warning['code'] for warning in row['warnings']])
                self.call('discard_skills', {'id': made['id']})
        for name in ('My Skill.zip', 'a\u200bb.zip', '.zip', '/'):
            made = self.unpack(*nameless, name=name)
            self.assertEqual((made['skills'], [each['reason']['code'] for each in made['refused']]), ([], ['no_usable_name']))

    def test_a_folder_packed_by_its_chooser_is_taken_as_a_folder(self):
        folder = self.skill(self.folder, 'poems.v1')
        (folder / 'SKILL.md').write_bytes(header('poems'))
        (folder / 'run').write_text('#!/bin/sh\n')
        packed = packing.pack(str(folder))
        self.assertEqual(packing.pack(str(folder)), packed)
        made = self.unpack(packed.data, name='poems.v1', kind='folder')
        self.assertEqual(made['skills'][0]['source'], {'kind': 'folder', 'name': 'poems.v1'})
        self.install(made)
        self.assertEqual(files.digest(files.look(os.path.join(self.library, 'poems'))), files.digest(files.look(str(folder))))
        shutil.rmtree(folder)

    def test_what_it_would_replace_and_what_it_would_hide(self):
        self.installed(*skill('sums', more={'same.md': b'x', 'other.md': b'x', 'gone.md': b'x'}))
        self.call('update_skill', {'place': 'agents', 'name': 'theirs', 'on': True})
        made = self.unpack(*skill('sums', more={'same.md': b'x', 'other.md': b'y', 'new.md': b'x'}), *skill('theirs', 'theirs'))
        sums, theirs = made['skills']
        self.assertEqual(sums['replaces'], {
            'folder': os.path.join(self.library, 'sums'), 'on': True, 'compared': True, 'changedSinceInstall': False, 'added': ['new.md'],
            'removed': ['gone.md'], 'changed': ['other.md'], 'more': 0})
        turned = self.unpack(*skill('sums', more={'a\u202eb': b'x', 'n' * 220: b'x'}))['skills'][0]['replaces']
        self.assertEqual(turned['added'], ['a⟨U+202E⟩b', 'n' * 199 + '…'])
        self.assertEqual((sums['hides'], theirs['replaces'], theirs['hides']), ([], None, [{'place': 'agents'}]))
        Path(self.library, 'sums', 'same.md').write_text('mine')
        os.chmod(os.path.join(self.library, 'sums', 'other.md'), 0o755)
        for number in range(60):
            Path(self.library, 'sums', f'{number:02}').write_text('mine')
        self.call('update_skill', {'place': 'library', 'name': 'sums', 'on': False})
        whole = self.call('preview_skill', {'id': made['id'], 'name': 'sums'})
        replaces = whole['replaces']
        self.assertEqual((replaces['changedSinceInstall'], replaces['changed'], len(replaces['removed']), replaces['more']),
                         (True, ['other.md', 'same.md'], 50, 11))
        self.assertEqual((whole['on'], replaces['on']), (False, False))
        with patch.object(skill_imports, 'COMPARE_SECONDS', -1):
            replaces = self.call('preview_skill', {'id': made['id'], 'name': 'sums'})['replaces']
        self.assertEqual((replaces['compared'], replaces['on']), (False, False))

    def test_a_replacement_is_on_or_off_as_the_one_there_is(self):
        for name in ('by-hand', 'turned-on', 'turned-off'):
            self.skill(self.library, name)
        for name, on in (('turned-on', True), ('turned-off', False)):
            self.call('update_skill', {'place': 'library', 'name': name, 'on': on})
        self.installed(*skill('new', 'new'))
        names = {'by-hand': False, 'turned-on': True, 'turned-off': False, 'new': True}
        made = self.unpack(*(entry for name in names for entry in skill(name, name)))
        self.assertEqual({row['name']: (row['on'], row['replaces']['on']) for row in made['skills']},
                         {name: (on, on) for name, on in names.items()})
        for name, on in names.items():
            whole = self.call('preview_skill', {'id': made['id'], 'name': name})
            self.assertEqual((whole['on'], whole['replaces']['on']), (on, on))
        answer = self.install(made, *names, replace=True)
        self.assertEqual({each['skill']['name']: each['skill']['on'] for each in answer['installed']}, names)
        self.assertEqual({row['name']: row['on'] for row in self.call('list_skills')['skills'] if row['place'] == 'library'},
                         names)

    def test_one_time_is_for_all_that_is_compared(self):
        self.assertEqual(skill_imports.COMPARE_SECONDS, 20)
        both = [*skill('one', 'one'), *skill('two', 'two')]
        self.installed(*both)
        ends, real, settled = [], installing.difference, skill_imports.state.settled

        def slow(old, new, end):
            ends.append(end)
            if len(ends) == 2:
                end = time.monotonic() - 1
            return real(old, new, end)
        with patch.object(installing, 'difference', slow), \
                patch.object(skill_imports.state, 'settled', side_effect=settled) as asked:
            made = self.unpack(*both)
        self.assertEqual([each['replaces']['compared'] for each in made['skills']], [True, False])
        self.assertEqual((len(set(ends)), asked.call_count), (1, 1))


class InstallTests(ImportCase):
    def rows(self):
        return {row['name']: row for row in self.db.skills.rows() if row['place'] == 'library'}

    def test_installed_new_it_is_on_and_its_scripts_run_only_where_that_was_said(self):
        notices = self.notices()
        begun = time.time()
        made = self.unpack(*skill('one', 'one', more=SCRIPT), *skill('two', 'two', more=SCRIPT), name='x.skill')
        answer = self.call('install_skills', {'id': made['id'], 'skills': [{'name': 'one'}, {'name': 'two', 'scripts': True}]})
        self.assertEqual((answer['failed'], answer['held']), ([], False))
        self.assertEqual([(each['skill']['name'], each['skill']['on'], each['skill']['scriptsAllowed'], each['replaced'],
                           each['old']) for each in answer['installed']],
                         [('one', True, False, False, None), ('two', True, True, False, None)])
        until(lambda: notices, WAIT)
        self.assertEqual([item['method'] for item in notices], [own.SKILLS_CHANGED])
        self.assertEqual(stat.S_IMODE(os.stat(self.library).st_mode), 0o700)
        self.assertEqual(sorted(os.listdir(self.library)), ['one', 'two'])
        row = self.rows()['two']
        hash = files.digest(files.look(os.path.join(self.library, 'two'))).hash
        self.assertGreaterEqual(row.pop('installed_at'), begun)
        self.assertGreaterEqual(row.pop('switched_at'), begun)
        self.assertEqual([finding['code'] for finding in row.pop('findings')], ['has_scripts'])
        self.assertEqual(row, {'place': 'library', 'path': '', 'name': 'two', 'is_on': True, 'scripts': True, 'hash': hash,
                               'source': {'kind': 'zip', 'name': 'x.skill'}, 'check_version': 1, 'installed_hash': hash,
                               'update_state': None})

    def test_what_a_list_and_a_page_say_of_an_installed_skill(self):
        begun = time.time()
        self.installed(*skill('sums', more={'a.md': b'<!-- x -->'}))
        self.skill(self.library, 'by-hand')

        def said(name):
            row = next(each for each in self.call('list_skills')['skills'] if each['name'] == name)
            return row['source'], row['findings'], row['changedSinceInstall']
        source = {'kind': 'zip', 'name': 'skills.zip'}
        self.assertEqual(said('sums'), (source, {'warnings': 1, 'notes': 0}, False))
        self.assertEqual(said('by-hand'), (None, None, None))
        self.assertEqual(said('theirs'), (None, None, None))
        whole = self.call('get_skill', {'place': 'library', 'name': 'sums'})
        self.assertEqual((whole['source'], [finding['code'] for finding in whole['findings']], whole['checkVersion'],
                          whole['changedSinceInstall']), (source, ['html_comment'], 1, False))
        self.assertTrue(begun <= whole['installedAt'] <= time.time())
        whole = self.call('get_skill', {'place': 'library', 'name': 'by-hand'})
        self.assertEqual((whole['source'], whole['findings'], whole['checkVersion'], whole['installedAt']), (None,) * 4)
        Path(self.library, 'sums', 'a.md').write_text('mine')
        self.assertTrue(said('sums')[2])
        # Said yes to again, it is as the person has it now, and still not as it was installed.
        self.call('update_skill', {'place': 'library', 'name': 'sums', 'on': True})
        row = next(each for each in self.call('list_skills')['skills'] if each['name'] == 'sums')
        self.assertEqual((row['changed'], row['changedSinceInstall'], row['source']), (False, True, source))

    def test_a_name_the_library_has_is_replaced_only_where_that_is_said(self):
        self.installed(*skill('sums', more={**SCRIPT, 'old.md': b'x'}), scripts=True)
        self.call('update_skill', {'place': 'library', 'name': 'sums', 'on': False})
        before = everything(self.library)
        made = self.unpack(*skill('sums', more={**SCRIPT, 'new.md': b'x'}), *skill('poems', 'poems'))
        answer = self.install(made)
        self.assertEqual([(each['name'], each['reason']) for each in answer['failed']], [('sums', 'exists')])
        self.assertIn('sums', answer['failed'][0]['message'])
        self.assertEqual([each['skill']['name'] for each in answer['installed']], ['poems'])  # it stands alone
        self.assertTrue(answer['held'])
        self.assertEqual({name: found for name, found in everything(self.library).items() if name.startswith('sums')}, before)
        answer = self.install(made, 'sums', replace=True)
        each, = answer['installed']
        self.assertEqual((each['replaced'], each['old'], each['skill']['on'], each['skill']['scriptsAllowed']),
                         (True, 'trash', False, False))  # as switched off, and its scripts not carried over
        self.assertEqual(sorted(os.listdir(os.path.join(self.library, 'sums'))), ['SKILL.md', 'new.md', 'scripts'])
        self.assertEqual(self.handed, [os.path.join(self.library, 'sums (replaced)')])
        self.assertIn('old.md', os.listdir(os.path.join(self.bin, '1-sums (replaced)')))
        self.assertNotIn('message', each)
        self.assertEqual(sorted(os.listdir(self.library)), ['poems', 'sums'])
        self.assertEqual(self.unpacked(), [])

    def test_with_no_trash_the_one_replaced_is_deleted_and_the_answer_says_so(self):
        self.installed(*skill('sums'))
        with patch.object(trash, 'to_trash', side_effect=trash.NoTrash('none here', True)):
            each, = self.installed(*skill('sums', more={'new.md': b'x'}), replace=True)
            self.assertEqual((each['old'], os.listdir(self.library)), ('deleted', ['sums']))
            with patch.object(trash, 'delete', side_effect=trash.TooMuch()):
                each, = self.installed(*skill('sums'), replace=True)
        self.assertEqual(each['old'], 'left')
        self.assertEqual(sorted(os.listdir(self.library)), ['sums', 'sums (replaced)'])
        self.assertIn(os.path.join(self.library, 'sums (replaced)'), each['message'])
        self.assertEqual([row['name'] for row in self.call('list_skills')['skills'] if row['place'] == 'library'], ['sums'])
        installing.settle(self.library)
        self.assertEqual(sorted(os.listdir(self.library)), ['sums', 'sums (replaced)'])

    def test_a_link_in_the_library_is_unlinked_and_what_it_leads_to_stays(self):
        mine = self.skill(self.folder, 'mine')
        os.mkdir(self.library)
        os.symlink(mine, os.path.join(self.library, 'mine'))
        before = everything(mine)
        each, = self.installed(*skill('mine', 'mine'), replace=True)
        self.assertEqual((each['old'], self.handed, everything(mine)), ('unlinked', [], before))
        self.assertFalse(os.path.islink(os.path.join(self.library, 'mine')))

    def test_a_folder_of_another_name_a_deeper_one_and_several(self):
        self.skill(self.library, 'folder')
        Path(self.library, 'folder', 'SKILL.md').write_bytes(header('sums'))
        each, = self.installed(*skill('sums'), replace=True)
        self.assertEqual((each['old'], os.listdir(self.library)), ('trash', ['sums']))
        self.skill(os.path.join(self.library, 'group'), 'poems')
        for name in ('x1', 'x2'):
            self.skill(self.library, name)
            Path(self.library, name, 'SKILL.md').write_bytes(header('twice'))
        os.mkdir(os.path.join(self.library, 'empty'))
        before = everything(self.library)
        made = self.unpack(*skill('poems', 'poems'), *skill('twice', 'twice'), *skill('empty', 'empty'), *skill('a', 'a', more=SCRIPT),
                           *skill('b', 'b'))
        Path(self.scratch, made['id'], '0', 'SKILL.md').write_text('---\nname: a\ndescription: another\n---\n')  # `a`, changed since
        answer = self.call('install_skills', {'id': made['id'], 'skills': [
            {'name': 'poems', 'replace': True}, {'name': 'twice', 'replace': True}, {'name': 'empty', 'replace': True},
            {'name': 'a'}, {'name': 'b', 'scripts': True}, {'name': 'nowhere'}]})
        self.assertEqual([(each['name'], each['reason']) for each in answer['failed']], [
            ('poems', 'inside'), ('twice', 'several'), ('empty', 'taken'), ('a', 'changed'), ('b', 'noScripts'),
            ('nowhere', 'notHeld')])
        for each in answer['failed']:
            self.assertTrue(each['message'][0].isupper(), each)
        self.assertEqual((answer['installed'], everything(self.library)), ([], before))

    def test_what_was_said_of_a_folder_that_is_gone_says_nothing_of_a_new_one(self):
        self.installed(*skill('sums', more=SCRIPT), scripts=True)
        self.call('update_skill', {'place': 'library', 'name': 'sums', 'on': False})
        shutil.rmtree(os.path.join(self.library, 'sums'))
        made = self.unpack(*skill('sums', more=SCRIPT))
        self.assertTrue(made['skills'][0]['on'])
        each = self.install(made)['installed'][0]
        self.assertEqual((each['skill']['on'], each['skill']['scriptsAllowed'], each['replaced']), (True, False, False))

    def test_nothing_is_installed_in_a_library_other_programs_use(self):
        os.symlink(self.agents, self.library)
        found = self.refused(self.installed, *skill('sums'))
        self.assertEqual(found.data['reason'], 'place')
        self.assertIn('~/.agents/skills', str(found))
        os.unlink(self.library)
        self.db.settings.set(SKILL_FOLDERS, [self.library])
        self.assertEqual(self.refused(self.installed, *skill('sums')).data['reason'], 'place')
        self.assertFalse(os.path.lexists(self.library))  # nor is one left that was not there
        parent = os.path.join(self.home, '.agents', 'skills', 'deep', 'er')
        with patch.object(self.db.skills, 'library', parent), patch.object(skill_imports.os, 'makedirs') as made:
            self.assertEqual(self.refused(self.installed, *skill('sums')).data['reason'], 'place')
        self.assertNotIn(parent, [call.args[0] for call in made.call_args_list])  # judged before a folder is made

    def test_a_library_on_another_disk_is_refused_with_nothing_moved(self):
        made = self.unpack(*skill('sums'))
        inner = getattr(self.engine, 'inner', self.engine)
        with patch.object(type(inner), '_disk', staticmethod(lambda folder: folder.startswith(self.scratch))):
            found = self.refused(self.install, made)
        self.assertEqual(found.data['reason'], 'place')
        self.assertIn('another disk', str(found))
        self.assertFalse(os.path.lexists(self.library))
        self.assertEqual(self.install(made)['failed'], [])

    def test_what_was_installed_is_told_though_the_rest_fails(self):
        made = self.unpack(*skill('one', 'one'), *skill('two', 'two'))
        notices, real = self.notices(), installing.put

        def putting(library, folder, name, *more):
            if name == 'two':
                raise RuntimeError('nothing the call knows of')
            return real(library, folder, name, *more)
        with patch.object(installing, 'put', putting), self.assertRaises(Exception):
            self.install(made, 'one', 'two')
        until(lambda: notices, WAIT)
        self.assertEqual([item['method'] for item in notices], [own.SKILLS_CHANGED])
        self.assertEqual(os.listdir(self.library), ['one'])

    def test_a_skill_is_on_the_disk_before_it_is_moved(self):
        self.installed(*skill('sums'))
        made = self.unpack(*skill('sums', more={'a/b.md': b'x'}))
        steps, sync, rename = [], os.fsync, os.rename

        def synced(fd):
            steps.append(os.path.basename(os.readlink(f'/proc/self/fd/{fd}')))
            sync(fd)

        def renamed(one, other):
            steps.append('rename')
            rename(one, other)
        with patch.object(installing.os, 'fsync', synced), patch.object(installing.os, 'rename', renamed):
            self.assertEqual(self.install(made, replace=True)['failed'], [])
        moved = steps.index('rename')
        self.assertEqual(sorted(steps[:moved]), ['0', 'SKILL.md', 'a', 'b.md'])
        self.assertIn(os.path.basename(self.library), steps[moved:])

    def test_a_row_that_cannot_be_written_undoes_the_install(self):
        self.installed(*skill('sums', more={'old.md': b'x'}))
        before, rows = everything(self.library), self.db.skills.rows()
        made = self.unpack(*skill('sums'), *skill('poems', 'poems'))
        with patch.object(type(self.db.skills), 'installed', side_effect=OSError(5, 'Input/output error')):
            answer = self.install(made, replace=True)
        self.assertEqual([(each['name'], each['reason']) for each in answer['failed']],
                         [('poems', 'notInstalled'), ('sums', 'notInstalled')])
        self.assertEqual((everything(self.library), self.db.skills.rows(), self.handed), (before, rows, []))
        self.assertEqual(self.install(made, replace=True)['failed'], [])  # and may be asked again


class StoppedTests(ImportCase):
    """A replacement stopped at each point, as a crash would, and what the start then does."""

    class Crash(BaseException):
        pass

    def replaced_until(self, point):
        """The library after a replacement of `sums` that ended at `point`, with nothing undone, and after a start."""
        shutil.rmtree(self.library, ignore_errors=True)
        folder = self.skill(self.library, 'sums')
        (folder / 'old.md').write_text('old')
        made = os.path.join(self.folder, 'made')
        shutil.rmtree(made, ignore_errors=True)
        os.mkdir(made)
        Path(made, 'SKILL.md').write_bytes(header('sums'))
        real, steps = os.rename, []

        def renaming(one, other):
            if steps and steps[-1] == 'crashed':
                raise self.Crash()  # nothing is undone by a process that is gone
            steps.append('rename')
            if len(steps) == (3 if point == 4 else point):  # the third is `let_go`'s
                steps.append('crashed')
                raise self.Crash()
            real(one, other)

        def writing():
            if point == 3:
                steps.append('crashed')
                raise self.Crash()

        def crashes(*_args):
            raise self.Crash()
        # A stop in `let_go` is before its rename (4), before the folder it leaves is removed (5), as the trash is asked (6), or
        # once that refused, as it is deleted (7).
        refuses = trash.NoTrash('none here', True)
        with patch.object(installing.os, 'rename', renaming), \
                patch.object(installing.os, 'rmdir', crashes if point == 5 else os.rmdir), \
                patch.object(trash, 'to_trash', side_effect=crashes if point == 6 else refuses), \
                patch.object(trash, 'delete', side_effect=crashes):
            try:
                aside = installing.put(self.library, made, 'sums', str(folder), writing)
                if point != 9:
                    installing.let_go(self.library, aside, 'sums')
            except self.Crash:
                pass
        if point < 3:  # nor is the folder it had made removed
            holder = os.path.join(self.library, '.tureen-replacing-0123abcd-sums')
            if not any(name.startswith('.') for name in os.listdir(self.library)):
                os.mkdir(holder)
        stopped = sorted(name.partition('-')[0] for name in os.listdir(self.library))
        with patch.object(trash, 'delete', side_effect=AssertionError), \
                patch.object(trash, 'to_trash', side_effect=AssertionError):
            installing.settle(self.library)
            settled = everything(self.library)
            installing.settle(self.library)
            self.assertEqual(everything(self.library), settled)  # a second start finds nothing to do
        found, = [each for each in self.call('list_skills')['skills'] if each['place'] == 'library']
        self.assertEqual(found['folder'], os.path.join(self.library, 'sums'))
        return stopped, sorted(os.listdir(self.library)), [os.path.exists(os.path.join(self.library, name, 'old.md'))
                                                         for name in sorted(os.listdir(self.library))]

    def test_each_point_a_crash_could_fall_on(self):
        old, both = (['sums'], [True]), (['sums', 'sums (replaced)'], [False, True])
        for point, stopped, after in (
                (1, ['.tureen', 'sums'], old),  # the folder aside made, nothing moved
                (2, ['.tureen'], old),  # the old one aside, the new one not in
                (3, ['.tureen', 'sums'], both),  # the new one in, its row not written
                (9, ['.tureen', 'sums'], both),  # its row written, nothing let go of
                (4, ['.tureen', 'sums'], both),
                (5, ['.tureen', 'sums', 'sums (replaced)'], both),  # named as replaced, the folder it was in not removed
                (6, ['sums', 'sums (replaced)'], both), (7, ['sums', 'sums (replaced)'], both)):
            with self.subTest(point=point):
                self.assertEqual(self.replaced_until(point), (stopped, *after))
        self.assertEqual(self.handed, [])

    def left(self):
        """A skill `sums` in the place of another that neither the trash nor a deletion took."""
        self.installed(*skill('sums', more={'old.md': b'x'}))
        with patch.object(trash, 'to_trash', side_effect=trash.NoTrash('none here', True)), \
                patch.object(trash, 'delete', side_effect=trash.TooMuch()):
            each, = self.installed(*skill('sums'), replace=True)
        self.assertEqual(each['old'], 'left')
        return os.path.join(self.library, 'sums (replaced)')

    def test_one_left_never_comes_back_whatever_becomes_of_the_new_one(self):
        for by_hand in (False, True):
            with self.subTest(by_hand=by_hand):
                aside = self.left()
                before = everything(aside)
                self.installed(*skill('sums', more={'newer.md': b'x'}), replace=True)  # not refused as `several`
                self.assertEqual(sorted(os.listdir(self.library)), ['sums', 'sums (replaced)'])
                self.assertEqual(os.path.basename(self.handed[-1]), 'sums (replaced 2)')
                if by_hand:
                    shutil.rmtree(os.path.join(self.library, 'sums'))
                else:
                    named = {'place': 'library', 'name': 'sums'}
                    self.refused(self.call, 'remove_skill', {**named, 'folder': aside}, error=SkillNotFoundError)
                    self.call('remove_skill', {**named, 'folder': os.path.join(self.library, 'sums')})
                installing.settle(self.library)
                self.assertEqual((os.listdir(self.library), everything(aside)), (['sums (replaced)'], before))
                found = self.call('list_skills')
                self.assertNotIn('sums', [each['name'] for each in found['skills']])
                self.assertEqual([(each['folder'], each['reason']['code']) for each in found['unread']], [(aside, 'replaced')])
                made = self.unpack(*skill('sums'))
                self.assertIsNone(made['skills'][0]['replaces'])
                self.assertEqual(self.install(made)['failed'], [])
                shutil.rmtree(self.library)

    def test_one_that_cannot_be_renamed_is_left_where_it_is_and_named_at_the_next_start(self):
        folder = self.skill(self.library, 'sums')
        aside = os.path.join(self.library, '.tureen-replacing-0123abcd-sums')
        os.mkdir(aside)
        os.rename(folder, os.path.join(aside, 'sums'))
        self.skill(self.library, 'sums')
        inside = os.path.join(aside, 'sums')
        with patch.object(installing.os, 'rename', side_effect=OSError(5, 'broken')):
            self.assertEqual(installing.let_go(self.library, inside, 'sums'), ('left', inside))
        self.assertEqual(self.handed, [])
        installing.settle(self.library)
        self.assertEqual(sorted(os.listdir(self.library)), ['sums', 'sums (replaced)'])

    def test_one_restored_from_the_trash_is_left_alone_and_not_read(self):
        self.installed(*skill('sums', more={'old.md': b'x'}))
        self.installed(*skill('sums'), replace=True)
        path, = self.handed
        self.assertEqual(path, os.path.join(self.library, 'sums (replaced)'))
        os.rename(os.path.join(self.bin, '1-sums (replaced)'), path)
        before = everything(self.library)
        installing.settle(self.library)
        self.assertEqual(everything(self.library), before)
        found = self.call('list_skills')
        self.assertEqual([each['folder'] for each in found['skills'] if each['place'] == 'library'],
                         [os.path.join(self.library, 'sums')])
        self.assertEqual([each['folder'] for each in found['unread']], [path])

    def test_the_start_settles_the_library_and_touches_nothing_that_is_not_its_own(self):
        self.skill(self.library, '.mine')
        self.skill(self.library, '.tureen-replacing-mine')
        os.mkdir(os.path.join(self.library, '.tureen-replacing-00000000-empty'))
        aside = os.path.join(self.library, '.tureen-replacing-0123abcd-sums')
        self.skill(aside, 'folder')  # of another name than the new one's
        os.symlink(self.agents, os.path.join(self.library, '.tureen-replacing-0123abcd-link'))
        two = os.path.join(self.library, '.tureen-replacing-0123abcd-two')
        for name in ('a', 'b'):  # not as an install leaves one
            self.skill(two, name)
        own = ['.mine', '.tureen-replacing-0123abcd-link', '.tureen-replacing-0123abcd-two', '.tureen-replacing-mine']
        starting = Engine.__new__(Engine)
        starting.storage, starting.skill_store = self.engine.storage, self.db.skills
        starting._init_skill_imports()
        self.assertEqual(sorted(os.listdir(self.library)), [*own, 'folder'])
        self.skill(aside, 'folder')  # that name is taken
        installing.settle(self.library)
        self.assertEqual(sorted(os.listdir(self.library)), [*own, 'folder', 'sums (replaced)'])

    def test_of_two_unfinished_of_one_name_the_newest_is_put_back(self):
        for id, at in (('aaaaaaaa', 100), ('bbbbbbbb', 300), ('cccccccc', 200)):
            folder = os.path.join(self.library, f'.tureen-replacing-{id}-sums')
            (self.skill(folder, 'sums') / 'which.md').write_text(id)
            os.utime(folder, (at, at))
        installing.settle(self.library)
        self.assertEqual({name: Path(self.library, name, 'which.md').read_text() for name in os.listdir(self.library)},
                         {'sums': 'bbbbbbbb', 'sums (replaced)': 'cccccccc', 'sums (replaced 2)': 'aaaaaaaa'})


engine_modes.over_socket(globals(), SkillCase, {})


class ImportAccessTests(ImportCase):
    """Over the socket alone: who may import, and whose a preview is."""
    connect = SkillAccessTests.connect

    def closed_while_it_reads(self):
        """A connection that closes while its archive is read, or before its call has begun, leaves nothing held."""
        store, reading, closed = self.engine.artifact_store, threading.Event(), threading.Event()
        for held_up in ('opened', 'get'):
            with self.subTest(held_up=held_up):
                reading.clear()
                closed.clear()
                artifact = self.artifact(archive(*skill('sums')))
                others = set(self.engine._import_owners)
                client, _checker = self.connect(False, 'command')
                until(lambda: set(self.engine._import_owners) > others, WAIT)
                real = getattr(store, held_up)

                def waits(artifact_id):
                    reading.set()
                    closed.wait(WAIT)
                    return real(artifact_id)

                def asks():
                    with contextlib.suppress(Exception):
                        client.unpack_skills({'artifact': artifact, 'name': 'x.zip'})
                with patch.object(store, held_up, waits):
                    thread = threading.Thread(target=asks, daemon=True)
                    thread.start()
                    self.assertTrue(reading.wait(WAIT))
                    client.close()
                    until(lambda: set(self.engine._import_owners) <= others, WAIT)
                    closed.set()
                    until(lambda: self.artifacts() == 0, WAIT)
                    thread.join(WAIT)
                until(lambda: self.unpacked() == [], WAIT)
                self.assertEqual((self.engine._skill_imports, self.engine._skill_imports_size), ({}, 0))

    def test_a_marked_connection_brings_nothing_in_and_a_preview_is_its_connection_s(self):
        artifact = self.artifact(archive(*skill('sums')))
        marked, watched = self.connect(True, 'command')
        for call, params in (('unpack_skills', {'artifact': artifact, 'name': 'x.zip'}), ('preview_skill', {'id': 'x', 'name': 'x'}),
                             ('install_skills', {'id': 'x', 'skills': [{'name': 'x'}]}), ('discard_skills', {'id': 'x'})):
            with self.assertRaises(ClientNotPermittedError):
                getattr(marked, call)(params)
        self.assertEqual(self.artifacts(), 1)
        command, checker = self.connect(False, 'command')
        made = command.unpack_skills({'artifact': artifact, 'name': 'x.zip'})
        other, _checker = self.connect(False, 'window')
        self.assertEqual(other.discard_skills({'id': made['id']}), {'discarded': False})
        with self.assertRaises(SkillNotFoundError):
            other.install_skills({'id': made['id'], 'skills': [{'name': 'sums'}]})
        with self.assertRaises(ArtifactNotFoundError):
            command.unpack_skills({'artifact': artifact, 'name': 'x.zip'})  # it was let go
        self.assertEqual(self.unpacked(), [made['id']])
        command.close()
        until(lambda: self.unpacked() == [], WAIT)
        self.closed_while_it_reads()
        watched.assertClean(self)
        checker.assertClean(self)


if __name__ == '__main__':
    unittest.main()
