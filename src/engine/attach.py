"""Where the daemon is found, and attaching to it: the client's half of starting on demand (process model, PM4).

The socket's folder is the discovery: `$XDG_RUNTIME_DIR/tureen/` natively, `$XDG_RUNTIME_DIR/app/<app id>/`
in the Flatpak, which every instance of the app shares (D10). The data folder is the one the window opens,
`$XDG_DATA_HOME/tureen` or `~/.local/share/tureen`, which GLib gives the window; each data folder has its own
daemon. With no runtime folder there is no daemon to reach or start, and nothing here falls back to `/tmp`.

`attach` follows the lock (PM4): a client that connects is attached; one that cannot, and finds the lock
held, waits for the engine that is starting; one that cannot, and could take the lock, starts the daemon
detached and waits for it to answer. Two clients that start one each end with one daemon, since the second
daemon finds the lock held and exits, and both attach to the first. The daemon is started in a session of its
own, with nothing of the client's but its environment: no input or output (a client never waits for the end
of a pipe the daemon holds, D8 and D10), no other descriptor, and the root folder as its working folder.
"""
import errno
import os
import pwd
import subprocess
import sys
import threading
import time
from typing import Mapping, Optional, Sequence

from . import lock as locks
from .connection import CONNECT_SECONDS, Connection, ConnectionClosed
from .server import INITIALIZE
from .errors import EngineError, UnsupportedOperationError

APP_ID = 'io.github.jackrabbithanna.Tureen'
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


class NoRuntimeFolder(RuntimeError):
    """There is no runtime folder, so no daemon can be reached or started."""


class WrongDataFolder(RuntimeError):
    """The daemon at this runtime folder's socket serves another data folder."""


class DaemonFailed(RuntimeError):
    """A daemon this client started exited before it answered."""

    def __init__(self, code: int):
        super().__init__(f'The daemon exited with code {code} before it answered')
        self.code = code


def runtime_folder(environ: Optional[Mapping[str, str]] = None) -> Optional[str]:
    """The socket's folder, or None when `XDG_RUNTIME_DIR` is not set to an absolute path."""
    environ = os.environ if environ is None else environ
    base = environ.get('XDG_RUNTIME_DIR', '')
    if not os.path.isabs(base):
        return None
    app = environ.get('FLATPAK_ID', '')
    return os.path.join(base, 'app', app) if app else os.path.join(base, 'tureen')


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


def launcher() -> list:
    """How this process runs `tureen daemon`: the launcher it was started by, under the same Python. Only a
    process started by the launcher has one; any other names its command to `attach`."""
    script = os.path.abspath(sys.argv[0]) if sys.argv and sys.argv[0] else ''
    if os.path.basename(script) != 'tureen' or not os.path.isfile(script):
        raise ValueError('This process was not started by the tureen launcher: name the command to start')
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


def _connect(path: str, params: dict, timeout: float) -> Connection:
    """`Connection.open`, but a failure to connect is raised as the OSError itself, and a failure after it as
    `_Unanswered`, since only the first may mean that no daemon is there."""
    connection = Connection(path)
    connection.connect(timeout)
    try:
        connection.server = connection.call(INITIALIZE, params, timeout)
    except EngineError as error:
        connection.close()
        if _stopping(error) or isinstance(error, ConnectionClosed):
            raise _Unanswered(str(error)) from error
        raise
    except BaseException as error:
        connection.close()
        if isinstance(error, OSError):
            raise _Unanswered(str(error)) from error
        raise
    return connection


class _Unanswered(Exception):
    """Connected, but `initialize` was not answered: a daemon is there, stopping or busy."""


def attach(params: dict, runtime: Optional[str] = None, data: Optional[str] = None,
           command: Optional[Sequence[str]] = None, environ: Optional[Mapping[str, str]] = None,
           deadline: float = START_SECONDS, starting: float = STARTING_SECONDS) -> Connection:
    """A connection to the daemon for `runtime`, `initialize`d with `params` (`connection.hello`), the daemon
    started with `command` when nothing is there. Folders not given are found in `environ` (this process's by
    default).

    A daemon is started only when connecting itself fails because no socket is there or nothing listens on it,
    and the lock is free. While the lock is held, or the daemon this client started is still running, an
    engine is starting, which may take as long as a migration of the stores: the wait goes on to `starting`
    seconds. Otherwise `deadline` applies. A refusal of `initialize` is raised; `WrongDataFolder` when the
    daemon there serves another data folder; `NoRuntimeFolder`, `DaemonFailed`, or TimeoutError."""
    runtime = runtime or runtime_folder(environ)
    if runtime is None:
        raise NoRuntimeFolder('XDG_RUNTIME_DIR is not set: there is no folder for the daemon\'s socket')
    data = os.path.abspath(data or data_folder(environ))
    path, held = socket_path(runtime), lock_path(runtime)
    began = time.monotonic()
    end, longest = began + deadline, began + max(deadline, starting)
    process: Optional[subprocess.Popen] = None
    started = 0
    last: Exception = TimeoutError('nothing was tried')
    try:
        while True:
            left = max(end, time.monotonic() + RETRY_SECONDS) - time.monotonic()
            absent = False
            try:
                connection = _connect(path, params, max(0.1, min(left, CONNECT_SECONDS)))
            except _Unanswered as error:
                last = error
            except OSError as error:
                last = error
                absent = error.errno in (errno.ENOENT, errno.ECONNREFUSED)
            else:
                served = connection.server.get('dataFolder') if isinstance(connection.server, dict) else None
                if served is None or served != folder_identity(data):
                    connection.close()
                    raise WrongDataFolder(f'The daemon at {path} serves another data folder than {data}')
                return connection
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
