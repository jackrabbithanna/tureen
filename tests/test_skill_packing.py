"""A chosen folder packed as the zip an import takes (step 13, WP-307, `skills.packing`): the same bytes twice, whatever
the files' times and other modes are, unpacked again as it was; and each thing it refuses, in words that name the file.
Every folder is the tests' own."""
import io
import os
import socket
import tempfile
import time
import unittest
import zipfile
from pathlib import Path
from unittest.mock import patch

from skill_kit import write_skill
from src.skills import files, packing, unpacking, words


class PackingTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory(prefix='tureen-pack-')
        self.addCleanup(temp.cleanup)
        self.root = Path(os.path.realpath(temp.name))
        self.folder = write_skill(self.root, 'sums', {'name': 'sums', 'description': 'Adds.'})
        (self.folder / 'scripts').mkdir()
        (self.folder / 'scripts' / 'add').write_text('#!/bin/sh\necho 3\n')
        (self.folder / 'scripts' / 'add').chmod(0o4750)
        (self.folder / 'Notes.md').write_bytes(b'x' * 200000)
        (self.folder / 'é ü').write_text('named so')
        (self.folder / 'empty').mkdir()

    def refused(self, code, name=None):
        with self.assertRaises(packing.NotPacked) as raised:
            packing.pack(str(self.folder))
        self.assertEqual(raised.exception.code, code)
        said = words.fault_words(code, raised.exception.facts)
        self.assertNotEqual(said, code)
        if name is not None:
            self.assertEqual(raised.exception.facts['file'], name)
            self.assertIn(name, said)

    def test_the_same_folder_packs_to_the_same_bytes_and_unpacks_as_it_was(self):
        first = packing.pack(str(self.folder))
        for path in self.folder.rglob('*'):
            os.utime(path, (1, 1))
        (self.folder / 'Notes.md').chmod(0o600)
        (self.folder / 'scripts' / 'add').chmod(0o711)
        time.sleep(0.01)
        self.assertEqual(packing.pack(str(self.folder)), first)
        self.assertEqual(first.left, [])
        with zipfile.ZipFile(io.BytesIO(first.data)) as held:
            self.assertEqual([(info.filename, info.external_attr >> 16) for info in held.infolist()], [
                ('Notes.md', 0o100644), ('SKILL.md', 0o100644), ('empty/', 0o40755), ('scripts/add', 0o100755),
                ('é ü', 0o100644)])
        with unpacking.opened(io.BytesIO(first.data), unpacking.Clock(time.monotonic() + 30)) as held:
            found, = held.skills
            self.assertEqual((found.path, found.top), ('', True))
            held.unpack(found, str(self.root / 'again'))
        again = files.look(str(self.root / 'again'))
        self.assertEqual(files.digest(again), files.digest(files.look(str(self.folder))))
        self.assertEqual(files.scripts(again), ['scripts/add'])
        self.assertTrue((self.root / 'again' / 'empty').is_dir())

    def test_a_git_folder_is_left_out_and_said(self):
        (self.folder / '.git' / 'objects').mkdir(parents=True)
        (self.folder / '.git' / 'way').symlink_to('/etc')
        (self.folder / 'scripts' / '.git').write_text('gitdir: /elsewhere')
        packed = packing.pack(str(self.folder))
        self.assertEqual(sorted(packed.left), ['.git', 'scripts/.git'])
        with zipfile.ZipFile(io.BytesIO(packed.data)) as held:
            self.assertFalse([name for name in held.namelist() if '.git' in name])

    def test_what_is_refused_names_the_file(self):
        way = self.folder / 'scripts' / 'way'
        for target in ('add', '/etc/passwd', 'nowhere', '..'):
            with self.subTest(target=target):
                way.symlink_to(target)
                self.refused('pack_link', 'scripts/way')
                way.unlink()
        os.mkfifo(way)
        self.refused('pack_special', 'scripts/way')
        way.unlink()
        with socket.socket(socket.AF_UNIX) as made:
            here = os.open(self.folder, os.O_RDONLY)
            self.addCleanup(os.close, here)
            made.bind(f'/proc/self/fd/{here}/sock')
            self.refused('pack_special', 'sock')
        (self.folder / 'sock').unlink()
        bad = os.path.join(os.fsencode(self.folder), b'caf\xe9')
        with open(bad, 'wb'):
            pass
        self.refused('pack_name', 'caf?')
        os.unlink(bad)
        self.assertEqual(packing.pack(str(self.folder)).left, [])

    def test_its_bounds(self):
        self.assertEqual((packing.FILES_MOST, packing.BYTES_MOST), (5000, 50 * 1024 * 1024))
        with patch.object(packing, 'FILES_MOST', 4):
            packing.pack(str(self.folder))
        with patch.object(packing, 'FILES_MOST', 3):
            self.refused('pack_too_many')
        with patch.object(packing, 'BYTES_MOST', 200000):
            self.refused('pack_too_large')
        with patch.object(packing, 'DEEPEST', 0):
            self.refused('pack_too_deep', 'empty')

    def test_it_stops_between_files(self):
        asked = []

        class Stop:
            def is_cancelled(self):
                asked.append(1)
                return len(asked) > 2
        packed, real = [], packing._Packing._file
        with patch.object(packing._Packing, '_file', lambda self, fd, path: (packed.append(path), real(self, fd, path))), \
                self.assertRaises(packing.NotPacked) as raised:
            packing.pack(str(self.folder), Stop())
        self.assertEqual((raised.exception.code, packed), (packing.STOPPED, ['Notes.md', 'SKILL.md']))
        Stop.is_cancelled = lambda self: False
        self.assertEqual(packing.pack(str(self.folder), Stop()), packing.pack(str(self.folder)))

    def test_a_folder_that_is_not_there_or_is_none(self):
        self.folder = self.root / 'nowhere'
        self.refused('pack_unreadable')
        self.folder = self.root / 'sums' / 'Notes.md'
        self.refused('pack_unreadable')


if __name__ == '__main__':
    unittest.main()
