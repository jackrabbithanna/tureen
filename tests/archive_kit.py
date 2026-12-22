"""Archives written for the tests of a skill's import (step 13, WP-307), hostile ones among them, each made in memory and
small. No file of one is ever run or opened by anything but the code under test.

`archive` writes a zip of (name, content) pairs or `Entry`s in their order; `patched` then changes an entry's headers to
say what no honest writer does: a flag, a size, a name with a NUL. `skill` gives a skill's files under a folder."""
import io
import stat
import struct
import warnings
import zipfile
from dataclasses import dataclass
from typing import Mapping, Optional

import yaml

ZEROS = 9 * 1024 * 1024
LOCAL, CENTRAL = b'PK\x03\x04', b'PK\x01\x02'


@dataclass(frozen=True)
class Entry:
    """An entry: its name, its content, its mode, kind of file and all, and how it is packed."""
    name: str
    data: bytes = b''
    mode: Optional[int] = None
    method: int = zipfile.ZIP_DEFLATED


def link(name: str, target: str = '/etc/passwd') -> Entry:
    return Entry(name, target.encode(), stat.S_IFLNK | 0o777)


def archive(*entries, comment: bytes = b'') -> bytes:
    made = io.BytesIO()
    with zipfile.ZipFile(made, 'w') as writer, warnings.catch_warnings():
        warnings.simplefilter('ignore')  # two entries of one name
        writer.comment = comment
        for entry in entries:
            entry = entry if isinstance(entry, Entry) else Entry(*entry)
            info = zipfile.ZipInfo(entry.name)
            info.external_attr = (0 if entry.mode is None else entry.mode) << 16
            info.compress_type = entry.method
            with writer.open(info, 'w') as target:
                for start in range(0, len(entry.data), 65536):
                    target.write(entry.data[start:start + 65536])
    return made.getvalue()


def patched(data: bytes, name: str, *, flags: int = 0, size: Optional[int] = None, named: Optional[bytes] = None,
            volume: Optional[int] = None, method: Optional[int] = None) -> bytes:
    """`data` with the headers of its entry `name` changed, the local and the central: `flags` set beside its own, its
    uncompressed `size` said to be another, its name another of the same length."""
    made, raw = bytearray(data), name.encode()
    for sign, start, flag, packed, sized, disk in ((LOCAL, 30, 6, 8, 22, None), (CENTRAL, 46, 8, 10, 24, 34)):
        at = -1
        while (at := data.find(sign, at + 1)) >= 0:
            if data[at + start:at + start + len(raw)] != raw or \
                    struct.unpack_from('<H', data, at + (26 if sign == LOCAL else 28))[0] != len(raw):
                continue
            struct.pack_into('<H', made, at + flag, struct.unpack_from('<H', data, at + flag)[0] | flags)
            if method is not None:
                struct.pack_into('<H', made, at + packed, method)
            if size is not None:
                struct.pack_into('<I', made, at + sized, size)
            if volume is not None and disk is not None:
                struct.pack_into('<H', made, at + disk, volume)
            if named is not None:
                assert len(named) == len(raw)
                made[at + start:at + start + len(raw)] = named
    return bytes(made)


def header(name: Optional[str], description: str = 'Adds numbers.', **fields) -> bytes:
    said = {**({} if name is None else {'name': name}), 'description': description, **fields}
    return ('---\n' + yaml.safe_dump(said, sort_keys=False, allow_unicode=True) + '---\n').encode()


def skill(folder: str, name: Optional[str] = 'sums', body: str = 'Add them.\n', more: Mapping[str, bytes] = {},
          **fields) -> list:
    """The entries of a skill in `folder` of an archive, '' for its top; `more` are its other files."""
    start = folder + '/' if folder else ''
    return [Entry(start + 'SKILL.md', header(name, **fields) + body.encode()),
            *(Entry(start + inner, data) for inner, data in more.items())]


def overlapping(name: str, other: str) -> bytes:
    """An archive of a skill `sums` with two more entries, the second said to lie where the first does."""
    data = archive(*skill('sums'), Entry(name, b'x' * 99), Entry(other, b'x' * 99))
    made = bytearray(data)
    places = [at for at in range(len(data)) if data.startswith(CENTRAL, at)]
    first, = struct.unpack_from('<I', data, places[-2] + 42)
    struct.pack_into('<I', made, places[-1] + 42, first)
    return bytes(made)


def bomb(name: str, size: int = 1024) -> bytes:
    """An archive of a skill `sums` whose entry `name` says it holds `size` bytes and holds 9 MiB of zeros."""
    return patched(archive(*skill('sums'), Entry(name, bytes(ZEROS))), name, size=size)
