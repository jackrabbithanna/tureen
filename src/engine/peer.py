"""Who is at the other end of a connection: the kernel's word on the peer, and whether it descends from us.

The daemon marks a connection whose peer descends from the daemon's own process: a tool call, an outside MCP
server it started, or anything those started (C38, measured in D14). The peer's process is held by a pidfd
from the socket (`SO_PEERPIDFD`) while its parents are walked in `/proc`, and the pidfd is checked afterwards
to name the same live process, so a reused process number cannot pass for it. Whatever cannot be read is
taken as descent: the mark only takes rights away. The run a marked peer works for (`run_of_peer`) gives it
something, so there it is the other way round: whatever cannot be read leads to none. A peer outside our PID namespace (another Flatpak
instance, the host seen from inside one) shows as process 0 and has nothing to walk; it is not marked.

A double fork sheds descent unless the daemon adopts its orphans (`adopt_orphans`), which is a setting of the
whole process, and makes it the parent that must reap them.
"""
import ctypes
import errno
import os
import select
import socket
import struct
from typing import Callable, NamedTuple, Optional

# Not named by Python's socket module; the kernel's number (asm-generic/socket.h), as D14 used it.
SO_PEERPIDFD = 77
PR_SET_CHILD_SUBREAPER, PR_GET_CHILD_SUBREAPER = 36, 37
# How many parents are walked at most before the peer is taken as a descendant.
MOST_PARENTS = 4096


class Peer(NamedTuple):
    pid: int
    uid: int
    gid: int


class ForRun(NamedTuple):
    """What a command was started for: its run, by its `id`, and whether the agent of that run which asked for it is given the plans of its project
    (`ToolContext.given_plans`), as it was when the command was started."""
    id: str
    given_plans: bool = False


def peer_of(sock: socket.socket) -> Peer:
    """The peer's process, user and group, as the kernel reported them when it connected."""
    pid, uid, gid = struct.unpack('3i', sock.getsockopt(socket.SOL_SOCKET, socket.SO_PEERCRED, struct.calcsize('3i')))
    return Peer(pid, uid, gid)


def _pidfd(sock: socket.socket, pid: int) -> Optional[int]:
    """The peer's pidfd from the socket; on a kernel without `SO_PEERPIDFD` (it answers ENOPROTOOPT, or EINVAL),
    one opened by number now and checked below as the socket's would be. None for any other failure: the
    socket's answer was not "unknown option", so the number may name someone else by now."""
    try:
        return struct.unpack('i', sock.getsockopt(socket.SOL_SOCKET, SO_PEERPIDFD, 4))[0]
    except OSError as error:
        if error.errno not in (errno.ENOPROTOOPT, errno.EINVAL):
            return None
    try:
        return os.pidfd_open(pid)
    except (OSError, AttributeError):
        return None


def _pidfd_names(fd: int, pid: int) -> bool:
    """Whether the pidfd still names live process `pid`: its fdinfo gives that number and it has not exited."""
    try:
        with open(f'/proc/self/fdinfo/{fd}', encoding='ascii') as file:
            named = next((line.split()[1] for line in file if line.startswith('Pid:')), None)
    except OSError:
        return False
    if named != str(pid):
        return False
    poller = select.poll()
    poller.register(fd, select.POLLIN)
    return not poller.poll(0)  # a pidfd polls readable once its process has exited


def _parent(pid: int) -> int:
    with open(f'/proc/{pid}/status', encoding='utf-8', errors='replace') as file:
        for line in file:
            if line.startswith('PPid:'):
                return int(line.split()[1])
    raise OSError(f'No parent in the status of process {pid}')


def _chain(pid: int, ancestor: int) -> Optional[list]:
    """The processes from `pid` up to `ancestor`, or up to process 1 when it is not among them; None when
    there are more than `MOST_PARENTS`. OSError or ValueError when a status cannot be read."""
    chain, current = [], pid
    for _step in range(MOST_PARENTS):
        chain.append(current)
        if current == ancestor or current <= 1:
            return chain
        current = _parent(current)
    return None


def descends(sock: socket.socket, ancestor: Optional[int] = None) -> bool:
    """Whether the peer of `sock` descends from process `ancestor` (ours by default). See the module's text.

    A walk that does not reach the ancestor is walked again and must find the same parents: a parent that
    exited and whose number was taken while the walk read it could otherwise lead elsewhere."""
    ancestor = os.getpid() if ancestor is None else ancestor
    pid = peer_of(sock).pid
    if pid == 0:
        return False
    fd = _pidfd(sock, pid)
    try:
        chain = _chain(pid, ancestor)
        if chain is None or chain[-1] == ancestor:
            return True
        if _chain(pid, ancestor) != chain:
            return True
        # The walk read numbers: they count only if the peer was still the process the socket named after it.
        return fd is None or not _pidfd_names(fd, pid)
    except (OSError, ValueError):
        return True
    finally:
        if fd is not None:
            os.close(fd)


def parents(sock: socket.socket, ancestor: Optional[int] = None) -> Optional[list]:
    """The processes from the peer of `sock` up to `ancestor` (ours by default), both among them; None where it does not
    descend from it, and wherever that cannot be told for certain: a status that cannot be read, a peer that has ended,
    a kernel whose sockets give no pidfd of it."""
    ancestor = os.getpid() if ancestor is None else ancestor
    pid = peer_of(sock).pid
    if pid <= 0:
        return None
    try:
        fd = struct.unpack('i', sock.getsockopt(socket.SOL_SOCKET, SO_PEERPIDFD, 4))[0]
    except OSError:
        return None  # one opened by its number now (`_pidfd`) might be another's that has it since
    try:
        chain = _chain(pid, ancestor)
        return chain if chain is not None and chain[-1] == ancestor and _pidfd_names(fd, pid) else None
    except (OSError, ValueError):
        return None
    finally:
        os.close(fd)


def run_of_peer(sock: socket.socket, run_of: Callable[[int], Optional[ForRun]], ancestor: Optional[int] = None) -> Optional[ForRun]:
    """The run the peer of `sock` works for: what `run_of` (`reaper.run_of`) has for the child of `ancestor` the
    peer descends from, or is. None where there is none and where it cannot be told.

    The peer's parents are walked once more after the look-up and must be the same: a parent that ended meanwhile, and
    whose number was taken, could otherwise lead to another's run. An orphan's parent is `ancestor` itself, which has
    nothing of it: it leads to no run, also while its command runs."""
    chain = parents(sock, ancestor)
    if chain is None or len(chain) < 2:
        return None
    found = run_of(chain[-2])
    return found if found is not None and parents(sock, ancestor) == chain else None


def adopt_orphans() -> bool:
    """Make this process the adopter of its descendants' orphans (`PR_SET_CHILD_SUBREAPER`), so that a double
    fork does not shed descent. For the daemon's own process only: it then reaps what it adopts. Returns
    whether the kernel took it."""
    libc = ctypes.CDLL(None, use_errno=True)
    if libc.prctl(PR_SET_CHILD_SUBREAPER, 1, 0, 0, 0) != 0:
        return False
    value = ctypes.c_int(0)
    return libc.prctl(PR_GET_CHILD_SUBREAPER, ctypes.byref(value), 0, 0, 0) == 0 and value.value == 1
