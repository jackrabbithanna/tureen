"""`tureen daemon`: the engine in a process of its own, serving its socket while clients are attached.

    tureen daemon [--data FOLDER] [--runtime FOLDER] [--grace SECONDS]

Started by the first client that needs it (`engine.attach`), or by systemd from a socket it holds; never at
login. In order: it makes itself not dumpable (C38: any process of the user could read its environment
otherwise; `TUREEN_DAEMON_DUMPABLE=1` leaves it dumpable, for development), takes the lock beside the socket
(another daemon holds it: exit 4), removes a stale socket unless something listens on it (exit 6), takes the
data folder's lock (another engine holds it: exit 5), and only then opens its log, opens the engine, binds its
socket or takes the one it was handed, and adopts its orphans. As the engine opens it deletes the sessions a stop
or a crash left that are not to be kept (a tab of single responses', a command's with `--no-log`); once it serves, it
sweeps the activity record on the engine's timer, then once a day (`engine.sessions`). A refusal is said on standard
error only. The process keeps the umask it was given, for what its runs write; its own files get their modes
explicitly.

It never serves with nothing to do. A client is attached from its `initialize` to the end of its connection; a
window of another version, which takes this daemon over or leaves, is not.
When the last goes and runs are in progress, the daemon finishes them and exits; with none, it exits after the
grace period, which a client attaching cancels. A daemon nobody attaches to exits after the grace too. A run that
waits for an answer keeps it while its question is open (PM7, `Engine.held_by_questions`): until the question's
expiry (`approval.wait_seconds`), at which the engine closes it unanswered and the run carries on, so the daemon
then finishes it and exits; a question with no expiry (a pause) for `approval.wait_seconds` from when nobody was
attached, after which it stays stored as it waits and the next daemon takes it up. A question nobody can be told of
is closed at once (`Engine.reachable`): nobody attached who may answer it, and no notification sent
(`notify_waiting`). An outside client's call that would ask, with no window attached, is asked only when a
notification could be sent (`can_notify`); else it is refused at once. The daemon sends its own notifications only while no window is attached (`notifications.Notices`):
a question nobody can see, withdrawn once it is closed, and each run of a window that finished with nobody attached.
SIGTERM and SIGINT stop it at once: working runs are closed as interrupted (failed, the code `interrupted`, saying the
service was ended, `ended_words`) while those waiting for an answer stay stored as they wait, the socket removed,
exit 0.

MCP over HTTP (`mcp.http`) is served only while a client is attached, `mcp_server.http` is on and there is a token
(`HTTP_TOKEN`): the listener opens as the first client attaches, closes as the last leaves, and follows its settings as
they change (`Life.changed`, the engine's notices). An HTTP request counts as no client. How it is, a port in use
included, is the daemon's own call `daemon/http` (`attach.HTTP`), and is told to every connection as it changes
(`attach.HTTP_CHANGED`). The token is the keyring's, held in memory (`mcp.http_token`): read, or made, as HTTP is on and
in use, with the keyring locked or absent none and HTTP off, said in its state and once in the log. Only a window
(never one the daemon's runs started) may see it or have a new one made (`attach.HTTP_TOKEN`, `NEW_HTTP_TOKEN`); a
new one refuses the old from the listener's next request.

A window of a later version takes it over (PM7, C41) by `daemon/exit` (`attach.EXIT`), and so does one of the same
version and another build (WP-383): where the call's `build` and this daemon's own stamp (`attach.BUILD`, which
`initialize`'s result says as `build`) are both there and differ. Stamps have no order, so the build started last wins.
It is refused to an earlier version, and to the same one with the same stamp or with none on either side. A command of
a later version or another build that is not marked may ask too, and is granted only
while no other client counts, no run works or waits for an answer and no job works (decision 7 of step 3): the
look and the decision are one step of `Life`, which no client attaching comes between, and once granted a client
that attaches is refused as stopping and tries again, to find the later daemon. It answers, then on its main loop:
takes no client, tells every connection it goes for the update (`attach.EXITING`, whose version is this daemon's own
where another build takes it over), closes its working runs as
interrupted by the update, or by another build (failed, the code `interrupted`, the restart rule's own record) while
those waiting for an
answer stay stored as they wait, closes every connection and removes the socket, lets its writes be made and its
stores close, lets go of its locks, and exits with `TAKEN_OVER`; all of it within `STOP_DEADLINE`, as any stop. A
client counts only if it is not marked (C38): something the daemon started never keeps it alive. Writes the
store holds (a write that failed, and those after it) keep it as runs do: with nobody attached it retries them each
`WRITES_RETRY_SECONDS`, and after `WRITES_HELD_SECONDS` exits, logging how many were not made and why.

While its engine opens, what it does (a backup, an upgrade of the database) is written beside the data folder's
lock for the client waiting to show (`attach.read_status`); why it could not open is written there too
(`attach.read_failure`). Both are removed as it takes the data folder's lock.

It logs to standard error when that is the journal, and otherwise to `daemon.log` in the data folder.

The outside MCP servers it starts over stdio (step 6, `mcp.client.Servers`) are its own: a running one does not keep
it up (PM7), and every stop ends them all, side by side, within its deadline (`SERVERS_SECONDS`). Each one's log is in
`mcp-logs` in the data folder. The protocol form each one answered in and its tool list as read are kept in the
store, on the engine's writer thread (`_remember_form`, the engine's `keep_server_tools`), and a list kept registers
the server's accepted tools again (`tools.mcp`), whose calls go over these connections; it and each start, failure and
ending of a server are told to the windows (`server_moved`).

Once its engine is open it decides the mode the agent's commands are in (step 7, WP-176, `tools.contain.decide`): the
sandbox started once, for at most `contain.CHECK_SECONDS` and its ending, before it binds its socket; in the Flatpak,
or with `agent.contain` off, nothing is started. In the Flatpak (WP-185) the check is the Flatpak's own sandbox's,
through its portal, whatever `agent.contain` says (`tools.portal.check`, in a folder made in the data folder's
`workspaces`), and its one connection to the portal is closed as the daemon stops; servers there are never contained
(CF4). The answer is kept on the engine (`Engine.containment`), which
`folders/list` gives and whoever shows it is told of where it is another (`Engine.mode_decided`), and logged with bubblewrap's own words on a failure. A change of `agent.contain` decides it again,
on a thread of its own; nothing else does (a change of the system, bubblewrap installed say, waits for the next start).
Whether a stdio MCP server may run in a sandbox (WP-188) is that same check (`Engine.server_containment`), which its
holder of connections reads at each contained start: with `agent.contain` off, which is the agent's commands' setting
and not the servers', the check is made for servers alone, once, so that the sandbox is still started once then.
"""
import argparse
import ctypes
import json
import logging
import logging.handlers
import os
import signal
import socket
import stat
import sys
import threading
import time
from collections import Counter
from gettext import gettext as _
from typing import TYPE_CHECKING, Callable, Optional

from . import flatpak, notifications
from .attach_failure import no_runtime_folder
from .credentials import CredentialError
from .engine import attach, reaper
from .engine import lock as locks
from .engine import own, peer
from .engine import records as rec
from .engine.calls import EngineService
from .engine.errors import ClientNotPermittedError, CredentialRefusedError, UnsupportedOperationError
from .engine.server import READ, WRITE, Caller, Method, Server, Service, check_path, own_folder
from .mcp import client as mcp_client
from .mcp import http as mcp_http
from .mcp.http_token import HttpToken
from .settings_registry import CONTAIN, MCP_HTTP, MCP_HTTP_PORT, MCP_START_SECONDS
from .tools import contain, paths

if TYPE_CHECKING:
    from .runtime import Runtime

log = logging.getLogger(__name__)

GRACE_SECONDS = 30.0
# How often the daemon looks at whether it is still in use.
LOOK_SECONDS = 0.1
# How long a starting daemon tries for the lock beside the socket: a client looking at it holds it a moment.
LOCK_PATIENCE = 0.5
# The most a stop may take before the process ends regardless.
STOP_DEADLINE = 30.0
# The most a stop waits for its stdio servers to end: each one's waits (`reaper.end`), side by side, and a margin.
SERVERS_SECONDS = sum(reaper.ENDING_SECONDS) + reaper.KILL_SECONDS + 1.0
# With writes held and nobody attached: how often they are tried again, and when the daemon gives them up.
WRITES_RETRY_SECONDS = 60.0
WRITES_HELD_SECONDS = 600.0
LOG_FILE = 'daemon.log'
LOG_BYTES, LOG_KEPT = 2 * 1024 * 1024, 2
SD_LISTEN_FDS_START = 3
# The bus the daemon's notifications go to: None for the session's (`notifications.session_address`), '' for none.
# Tests set it, so that no daemon of theirs reaches a desktop's bus.
NOTIFY_BUS: Optional[str] = None
PR_GET_DUMPABLE, PR_SET_DUMPABLE = 3, 4


# The token MCP over HTTP is reached with (`mcp.http`), given or None while there is none, when the listener is not
# opened. None here: the keyring's, held in memory by `mcp.http_token.HttpToken`, which calls `Daemon.token_changed` as
# it changes. A test may give its own, read for every request (so held in memory too); the keyring is then not read,
# and no new one is made.
HTTP_TOKEN: Optional[Callable[[], Optional[str]]] = None

OK, FAILED, USAGE, NO_RUNTIME_FOLDER, RUNNING, DATA_IN_USE, SOCKET_IN_USE, TAKEN_OVER = 0, 1, 2, 3, 4, 5, 6, 7
assert (RUNNING, SOCKET_IN_USE) == attach.ANOTHER


def ended_words() -> str:
    """Why a run working when the daemon was told to end (SIGTERM, SIGINT: a logout, a shutdown) was closed: its
    message, failed with the code `interrupted` (PM7)."""
    return _('Interrupted: Tureen’s background service was ended, as at a logout or a shutdown')


def not_dumpable() -> tuple:
    """Mark this process not dumpable (no core, `/proc` of it closed to the user's other processes), unless
    the development switch is set. (marked, error): whether it is marked, and the errno of a `prctl` that
    failed, or 0."""
    libc = ctypes.CDLL(None, use_errno=True)
    error = 0
    if os.environ.get('TUREEN_DAEMON_DUMPABLE') != '1' and libc.prctl(PR_SET_DUMPABLE, 0, 0, 0, 0) != 0:
        error = ctypes.get_errno()
    return libc.prctl(PR_GET_DUMPABLE, 0, 0, 0, 0) == 0, error


def _journal() -> bool:
    """Whether standard error is the journal: systemd names its stream in `JOURNAL_STREAM`."""
    try:
        device, inode = (int(part) for part in os.environ.get('JOURNAL_STREAM', '').split(':'))
        found = os.fstat(2)
    except (ValueError, OSError):
        return False
    return (found.st_dev, found.st_ino) == (device, inode)


class _PrivateLog(logging.handlers.RotatingFileHandler):
    """A rotating log whose every file is made mode 600, whatever the umask."""

    def _open(self):
        fd = os.open(self.baseFilename, os.O_WRONLY | os.O_CREAT | os.O_APPEND | os.O_CLOEXEC, 0o600)
        os.fchmod(fd, 0o600)
        return os.fdopen(fd, 'a', encoding=self.encoding, errors=self.errors)


def start_logging(data: str) -> Optional[str]:
    """Log to the journal, or to a file of a few MiB in the data folder, mode 600. Returns the file's path."""
    root = logging.getLogger()
    root.setLevel(logging.INFO)
    path = None
    if _journal():
        handler: logging.Handler = logging.StreamHandler(sys.stderr)
        handler.setFormatter(logging.Formatter('%(levelname)s %(name)s: %(message)s'))
    else:
        path = os.path.join(data, LOG_FILE)
        handler = _PrivateLog(path, maxBytes=LOG_BYTES, backupCount=LOG_KEPT, encoding='utf-8')
        handler.setFormatter(logging.Formatter('%(asctime)s %(process)d %(levelname)s %(name)s: %(message)s'))
    root.addHandler(handler)

    def unhandled(kind, value, trace):
        log.critical('Unhandled exception', exc_info=(kind, value, trace))
    sys.excepthook = unhandled
    threading.excepthook = lambda args: log.critical(
        'Unhandled exception in thread %s', args.thread.name if args.thread else '?',
        exc_info=(args.exc_type, args.exc_value, args.exc_traceback))  # type: ignore[arg-type]
    return path


def passed_socket(path: str) -> Optional[socket.socket]:
    """The socket systemd handed this process, if it did: `LISTEN_PID` names this process and `LISTEN_FDS`
    one descriptor, a Unix stream socket that listens. The variables are removed, so nothing started later
    takes them for its own. A socket bound elsewhere than `path` is refused (ValueError)."""
    pid, count = os.environ.pop('LISTEN_PID', ''), os.environ.pop('LISTEN_FDS', '')
    os.environ.pop('LISTEN_FDNAMES', None)
    if pid != str(os.getpid()) or not count:
        return None
    if count != '1':
        raise ValueError(f'systemd handed {count} sockets; the daemon takes one')
    os.set_inheritable(SD_LISTEN_FDS_START, False)
    found = socket.socket(fileno=SD_LISTEN_FDS_START)
    if (found.family != socket.AF_UNIX or found.type != socket.SOCK_STREAM
            or not found.getsockopt(socket.SOL_SOCKET, socket.SO_ACCEPTCONN)):
        found.detach()
        raise ValueError('The socket handed to the daemon is not a listening Unix stream socket')
    if found.getsockname() != path:
        name = found.getsockname()
        found.detach()
        raise ValueError(f'The socket handed to the daemon is {name}, not {path}')
    return found


def listened_on(path: str, table: str = '/proc/net/unix') -> bool:
    """Whether some process listens on the socket at `path` (`/proc/net/unix`), found without connecting, which
    would start whatever systemd holds there. A table that cannot be read says yes: the socket is then left."""
    try:
        with open(table, encoding='utf-8', errors='replace') as file:
            lines = file.read().splitlines()[1:]
    except OSError:
        return True
    for line in lines:
        fields = line.split(None, 7)
        try:
            listens = int(fields[3], 16) & 0x10000
        except (IndexError, ValueError):
            continue
        if len(fields) == 8 and fields[7] == path and listens:
            return True
    return False


class Life:
    """When the daemon has nothing left to do. `attach` counts a client in (False once it is ending), as `who` it
    is (its kind and version), `leave` out; `watch` returns why it ends: the grace passed with nobody attached, or the
    runs it finished alone. `waits(alone)`, given the seconds nobody has been attached, says an open question keeps it
    meanwhile. `end_if(held)` ends it only when `held(clients)`, called with the clients counted by who they are,
    finds nothing in the way: one decision, which no client attaching can come between."""

    def __init__(self, idle: Callable[[], bool], grace: float, look: float = LOOK_SECONDS,
                 waits: Callable[[float], bool] = lambda alone: False):
        self.idle, self.grace, self.look, self.waits = idle, grace, look, waits
        # Called once a client has attached or left, outside the lock: the HTTP listener looks again (`mcp.http.Door`).
        self.changed: Callable[[], None] = lambda: None
        self.attached = 0
        self.clients: Counter = Counter()
        self.ending = False
        self._cond = threading.Condition()

    def attach(self, who: tuple = ('', '')) -> bool:
        with self._cond:
            if self.ending:
                return False
            self.attached += 1
            self.clients[who] += 1
            self._cond.notify_all()
        self.changed()
        return True

    def leave(self, who: tuple = ('', '')):
        with self._cond:
            self.attached -= 1
            self.clients[who] -= 1
            self._cond.notify_all()
        self.changed()

    def end(self):
        """End now: no client is taken from here on."""
        with self._cond:
            self.ending = True
            self._cond.notify_all()

    def end_if(self, held: Callable[[dict], Optional[dict]]) -> Optional[dict]:
        """End now, as `end`, unless `held({(kind, version): clients})` says what is in the way, which is returned.
        Already ending: nothing is asked. Clients wait to attach meanwhile, and the watch does not look."""
        with self._cond:
            if not self.ending:
                found = held({who: count for who, count in self.clients.items() if count > 0})
                if found is not None:
                    return found
                self.ending = True
                self._cond.notify_all()
            return None

    def watch(self) -> str:
        alone_since: Optional[float] = time.monotonic()
        worked = False
        with self._cond:
            while not self.ending:
                if self.attached:
                    alone_since, worked = None, False
                    self._cond.wait()
                    continue
                now = time.monotonic()
                if alone_since is None:
                    alone_since = now
                if not self.idle():
                    worked = True
                elif self.waits(now - alone_since):
                    pass  # an open question keeps it: at its expiry the run carries on, and is finished first
                elif worked:
                    self.ending = True
                    return 'runs finished'
                elif now - alone_since >= self.grace:
                    self.ending = True
                    return 'grace'
                self._cond.wait(self.look)
            return 'stopped'


class Counted(Service):
    """A service whose unmarked clients are counted by `life` from `initialize` on, and which refuses every
    client once it is ending. A marked connection (something the daemon started) is served but not counted:
    it cannot keep the daemon alive, and is closed with the rest when it stops. The result of `initialize`
    names the data folder served (`dataFolder`), for a client to check it reached its own, and the daemon's stamp
    (`build`) where it has one. A bridge (`bridge`, an MCP
    connection) is counted and refused the same way, from its opening line on (not from its first request) until it
    closes, unless marked; its answer names the data folder too, and its lines go to the inner service's MCP side."""

    def __init__(self, inner: Service, life: Life, folder: dict, version: str = '', build: Optional[str] = None):
        self.inner, self.life, self.folder, self.version, self.build = inner, life, folder, version, build
        self.methods = inner.methods
        self._lock = threading.Lock()
        self._told: dict = {}  # each attached connection's `notify`, for `tell`

    def counts(self, caller: Caller) -> bool:
        """Whether `caller` keeps the daemon: not marked, and no window of another version, which takes this daemon
        over or leaves as it learns the version, and must not hold its grace back."""
        return not caller.marked and not (caller.kind == 'window' and self.version and caller.version != self.version)

    def initialize(self, params, marked: bool, pid: int) -> tuple:
        caller, result = self.inner.initialize(params, marked, pid)
        if not self.life.attach((caller.kind, caller.version)) if self.counts(caller) else self.life.ending:
            raise UnsupportedOperationError('The engine is stopping', {'reason': attach.STOPPING})
        return caller, {**result, 'dataFolder': self.folder, **({'build': self.build} if self.build else {})}

    def bridge(self, opening: dict, marked: bool, pid: int) -> tuple:
        """A bridge (`tureen mcp`) is counted as `initialize` counts a client, as kind `mcp`, until its connection
        closes; it is told nothing (`tell` does not reach it)."""
        caller, result, ends = self.inner.bridge(opening, marked, pid)
        counted = self.counts(caller)
        if not self.life.attach((caller.kind, caller.version)) if counted else self.life.ending:
            raise UnsupportedOperationError('The engine is stopping', {'reason': attach.STOPPING})

        def detach():
            try:
                if ends is not None:
                    ends()
            finally:
                if counted:
                    self.life.leave((caller.kind, caller.version))
        return caller, {**result, 'dataFolder': self.folder}, detach

    def mcp(self, caller: Caller, send):
        return self.inner.mcp(caller, send)

    def attached(self, caller: Caller, notify, close):
        try:
            ends = self.inner.attached(caller, notify, close)
        except Exception:
            log.exception('A connection could not be attached')
            ends = None
        key = object()
        with self._lock:
            self._told[key] = notify

        def detach():
            with self._lock:
                self._told.pop(key, None)
            try:
                if ends is not None:
                    ends()
            finally:
                if self.counts(caller):
                    self.life.leave((caller.kind, caller.version))
        return detach

    def tell(self, method: str, params: dict):
        """Send a notice to every connection attached, marked ones too."""
        with self._lock:
            told = list(self._told.values())
        for notify in told:
            notify(method, params)


def _write_record(path: str, found: Optional[dict]):
    """Write a small JSON object for a client to read (`attach.read_record`), mode 600 and replaced whole; None
    removes it."""
    try:
        if found is None:
            os.unlink(path)
            return
        temporary = path + '.new'
        descriptor = os.open(temporary, os.O_WRONLY | os.O_CREAT | os.O_TRUNC | os.O_NOFOLLOW | os.O_CLOEXEC, 0o600)
        with os.fdopen(descriptor, 'w', encoding='utf-8') as file:
            json.dump(found, file)
        os.replace(temporary, path)
    except FileNotFoundError:
        pass
    except OSError:
        log.warning('%s was not written', path, exc_info=True)


def record_failure(data: str, error: Optional[BaseException]):
    """Say why the engine could not open, for the window that started this daemon (`attach.read_failure`): what
    the window said when it opened the stores itself. None removes what an earlier start said."""
    _write_record(attach.failure_path(data), None if error is None else {
        'message': str(error) or type(error).__name__, 'backupPath': getattr(error, 'backup_path', None)})


def record_status(data: str, message: Optional[str]):
    """Say what the engine opening does (`attach.read_status`), as the window said it when it opened the stores
    itself; None once it is open, or could not open."""
    _write_record(attach.status_path(data), None if message is None else {'message': message})


def _refuse(message: str, code: int) -> int:
    print(message, file=sys.stderr, flush=True)
    if logging.getLogger().handlers:
        log.warning('Refused: %s', message)
    return code


def _lock_patiently(lock: locks.Lock) -> bool:
    end = time.monotonic() + LOCK_PATIENCE
    while not lock.take():
        if time.monotonic() >= end:
            return False
        time.sleep(0.02)
    return True


def parse(argv) -> argparse.Namespace:
    parser = argparse.ArgumentParser(prog='tureen daemon')
    parser.add_argument('--data', help='the data folder (default: as the window finds it)')
    parser.add_argument('--runtime', help='the folder of the socket and its lock (default: from XDG_RUNTIME_DIR, '
                                          'else /run/user/UID)')
    parser.add_argument('--grace', type=float, default=GRACE_SECONDS,
                        help='seconds to stay with no client attached (default: %(default)s)')
    return parser.parse_args(argv)


def main(argv, version: str, kinds=None, methods: Optional[Callable] = None,
         reap_seconds: float = reaper.REAP_SECONDS) -> int:
    """Run the daemon; its exit code. `kinds` are the runtime's (the application's by default); `methods(daemon)`
    gives calls to add to the table, for tests."""
    marked, error = not_dumpable()
    try:
        options = parse(argv)
    except SystemExit as exit_:
        return USAGE if exit_.code else OK
    try:
        runtime_folder = options.runtime or attach.runtime_folder()
    except attach.NoRuntimeFolder as missing:
        return _refuse(no_runtime_folder(missing), NO_RUNTIME_FOLDER)
    data = os.path.abspath(options.data or attach.data_folder())
    runtime_folder = os.path.abspath(runtime_folder)
    try:
        check_path(attach.socket_path(runtime_folder))
    except ValueError as refused:
        return _refuse(str(refused), FAILED)
    daemon = Daemon(runtime_folder, data, version, options.grace, kinds, reap_seconds)
    daemon.dumpable, daemon.dumpable_error = not marked, error
    return daemon.run(methods)


def _signal_add(priority, number, handler, *data):
    """GLib's watch on a Unix signal, under either of the two names it has had.

    A newer GLib has it in `GLibUnix`, and there `GLib.unix_signal_add` is deprecated or, under an older PyGObject
    beside a newer GLib, absent; an older GLib has only the latter.
    """
    import gi
    try:
        gi.require_version('GLibUnix', '2.0')
        from gi.repository import GLibUnix
        add = GLibUnix.signal_add
    except (ValueError, ImportError, AttributeError):
        from gi.repository import GLib
        add = GLib.unix_signal_add
    return add(priority, number, handler, *data)


class Daemon:
    """One daemon's life; see the module's text."""

    def __init__(self, runtime_folder: str, data: str, version: str, grace: float, kinds, reap_seconds: float):
        self.runtime_folder, self.data, self.version = runtime_folder, data, version
        self.build = attach.BUILD
        self.path = attach.socket_path(runtime_folder)
        self.grace, self.kinds, self.reap_seconds = grace, kinds, reap_seconds
        self.dumpable = False
        self.dumpable_error = 0
        self.adopts = False
        self.log_path: Optional[str] = None
        self.runtime: Optional[Runtime] = None
        self.server: Optional[Server] = None
        self.counted: Optional[Counted] = None
        self.life: Optional[Life] = None
        self.notices: Optional[notifications.Notices] = None
        self.door: Optional[mcp_http.Door] = None
        self.http_token: Optional[HttpToken] = None
        self.reaper: Optional[reaper.Reaper] = None
        self.servers: Optional[mcp_client.Servers] = None
        self.passed = False
        self._stopping = threading.Lock()
        self._containing = threading.Lock()  # one decision of the mode of commands at a time (`_contain`)
        self._stopped = False
        self._held_since: Optional[float] = None
        self._retried = 0.0
        self.code = OK  # what a clean stop exits with: `TAKEN_OVER` after a take-over

    def run(self, methods=None) -> int:
        from gi.repository import GLib
        for number in (signal.SIGTERM, signal.SIGINT):
            _signal_add(GLib.PRIORITY_HIGH, number, self._signalled, number)
        try:
            own_folder(self.path)
        except OSError as error:
            return _refuse(str(error), FAILED)
        lock = locks.Lock(attach.lock_path(self.runtime_folder))
        if not _lock_patiently(lock):
            return _refuse(_('A Tureen daemon is already running for {0}.').format(self.runtime_folder), RUNNING)
        try:
            return self._locked(methods)
        finally:
            lock.release()

    def _locked(self, methods) -> int:
        """With the lock beside the socket: what is said before the log is open goes to standard error."""
        try:
            listening = passed_socket(self.path)
        except (ValueError, OSError) as error:
            return _refuse(f'The socket handed to the daemon cannot be served: {error}', FAILED)
        self.passed = listening is not None
        if listening is None and self._socket_in_use():
            return _refuse(_('Something else is listening on {0}.').format(self.path), SOCKET_IN_USE)
        data_lock = locks.data_lock(self.data)
        if not data_lock.take():
            return _refuse(str(locks.FolderInUse(self.data)), DATA_IN_USE)
        # What an earlier start said is not this one's.
        record_failure(self.data, None)
        record_status(self.data, None)
        try:
            self.log_path = start_logging(self.data)
            log.info('Tureen %s daemon %s starting for %s', self.version, os.getpid(), self.data)
            if self.dumpable_error:
                log.warning('The daemon could not make itself not dumpable: %s', os.strerror(self.dumpable_error))
            log.info('The daemon is %s', 'dumpable' if self.dumpable else 'not dumpable')
            return self._serve(methods, listening, data_lock)
        finally:
            data_lock.release()

    def _serve(self, methods, listening, data_lock) -> int:
        from .runtime import APP_KINDS, Runtime
        self.runtime = runtime = Runtime(self.data, kinds=APP_KINDS if self.kinds is None else self.kinds,
                                         lock=data_lock, progress=lambda message: record_status(self.data, message))
        try:
            try:
                runtime.start()
            except Exception as error:
                log.exception('The engine could not be opened')
                record_failure(self.data, error)
                return FAILED
            finally:
                record_status(self.data, None)
            runtime.delete_single_responses()  # what a crash left of a tab of single responses
            runtime.delete_quick_sessions()  # and of the quick ask's
            try:
                runtime.engine.delete_unkept()  # and of a command's session not to be kept (`--no-log`)
            except Exception:
                log.exception('The sessions not to be kept could not be read')
            self.adopts = peer.adopt_orphans()
            self.reaper = reaper.Reaper(self.reap_seconds).start()
            self._contain()
            engine = runtime.engine
            self.servers = mcp_client.Servers(self.data, runtime.context.credentials, self.version,
                                              start_seconds=self._start_seconds, moved=runtime.engine.server_moved,
                                              keep=runtime.engine.keep_server_tools, remember=self._remember_form,
                                              signed=self._keep_sign_in,
                                              sandbox=lambda: engine.server_containment)
            runtime.context.outside_tools.attach(self.servers)
            self.life = Life(self._idle, self.grace, waits=runtime.engine.held_by_questions)
            life = self.life
            self.notices = notifications.Notices(runtime.engine, notifications.Sender(NOTIFY_BUS),
                                                 alone=lambda: life.attached == 0).start()
            runtime.engine.notifier = self.notify_waiting
            runtime.engine.teller = self.can_notify
            runtime.engine.messenger = self.notices.message
            runtime.engine.version = self.version
            service = EngineService(runtime.engine, f'unix:{self.path}', self.version)
            folder = attach.folder_identity(self.data)
            assert folder is not None, 'the data lock is held'
            self.counted = Counted(service, self.life, folder, self.version, self.build)
            self.server = Server(self.path, self.counted, listening=listening, run_of=reaper.run_of)
            service.methods.add(Method(attach.EXIT, WRITE, self.exit_asked))
            # MCP over HTTP's token: the keyring's, held in memory, unless a test gave its own.
            if HTTP_TOKEN is None:
                self.http_token = HttpToken(runtime.context.credentials, self.token_changed)
            service.methods.add(Method(attach.HTTP, READ, self.http_state))
            service.methods.add(Method(attach.HTTP_TOKEN, READ, self.token_asked))
            service.methods.add(Method(attach.NEW_HTTP_TOKEN, WRITE, self.new_token))
            for method in (methods(self) if methods is not None else ()):
                service.methods.add(method)
            try:
                self.server.start()
            except OSError:
                log.exception('The socket could not be bound')
                return FAILED
            log.info('Serving %s%s', self.path, ' (handed by systemd)' if self.passed else '')
            # MCP over HTTP, open while a client is attached and the settings and a token allow it.
            # What pokes it is in place before it first looks, so that no attach nor change falls between.
            token, load = HTTP_TOKEN, None
            if self.http_token is not None:
                token, load = self.http_token.value, self.http_token.load
            assert token is not None
            self.door = mcp_http.Door(service, token, lambda: life.attached > 0, load)
            counted = self.counted
            self.door.changed = lambda state: counted.tell(attach.HTTP_CHANGED, own.result(attach.HTTP, state))
            life.changed = self.door.poke
            runtime.engine.listen_changes(self._settings_changed)
            self.door.start()
            runtime.engine.start_sweeping()  # the activity's sweep, on the engine's timer: now, then once a day
            threading.Thread(target=self._watch, name='TureenDaemonLife', daemon=True).start()
            try:
                runtime.run()
            except Exception:
                log.exception('The engine did not stop cleanly')
                return FAILED
            log.info('Stopped')
            return self.code
        finally:
            if self.door is not None:
                self.door.stop()
            if self.server is not None:
                self.server.stop()
            if self.servers is not None:
                self.servers.end_all()
            if not runtime.stopped:
                try:
                    runtime.stop()
                except Exception:
                    log.exception('The engine did not stop cleanly')
            if self.notices is not None:
                self.notices.close()
            if self.reaper is not None:
                self.reaper.stop()
            if flatpak.in_flatpak():
                from .tools import host, portal
                portal.close()
                host.close()

    def _idle(self) -> bool:
        """Whether the engine has nothing in progress, its store's writes included (see the module)."""
        assert self.runtime is not None
        writer = self.runtime.context.storage.writer
        if writer.error is None and writer.idle:
            self._held_since = None
            return self.runtime.engine.idle
        now = time.monotonic()
        if self._held_since is None:
            self._held_since = self._retried = now
        if writer.error is not None and now - self._retried >= WRITES_RETRY_SECONDS:
            self._retried = now
            log.info('Trying again the writes held: %s', writer.error)
            writer.retry()
        if now - self._held_since < WRITES_HELD_SECONDS:
            return False
        log.error('Exiting with %d writes of the store not made, held %.0f s with no client attached: %s',
                  writer.waiting, now - self._held_since, writer.error or 'still writing')
        return True

    def _start_seconds(self) -> float:
        """`mcp_client.start_seconds` as the settings say now."""
        assert self.runtime is not None
        try:
            found = self.runtime.engine.get_settings({'keys': [MCP_START_SECONDS]})['values'][MCP_START_SECONDS]
            return float(found['value'])
        except Exception:
            log.exception('The setting %s could not be read; %s s it is', MCP_START_SECONDS,
                          mcp_client.START_SECONDS)
            return mcp_client.START_SECONDS

    def _contain(self):
        """Decide the mode the agent's commands are in, as `agent.contain` says now, and keep it on the engine. One at
        a time (`_containing`), so that the start and every change of the setting are decided in turn; the setting is
        read again, under the lock, just before the mode is kept, and decided again if it changed meanwhile, so the
        mode kept is that of the setting's last value. Reading the setting here, on a thread of its own, is safe: the
        store gives each thread its own connection to the database (`Connections.connection`), and a read in WAL mode
        neither waits for the writer nor is seen half-written."""
        assert self.runtime is not None
        engine = self.runtime.engine
        with self._containing:
            enabled = self._contain_enabled(engine)
            for _try in range(3):
                try:
                    found = contain.decide(enabled, own=paths.own_folders(data=self.data),
                                           workspaces=os.path.join(self.data, paths.WORKSPACES))
                except Exception:
                    log.exception('Whether commands can be contained could not be found out')
                    return
                now = self._contain_enabled(engine)
                if now == enabled:
                    break
                enabled = now
            else:
                log.warning('The setting %s kept changing while the mode of commands was decided; the last decision '
                            'is kept', CONTAIN)
            engine.mode_decided(found)
            log.info('Commands: %s%s%s (%s)', found.mode, f', {found.cause}' if found.cause else '',
                     f': {found.detail}' if found.detail else '',
                     'the Flatpak\'s sandbox' if found.kind == contain.FLATPAK_SANDBOX
                     else f'this computer\'s sandbox, from the Flatpak, Landlock ABI {found.landlock}, {found.facts}'
                     if found.kind == contain.HOST else f'Landlock ABI {found.landlock}')
            engine.server_containment = self._server_check(found, engine.server_containment)

    def _server_check(self, found, known):
        """Whether stdio MCP servers may run in a sandbox (WP-188): the check just made for commands, or, where
        `agent.contain` is off and none was made, one made for servers alone, once; in the Flatpak, none (CF4)."""
        if found.kind in (contain.FLATPAK_SANDBOX, contain.HOST):
            return contain.check()
        if found.cause != contain.SWITCHED_OFF:
            return found
        if known is not None and known.cause != contain.SWITCHED_OFF:
            return known
        try:
            checked = contain.check(own=paths.own_folders(data=self.data))
        except Exception:
            log.exception('Whether servers can be contained could not be found out')
            return None
        log.info('Servers: %s%s%s', checked.mode, f', {checked.cause}' if checked.cause else '',
                 f': {checked.detail}' if checked.detail else '')
        return checked

    @staticmethod
    def _contain_enabled(engine) -> bool:
        try:
            return engine.get_settings({'keys': [CONTAIN]})['values'][CONTAIN]['value'] is not False
        except Exception:
            log.exception('The setting %s could not be read; commands are contained where they can be', CONTAIN)
            return True

    def _remember_form(self, server_id: str, revision: str):
        """Remember the protocol revision a server answered in (C57), on the writer."""
        assert self.runtime is not None
        store = self.runtime.engine.server_store
        self.runtime.engine.write(lambda: store.remember_form(server_id, revision))

    def _keep_sign_in(self, server_id: str, url: str, state: dict):
        """Keep how the sign-in to a server is with its row (WP-357), on the writer."""
        assert self.runtime is not None
        store = self.runtime.engine.server_store
        self.runtime.engine.write(lambda: store.keep_sign_in(server_id, url, state))

    def _socket_in_use(self) -> bool:
        """With the lock held, a socket file left at the path is stale and removed, unless something listens on
        it (systemd's socket, or a process that is no daemon of this folder), or that cannot be known."""
        try:
            found = os.lstat(self.path)
        except FileNotFoundError:
            return False
        if not stat.S_ISSOCK(found.st_mode) or listened_on(self.path):
            return True
        os.unlink(self.path)
        return False

    def _watch(self):
        assert self.life is not None
        why = self.life.watch()
        if why == 'runs finished':
            self.finished_alone()
        if why != 'stopped':
            log.info('Exiting: %s', why)
            from gi.repository import GLib
            GLib.idle_add(self.stop)

    def notify_waiting(self, task_id: str) -> bool:
        """Tell a person that run `task_id` waits for an answer when no client that may answer it is attached (PM7):
        True when a notification reached a notification service, now or for this question before. The engine asks it
        as the question is asked and again each time a connection closes while it is open (`Engine.reachable`), and
        closes the question at once, unanswered, when it says False: no service, notifications switched off
        (`notify.approval`), or a command's run that no window answers. Waits on the notifications' own thread, a few
        seconds at most (`notifications.TOLD_SECONDS`)."""
        return self.notices is not None and self.notices.waiting(task_id)

    def _settings_changed(self, item: dict):
        """A change of the settings: MCP over HTTP looks again when it is one of its own; the mode of commands is
        decided again when `agent.contain` changes."""
        keys = (item.get('params') or {}).get('keys') or ()
        if item.get('method') != own.SETTINGS_CHANGED:
            return
        if {MCP_HTTP, MCP_HTTP_PORT} & set(keys) and self.door is not None:
            self.door.poke()
        if CONTAIN in keys and self.runtime is not None:
            threading.Thread(target=self._contain, name='TureenContain', daemon=True).start()

    def token_changed(self):
        """MCP over HTTP's token was made, changed or dropped, or the keyring found otherwise (`HttpToken`): the
        listener looks again, opening once there is one and closing when there is none."""
        if self.door is not None:
            self.door.poke()

    @staticmethod
    def _window_only(caller: Caller):
        """The token is the window's alone to see and renew: never a command's, an MCP client's (which has no engine
        call at all), nor a window's the daemon's own runs started."""
        if caller.kind != 'window' or caller.marked:
            raise ClientNotPermittedError('Only the window may make this call')

    def token_asked(self, caller: Caller, params) -> dict:
        """`daemon/httpToken` (`attach.HTTP_TOKEN`), the window's alone: `{token, keyring}`, the token held (read
        from the keyring if it has not been; none made) or None, and what the keyring was found to be."""
        self._window_only(caller)
        own.params(attach.HTTP_TOKEN, params)
        if self.http_token is None:
            given = HTTP_TOKEN() if HTTP_TOKEN is not None else None
            return own.result(attach.HTTP_TOKEN, {'token': given, 'keyring': 'available'})
        self.http_token.load(make_one=False)
        return own.result(attach.HTTP_TOKEN, {'token': self.http_token.value(), 'keyring': self.http_token.keyring})

    def new_token(self, caller: Caller, params) -> dict:
        """`daemon/newHttpToken` (`attach.NEW_HTTP_TOKEN`), the window's alone: a new token made and kept in the
        keyring in place of the old, which the listener refuses from its next request; `{token}`. Refused, the old
        kept, when the keyring could not keep it."""
        self._window_only(caller)
        own.params(attach.NEW_HTTP_TOKEN, params)
        if self.http_token is None:
            raise UnsupportedOperationError('This daemon was given its token: no new one is made')
        try:
            made = self.http_token.renew()
        except CredentialError:
            if self.http_token.keyring == 'absent':
                raise CredentialRefusedError(_('No keyring could be reached, so a new token could not be kept.')) \
                    from None
            raise CredentialRefusedError(_('The keyring is locked, so a new token could not be kept. Unlock it and '
                                           'try again.')) from None
        return own.result(attach.NEW_HTTP_TOKEN, {'token': made})

    def http_state(self, _caller: Caller, params) -> dict:
        """`daemon/http` (`attach.HTTP`): how MCP over HTTP is (`mcp.http.Door.state`): `state`, one of
        `mcp.http.STATES` (off, unused: no client attached, noToken, keyringLocked, noKeyring, open, portInUse, failed
        with its `message`), and
        the `port` the settings name; for Preferences to say (WP-140)."""
        own.params(attach.HTTP, params)
        found = self.door.state() if self.door is not None else {'state': mcp_http.OFF, 'port': None}
        return own.result(attach.HTTP, found)

    def can_notify(self) -> bool:
        """Whether a person could be told by a notification now that a run waits, before anything is asked
        (`Engine.teller`): a notification service on the bus and `notify.approval` on. With no window attached, an
        outside client's call that would ask has somebody to ask by it, and is otherwise refused at once (WP-136)."""
        return self.notices is not None and self.notices.can_tell()

    def finished_alone(self):
        """The runs in progress when the last client left have finished: each of a window's is told of (PM7), once,
        if it was not as it finished."""
        log.info('The runs in progress finished with no client attached')
        if self.notices is not None:
            self.notices.finished_alone()

    def exit_asked(self, caller: Caller, params) -> dict:
        """`daemon/exit` (`attach.EXIT`): a later version, or another build of this one, takes this daemon over. Refused
        to an earlier version, to the same one unless both stamps are there and differ, and to one that cannot be ordered
        against this one; answered again while it goes. A window is granted
        it whatever runs (C41). A command only when nothing is in use (`in_use`): it never interrupts anything."""
        if caller.kind not in attach.TAKERS:
            raise ClientNotPermittedError('Only the window or a command may make this call')
        found = own.params(attach.EXIT, params)
        asked = found['version']
        build = found.get('build')
        rebuilt = asked == self.version and build is not None and self.build is not None and build != self.build
        if not rebuilt and attach.compare_versions(asked, self.version) != 1:
            raise UnsupportedOperationError(f'Tureen {asked} does not take over Tureen {self.version}: only a later '
                                            'version or another build does',
                                            {'reason': attach.NOT_LATER, 'version': self.version})
        assert self.runtime is not None and self.life is not None
        if caller.kind == 'command':
            asker = (caller.kind, caller.version) if rebuilt else None
            held = self.life.end_if(lambda counted: self.in_use(counted, asker))
            if held is not None:
                log.info('Tureen %s (%s, a command) may not take this daemon over: %s', asked, caller.name,
                         ', '.join(held['held']))
                raise UnsupportedOperationError(f'Tureen {self.version} is in use: {", ".join(held["held"])}',
                                                {'reason': attach.IN_USE, 'version': self.version, **held})
        working = 0
        try:
            for state in (rec.WORKING, rec.SUBMITTED):
                working += self.runtime.engine.list_tasks({'status': state, 'pageSize': 1})['totalSize']
        except Exception:
            log.exception('The runs in progress could not be counted')
        if rebuilt:
            log.info('Another build of Tureen %s (%s) takes this daemon over: exiting, %d runs in progress. Its build is '
                     '%s, this one %s', asked, caller.name, working, build, self.build)
        else:
            log.info('Tureen %s (%s) takes this daemon over: exiting, %d runs in progress', asked, caller.name, working)
        from gi.repository import GLib
        GLib.idle_add(self.stop, asked, False, rebuilt)
        return {'exiting': True, 'version': self.version, 'working': working}

    def in_use(self, counted: dict, asker: Optional[tuple] = None) -> Optional[dict]:
        """What keeps a command from taking this daemon over, given the clients counted (`{(kind, version): n}`):
        `{held, clients}`, `held` naming each of `attach.HELD` that holds and `clients` the others attached by kind,
        or None. A command of a later version is no other client: it is the asker, or another that asks too. A command
        of another build gives `asker`, who it is among the clients: it alone is no other client, since a second command
        of its build that was refused goes on working with this daemon. Called
        by `Life.end_if`, so no client attaches meanwhile; with no other attached, no run can start, and a run or a
        job the engine has from before is found here: a run by its stored state, a job by the engine's list."""
        assert self.runtime is not None
        engine = self.runtime.engine
        clients: Counter = Counter()
        for (kind, version), count in counted.items():
            if asker is not None:
                count -= (kind, version) == asker
                if count:
                    clients[kind] += count
            elif not (kind == 'command' and attach.compare_versions(version, self.version) == 1):
                clients[kind] += count
        held = []
        if clients:
            held.append(attach.CLIENTS)
        try:
            stored = {state: engine.list_tasks({'status': state, 'pageSize': 1})['totalSize']
                      for state in (rec.WORKING, rec.SUBMITTED, *rec.WAITING)}
            jobs = sum(1 for job in engine.list_jobs()['jobs'] if job['state'] in own.JOB_STATES[:2])  # queued, working
        except Exception:
            log.exception('What is in progress could not be read: a command does not take this daemon over')
            stored, jobs = {rec.WORKING: 1}, 0
        if stored[rec.WORKING] or stored.get(rec.SUBMITTED):
            held.append(attach.WORKING)
        if any(stored.get(state) for state in rec.WAITING):
            held.append(attach.WAITING)
        if jobs:
            held.append(attach.JOBS)
        return {'held': held, 'clients': dict(clients)} if held else None

    def _signalled(self, number) -> bool:
        """Kept for every signal after the first, which the stop already under way covers. The working runs are
        closed as interrupted by the service's end (`ended_words`), as at a logout or a shutdown."""
        log.info('Stopping on signal %s', number)
        self.stop(ended=True)
        return True

    def stop(self, later: Optional[str] = None, ended: bool = False, rebuilt: bool = False) -> bool:
        """On the main loop: take no client, close the working runs, close every connection, remove the socket,
        and end the loop, after which the runtime closes. Ends the process if all that takes too long. With
        `later`, the version taking this daemon over: every connection is told first, and the working runs are
        closed as interrupted by the update, or with `rebuilt` by another build of that version. `ended`, the daemon
        told to end (SIGTERM, SIGINT): they are closed as
        interrupted by that (`ended_words`). Otherwise, its own decision with nobody attached, they are cancelled."""
        with self._stopping:
            if self._stopped:
                return False
            self._stopped = True
        watchdog = threading.Timer(STOP_DEADLINE, self._stuck)
        watchdog.daemon = True
        watchdog.start()
        if self.life is not None:
            self.life.end()
        if self.door is not None:
            self.door.stop()  # its calls stopped before the engine's runs are closed
        ending = None
        if self.servers is not None:
            ending = threading.Thread(target=self.servers.end_all, name='TureenMcpServersEnding', daemon=True)
            ending.start()  # beside the engine's stop
        interrupted = ended_words() if ended else None
        if ended and self.notices is not None:
            self.notices.hush()  # no notice of the runs closed as the session goes away (WP-237)
        if later is not None:
            self.code = TAKEN_OVER
            interrupted = (_('Interrupted by another build of Tureen {0}') if rebuilt
                           else _('Interrupted by the update to Tureen {0}')).format(later)
            if self.counted is not None:
                self.counted.tell(attach.EXITING, {'reason': attach.UPDATE, 'version': later})
        if self.runtime is not None and not self.runtime.stopped:
            try:
                self.runtime.engine.stop(interrupted=interrupted)
            except RuntimeError:
                pass  # not started: there is nothing to stop
            except Exception:
                log.exception('The engine could not be stopped')
        if self.server is not None:
            self.server.stop()
        if ending is not None:
            ending.join(SERVERS_SECONDS)
        if self.runtime is not None:
            self.runtime.quit()
        return False

    def _stuck(self):
        try:
            log.error('The daemon did not stop in %s s and ends now', STOP_DEADLINE)
            logging.shutdown()
        finally:
            os._exit(FAILED)
