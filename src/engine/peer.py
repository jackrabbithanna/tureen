"""Who is at the other end of a connection: the kernel's word on the peer, and whether it descends from us.

The daemon marks a connection whose peer descends from the daemon's own process: a tool call, an outside MCP
server it started, or anything those started (C38, measured in D14). The peer's process is held by a pidfd
from the socket (`SO_PEERPIDFD`) while its parents are walked in `/proc`, and the pidfd is checked afterwards
to name the same live process, so a reused process number cannot pass for it. Whatever cannot be read is
taken as descent: the mark only takes rights away. A peer outside our PID namespace (another Flatpak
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
from typing import NamedTuple, Optional

# Not named by Python's socket module; the kernel's number (asm-generic/socket.h), as D14 used it.
SO_PEERPIDFD = 77
PR_SET_CHILD_SUBREAPER, PR_GET_CHILD_SUBREAPER = 36, 37
# How many parents are walked at most before the peer is taken as a descendant.
MOST_PARENTS = 4096


class Peer(NamedTuple):
    pid: int
    uid: int
    gid: int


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


def adopt_orphans() -> bool:
    """Make this process the adopter of its descendants' orphans (`PR_SET_CHILD_SUBREAPER`), so that a double
    fork does not shed descent. For the daemon's own process only: it then reaps what it adopts. Returns
    whether the kernel took it."""
    libc = ctypes.CDLL(None, use_errno=True)
    if libc.prctl(PR_SET_CHILD_SUBREAPER, 1, 0, 0, 0) != 0:
        return False
    value = ctypes.c_int(0)
    return libc.prctl(PR_GET_CHILD_SUBREAPER, ctypes.byref(value), 0, 0, 0) == 0 and value.value == 1
