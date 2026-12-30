"""Changing a user's file as Tureen's file tools do (step 7, WP-174): headless, no process and no SQL. Used by the
writing tools (`tools.os_write`) and by putting a file back (`file_changes`).

**One at a time.** `held(path)` holds a lock for one resolved path, across every run and call of this process, for as
long as a change takes from reading the file to renaming the new one into place.

**Where.** A path here is resolved and checked (`tools.paths`), and reached as `paths.open_parent` reaches it: one
folder at a time from `/`, never through a link, so a folder that became a link since the check fails with
`PathChanged`. The last part is never followed either: a file is read with `O_NOFOLLOW` (a link there fails the same
way), and the new content is renamed over the name, so a link put in the file's place is replaced, never written
through.

**Replacing** (`replace`): a temporary file made beside the file (`.<name>.<random>.tureen`, the name cut to keep the
whole within 255 bytes), with the old file's permission bits where there was one, less set-user-id and set-group-id
(else 0o666 less the umask), written, synced, renamed over the name, and the folder synced, as the artifact store keeps
its files. A failure before the rename removes the temporary file; a crash leaves it (`.name.xxxxxxxx.tureen`), and
nothing sweeps it. Once renamed the file is replaced: a failed sync of the folder after is logged, not raised. A
rename makes a new file: a hard link of the old one (`st_nlink` over 1) keeps the old content under its other
names, and the old file's owner, group, extended attributes and ACLs are not carried over."""
import contextlib
import errno
import hashlib
import io
import logging
import os
import secrets
import stat
import threading
from typing import Any, Callable, Iterator, Optional

from .paths import PathChanged

log = logging.getLogger(__name__)

# The permission bits a new file keeps of the old one's: not set-user-id nor set-group-id.
KEPT_MODE = 0o1777
# The largest file the file tools read, write or keep, and that a check of what a file holds now reads.
FILE_BYTES = 16 * 1024 * 1024
# What a path holds where that is no content's hash (`holds`, `file_changes.state`): a file larger than `FILE_BYTES`, which
# is not read; no file.
LARGE, NONE = 'large', 'none'
_LOCKS: dict = {}  # a path: [its lock, how many hold or wait for it]
_GUARD = threading.Lock()


class NotAFile(OSError):
    """What is at a path is not a regular file: `kind` says what it is, in words (`a folder`)."""

    def __init__(self, kind: str):
        super().__init__(errno.EISDIR if kind == 'a folder' else errno.EINVAL, kind)
        self.kind = kind


class TooLarge(OSError):
    """A file larger than a caller reads: `size` its bytes."""

    def __init__(self, size: int):
        super().__init__(errno.EFBIG, 'too large')
        self.size = size


def kind_of(mode: int) -> str:
    if stat.S_ISDIR(mode):
        return 'a folder'
    if stat.S_ISFIFO(mode):
        return 'a named pipe'
    if stat.S_ISSOCK(mode):
        return 'a socket'
    if stat.S_ISCHR(mode) or stat.S_ISBLK(mode):
        return 'a device'
    return 'a file' if stat.S_ISREG(mode) else 'not a file'


@contextlib.contextmanager
def held(path: str) -> Iterator[None]:
    """Hold the lock of the resolved `path`, waiting for whoever holds it."""
    with _GUARD:
        entry = _LOCKS.setdefault(path, [threading.Lock(), 0])
        entry[1] += 1
    try:
        with entry[0]:
            yield
    finally:
        with _GUARD:
            entry[1] -= 1
            if not entry[1]:
                del _LOCKS[path]


def digest(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def holds(data: Optional[bytes]) -> str:
    """What a file of the content `data` holds, as an agent's look keeps it (`types.SAW`); None: there is no file."""
    return NONE if data is None else digest(data)


class Passing(io.RawIOBase):
    """The open regular file `fd`, of `size` bytes as it was opened, read once from its start to its end, each byte hashed
    as it is given (step 23, WP-440): what `read` gives is of the version it says the file held. A file larger than
    `FILE_BYTES` is not hashed, and reading a part of it costs nothing more. It leaves `fd` open."""

    def __init__(self, fd: int, size: int):
        super().__init__()
        self._fd = fd
        self._hash = hashlib.sha256()
        self._passed = 0
        self._large = size > FILE_BYTES

    def readable(self) -> bool:
        return True

    def readinto(self, buffer: Any) -> int:
        count = os.readv(self._fd, [buffer])
        self._pass(memoryview(buffer)[:count])
        return count

    def _pass(self, piece: Any) -> None:
        self._passed += len(piece)
        self._large = self._large or self._passed > FILE_BYTES
        if not self._large:
            self._hash.update(piece)

    def state(self, between: Callable[[], Any]) -> Optional[str]:
        """What the whole file held (`holds`), what was not yet read of it read now, `between` called before each piece
        (it may raise, to stop); None where the rest cannot be read."""
        try:
            while not self._large:
                between()
                piece = os.read(self._fd, 1024 * 1024)
                if not piece:
                    return self._hash.hexdigest()
                self._pass(piece)
        except OSError:
            return None
        return LARGE


def read(parent: int, name: str, most: int) -> Optional[tuple]:
    """(the bytes, the stat) of the regular file `name` in the folder `parent`, opened without following a link;
    None when there is none. PathChanged when `name` is now a link; NotAFile for something else there; TooLarge
    past `most` bytes."""
    try:
        fd = os.open(name, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK | os.O_CLOEXEC, dir_fd=parent)
    except FileNotFoundError:
        return None
    except OSError as exc:
        if exc.errno == errno.ELOOP:
            raise PathChanged(exc.errno, f'{name} changed since it was checked') from None
        if exc.errno == errno.ENXIO:  # a socket, or a pipe with no writer
            raise NotAFile('a socket or a named pipe') from None
        raise
    try:
        info = os.fstat(fd)
        if not stat.S_ISREG(info.st_mode):
            raise NotAFile(kind_of(info.st_mode))
        if info.st_size > most:
            raise TooLarge(info.st_size)
        chunks = []
        size = 0
        while True:
            chunk = os.read(fd, 1024 * 1024)
            if not chunk:
                break
            size += len(chunk)
            if size > most:
                raise TooLarge(size)
            chunks.append(chunk)
        return b''.join(chunks), info
    finally:
        os.close(fd)


def _sync_folder(parent: int) -> None:
    fd = os.open('.', os.O_RDONLY | os.O_DIRECTORY | os.O_CLOEXEC, dir_fd=parent)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)


def replace(parent: int, name: str, data: bytes, mode: Optional[int] = None) -> None:
    """Put `data` at `name` in the folder `parent` (see the module), with the permission bits `mode` (`KEPT_MODE` of
    it), else a new file's."""
    tail = f'.{secrets.token_hex(4)}.tureen'.encode()
    temp = os.fsdecode(b'.' + os.fsencode(name)[:255 - 1 - len(tail)] + tail)
    fd = os.open(temp, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW | os.O_CLOEXEC, 0o666, dir_fd=parent)
    try:
        try:
            if mode is not None:
                os.fchmod(fd, mode & KEPT_MODE)
            view = memoryview(data)
            while view:
                view = view[os.write(fd, view):]
            os.fsync(fd)
        finally:
            os.close(fd)
        os.rename(temp, name, src_dir_fd=parent, dst_dir_fd=parent)
    except BaseException:
        with contextlib.suppress(OSError):
            os.unlink(temp, dir_fd=parent)
        raise
    try:
        _sync_folder(parent)
    except OSError:
        log.warning('The folder of %s could not be synced after it was replaced', name, exc_info=True)


def remove(parent: int, name: str) -> None:
    """Remove the file `name` of the folder `parent` (a link there is removed, not followed)."""
    os.unlink(name, dir_fd=parent)
    _sync_folder(parent)


__all__ = ['FILE_BYTES', 'KEPT_MODE', 'LARGE', 'NONE', 'NotAFile', 'Passing', 'TooLarge', 'digest', 'held', 'holds', 'kind_of',
           'read', 'remove', 'replace']
