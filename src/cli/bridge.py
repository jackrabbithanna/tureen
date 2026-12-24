"""`tureen mcp`: the bridge from an MCP client's standard input and output to the daemon's socket (MC8). The launcher
sends `mcp` here before the command line's parser is loaded, and it never goes through `engine.client`, so it loads
no `gi`.

It reaches the daemon serving the data folder as a command does (`attach.reach`: the runtime folder, a daemon
started when none is there, the wait for one starting and for one stopping), but its opening is its own: one line,
`{"tureen": "mcp", "bridge": 1, "version": …}` (`engine.names.BRIDGE`), never the engine's `initialize`. Once the
daemon has accepted it, the bridge passes the bytes of standard input to the socket and the socket's to standard
output as they come, and parses nothing: every line, `initialize` included, is the daemon's to answer. Standard
output carries the daemon's lines alone; the bridge's own words go to standard error.

How it ends: standard input closed, the socket closed, status 0 (`statuses.OK`). The daemon gone, a line on standard
error and `statuses.NO_SERVICE`. No daemon reached or started, the words a command says (`attach_failure`), nothing
on standard output, `statuses.NO_SERVICE`; the same for a daemon that answers the opening with anything but its
acceptance (an earlier version that does not know it), which is never asked to make way. Standard output closed by
the client: the socket closed, `statuses.FAILED`, nothing said. Any argument: `statuses.USAGE`."""
import json
import os
import socket
import sys
import threading
from gettext import gettext as _
from typing import Optional, Sequence

from ..attach_failure import COMMAND, explain
from ..engine import attach
from ..engine.names import ACCEPTED, BRIDGE, BRIDGE_FORM, BRIDGE_MCP, REFUSED
from ..engine.server import check_path
from . import statuses
from .output import Output, prepare

FORM = 1
READ_SIZE = 65536
# The longest answer to the opening read: a longer one is not a daemon's acceptance.
ANSWER_LIMIT = 64 * 1024


class NotBridged(RuntimeError):
    """The daemon answered the opening with something other than its acceptance: it does not take a bridge."""


class Opened:
    """The socket the daemon accepted the bridge on, and what came after its acceptance in the same read."""

    def __init__(self, sock: socket.socket, rest: bytes):
        self.sock, self.rest = sock, rest

    def close(self):
        self.sock.close()


def opening_line(version: str) -> bytes:
    return (json.dumps({BRIDGE: BRIDGE_MCP, BRIDGE_FORM: FORM, 'version': version}, separators=(',', ':'))
            + '\n').encode()


def _answer(sock: socket.socket) -> tuple:
    """The daemon's first line and what followed it; `attach.Unanswered` when it closed first."""
    held = b''
    while b'\n' not in held:
        data = sock.recv(READ_SIZE)
        if not data:
            raise attach.Unanswered('The daemon closed the connection before it answered')
        held += data
        if len(held) > ANSWER_LIMIT and b'\n' not in held:
            raise NotBridged('The daemon answered with a line too long to be its acceptance')
    line, rest = held.split(b'\n', 1)
    return line, rest


def opening(version: str):
    """An opening for `attach.reach`: the bridge's line, and the daemon's answer to it."""
    sent = opening_line(version)

    def open_one(path: str, timeout: float) -> tuple:
        check_path(path)  # a path the kernel cannot hold is said, as `Connection` says it, never waited out
        sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        sock.settimeout(timeout)
        try:
            sock.connect(path)
        except BaseException:
            sock.close()
            raise
        try:
            sock.sendall(sent)
            line, rest = _answer(sock)
        except OSError as error:
            sock.close()
            raise attach.Unanswered(str(error)) from error
        except BaseException:
            sock.close()
            raise
        try:
            answer = json.loads(line)
        except ValueError:
            answer = None
        said = answer.get(BRIDGE) if isinstance(answer, dict) and 'jsonrpc' not in answer else None
        if said == ACCEPTED:
            sock.settimeout(None)
            return Opened(sock, rest), answer
        sock.close()
        if said == REFUSED and answer.get('reason') == attach.STOPPING:
            raise attach.Unanswered('The daemon is stopping')
        raise NotBridged(str(answer.get('message')) if said == REFUSED else 'The daemon does not know the bridge')
    return open_one


def _write_all(fd: int, data: bytes):
    view = memoryview(data)
    while view:
        view = view[os.write(fd, view):]


def relay(opened: Opened, output: Output, stdin: int = 0, stdout: int = 1) -> int:
    """Pass bytes both ways until standard input closes (`OK`), the daemon goes (`NO_SERVICE`, said) or standard
    output does (`FAILED`); the socket is closed in every case."""
    sock = opened.sock
    ended = threading.Event()

    def pump():
        try:
            while True:
                data = os.read(stdin, READ_SIZE)
                if not data:
                    ended.set()
                    break
                sock.sendall(data)
        except OSError:
            pass  # the daemon gone: the reader below finds the socket closed
        try:
            sock.shutdown(socket.SHUT_RDWR)
        except OSError:
            pass

    try:
        try:
            _write_all(stdout, opened.rest)
            threading.Thread(target=pump, name='TureenBridgeInput', daemon=True).start()
            while True:
                try:
                    data = sock.recv(READ_SIZE)
                except OSError:
                    data = b''
                if not data:
                    break
                _write_all(stdout, data)
        except OSError:
            return statuses.FAILED  # standard output closed: nobody reads what the daemon says
        if ended.is_set():
            return statuses.OK
        output.say(_('The connection to Tureen’s background service was lost.'))
        return statuses.NO_SERVICE
    finally:
        opened.close()


def main(argv: Sequence[str], version: str, launcher: Optional[str] = None, **options) -> int:
    """`tureen mcp` with the arguments after `mcp`; its exit status. `options` go to `attach.reach` (tests name
    their folders and daemon)."""
    prepare(sys.stderr)
    output = Output()
    if argv:
        output.say(_('tureen mcp takes no arguments.'))
        return statuses.USAGE
    if launcher is not None:
        attach.LAUNCHER = launcher
    if output.person:
        options.setdefault('progress', output.say)
    try:
        opened = attach.reach(opening(version), **options)
    except NotBridged:
        output.say(_('Tureen’s background service did not take this connection for an MCP client. If Tureen was '
                     'updated, close every Tureen window, wait until the service exits, and try again.'))
        return statuses.NO_SERVICE
    except Exception as error:  # every way attaching fails is the service not reached
        data = options.get('data') or attach.data_folder(options.get('environ'))
        output.say(explain(error, data, COMMAND)[1])
        return statuses.NO_SERVICE
    return relay(opened, output)
