"""The locks that keep one engine to a data folder (process model, PM4 and PM5).

A lock is `flock` on a file, held for as long as its holder lives and let go by the kernel when it dies, so a
lock that is free says that nothing holds it now, whatever files were left. The file itself is never deleted:
removing a lock file while another process opens it would let two hold "the same" lock. Its descriptor is
close-on-exec, so nothing the holder starts keeps the lock alive after it.

Two are held. `engine.lock` in the data folder, by every process that opens an engine on it (the daemon; a test or
tool with an engine in process), so that a second engine on one folder cannot start. The window holds none: it is
a client of the daemon.
`tureen.lock` beside the socket, by the daemon alone, which is what a client reads to tell a daemon that is
starting from a socket that is stale.
"""
import errno
import fcntl
import os
from gettext import gettext as _
from typing import Optional

DATA_LOCK = 'engine.lock'


class FolderInUse(RuntimeError):
    """Another engine holds the data folder's lock."""

    def __init__(self, folder: str):
        super().__init__(_('Another Tureen engine is using the data folder {0}.').format(folder))
        self.folder = folder


class Lock:
    """An exclusive `flock` on `path`, taken without waiting and held until `release`."""

    def __init__(self, path: str):
        self.path = path
        self._fd: Optional[int] = None

    @property
    def held(self) -> bool:
        return self._fd is not None

    def take(self) -> bool:
        """Take the lock: False when another holds it. The file is made, mode 600, if it is not there; any
        other failure is raised."""
        if self._fd is not None:
            return True
        fd = os.open(self.path, os.O_RDWR | os.O_CREAT | os.O_CLOEXEC | os.O_NOFOLLOW, 0o600)
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError as error:
            os.close(fd)
            if error.errno in (errno.EWOULDBLOCK, errno.EAGAIN):
                return False
            raise
        self._fd = fd
        return True

    def release(self):
        if self._fd is not None:
            fd, self._fd = self._fd, None
            os.close(fd)


def held(path: str) -> bool:
    """Whether another process holds the lock at `path` now. Found by taking it for a moment, so a holder that
    is taking it at that very moment may find it held: the daemon tries for a short while before it refuses."""
    try:
        fd = os.open(path, os.O_RDONLY | os.O_CLOEXEC | os.O_NOFOLLOW)
    except FileNotFoundError:
        return False
    try:
        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError as error:
        if error.errno in (errno.EWOULDBLOCK, errno.EAGAIN):
            return True
        raise
    finally:
        os.close(fd)
    return False


def data_lock(folder: str) -> Lock:
    """The data folder's lock, the folder made if need be."""
    os.makedirs(folder, exist_ok=True)
    return Lock(os.path.join(folder, DATA_LOCK))
