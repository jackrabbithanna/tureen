"""An archive of skills, unpacked within limits (step 13, WP-307): what is in it told from its list of names, and each
skill's own files written into a folder the caller gives. Nothing else of it is written or read, and nothing of it is run.
The daemon alone loads this. No widgets.

**The archive is a zip,** whatever its name ends in, read from an open file. It is refused whole (`Refused`, whose `note`
is a code and its facts; `skills.words` says each): no zip, or one that cannot be read or is one part of several; past
`ARCHIVE_MOST` bytes, `ENTRIES_MOST` names or `DIRECTORY_MOST` bytes of them; and where the name of any entry, wherever it
is, is absolute, has a `..` part, a backslash or a control character, a NUL among them: before any path is made of one.

**The skills in it** (`Archive.skills`) are the folders whose `SKILL.md`, or `skill.md`, the names have, in this order:
the top; those under `skills/`, `.agents/skills/`, `.claude/skills/` and `.codex/skills/`; and the rest, each looked
through as a place is (`places.LEVELS` deep, no folder whose name begins with a dot). A folder in a skill's folder is no
second skill. Where everything lies in one folder, as GitHub writes an archive, that folder is the top. `SKILLS_MOST` are
offered, `more` says how many more there were.

**A skill** (`Archive.unpack`) is refused alone, the others standing: for a link, or anything that is no file or folder;
an entry locked with a password, or packed in another way than plainly or deflated (the others may take any amount of
memory); two names that are the same but for the case of their letters; and past a skill's own limits, `files.FILES_MOST`
files, `FILE_MOST` bytes in one and `files.BYTES_MOST` in all, and `FOLDERS_MOST` folders, `DEEPEST` deep. **The bytes are
counted as they come out,** a piece at a time, and never as the zip says. Where a skill is refused, or the work is stopped,
its folder is gone. What systems leave in a folder (`LEFT_OUT`) is passed over, and named, `LEFT_MOST` of a skill at most and
the rest counted.

**How much is unpacked in all** is the caller's to bound: `room`, told of each piece before it is written, may
raise `Refused`.

**It is written with no link followed:** each folder is made and opened from the one it is in, from the skill's own, and
each file made there anew. Folders are 0755, files 0644, or 0755 where the entry may be executed, and never another bit.

`Clock` is the time the work may take and whether it was told to stop, asked between files and pieces,
and for each entry of the list of names."""
import contextlib
import copy
import os
import re
import shutil
import stat
import struct
import time
import unicodedata
import zipfile
import zlib
from dataclasses import dataclass
from typing import Any, BinaryIO, Callable, Iterable, Iterator, Optional

from ..tools.paths import SKILLS
from .files import BYTES_MOST, FILES_MOST
from .places import LEVELS
from .reading import FILE, LOWER_FILE, Note

ARCHIVE_MOST = 50 * 1024 * 1024
ENTRIES_MOST = 10000
# The most of the archive's list of names read, in bytes: a record is made of each before they can be counted.
DIRECTORY_MOST = 4 * 1024 * 1024
SKILLS_MOST = 64
FILE_MOST = 1024 * 1024
FOLDERS_MOST = 256
DEEPEST = 32
# The most names given of what was passed over in one skill.
LEFT_MOST = 1000
LEFT_OUT = ('__MACOSX', '.DS_Store', '.git')
# Where skills are looked for first, in this order, below the archive's top.
KEPT_IN = (('skills',), *SKILLS)

_PIECE = 64 * 1024
_FOLDER = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW | os.O_CLOEXEC
_NEW = os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW | os.O_CLOEXEC
_CONTROL = re.compile('[\x00-\x1f\x7f-\x9f]')
_DRIVE = re.compile('[A-Za-z]:/')
_LOCKED, _AES = 0x1, 99
# The record a zip ends with: its sign, and where the numbers of its disks are.
_END, _END_SIZE, _COMMENT_MOST = b'PK\x05\x06', 22, 65535
# What reading another's zip raises.
_BROKEN = (zipfile.BadZipFile, zlib.error, struct.error, EOFError, NotImplementedError, RuntimeError, ValueError)


class Refused(Exception):
    """An archive, or one skill of it, that is not taken; `note` says why."""

    def __init__(self, code: str, **facts):
        super().__init__(code)
        self.note = Note(code, facts)


class Late(Exception):
    """The time given is over."""


class Stopped(Exception):
    """The work was told to stop."""


class Clock:
    """The time work may take, `end` of `time.monotonic()`, and what may stop it: `stop`, asked `is_cancelled()`."""

    def __init__(self, end: float, stop: Any = None):
        self.end, self.stop = end, stop

    def check(self) -> None:
        if self.stop is not None and self.stop.is_cancelled():
            raise Stopped()
        if time.monotonic() > self.end:
            raise Late()


@dataclass(frozen=True)
class _Entry:
    """An entry of the archive, and its name as the parts of a path. `info` is the zip's, or of a list `find` is given."""
    info: Any
    parts: tuple


@dataclass(frozen=True)
class Found:
    """A skill's folder in the archive, as the parts of its path; whether it is the archive's top; and its entries."""
    parts: tuple
    top: bool
    entries: tuple

    @property
    def path(self) -> str:
        return '/'.join(self.parts)


class _TooLong(Exception):
    """More was asked of the file at once than a list of names may be."""


class _Source:
    """The archive's file, of which no more than `DIRECTORY_MOST` is read at once: the list of names is read in one."""

    def __init__(self, file: BinaryIO):
        self.file = file
        self.seek, self.tell = file.seek, file.tell

    def seekable(self) -> bool:
        return True

    def read(self, size: Optional[int] = -1) -> bytes:
        size = -1 if size is None else size
        data = self.file.read(DIRECTORY_MOST + 1 if size < 0 else min(size, DIRECTORY_MOST + 1))
        if len(data) > DIRECTORY_MOST:
            raise _TooLong()
        return data

    def close(self) -> None:
        """The file is the caller's."""


@contextlib.contextmanager
def opened(file: BinaryIO, clock: Clock, room: Callable[[int], None] = lambda _size: None) -> 'Iterator[Archive]':
    """The archive in an open file, looked at and not unpacked; `Refused` for one that is not taken. `room` is told how many
    bytes are to be written before they are."""
    clock.check()
    size = file.seek(0, os.SEEK_END)
    if size > ARCHIVE_MOST:
        raise Refused('archive_too_large')
    file.seek(max(size - _END_SIZE - _COMMENT_MOST, 0))
    tail = file.read()
    at = tail.rfind(_END)
    if at < 0 or len(tail) < at + _END_SIZE:
        raise Refused('not_zip')
    if any(disk not in (0, 0xffff) for disk in struct.unpack_from('<HH', tail, at + 4)):
        raise Refused('spans_disks')
    try:
        held = zipfile.ZipFile(_Source(file))
    except _TooLong:
        raise Refused('too_many_entries') from None
    except _BROKEN:
        raise Refused('damaged_zip') from None
    with held:
        yield Archive(held, clock, room)


def name_fault(name: str) -> Optional[str]:
    """Why no path is made of an entry's name."""
    if name.startswith('/') or _DRIVE.match(name):
        return 'entry_absolute'
    if '..' in name.split('/'):
        return 'entry_leads_out'
    if '\\' in name:
        return 'entry_backslash'
    return 'entry_control' if _CONTROL.search(name) else None


def _entries(infos: list, clock: Clock) -> list:
    """The archive's entries, once every name of them was checked."""
    if len(infos) > ENTRIES_MOST:
        raise Refused('too_many_entries')
    made = []
    for info in infos:
        clock.check()
        # As written, and as the library reads it: it cuts a name at a NUL, and takes another from a further field.
        for name in (info.orig_filename, info.filename):
            fault = name_fault(name)
            if fault is not None:
                raise Refused(fault, name=name)
        if info.volume not in (0, 0xffff):
            raise Refused('spans_disks')
        parts = tuple(part for part in info.filename.split('/') if part not in ('', '.'))
        if parts:
            made.append(_Entry(info, parts))
    return made


def left_out(parts: tuple) -> Optional[int]:
    """How many of a path's parts lead to what is passed over; None for a path that is not."""
    return next((number for number, part in enumerate(parts, 1) if part in LEFT_OUT), None)


def _rank(folder: tuple) -> Optional[tuple]:
    """Where a folder comes in the order skills are looked for, by its path below the top; None for one not looked in."""
    rank, inner = (0 if not folder else len(KEPT_IN) + 1), folder
    for number, kept in enumerate(KEPT_IN, 1):
        if folder[:len(kept)] == kept and len(folder) > len(kept):
            rank, inner = number, folder[len(kept):]
            break
    if len(inner) > LEVELS or any(part.startswith('.') for part in inner):
        return None
    return rank, len(inner), inner


def _find(entries: list, clock: Clock) -> tuple:
    """(the skills' folders in their order, `SKILLS_MOST` at most; how many more there are; the parts of the top's path)."""
    kept = [entry for entry in entries if left_out(entry.parts) is None]
    tops = {entry.parts[0] for entry in kept}
    one = len(tops) == 1 and all(len(entry.parts) > 1 or entry.info.is_dir() for entry in kept)
    base = tuple(tops) if one else ()
    ranks = {}
    for entry in kept:
        clock.check()
        if entry.parts[-1] in (FILE, LOWER_FILE) and not entry.info.is_dir() and len(entry.parts) > len(base):
            rank = _rank(entry.parts[len(base):-1])
            if rank is not None:
                ranks[entry.parts[:-1]] = rank
    folders = sorted((folder for folder in ranks if not any(folder[:length] in ranks for length in range(len(folder)))),
                     key=lambda folder: ranks[folder])
    offered = folders[:SKILLS_MOST]
    inside: dict = {folder: [] for folder in offered}
    deepest = max(map(len, offered), default=0)
    for entry in entries:
        clock.check()
        for length in range(min(deepest, len(entry.parts) - 1) + 1):
            if entry.parts[:length] in inside:
                inside[entry.parts[:length]].append(_Entry(entry.info, entry.parts[length:]))
                break
    return tuple(Found(folder, folder == base, tuple(inside[folder])) for folder in offered), \
        len(folders) - len(offered), base


def find(files: Iterable[tuple], clock: Clock) -> tuple:
    """The skills among `files`, looked for as in an archive that holds them: (each a `Found`, `SKILLS_MOST` at most; how
    many more). Each file is (the parts of its path, what it is, with `is_dir()`)."""
    return _find([_Entry(info, parts) for parts, info in files], clock)[:2]


class Archive:
    """An archive open to be unpacked: its `skills`, how many `more` it has than are offered, and `base`, the parts of its
    top's path: its one folder's, or none."""

    def __init__(self, held: zipfile.ZipFile, clock: Clock, room: Callable[[int], None]):
        self._zip, self._clock, self._room = held, clock, room
        self.skills, self.more, self.base = _find(_entries(held.infolist(), clock), clock)
        if not self.skills:
            raise Refused('no_skill')
        if all(any(_locked(entry.info) for entry in found.entries if left_out(entry.parts) is None)
               for found in self.skills):
            raise Refused('zip_locked')

    def unpack(self, found: Found, into: str) -> tuple:
        """Write a skill's files into the folder `into`, made here, whose parent is a real path; (the paths in the
        archive of what was passed over, how many more there were). `Refused`, `Late` or `Stopped` with the folder gone."""
        self._clock.check()
        skill = _Skill(self._zip, self._clock, self._room, found)
        os.mkdir(into, 0o700)
        try:
            skill.write(into)
        except BaseException:
            shutil.rmtree(into, ignore_errors=True)
            raise
        return ['/'.join((*found.parts, *left)) for left in skill.left], len(skill.passed) - len(skill.left)


def _locked(info: zipfile.ZipInfo) -> bool:
    return bool(info.flag_bits & _LOCKED) or info.compress_type == _AES


class _Skill:
    """A skill's folders and files as its entries' names and modes have them, checked before one is written."""

    def __init__(self, held: zipfile.ZipFile, clock: Clock, room: Callable[[int], None], found: Found):
        self._zip, self._clock, self._room = held, clock, room
        self.files: list = []
        self.folders: list = []
        self.passed: set = set()  # what is passed over, and the first of it in its order
        self.left: list = []
        self._names: dict = {}  # a path with the case of its letters aside -> (as written, whether a folder)
        for entry in found.entries:
            clock.check()
            self._take(entry)

    def _take(self, entry: _Entry) -> None:
        info, parts = entry.info, entry.parts
        left = left_out(parts)
        if left is not None:
            if parts[:left] not in self.passed:
                self.passed.add(parts[:left])
                if len(self.left) < LEFT_MOST:
                    self.left.append(parts[:left])
            return
        name, kind = '/'.join(parts), stat.S_IFMT(info.external_attr >> 16)
        if kind == stat.S_IFLNK:
            raise Refused('link', file=name)
        if kind not in (0, stat.S_IFREG, stat.S_IFDIR) or kind == stat.S_IFDIR and not info.is_dir():
            raise Refused('special', file=name)
        if _locked(info):
            raise Refused('locked', file=name)
        folders = parts if info.is_dir() else parts[:-1]
        if len(folders) > DEEPEST:
            raise Refused('too_many_folders', file=name)
        for length in range(1, len(folders) + 1):
            if self._name(folders[:length], True):
                self.folders.append(folders[:length])
                if len(self.folders) > FOLDERS_MOST:
                    raise Refused('too_many_folders', file=name)
        if info.is_dir():
            return
        if info.compress_type not in (zipfile.ZIP_STORED, zipfile.ZIP_DEFLATED):
            raise Refused('packed', file=name)
        self._name(parts, False)
        self.files.append((parts, info))
        if len(self.files) > FILES_MOST:
            raise Refused('too_many_files', file=name, most=FILES_MOST)

    def _name(self, parts: tuple, folder: bool) -> bool:
        """Take a name in the skill; whether it is new. `Refused` where another is the same, or but for case."""
        key = tuple(unicodedata.normalize('NFC', part).casefold() for part in parts)
        before = self._names.setdefault(key, (parts, folder))
        if before[0] is parts:
            return True
        if folder and before == (parts, True):
            return False
        raise Refused('same_name', file='/'.join(parts), other='/'.join(before[0]))

    def write(self, into: str) -> None:
        top = os.open(into, _FOLDER)
        try:
            os.fchmod(top, 0o755)
            for parts in self.folders:
                self._written('/'.join(parts), lambda: self._folder(top, parts))
            total = 0
            for parts, info in self.files:
                self._clock.check()
                total = self._file(top, parts, info, total)
        finally:
            os.close(top)

    @staticmethod
    def _written(name: str, work: Any) -> Any:
        try:
            return work()
        except OSError as exc:
            raise Refused('not_written', file=name, error=exc.strerror or str(exc)) from None

    @staticmethod
    def _open(top: int, parts: tuple) -> int:
        """A folder of the skill, opened from its top one at a time and never through a link."""
        fd = os.dup(top)
        for part in parts:
            try:
                inner = os.open(part, _FOLDER, dir_fd=fd)
            finally:
                os.close(fd)
            fd = inner
        return fd

    def _folder(self, top: int, parts: tuple) -> None:
        parent = self._open(top, parts[:-1])
        try:
            os.mkdir(parts[-1], 0o700, dir_fd=parent)
            made = os.open(parts[-1], _FOLDER, dir_fd=parent)
            try:
                os.fchmod(made, 0o755)
            finally:
                os.close(made)
        finally:
            os.close(parent)

    def _new(self, top: int, parts: tuple, mode: int) -> int:
        parent = self._open(top, parts[:-1])
        try:
            made = os.open(parts[-1], _NEW, 0o600, dir_fd=parent)
        finally:
            os.close(parent)
        try:
            os.fchmod(made, mode)
        except BaseException:
            os.close(made)
            raise
        return made

    def _file(self, top: int, parts: tuple, info: zipfile.ZipInfo, total: int) -> int:
        """Write one file; the skill's bytes with it, of which there were `total`."""
        name, size = '/'.join(parts), 0
        pieces = self._pieces(info, name)
        made = self._written(name, lambda: self._new(top, parts, 0o755 if (info.external_attr >> 16) & 0o111 else 0o644))
        try:
            for piece in pieces:
                self._clock.check()
                size += len(piece)
                if size > FILE_MOST:
                    raise Refused('file_too_large', file=name)
                if total + size > BYTES_MOST:
                    raise Refused('skill_too_large', file=name)
                self._room(len(piece))
                rest = memoryview(piece)
                while rest:
                    rest = rest[self._written(name, lambda: os.write(made, rest)):]
        finally:
            os.close(made)
        if size != info.file_size:
            raise Refused('damaged', file=name)
        return total + size

    def _pieces(self, info: zipfile.ZipInfo, name: str) -> Iterator[bytes]:
        """An entry's content as it comes out, `_PIECE` at most at a time, whatever size the zip says; its checksum is
        compared at its end."""
        info = copy.copy(info)
        info.file_size = 1 << 62  # else the library stops at the size the zip says
        try:
            with self._zip.open(info) as source:
                while piece := source.read(_PIECE):
                    yield piece
        except (*_BROKEN, OSError):
            raise Refused('damaged', file=name) from None
