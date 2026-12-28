"""Where the daemon is found, and attaching to it: the client's half of starting on demand (process model, PM4).

The socket's folder is the discovery: `$XDG_RUNTIME_DIR/tureen/` natively, `$XDG_RUNTIME_DIR/app/<app id>/`
in the Flatpak, which every instance of the app shares (D10). With `XDG_RUNTIME_DIR` unset, as from cron, the
user's `/run/user/<uid>` is used when it is theirs alone (D11), so such a command reaches the daemon the desktop
uses. The data folder is the one the window opens, `$XDG_DATA_HOME/tureen` or `~/.local/share/tureen`, which GLib
gives the window; each data folder has its own daemon. With no runtime folder there is no daemon to reach or
start, and nothing here falls back to `/tmp`.

`attach` follows the lock (PM4): a client that connects is attached; one that cannot, and finds the lock
held, waits for the engine that is starting; one that cannot, and could take the lock, starts the daemon
detached and waits for it to answer. Two clients that start one each end with one daemon, since the second
daemon finds the lock held and exits, and both attach to the first. The daemon is started in a session of its
own, with nothing of the client's but its environment: no input or output (a client never waits for the end
of a pipe the daemon holds, D8 and D10), no other descriptor, and the root folder as its working folder.
"""
import errno
import json
import os
import pwd
import re
import stat
import subprocess
import sys
import threading
import time
from gettext import gettext as _
from typing import Any, Callable, Mapping, Optional, Sequence

from . import lock as locks
from .connection import CONNECT_SECONDS, Connection, ConnectionClosed
from .server import INITIALIZE
from .errors import ClientNotPermittedError, EngineError, UnsupportedOperationError

APP_ID = 'io.github.jackrabbithanna.Tureen'
# Where the system makes each user's runtime folder for a login (`/run/user/<uid>`), looked in when
# `XDG_RUNTIME_DIR` is not set (D11, decided on 2026-12-01). Tests name a folder of their own.
RUN_USER = '/run/user'
SOCKET = 'tureen.sock'
LOCK = 'tureen.lock'
# What `initialize` is refused with by a daemon that is about to exit: the client tries again.
STOPPING = 'stopping'
# How long a client waits for an engine to answer, the start included (opening the stores may migrate them).
START_SECONDS = 30.0
# How long a client waits for an engine that holds the lock and is still starting (a migration of the stores).
STARTING_SECONDS = 600.0
RETRY_SECONDS = 0.05
# How many daemons one client starts before it gives up: each that found another holding the lock is one.
MOST_STARTS = 3
# The daemon's exit codes a starting client reads: another daemon holds the lock or serves the socket.
ANOTHER = (4, 6)

# The take-over by a later version (PM7, C41): the one call a window of a later version makes to an older daemon,
# and the notice that daemon then gives every connection before it closes them. Both are fixed: a daemon of any
# later release serves the call with this meaning to a window that says `initialize` in this binding's version, 1,
# which is how a release with a later binding reaches it (its versions come in the refusal of its own).
EXIT = 'daemon/exit'
EXITING = 'notifications/daemon/exiting'
# How the daemon's MCP over HTTP is (step 5, WP-139: `mcp.http.Door.state`), which any client may read.
HTTP = 'daemon/http'
# Told to every connection as that changes (WP-140), for Preferences to show.
HTTP_CHANGED = 'notifications/daemon/http'
# MCP over HTTP's token (WP-140: `mcp.http_token`), shown and made anew for the window alone, never for a command, an
# MCP client or a connection the daemon's own runs started.
HTTP_TOKEN, NEW_HTTP_TOKEN = 'daemon/httpToken', 'daemon/newHttpToken'
UPDATE = 'update'
# Who may ask: a window of a later version, or of another build of the same version (WP-383: `build`, `BUILD`), granted
# whatever is in progress (C41), and a command of either that is not marked, granted only an idle daemon (decision 7 of
# step 3). A refusal is -32004 with `{reason, version}`:
# `NOT_LATER`, or, to a command, `IN_USE` with `held`, a list of `HELD`, and `clients`, those attached by kind.
TAKERS = ('window', 'command')
NOT_LATER, IN_USE = 'notLater', 'inUse'
CLIENTS, WORKING, WAITING, JOBS = 'clients', 'working', 'waiting', 'jobs'
HELD = (CLIENTS, WORKING, WAITING, JOBS)
# How long a window waits for an older daemon to close its connections once asked: beyond the daemon's own bound on
# a stop (`daemon.STOP_DEADLINE`), after which it ends itself.
TAKE_OVER_SECONDS = 40.0
# A version: whole numbers joined by dots, and a label after them (`0.22.0`, `0.22.0-dev`).
VERSION = re.compile(r'(\d+(?:\.\d+)*)(?:[-+~][0-9A-Za-z.+~-]*)?')


# The stamp of the build this process runs: a hash of its installed sources (`tools/build_stamp.py`), read by the
# launcher as the process starts. None in a checkout, a test or a tool. Stamps have no order: two are the same build or
# they are not.
BUILD: Optional[str] = None


def another_build(answer) -> bool:
    """Whether the daemon that answered `initialize` with `answer`, of this client's own version, is another build than
    this process: both say their stamp and the two differ."""
    found = answer.get('build') if isinstance(answer, dict) else None
    return BUILD is not None and isinstance(found, str) and bool(found) and found != BUILD


def compare_versions(first, second) -> Optional[int]:
    """-1, 0 or 1 as Tureen `first` is earlier than, the same as, or later than `second`, by their numbers in order
    (a missing number is 0); None when either cannot be read, or their numbers are the same and their labels are
    not, which orders nothing."""
    if not isinstance(first, str) or not isinstance(second, str):
        return None
    if first == second:
        return 0
    found = [match for match in (VERSION.fullmatch(text) for text in (first, second)) if match is not None]
    if len(found) < 2:
        return None
    numbers = [[int(part) for part in match.group(1).split('.')] for match in found]
    width = max(len(numbers[0]), len(numbers[1]))
    one, other = (tuple(part + [0] * (width - len(part))) for part in numbers)
    if one == other:
        return None
    return 1 if one > other else -1


class OtherVersion(RuntimeError):
    """The daemon serving the data folder is another version of Tureen's, which this client (of version `mine`) does
    not take over and leaves serving: `newer` when it is later than this client's (Tureen was updated while this
    window was open), `unordered` when which is later cannot be told; else it is earlier and refused to make way."""

    def __init__(self, version: str, mine: str = ''):
        super().__init__(f'The daemon serving this data folder is Tureen {version}')
        self.version, self.mine = version, mine
        order = compare_versions(version, mine)
        self.newer, self.unordered = order == 1, order is None


class OtherBuild(OtherVersion):
    """The daemon serving the data folder is another build of this client's own version, found as a window attached
    again, which never asks it to go: the window is the one to be closed and started again."""


class TakeOverFailed(RuntimeError):
    """An older daemon serving the data folder, or another build's, did not make way for this version: it refused
    (`refused`, a
    daemon that has no `EXIT`), or did not close its connections within `TAKE_OVER_SECONDS`. A refusal to a command
    says what is in use (`held`, of `HELD`, and `clients`, those attached by kind); `permitted` is False when this
    client may not ask at all (a client Tureen started, which may only read)."""

    def __init__(self, version: str, refused: bool, seconds: float = 0.0, held: Sequence[str] = (),
                 clients: Optional[Mapping[str, int]] = None, permitted: bool = True):
        super().__init__(f'Tureen {version} in the background ' + ('refused to exit' if refused
                                                                  else f'did not exit in {seconds:.0f} s'))
        self.version, self.refused, self.seconds = version, refused, seconds
        self.held, self.clients, self.permitted = tuple(held), dict(clients or {}), permitted


def _refusal(served: str, error: EngineError) -> TakeOverFailed:
    """What the refusal of `EXIT` says, read leniently: a daemon of another release may say less, or more."""
    data = error.data if isinstance(error.data, dict) else {}
    held = data.get('held') if data.get('reason') == IN_USE else None
    held = [item for item in held if item in HELD] if isinstance(held, list) else []
    found = data.get('clients')
    clients = {kind: count for kind, count in (found.items() if isinstance(found, dict) else ())
               if isinstance(kind, str) and isinstance(count, int) and count > 0}
    return TakeOverFailed(served, True, held=held, clients=clients,
                          permitted=not isinstance(error, ClientNotPermittedError))


def take_over(connection: Connection, version: str, served: str, bound: Optional[float] = None,
              build: Optional[str] = None) -> dict:
    """Ask the older daemon at the other end of `connection` (a window's or a command's, initialized), or with `build`
    (this client's stamp) one of the same version and another build, to exit for `version`, and wait for it to
    close the connection, which it does once its runs are closed; it then lets go of
    its locks, which the next `attach` waits for. Its answer (`{exiting, version, working}`), or {} when it went as it
    answered. `TakeOverFailed` when it refused or stayed: it is left as it is, never signalled."""
    bound = TAKE_OVER_SECONDS if bound is None else bound
    end = time.monotonic() + bound
    try:
        answer = connection.call(EXIT, {'version': version, 'reason': UPDATE,
                                        **({'build': build} if build is not None else {})}, bound)
    except ConnectionClosed:
        answer = {}
    except TimeoutError:
        raise TakeOverFailed(served, False, bound) from None
    except EngineError as error:
        raise _refusal(served, error) from error
    if not connection.closed.wait(max(0.0, end - time.monotonic())):
        raise TakeOverFailed(served, False, bound)
    return answer if isinstance(answer, dict) else {}


class NoRuntimeFolder(RuntimeError):
    """There is no runtime folder, so no daemon can be reached or started: `XDG_RUNTIME_DIR` is not set, and
    `looked` (the user's folder under `RUN_USER`) is not a folder of the user's alone."""

    def __init__(self, looked: str):
        super().__init__(f'XDG_RUNTIME_DIR is not set, and {looked} is not a folder of this user\'s alone')
        self.looked = looked


class WrongDataFolder(RuntimeError):
    """The daemon at this runtime folder's socket serves another data folder."""


class DaemonFailed(RuntimeError):
    """A daemon this client started exited before it answered."""

    def __init__(self, code: int):
        super().__init__(f'The daemon exited with code {code} before it answered')
        self.code = code


# In the data folder, beside its lock: why the engine of the daemon last started there could not open, for the
# client that started it to say (`read_failure`), and what an engine opening there is doing (`read_status`: a backup
# or an upgrade of the database), for a client that waits. Written by the daemon (`daemon.Daemon`): both are
# removed as it takes the data folder's lock, and the status again once it serves.
FAILURE = 'start-failure.json'
STATUS = 'start-status.json'
# The most of either file read: a bigger one is not the daemon's.
MOST_BYTES = 64 * 1024


def failure_path(data: str) -> str:
    return os.path.join(data, FAILURE)


def status_path(data: str) -> str:
    return os.path.join(data, STATUS)


def read_record(path: str) -> Optional[dict]:
    """A small JSON object the daemon wrote: None when there is none, or what is there is no regular file (a link
    is not followed), is bigger than `MOST_BYTES` or is not an object."""
    try:
        descriptor = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK | os.O_CLOEXEC)
    except OSError:
        return None
    try:
        with os.fdopen(descriptor, 'rb') as file:
            if not stat.S_ISREG(os.fstat(file.fileno()).st_mode):
                return None
            raw = file.read(MOST_BYTES + 1)
    except OSError:
        return None
    if len(raw) > MOST_BYTES:
        return None
    try:
        found = json.loads(raw)
    except ValueError:
        return None
    return found if isinstance(found, dict) else None


def read_failure(data: str) -> Optional[dict]:
    """`{message, backupPath}`: why the engine could not open the data folder at its daemon's last start; None
    when it opened, or nothing says."""
    found = read_record(failure_path(data))
    if found is None or not isinstance(found.get('message'), str):
        return None
    backup = found.get('backupPath')
    return {'message': found['message'], 'backupPath': backup if isinstance(backup, str) else None}


def read_status(data: str) -> Optional[str]:
    """What the engine opening the data folder says it is doing (translated already), or None."""
    found = read_record(status_path(data))
    message = found.get('message') if found is not None else None
    return message if isinstance(message, str) and message else None


def runtime_folder(environ: Optional[Mapping[str, str]] = None, users: Optional[str] = None) -> str:
    """The socket's folder, found in two steps (D11): under `XDG_RUNTIME_DIR` when it is set to an absolute path;
    else under `<users>/<uid>` (`RUN_USER` by default) when that is a folder, not a link, of this user's own and of
    mode 700 exactly, as the system makes it for a login. `NoRuntimeFolder` otherwise: nothing falls back to `/tmp`."""
    environ = os.environ if environ is None else environ
    base = environ.get('XDG_RUNTIME_DIR', '')
    if not os.path.isabs(base):
        base = os.path.join(RUN_USER if users is None else users, str(os.getuid()))
        if not _own_folder(base):
            raise NoRuntimeFolder(base)
    app = environ.get('FLATPAK_ID', '')
    return os.path.join(base, 'app', app) if app else os.path.join(base, 'tureen')


def _own_folder(path: str) -> bool:
    try:
        found = os.lstat(path)
    except OSError:
        return False
    return stat.S_ISDIR(found.st_mode) and found.st_uid == os.getuid() and stat.S_IMODE(found.st_mode) == 0o700


def data_folder(environ: Optional[Mapping[str, str]] = None) -> str:
    """The data folder, by the rule GLib's `get_user_data_dir` follows, which the window's storage uses."""
    environ = os.environ if environ is None else environ
    base = environ.get('XDG_DATA_HOME', '')
    if not base:
        home = environ.get('HOME', '') or pwd.getpwuid(os.getuid()).pw_dir
        base = os.path.join(home, '.local', 'share')
    return os.path.join(base, 'tureen')


def socket_path(folder: str) -> str:
    return os.path.join(folder, SOCKET)


def lock_path(folder: str) -> str:
    return os.path.join(folder, LOCK)


# The launcher the build installed (`meson.build` writes it into `tureen`), as the daemon's units name it; None when
# this process was not started by an installed launcher.
LAUNCHER: Optional[str] = None


def launcher() -> list:
    """How this process runs `tureen daemon`: the launcher the build installed (`LAUNCHER`), else the script this
    process was started by, whatever its name, under the same Python. Any other process names its command to
    `attach`."""
    script = LAUNCHER or (os.path.abspath(sys.argv[0]) if sys.argv and sys.argv[0] else '')
    # A Python module is a test's or a tool's, never a launcher: one of them names its command.
    if not script or not os.path.isfile(script) or (LAUNCHER is None and script.endswith('.py')):
        raise ValueError(_('Tureen’s background service cannot be started: this process was not started by the '
                           'tureen launcher.'))
    return [sys.executable, script, 'daemon']


def start(command: Sequence[str], runtime: str, data: str) -> subprocess.Popen:
    """Start the daemon detached: its own session, no input or output, no other descriptor of ours."""
    return subprocess.Popen([*command, '--runtime', runtime, '--data', data], stdin=subprocess.DEVNULL,
                            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, close_fds=True,
                            start_new_session=True, cwd='/')


def _stopping(error: EngineError) -> bool:
    return isinstance(error, UnsupportedOperationError) and error.data == {'reason': STOPPING}


def _wait_for(process: subprocess.Popen):
    """The daemon is this process's child until this process exits: its exit is waited for here, so it does
    not stay a zombie, and nothing else of ours waits for it."""
    threading.Thread(target=process.wait, name='TureenDaemonChild', daemon=True).start()


def folder_identity(data: str) -> Optional[dict]:
    """What names a data folder whatever path reaches it: the device and inode of its engine's lock file, which
    the daemon states in `initialize`'s result as `dataFolder`. None when there is no lock file."""
    try:
        found = os.stat(os.path.join(data, locks.DATA_LOCK))
    except OSError:
        return None
    return {'device': found.st_dev, 'inode': found.st_ino}


def _connect(path: str, params: dict, timeout: float) -> tuple:
    """`Connection.open`, but a failure to connect is raised as the OSError itself, and a failure after it as
    `Unanswered`, since only the first may mean that no daemon is there: an opening for `reach`."""
    connection = Connection(path)
    connection.connect(timeout)
    try:
        connection.server = connection.call(INITIALIZE, params, timeout)
    except EngineError as error:
        connection.close()
        if _stopping(error) or isinstance(error, ConnectionClosed):
            raise Unanswered(str(error)) from error
        raise
    except BaseException as error:
        connection.close()
        if isinstance(error, OSError):
            raise Unanswered(str(error)) from error
        raise
    return connection, connection.server


class Unanswered(Exception):
    """Connected, but the opening was not answered: a daemon is there, stopping or busy."""


def attach(params: dict, runtime: Optional[str] = None, data: Optional[str] = None,
           command: Optional[Sequence[str]] = None, environ: Optional[Mapping[str, str]] = None,
           deadline: float = START_SECONDS, starting: float = STARTING_SECONDS,
           progress: Optional[Callable[[str], Any]] = None) -> Connection:
    """A connection to the daemon for `runtime`, `initialize`d with `params` (`connection.hello`), the daemon
    started with `command` when nothing is there. Folders not given are found in `environ` (this process's by
    default).

    A daemon is started only when connecting itself fails because no socket is there or nothing listens on it,
    and the lock is free. While the lock is held, or the daemon this client started is still running, an
    engine is starting, which may take as long as a migration of the stores: the wait goes on to `starting`
    seconds. Otherwise `deadline` applies. Meanwhile `progress(message)` is told each new thing the engine opening
    says it is doing (`read_status`), from this thread. A refusal of `initialize` is raised; `WrongDataFolder` when the
    daemon there serves another data folder; `NoRuntimeFolder`, `DaemonFailed`, or TimeoutError."""
    return reach(lambda path, timeout: _connect(path, params, timeout), runtime, data, command, environ, deadline,
                 starting, progress)


def reach(opening: Callable[[str, float], tuple], runtime: Optional[str] = None, data: Optional[str] = None,
          command: Optional[Sequence[str]] = None, environ: Optional[Mapping[str, str]] = None,
          deadline: float = START_SECONDS, starting: float = STARTING_SECONDS,
          progress: Optional[Callable[[str], Any]] = None) -> Any:
    """`attach` with an opening of the caller's: `opening(path, timeout)` connects to the socket at `path` and makes
    the first exchange within `timeout`, giving (what it opened, which has `close()`; the daemon's answer, a dict
    naming its `dataFolder`). It raises the OSError of a connect that failed, `Unanswered` when it connected and was
    not answered (a daemon stopping), or what refuses it, which is raised from here. What it opened is returned."""
    runtime = runtime or runtime_folder(environ)
    data = os.path.abspath(data or data_folder(environ))
    path, held = socket_path(runtime), lock_path(runtime)
    began = time.monotonic()
    end, longest = began + deadline, began + max(deadline, starting)
    process: Optional[subprocess.Popen] = None
    started = 0
    last: Exception = TimeoutError('nothing was tried')
    said: Optional[str] = None
    try:
        while True:
            left = max(end, time.monotonic() + RETRY_SECONDS) - time.monotonic()
            absent = False
            try:
                opened, answer = opening(path, max(0.1, min(left, CONNECT_SECONDS)))
            except Unanswered as error:
                last = error
            except OSError as error:
                last = error
                absent = error.errno in (errno.ENOENT, errno.ECONNREFUSED)
            else:
                served = answer.get('dataFolder') if isinstance(answer, dict) else None
                if served is None or served != folder_identity(data):
                    opened.close()
                    raise WrongDataFolder(f'The daemon at {path} serves another data folder than {data}')
                return opened
            if progress is not None:
                status = read_status(data)
                if status is not None and status != said:
                    said = status
                    progress(status)
            if process is not None and process.poll() is not None:
                if process.returncode not in (0, *ANOTHER):
                    raise DaemonFailed(process.returncode)
                process = None
            locked = locks.held(held)
            if absent and process is None and started < MOST_STARTS and not locked:
                process = start(command or launcher(), runtime, data)
                started += 1
            now = time.monotonic()
            # An engine that holds the lock, or the one this client started, is starting, however long its stores
            # take to open.
            if now >= (longest if locked or process is not None else end):
                raise TimeoutError(f'No engine answered at {path} in {now - began:.0f} s ({last})')
            time.sleep(RETRY_SECONDS)
    finally:
        if process is not None:
            _wait_for(process)
