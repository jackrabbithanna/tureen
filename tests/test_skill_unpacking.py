"""An archive of skills unpacked within limits (step 13, WP-307, `skills.unpacking`): every fault of form refused by its
code, the archive whole or one skill beside those that stand; nothing ever outside the folder given, and that folder gone
where a skill was refused; the skills found from the names alone, in their order; files written with no bits but two. Each
archive is the tests' own (`archive_kit`), in memory, and everything is written under a temporary folder."""
import io
import os
import stat
import tempfile
import time
import unittest
import zipfile
from pathlib import Path
from unittest.mock import patch

from archive_kit import Entry, archive, bomb, link, overlapping, patched, skill
from src.skills import unpacking, words
from src.skills.unpacking import Clock, Late, Refused, Stopped

SECONDS = 30


class UnpackCase(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory(prefix='tureen-unpack-')
        self.addCleanup(temp.cleanup)
        self.root = os.path.realpath(temp.name)
        self.scratch = os.path.join(self.root, 'a', 'b', 'scratch')
        os.makedirs(self.scratch)

    def everything(self):
        return sorted(str(path.relative_to(self.root)) for path in Path(self.root).rglob('*'))

    def unpack(self, data, clock=None):
        """({folder in the archive: code it was refused for, or the names unpacked}, the names left out)."""
        clock = clock or Clock(time.monotonic() + SECONDS)
        made, left = {}, []
        with unpacking.opened(io.BytesIO(data), clock) as held:
            for index, found in enumerate(held.skills):
                into = os.path.join(self.scratch, str(index))
                try:
                    left += held.unpack(found, into)[0]
                    made[found.path] = sorted(str(path.relative_to(into)) for path in Path(into).rglob('*')
                                              if not path.is_dir())
                except Refused as refused:
                    self.assertFalse(os.path.lexists(into))
                    self.assertNotEqual(words.note_words(refused.note), refused.note.code)
                    made[found.path] = refused.note.code
        return made, left

    def refused(self, data):
        with self.assertRaises(Refused) as raised:
            self.unpack(data)
        self.assertNotEqual(words.note_words(raised.exception.note), raised.exception.note.code)
        return raised.exception.note


class NothingOutsideTests(UnpackCase):
    """First of the two things that must hold: nothing of an archive is ever outside its folder."""

    def test_a_name_that_leads_out_anywhere_refuses_the_archive_before_a_byte(self):
        before = self.everything()
        good = skill('sums')
        for name, code in (('../out.txt', 'entry_leads_out'), ('sums/../../out.txt', 'entry_leads_out'),
                           ('sums/..', 'entry_leads_out'), ('other/../../../../out.txt', 'entry_leads_out'),
                           (os.path.join(self.root, 'out.txt'), 'entry_absolute'), ('/out.txt', 'entry_absolute'),
                           ('C:/out.txt', 'entry_absolute'), ('sums\\..\\out.txt', 'entry_backslash'),
                           ('sums/a\nb', 'entry_control'), ('sums/a\x1bb', 'entry_control'),
                           ('sums/a\x85b', 'entry_control')):
            for order in ([*good, Entry(name, b'out')], [Entry(name, b'out'), *good]):
                with self.subTest(name=name):
                    note = self.refused(archive(*order))
                    self.assertEqual((note.code, note.facts), (code, {'name': name}))
                    self.assertEqual(self.everything(), before)
        nul = patched(archive(*good, Entry('sums/aXb', b'out')), 'sums/aXb', named=b'sums/a\0b')
        self.assertEqual(self.refused(nul).code, 'entry_control')
        self.assertEqual(self.everything(), before)

    def test_nothing_is_written_through_a_link_nor_outside_the_folder(self):
        far = os.path.join(self.root, 'far')
        os.mkdir(far)
        before = self.everything()
        for entries in ([link('sums/out', far), Entry('sums/out/x.txt', b'x')], [link('sums/out', far)],
                        [link('sums/SKILL2.md', '../../../../x')], [Entry('sums/out/x.txt', b'x'), link('sums/out', far)]):
            with self.subTest(entries=[entry.name for entry in entries]):
                self.assertEqual(self.unpack(archive(*skill('sums'), *entries))[0], {'sums': 'link'})
                self.assertEqual(self.everything(), before)
        # Nor where a link comes to be at the folder's own path, or in it as it is written.
        os.symlink(far, os.path.join(self.scratch, '0'))
        with self.assertRaises(OSError):
            self.unpack(archive(*skill('sums')))
        self.assertEqual(os.listdir(far), [])
        os.unlink(os.path.join(self.scratch, '0'))
        real = unpacking._Skill._pieces

        def linking(this, info, name):
            if name == 'b/x.txt':
                os.rmdir(os.path.join(self.scratch, '0', 'b'))
                os.symlink(far, os.path.join(self.scratch, '0', 'b'))
            return real(this, info, name)
        with patch.object(unpacking._Skill, '_pieces', linking):
            made = self.unpack(archive(*skill('sums'), Entry('sums/b/x.txt', b'x')))[0]
        self.assertEqual(made, {'sums': 'not_written'})
        self.assertEqual((os.listdir(far), self.everything()), ([], before))

    def test_what_is_outside_every_skill_is_never_unpacked(self):
        made, _left = self.unpack(archive(*skill('skills/sums'), Entry('README.md', b'x'), link('other/link'),
                                          Entry('other/big', bytes(2 * 1024 * 1024))))
        self.assertEqual(made, {'skills/sums': ['SKILL.md']})
        self.assertEqual(self.everything(), ['a', 'a/b', 'a/b/scratch', 'a/b/scratch/0', 'a/b/scratch/0/SKILL.md'])


class FaultTests(UnpackCase):
    """And the second: each fault of form is refused, by a code whose words name it."""

    def test_an_archive_that_is_none_or_cannot_be_read(self):
        good = archive(*skill('sums'))
        for data, code in ((b'', 'not_zip'), (b'plain text', 'not_zip'), (b'\x1f\x8b\x08' + bytes(40), 'not_zip'),
                           (good[:-30], 'not_zip'), (good.replace(b'PK\x01\x02', b'PK\x01\x03'), 'damaged_zip'),
                           (patched(good, 'sums/SKILL.md', volume=1), 'spans_disks'),
                           (good[:-18] + b'\1\0' + good[-16:], 'spans_disks'),
                           (archive(), 'no_skill'), (archive(Entry('README.md', b'x')), 'no_skill'),
                           (archive(Entry('sums/notes.md', b'x')), 'no_skill')):
            with self.subTest(code=code, start=data[:12]):
                self.assertEqual(self.refused(data).code, code)
        self.assertEqual(os.listdir(self.scratch), [])

    def test_the_archive_s_own_bounds(self):
        data = archive(*skill('sums'), Entry('a', b''), Entry('b', b''))
        for name, most, code in (('ARCHIVE_MOST', len(data) - 1, 'archive_too_large'),
                                 ('ENTRIES_MOST', 2, 'too_many_entries'), ('DIRECTORY_MOST', 100, 'too_many_entries')):
            with self.subTest(name=name), patch.object(unpacking, name, most):
                self.assertEqual(self.refused(data).code, code)
        with patch.object(unpacking, 'ARCHIVE_MOST', len(data)), patch.object(unpacking, 'ENTRIES_MOST', 3):
            self.assertEqual(self.unpack(data)[0], {'sums': ['SKILL.md']})
        self.assertEqual((unpacking.ARCHIVE_MOST, unpacking.ENTRIES_MOST), (50 * 1024 * 1024, 10000))

    def test_each_fault_of_a_skill_refuses_it_and_the_others_stand(self):
        mib = 1024 * 1024
        many = [Entry(f'bad/{number:03}.txt', b'x') for number in range(300)]
        deep = '/'.join(['bad', *('d' * (unpacking.DEEPEST + 1)), 'x.txt'])
        for entries, code, named in (
                ([link('bad/way')], 'link', 'way'),
                ([Entry('bad/pipe', b'', stat.S_IFIFO | 0o644)], 'special', 'pipe'),
                ([Entry('bad/disk', b'', stat.S_IFBLK | 0o644)], 'special', 'disk'),
                ([Entry('bad/tty', b'', stat.S_IFCHR | 0o644)], 'special', 'tty'),
                ([Entry('bad/sock', b'', stat.S_IFSOCK | 0o644)], 'special', 'sock'),
                (many, 'too_many_files', '255.txt'),
                ([Entry('bad/big.bin', bytes(mib + 1))], 'file_too_large', 'big.bin'),
                ([Entry(f'bad/{number}.bin', bytes(mib)) for number in range(8)], 'skill_too_large', '7.bin'),
                ([Entry('bad/Notes.md', b'x'), Entry('bad/notes.md', b'y')], 'same_name', 'notes.md'),
                ([Entry('bad/notes.md', b'x'), Entry('bad/notes.md', b'y')], 'same_name', 'notes.md'),
                ([Entry('bad/./notes.md', b'x'), Entry('bad//notes.md', b'y')], 'same_name', 'notes.md'),
                ([Entry('bad/Refs/a', b'x'), Entry('bad/refs/b', b'y')], 'same_name', 'refs'),
                ([Entry('bad/a', b'x'), Entry('bad/a/b', b'y')], 'same_name', 'a'),
                ([Entry('bad/a/b', b'x'), Entry('bad/a', b'y')], 'same_name', 'a'),
                ([Entry(deep, b'x')], 'too_many_folders', deep[4:]),
                ([Entry(f'bad/{number}/', b'') for number in range(257)], 'too_many_folders', '256'),
                ([Entry('bad/x.txt', b'x' * 99, method=zipfile.ZIP_BZIP2)], 'packed', 'x.txt'),
                ([Entry('bad/' + 'n' * 300, b'x')], 'not_written', 'n' * 300)):
            with self.subTest(code=code, named=named[:20]):
                with unpacking.opened(io.BytesIO(archive(*skill('bad'), *entries, *skill('good'))),
                                      Clock(time.monotonic() + SECONDS)) as held:
                    bad, good = held.skills
                    with self.assertRaises(Refused) as raised:
                        held.unpack(bad, os.path.join(self.scratch, 'bad'))
                    note = raised.exception.note
                    self.assertEqual((note.code, note.facts['file']), (code, named))
                    self.assertIn(named, words.note_words(note))
                    self.assertEqual(os.listdir(self.scratch), [])
                    held.unpack(good, os.path.join(self.scratch, 'good'))
                    self.assertEqual(os.listdir(os.path.join(self.scratch, 'good')), ['SKILL.md'])
                    os.unlink(os.path.join(self.scratch, 'good', 'SKILL.md'))
                    os.rmdir(os.path.join(self.scratch, 'good'))

    def test_a_locked_entry_refuses_its_skill_and_where_all_are_the_zip_is_locked(self):
        both = archive(*skill('bad'), *skill('good'))
        locked = patched(both, 'bad/SKILL.md', flags=1)
        self.assertEqual(self.unpack(locked)[0], {'bad': 'locked', 'good': ['SKILL.md']})
        self.assertEqual(self.refused(patched(locked, 'good/SKILL.md', flags=1)).code, 'zip_locked')

    def test_a_bomb_ends_at_the_limit_as_its_bytes_come_out(self):
        written: list = []
        real = os.write

        def counted(fd, piece):
            written.append(len(piece))
            return real(fd, piece)
        for size in (1024, 9 * 1024 * 1024, 0):
            data = bomb('sums/data.bin', size)
            self.assertLess(len(data), 64 * 1024)
            del written[:]
            with self.subTest(size=size), patch.object(unpacking.os, 'write', counted):
                self.assertEqual(self.unpack(data)[0], {'sums': 'file_too_large'})
            self.assertLessEqual(sum(written), unpacking.FILE_MOST + 1024)
            self.assertLessEqual(max(written), 64 * 1024)
            self.assertEqual(os.listdir(self.scratch), [])

    def test_an_entry_whose_content_is_not_what_the_zip_says_is_damaged(self):
        data = archive(*skill('sums'), Entry('sums/x.txt', b'y' * 100))
        for wrong in (patched(data, 'sums/x.txt', size=99), patched(data, 'sums/x.txt', size=101),
                      data.replace(b'PK\x03\x04', b'PK\x03\x05')):
            with self.subTest(wrong=wrong[:4]):
                self.assertEqual(self.unpack(wrong)[0], {'sums': 'damaged'})
        stored = archive(*skill('sums'), Entry('sums/x.txt', b'y' * 100, method=zipfile.ZIP_STORED))
        self.assertEqual(self.unpack(stored.replace(b'y' * 100, b'y' * 99 + b'z'))[0], {'sums': 'damaged'})

    def test_two_entries_of_one_range_are_not_unpacked_twice(self):
        for name, other in (('sums/a.txt', 'sums/b.txt'), ('sums/a.txt', 'sums/a.txt')):
            with self.subTest(other=other):
                self.assertIn(self.unpack(overlapping(name, other))[0]['sums'], ('damaged', 'same_name'))
                self.assertEqual(os.listdir(self.scratch), [])

    def test_the_caller_s_bound_is_told_before_a_byte_is_written(self):
        told: list = []

        def room(size):
            told.append(size)
            if sum(told) > 70000:
                raise Refused('held_too_large')
        with unpacking.opened(io.BytesIO(archive(*skill('sums'), Entry('sums/x', bytes(200000)))),
                              Clock(time.monotonic() + SECONDS), room) as held:
            with patch.object(unpacking.os, 'write', wraps=os.write) as wrote, self.assertRaises(Refused):
                held.unpack(held.skills[0], os.path.join(self.scratch, '0'))
        self.assertEqual(sum(len(call.args[1]) for call in wrote.call_args_list), sum(told[:-1]))
        self.assertLessEqual(max(told), 64 * 1024)
        self.assertEqual(os.listdir(self.scratch), [])

    def test_a_file_that_cannot_be_given_its_mode_is_closed(self):
        before = os.listdir('/proc/self/fd')
        with unpacking.opened(io.BytesIO(archive(*skill('sums'))), Clock(time.monotonic() + SECONDS)) as held:
            real = os.fchmod
            with patch.object(unpacking.os, 'fchmod', side_effect=[None, OSError(1, 'no')]), self.assertRaises(Refused):
                held.unpack(held.skills[0], os.path.join(self.scratch, '0'))
            self.assertIs(os.fchmod, real)
        self.assertEqual(len(os.listdir('/proc/self/fd')), len(before))

    def test_past_its_time_or_told_to_stop_it_ends_with_nothing_left(self):
        data = archive(*skill('sums'), Entry('sums/x.txt', b'x'))
        with self.assertRaises(Late):
            self.unpack(data, Clock(time.monotonic() - 1))

        class Stop:
            asked = 0

            def is_cancelled(self):
                self.asked += 1
                return self.asked > most
        for most in range(5):
            with self.subTest(most=most), self.assertRaises(Stopped):
                self.unpack(data, Clock(time.monotonic() + SECONDS, Stop()))
            self.assertEqual(os.listdir(self.scratch), [])


class FoundTests(UnpackCase):
    def found(self, *entries):
        with unpacking.opened(io.BytesIO(archive(*entries)), Clock(time.monotonic() + SECONDS)) as held:
            return [(each.path, each.top) for each in held.skills], held.more

    def test_the_order_and_what_is_no_second_skill(self):
        entries = [Entry('README.md', b'x')]
        for folder in ('other/x', 'z', 'a/b/c/d', 'a/b/c/e/f', '.codex/skills/k', '.claude/skills/c', '.agents/skills/a',
                       'skills/two', 'skills/one', 'skills/one/inner', 'skills/group/three', 'skills/.system/hidden',
                       '.github/x', 'notes/.old/x'):
            entries += skill(folder)
        self.assertEqual(self.found(*entries), ([(path, False) for path in (
            'skills/one', 'skills/two', 'skills/group/three', '.agents/skills/a', '.claude/skills/c', '.codex/skills/k',
            'z', 'other/x', 'a/b/c/d')], 0))

    def test_a_skill_at_the_top_is_the_only_one_and_one_folder_alone_is_the_top(self):
        self.assertEqual(self.found(*skill(''), *skill('skills/one')), ([('', True)], 0))
        self.assertEqual(self.found(*skill('repo-main'), *skill('repo-main/skills/one')), ([('repo-main', True)], 0))
        five = [entry for name in 'abcde' for entry in skill(f'repo-main/skills/{name}')]
        for more in ([], [Entry('__MACOSX/repo-main/._x', b'x')], [Entry('.DS_Store', b'x')], [Entry('repo-main/', b'')]):
            self.assertEqual(self.found(*more, Entry('repo-main/README.md', b'x'), *five),
                             ([(f'repo-main/skills/{name}', False) for name in 'abcde'], 0))
        self.assertEqual(self.found(Entry('LICENSE', b'x'), *skill('sums')), ([('sums', False)], 0))

    def test_the_file_s_name_is_the_reader_s(self):
        self.assertEqual(self.found(Entry('x/skill.md', b'x'), Entry('y/Skill.md', b'x'), Entry('z/SKILL.md/a', b'x'),
                                    Entry('w', b'')), ([('x', False)], 0))

    def test_sixty_four_are_offered_and_the_rest_counted(self):
        entries = [entry for number in range(70) for entry in skill(f'skills/s{number:02}')]
        found, more = self.found(*entries)
        self.assertEqual((len(found), found[-1][0], more), (64, 'skills/s63', 6))


class WrittenTests(UnpackCase):
    def test_two_modes_alone_and_what_is_left_out_is_said(self):
        data = archive(*skill('sums'), Entry('sums/run', b'x', stat.S_IFREG | 0o4711), Entry('sums/plain', b'x', 0o600),
                       Entry('sums/all', b'x', stat.S_IFREG | 0o666), Entry('sums/empty/', b'', stat.S_IFDIR | 0o700),
                       Entry('sums/refs/a.md', b'x'), Entry('sums/.git/config', b'x'), link('sums/.git/link'),
                       Entry('sums/refs/.DS_Store', b'x'), Entry('sums/__MACOSX/._a', b'x'))
        before = os.umask(0o077)
        try:
            made, left = self.unpack(data)
        finally:
            os.umask(before)
        self.assertEqual(made, {'sums': ['SKILL.md', 'all', 'plain', 'refs/a.md', 'run']})
        self.assertEqual(sorted(left), ['sums/.git', 'sums/__MACOSX', 'sums/refs/.DS_Store'])
        top = Path(self.scratch) / '0'
        self.assertEqual({name: oct(stat.S_IMODE((top / name).stat().st_mode)) for name in (
            '.', 'run', 'plain', 'all', 'empty', 'refs', 'refs/a.md', 'SKILL.md')}, {
                '.': '0o755', 'run': '0o755', 'plain': '0o644', 'all': '0o644', 'empty': '0o755', 'refs': '0o755',
                'refs/a.md': '0o644', 'SKILL.md': '0o644'})

    def test_nine_thousand_left_out_are_counted_in_time(self):
        data = archive(*skill('a'), *(Entry(f'a/{number:04}/.git', b'') for number in range(9000)))
        self.assertLess(len(data), 1024 * 1024)
        begun = time.monotonic()
        with unpacking.opened(io.BytesIO(data), Clock(begun + SECONDS)) as held:
            left, more = held.unpack(held.skills[0], os.path.join(self.scratch, '0'))
        self.assertLess(time.monotonic() - begun, 8)
        self.assertEqual((len(left), left[0], left[-1], more), (1000, 'a/0000/.git', 'a/0999/.git', 8000))
        asked = [0]

        class Stop:
            def is_cancelled(self):
                asked[0] += 1
                return False
        with unpacking.opened(io.BytesIO(data), Clock(time.monotonic() + SECONDS, Stop())) as held:
            self.assertGreaterEqual(asked[0], 18000)  # for each entry, as names are checked and as skills are found
            unpacking._Skill(held._zip, held._clock, held._room, held.skills[0])
        self.assertGreaterEqual(asked[0], 27000)

    def test_an_empty_file_and_one_at_each_limit_are_taken(self):
        mib = 1024 * 1024
        data = archive(*skill('sums'), Entry('sums/empty', b''), Entry('sums/none', b'', method=zipfile.ZIP_STORED),
                       Entry('sums/whole', bytes(mib)), Entry('sums/stored', b'x' * 70000, method=zipfile.ZIP_STORED))
        self.assertEqual(self.unpack(data)[0], {'sums': ['SKILL.md', 'empty', 'none', 'stored', 'whole']})
        self.assertEqual([os.path.getsize(os.path.join(self.scratch, '0', name)) for name in (
            'empty', 'none', 'stored', 'whole')], [0, 0, 70000, mib])


if __name__ == '__main__':
    unittest.main()
