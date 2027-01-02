"""Reaping the orphans the daemon adopts (`peer.adopt_orphans`), and only those; and the one way a child of the
daemon is ever signalled (`end`).

An adopted orphan becomes this process's child, and its exit leaves a zombie until this process waits for it.
The reaper waits for nothing else: it never calls `waitpid` on -1, 0 or a group, only on a number it has just
read as a zombie child of this process. The reaper itself never signals anything.

The children this process starts itself are its own code's to wait for, with their exit status. They are
started with `spawn` and waited for with `wait` (or `poll`), which name a child (`own`) under the reaper's lock
before it can be looked at and let it go (`disown`) once waited for; the reaper passes over every child so named. Of a
child started for a run (`spawn`'s `for_run`, a command of the shell tool's) that is kept beside it, with a pidfd,
so that `run_of` gives it for that one process while it lives, and never for another that has its number by now. No
other module of the daemon starts a process (a test of the architecture holds to that), since a child the
reaper did not know of could lose its status to it. A zombie is taken only once it has been seen on two
looks, which is a margin, not a protection.

The one exception to "no signal" (step 6, decision 4) is `end`, for an outside MCP server over stdio that does not go
when its input is closed, and for a command stopped or at its time limit (step 7, `tools.runner`): SIGTERM, then SIGKILL, to the one PID of a child `spawn` started and that is still named and
unreaped, checked and sent under the lock that every `poll` of it takes, so that the number cannot have passed to
another process. Never a group, PID 0 or -1, and never the child's own children: an orphan it leaves is adopted and
reaped as any other. A test of the architecture fails for a signal sent anywhere else in the source.
"""
import logging
import os
import select
import signal
import subprocess
import threading
from typing import NamedTuple, Optional, TypeAlias

from .peer import ForRun

log = logging.getLogger(__name__)

REAP_SECONDS = 1.0
# How long `end` waits after closing a child's input, and after its SIGTERM (decision 4); and after its SIGKILL, which
# only a process stuck in the kernel outlasts.
ENDING_SECONDS = (5.0, 5.0)
KILL_SECONDS = 5.0
# What ended a child (`Ended.stage`): its input closed, SIGTERM, SIGKILL; or nothing within the waits.
INPUT, TERMINATE, KILL, STUCK = 'input', 'terminate', 'kill', 'stuck'

# For a module that starts a child through `spawn` and must not import `subprocess` itself (a test of the architecture):
# a pipe, standard error sent where standard output goes, and what is thrown away.
PIPE = subprocess.PIPE
STDOUT = subprocess.STDOUT
DEVNULL = subprocess.DEVNULL
Child: TypeAlias = subprocess.Popen


class _Owned(NamedTuple):
    """A child this process waits for itself, and the run it was started for, None for none, with the pidfd that holds
    it to that process."""
    child: subprocess.Popen
    for_run: Optional[ForRun] = None
    pidfd: Optional[int] = None

    def close(self):
        if self.pidfd is not None:
            os.close(self.pidfd)


_lock = threading.RLock()
_owned: dict = {}  # each such child's number -> _Owned


def own(child: subprocess.Popen, for_run: Optional[ForRun] = None):
    """A child this process started and will wait for itself: never the reaper's. See `spawn`. It takes the place of an ended one of
    its number that was not let go yet."""
    pidfd = None
    if for_run is not None:
        try:
            pidfd = os.pidfd_open(child.pid)
        except (OSError, AttributeError):
            for_run = None  # nothing would hold the run to this process alone: it is told for none
    with _lock:
        before = _owned.get(child.pid)
        _owned[child.pid] = _Owned(child, for_run, pidfd)
        if before is not None:
            before.close()


def disown(child: subprocess.Popen):
    """Its owner has waited for it. Another child that was given its number since is still its own owner's."""
    with _lock:
        held = _owned.get(child.pid)
        if held is None or held.child is not child:
            return
        del _owned[child.pid]
        held.close()


def run_of(pid: int) -> Optional[ForRun]:
    """The run that child `pid` of this process was started for, while it lives; None for any other process, for a child
    started for no run, and for one that has ended, whoever has its number by now."""
    with _lock:
        held = _owned.get(pid)
        if held is None or held.pidfd is None:
            return None
        poller = select.poll()
        poller.register(held.pidfd, select.POLLIN)
        return None if poller.poll(0) else held.for_run  # a pidfd polls readable once its process has exited


def spawn(args, for_run: Optional[ForRun] = None, **options) -> subprocess.Popen:
    """Start a child that this process's code waits for with `wait`: `subprocess.Popen(args, **options)`,
    named before the reaper can look. `for_run` is the run it is started for (`run_of`): a command of the shell tool's.
    Whatever serves more than one run, or is Tureen's own doing, names none."""
    with _lock:
        child = subprocess.Popen(args, **options)
        own(child, for_run)
    return child


def wait(child: subprocess.Popen, timeout: Optional[float] = None) -> int:
    """Wait for a child `spawn` started, and let the reaper have its number again. TimeoutExpired leaves it
    named, still to be waited for. A child that `end` may signal is waited for only by `end` itself, on its one
    thread, and looked at elsewhere only with `poll`: a wait from another thread could reap it between `end`'s look
    and its signal."""
    code = child.wait(timeout)
    disown(child)
    return code


def poll(child: subprocess.Popen) -> Optional[int]:
    """A child `spawn` started: its exit status once it has ended, waited for and let go; None while it runs. Taken
    under the lock `end` signals under, so that no other thread reaps it between `end`'s look and its signal: the
    one way, beside `end`'s own waits, that a child `end` may signal is waited for."""
    with _lock:
        code = child.poll()
    if code is not None:
        disown(child)
    return code


class Ended(NamedTuple):
    """How `end` ended a child: its exit status (None if it outlasted even SIGKILL), and the stage that did it."""
    code: Optional[int]
    stage: str


def _signal_held(child: subprocess.Popen, number: int) -> bool:
    """Send `number` to the child's own PID, while this process still holds it unreaped: whether it was sent."""
    with _lock:
        if child.pid <= 1 or child.pid not in _owned or child.poll() is not None:
            return False
        os.kill(child.pid, number)
        return True


def end(child: subprocess.Popen, seconds: tuple = ENDING_SECONDS, kill_seconds: float = KILL_SECONDS) -> Ended:
    """End a child `spawn` started that speaks over its standard input (decision 4): close its input and wait
    `seconds[0]`; then SIGTERM to its PID and wait `seconds[1]`; then SIGKILL to its PID and wait `kill_seconds`.
    Its own children are not signalled. Only this call waits for the child, on the caller's one thread; any other
    thread looks at it with `poll` alone. A child that outlasts it all is let go to the reaper, to be taken as it
    ends."""
    if child.stdin is not None:
        try:
            child.stdin.close()
        except OSError:
            pass  # a pipe it already left
    previous = INPUT
    for stage, number, wait_seconds in ((INPUT, None, seconds[0]), (TERMINATE, signal.SIGTERM, seconds[1]),
                                        (KILL, signal.SIGKILL, kill_seconds)):
        if number is not None and not _signal_held(child, number):
            code = poll(child)
            if code is not None:
                return Ended(code, previous)
        try:
            return Ended(wait(child, wait_seconds), stage)
        except subprocess.TimeoutExpired:
            previous = stage
    log.error('Process %s did not end on SIGKILL; it is left to the reaper', child.pid)
    disown(child)
    return Ended(None, STUCK)


def children_of(pid: int) -> list:
    """The children of process `pid`, by `/proc` (none once it has gone)."""
    found: set = set()
    try:
        tasks = os.listdir(f'/proc/{pid}/task')
    except OSError:
        return []
    for task in tasks:
        try:
            with open(f'/proc/{pid}/task/{task}/children', encoding='ascii') as file:
                found.update(int(number) for number in file.read().split())
        except OSError:
            continue
    return sorted(found)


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
