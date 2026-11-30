"""Reaping the orphans the daemon adopts (`peer.adopt_orphans`), and only those.

An adopted orphan becomes this process's child, and its exit leaves a zombie until this process waits for it.
The reaper waits for nothing else: it never calls `waitpid` on -1, 0 or a group, only on a number it has just
read as a zombie child of this process. It sends no signal, ever.

The children this process starts itself are its own code's to wait for, with their exit status. They are
started with `spawn` and waited for with `wait`, which name a child (`own`) under the reaper's lock before it
can be looked at and let it go (`disown`) once waited for; the reaper passes over every child so named. No
other module of the daemon starts a process (a test of the architecture holds to that), since a child the
reaper did not know of could lose its status to it. A zombie is taken only once it has been seen on two
looks, which is a margin, not a protection.
"""
import logging
import os
import subprocess
import threading
from typing import Optional

log = logging.getLogger(__name__)

REAP_SECONDS = 1.0

_lock = threading.RLock()
_owned: set = set()


def own(pid: int):
    """A child this process started and will wait for itself: never the reaper's. See `spawn`."""
    with _lock:
        _owned.add(pid)


def disown(pid: int):
    """Its owner has waited for it."""
    with _lock:
        _owned.discard(pid)


def spawn(args, **options) -> subprocess.Popen:
    """Start a child that this process's code waits for with `wait`: `subprocess.Popen(args, **options)`,
    named before the reaper can look."""
    with _lock:
        child = subprocess.Popen(args, **options)
        own(child.pid)
    return child


def wait(child: subprocess.Popen, timeout: Optional[float] = None) -> int:
    """Wait for a child `spawn` started, and let the reaper have its number again. TimeoutExpired leaves it
    named, still to be waited for."""
    code = child.wait(timeout)
    disown(child.pid)
    return code


def _children() -> list:
    """This process's children, by `/proc`: each thread's list of them, or, on a kernel that keeps no such
    list, every process's parent."""
    found: set = set()
    if os.path.exists(f'/proc/self/task/{os.getpid()}/children'):
        for task in os.listdir('/proc/self/task'):
            try:
                with open(f'/proc/self/task/{task}/children', encoding='ascii') as file:
                    found.update(int(pid) for pid in file.read().split())
            except (FileNotFoundError, ProcessLookupError):
                continue  # a thread that has ended
        return sorted(found)
    me = os.getpid()
    for name in os.listdir('/proc'):
        if name.isdigit():
            try:
                if _stat(int(name))[1] == me:
                    found.add(int(name))
            except (OSError, ValueError):
                continue
    return sorted(found)


def _stat(pid: int) -> tuple:
    """(state, parent) from `/proc/<pid>/stat`."""
    with open(f'/proc/{pid}/stat', encoding='utf-8', errors='replace') as file:
        fields = file.read().rsplit(')', 1)[1].split()
    return fields[0], int(fields[1])


class Reaper:
    """Looks every `seconds` for zombies among this process's children that nobody owns, and waits for each."""

    def __init__(self, seconds: float = REAP_SECONDS):
        self.seconds = seconds
        self.reaped = 0
        self._seen: set = set()
        self._stopped = threading.Event()
        self._thread: Optional[threading.Thread] = None

    def start(self):
        self._thread = threading.Thread(target=self._run, name='TureenReaper', daemon=True)
        self._thread.start()
        return self

    def stop(self):
        self._stopped.set()
        if self._thread is not None and self._thread is not threading.current_thread():
            self._thread.join(self.seconds + 1.0)

    def _run(self):
        while not self._stopped.wait(self.seconds):
            try:
                self.look()
            except Exception:
                log.exception('The reaper could not look at its children')

    def look(self):
        """One look: wait for each unowned zombie child seen on the look before too."""
        me = os.getpid()
        with _lock:
            zombies = set()
            for pid in _children():
                if pid <= 1 or pid == me or pid in _owned:
                    continue
                try:
                    state, parent = _stat(pid)
                except (OSError, ValueError):
                    continue
                if state == 'Z' and parent == me:
                    zombies.add(pid)
            for pid in zombies & self._seen:
                try:
                    done, _status = os.waitpid(pid, os.WNOHANG)
                except ChildProcessError:
                    continue
                if done == pid:
                    self.reaped += 1
                    log.info('Reaped process %s, which the daemon adopted', pid)
            self._seen = zombies - self._seen
