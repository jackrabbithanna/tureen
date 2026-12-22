"""A folder a person chose, packed as the one zip the engine takes a skill's import from (step 13, WP-307), in memory: the
engine opens no path a client names, so whoever chose the folder reads it. Pure, with nothing to load: the window and a
command use it.

**The same folder packs to the same bytes:** its files by name, with no time and no owner, and of a mode only whether the
file may be executed. A folder is kept where it is empty.

**Refused** (`NotPacked`, a code and its facts, which `skills.words.fault_words` says), naming the file: a link, wherever it
leads; anything that is no file and no folder; a name that is not UTF-8; and past `FILES_MOST` files, as many folders,
`DEEPEST` folders deep or `BYTES_MOST` bytes, of the files or of the zip. No link is followed below the folder chosen, and
nothing is opened that could block. What is named `.git` is left out, and said (`Packed.left`)."""
import io
import os
import stat
import zipfile
from typing import NamedTuple

FILES_MOST = 5000
BYTES_MOST = 50 * 1024 * 1024
DEEPEST = 64
LEFT_OUT = '.git'

_PIECE = 64 * 1024
_FOLDER = os.O_RDONLY | os.O_DIRECTORY | os.O_CLOEXEC
_FILE = os.O_RDONLY | os.O_NONBLOCK | os.O_NOFOLLOW | os.O_CLOEXEC
# The one time every entry has: the first a zip can say.
_TIME = (1980, 1, 1, 0, 0, 0)


class Packed(NamedTuple):
    """The zip, and the paths in the folder of what was left out."""
    data: bytes
    left: list


class NotPacked(Exception):
    """A folder that is not packed: `code` and `facts` say why."""

    def __init__(self, code: str, **facts):
        super().__init__(code)
        self.code, self.facts = code, facts


def pack(folder: str) -> Packed:
    """The zip of a folder; `NotPacked` for one that is not taken."""
    made = io.BytesIO()
    try:
        top = os.open(folder, _FOLDER)
    except OSError as exc:
        raise NotPacked('pack_unreadable', file=folder, error=exc.strerror or '') from None
    try:
        with zipfile.ZipFile(made, 'w') as writer:
            left = _Packing(writer, made).folder(top, '', 0)
    finally:
        os.close(top)
    if made.tell() > BYTES_MOST:
        raise NotPacked('pack_too_large', most=BYTES_MOST)
    return Packed(made.getvalue(), left)


class _Packing:
    def __init__(self, writer: zipfile.ZipFile, made: io.BytesIO):
        self._writer, self._made = writer, made
        self._files = self._folders = self._bytes = 0

    def folder(self, fd: int, path: str, deep: int) -> list:
        """Pack the folder open as `fd`, whose path in the zip is `path`; what was left out of it."""
        left: list = []
        try:
            names = []
            with os.scandir(fd) as entries:
                for entry in entries:
                    names.append(entry.name)
                    if len(names) > 2 * FILES_MOST:
                        raise NotPacked('pack_too_many', most=FILES_MOST)
        except OSError as exc:
            raise NotPacked('pack_unreadable', file=path or '.', error=exc.strerror or '') from None
        if path and not names:
            self._writer.writestr(self._entry(path + '/', stat.S_IFDIR | 0o755), b'')
        for name in sorted(names, key=os.fsencode):
            inner = f'{path}/{name}' if path else name
            try:
                inner.encode('utf-8')
            except UnicodeEncodeError:
                raise NotPacked('pack_name', file=inner.encode('utf-8', 'replace').decode('utf-8')) from None
            if name == LEFT_OUT:
                left.append(inner)
                continue
            try:
                left += self._one(fd, name, inner, deep)
            except OSError as exc:
                raise NotPacked('pack_unreadable', file=inner, error=exc.strerror or '') from None
        return left

    def _one(self, parent: int, name: str, path: str, deep: int) -> list:
        mode = os.stat(name, dir_fd=parent, follow_symlinks=False).st_mode
        if stat.S_ISLNK(mode):
            raise NotPacked('pack_link', file=path)
        if stat.S_ISDIR(mode):
            self._folders += 1
            if self._folders > FILES_MOST or deep >= DEEPEST:
                raise NotPacked('pack_too_deep' if deep >= DEEPEST else 'pack_too_many', file=path, most=FILES_MOST)
            fd = os.open(name, _FOLDER | os.O_NOFOLLOW, dir_fd=parent)
            try:
                return self.folder(fd, path, deep + 1)
            finally:
                os.close(fd)
        if not stat.S_ISREG(mode):
            raise NotPacked('pack_special', file=path)
        self._files += 1
        if self._files > FILES_MOST:
            raise NotPacked('pack_too_many', file=path, most=FILES_MOST)
        fd = os.open(name, _FILE, dir_fd=parent)
        try:
            self._file(fd, path)
        finally:
            os.close(fd)
        return []

    def _file(self, fd: int, path: str) -> None:
        mode = os.fstat(fd).st_mode
        if not stat.S_ISREG(mode):  # another was put in its place
            raise NotPacked('pack_special', file=path)
        with self._writer.open(self._entry(path, stat.S_IFREG | (0o755 if mode & 0o111 else 0o644)), 'w') as target:
            while piece := os.read(fd, _PIECE):
                self._bytes += len(piece)
                if self._bytes > BYTES_MOST or self._made.tell() > BYTES_MOST:
                    raise NotPacked('pack_too_large', file=path, most=BYTES_MOST)
                target.write(piece)

    @staticmethod
    def _entry(path: str, mode: int) -> zipfile.ZipInfo:
        info = zipfile.ZipInfo(path, _TIME)
        info.create_system, info.external_attr = 3, mode << 16
        info.compress_type = zipfile.ZIP_DEFLATED
        return info
