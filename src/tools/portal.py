"""Commands in the Flatpak's own sandbox (step 7, WP-185): started through the Flatpak portal
(`org.freedesktop.portal.Flatpak`, `PORTAL`) on one connection to the session bus the daemon holds for it, as the
lead's trial settled on 2026-12-06. Headless; Gio and GLib alone, loaded where the connection is made.

**The connection** (`Bus`) is the daemon's one for the portal, opened at the start-up check and again at a command
when it was lost: a connection of its own (never the process's shared one), on a thread of its own that runs a GLib
main context of its own, made the thread's default before the connection is made, so that the portal's signals
(`SpawnStarted`, `SpawnExited`) are delivered there and nowhere else. That thread does nothing but put what they say
in `Portal.events` under one condition and wake who waits; it never calls into the engine, takes no other lock and
waits on nothing, so it cannot deadlock with the engine's threads. The calls (`Spawn`, `SpawnSignal`, the version)
are made from the thread of the command that needs them, synchronously, which GDBus allows from any thread. The
portal accepts `SpawnSignal` only on the connection that called `Spawn` (D3), hence one connection. A connection
lost (`closed`) is closed, its thread and loop ended, and another opened at the next command; where it cannot be,
commands are refused in words. Each command is watched and signalled on the connection that started it (`_Command.bus`),
never on a later one. A command whose connection was lost cannot be signalled again, nor seen to end by the portal:
its result says so (`runner.Ran.unended`), and its folder is refused to later commands (`_unended`) until its
sandbox's first process is seen gone here; where that process was never told (the loss came before
`SpawnStarted`), until the daemon starts again, since nothing can show it ended. Making the connection, and each call
on it, is bounded (`CONNECT_SECONDS`, `CALL_MS`).

**Events** are kept by the portal's number for the commands waited on (`Portal.live`); those of a number given up
before its end are dropped as they arrive, up to and with its `SpawnExited` (the number is the portal's process on the
host, not given again before that), so that a later command given the same number never takes them; the bound on
those kept for numbers not yet waited on never drops a live one's.

**Descriptors**: one `Spawn` carries standard input, the output's pipe twice (for standard output and error: given
once for both, the portal lost standard error) and one descriptor per folder given; the session bus takes at most 16 in one message by default (`max_message_unix_fds`,
which /usr/share/dbus-1/session.conf leaves at its default, "since the in-kernel limit is also relatively low", and
which system.conf shows commented out at 16; `dbus-daemon(1)` names the limit). A command is refused in words where
it would give more than `MOST_EXPOSED` folders (13 descriptors in all), three below that default, room for a
session bus built with a lower one and for a call that grows by a descriptor or two.

**Starting** (`run`): `Spawn` with the flags sandbox, expose PIDs and notify start, and no network unless the
folder's network is on (`SANDBOX`, `EXPOSE_PIDS`, `NOTIFY_START`, `NO_NETWORK`); the working folder as where it
starts; each writable folder by `sandbox-expose-fd` and each read-only one by `sandbox-expose-fd-ro`, an `O_PATH`
descriptor of each opened once with no link followed at its end and checked to be the very folder or file the caller
checked (`expected`, the identity its `lstat` gave), which is the descriptor sent, and which the portal shows inside
at the same path (the
`.git` folders, the folders of skills and the folders of linked files the walk finds, `tools.contain.scan`, are the
read-only ones inside the writable workspace; a folder of skills by way of the whole `.agents`, `.claude` or `.codex`
that holds it, which a command could else move aside, so it cannot write that folder's other files either; the skills whose scripts may run are given read-only after them, as many
as `MOST_EXPOSED` leaves room for, WP-301); standard input `/dev/null` (a pipe where the call keeps it open, WP-266),
standard output and
error one pipe of the runner's; the command
as `env -i PATH=/app/bin:/usr/bin HOME=… LANG=C.UTF-8 … <the folder's variables> /bin/sh -c COMMAND`
(`arguments`), since the portal's own flag that clears the environment fails on Flatpak 1.16.6 (D3) and without one
the command would get every variable the Flatpak instance started with. A command or a value holding a NUL byte is
refused in words before anything starts. The portal starts the process, never the
daemon: `engine.reaper.spawn` stays the one place a child of the daemon is started.

**A folder the portal drops** (WP-186): one Tureen sees through a mount of its own, whose path the portal cannot
match on the host, reaches the sandbox as nothing, and bubblewrap stops as it sets up (`CHDIR`, D3): no command of
the person's ran, so where the sandbox never said it started and its last words are those, the command is refused in
words (`dropped_words`, the result's code `DROPPED`, the check's own cause), never run outside the sandbox.

**Reading** the output goes on until the portal says the command ended (`SpawnExited`), never until the end of the
pipe, which a process the command left behind holds open; then for at most `runner.DRAIN_SECONDS`. The output is kept,
cut and told as the runner does (`tools.runner`), and the result is the runner's `Ran`.

**The ending, exactly as the trial settled it.** At the time limit, or a stop while it runs: `SpawnSignal(pid,
SIGKILL, to the process group)`, which ended every process of the command at once in the trial, then a wait for
`SpawnExited` of at most `KILL_SECONDS`. After `SpawnExited`, however the command ended: where the sandbox's first
process (`relpid`, from `SpawnStarted`, as this side sees it) is still there, is still the process it was when it
started, and is a `bwrap` whose parent is process 1 here, one SIGKILL to it, which ends what the command left (by a
pidfd opened before it is looked at, so that the process looked at is the one signalled); the
result names those processes (`left`) and says they were ended with the sandbox. `relpid` is never signalled before
`SpawnExited`: killed while the command ran, it left the portal's outer `bwrap` on the host for good. A sandbox that
reports no `SpawnStarted` within `START_SECONDS` (one that fails as it is set up, with PIDs exposed, never reports an
exit, D3) is given up, in words, and signalled the same way; the wait for it heeds a stop and a time limit shorter
than that. A signal the portal does not take is said as such, never as an ending: where the command then ends by
itself (at its limit, just before the signal), it is reported as having ended so, and where it is not seen to end, as
possibly still running (`unended`). A fault while it is watched ends it the same way and comes back in words, never
as an exception. Nothing like D3's kill-all step exists here. **Not
closed:** if the daemon dies while a command runs, its processes stay until they end by themselves.

**Kept running** (WP-266): `Spawn` is called, and the command watched, on a thread of the command's own (`launch`),
as the runner's are; the process is the portal's, not the daemon's, so no thread of the daemon's holds its life. A
command still running at its call's limit is kept or ended as `runner.handed` decides, but only once the service said
it started: a limit shorter than `START_SECONDS` waits for that, and one given up is ended and said not started, never
kept; a kept one is ended (its input closed, then `SpawnSignal` as above) at a stop asked of it or at its longest life.

**The start-up check** (`check`): `true` started the same way in a folder made for it in the data folder's
`workspaces`, without exposed PIDs (a sandbox that fails as it is set up then reports its exit at once, D3), for at
most `CHECK_SECONDS`; the causes D3 tells apart are told apart by what the portal answers (`NO_BUS`,
`PORTAL_MISSING`, `PORTAL_OLD`, `PORTAL_REFUSED`, `DROPPED`, `FOLDER`, `TIMED_OUT`, `OTHER`), each in words. Where it
fails there is no shell (C38) and the file tools still work.

**Files that may hold secrets** are not hidden there: the portal shows a folder whole, so a command can read every
file of the workspace, those among them, unasked (`readable_words`, said with the mode and on each question).

**The network** there is the host's whole or none: the portal has no Landlock under it, so with a folder's network on
a command reaches everything this computer reaches, the services on it included (`network_words`, `NETWORK_WHERE`).
Only the runtime's tools are there: no git, no compiler (`TOOLS`).

What the model reads is English; what a person reads is translated.
"""
import logging
import os
import select
import shutil
import signal
import tempfile
import threading
import time
from gettext import gettext as _
from typing import Any, Callable, Iterable, NamedTuple, Optional

from ..engine import reaper
from . import contain, runner

log = logging.getLogger(__name__)

PORTAL = 'org.freedesktop.portal.Flatpak'
OBJECT = '/org/freedesktop/portal/Flatpak'
PROPERTIES = 'org.freedesktop.DBus.Properties'
BUS_NAME, BUS_OBJECT = 'org.freedesktop.DBus', '/org/freedesktop/DBus'


class Service(NamedTuple):
    """A service on the session bus that starts commands for Tureen: its name, object and interface, and its call
    that signals a command it started. The portal's (`PORTAL_SERVICE`), and the host's (`tools.host`, WP-187)."""
    name: str
    path: str
    interface: str
    signal_method: str


PORTAL_SERVICE = Service(PORTAL, OBJECT, PORTAL, 'SpawnSignal')
# What the portal's signals say of a command (`Portal`'s events).
PORTAL_EVENTS = {'SpawnStarted': 'started', 'SpawnExited': 'exited'}
# `Spawn`'s flags (flatpak-portal's; libportal's spawn.h for the first four: 1 << 2, 1 << 3) and the bit of the
# portal's `supports` that says it can expose the command's PIDs; the version that takes `sandbox-expose-fd`.
SANDBOX, NO_NETWORK, EXPOSE_PIDS, NOTIFY_START = 4, 8, 32, 64
SUPPORTS_EXPOSE_PIDS = 1
LEAST_VERSION = 3
EXPOSE, EXPOSE_RO = 'sandbox-expose-fd', 'sandbox-expose-fd-ro'
# What a command is started with inside: `env` to clear the environment, the runtime's `PATH`, the shell.
ENV, SHELL, PATH = '/usr/bin/env', '/bin/sh', '/app/bin:/usr/bin'
# How long the check waits for `true`; how long a command may take to report its start; how long, after the
# signal to its group, for its end; how long a call on the bus may take, in milliseconds.
CHECK_SECONDS = 10.0
START_SECONDS = 10.0
KILL_SECONDS = 5.0
CALL_MS = 15000
# How long making the connection may take.
CONNECT_SECONDS = 10.0
# The most folders one start gives the sandbox (see the module): with the three standard streams, 13 descriptors.
MOST_EXPOSED = 10
# The most commands' events kept for numbers nobody waits for (a command given up, another caller's).
MOST_EVENTS = 64
# Why the check failed (`contain.Check.cause` in the Flatpak).
NO_BUS, PORTAL_MISSING, PORTAL_OLD, PORTAL_REFUSED = 'no_bus', 'portal_missing', 'portal_old', 'portal_refused'
DROPPED, FOLDER, TIMED_OUT, OTHER = 'dropped', 'folder', 'timed_out', 'other'
MISSING_NAMES = ('ServiceUnknown', 'NameHasNoOwner')
# What bubblewrap says, as the sandbox is set up, of a working folder the portal did not give it (D3).
CHDIR = 'bwrap: Can\'t chdir'


# Where a command runs, in words for the model and the record (CF6).
NO_NETWORK_WHERE = 'in the Flatpak\'s sandbox with no network'
NETWORK_WHERE = ('in the Flatpak\'s sandbox with the network on, from which everything this computer can reach can be '
                 'reached, services on this computer, a model server among them, included')
TOOLS = ('Only the Flatpak runtime\'s programs are there: sh, coreutils, grep, sed, awk, find, diff, tar and python3 '
         'with its standard library; no git and no compiler.')
LOST = ('Tureen\'s connection to the session bus, through which commands are started in the Flatpak\'s sandbox, is '
        'lost; commands are refused until it is back. Try again in a moment.')
LOST_RUNNING = ('Tureen\'s connection to the session bus was lost while the command ran: it may still be running in '
                'the Flatpak\'s sandbox, and Tureen can no longer end it nor see it end. Commands in {folder} are '
                'refused until it is seen to have ended.')
NOT_ENDED = ('The Flatpak portal did not take the signal that ends the command ({why}), and it was not seen to end: it '
             'may still be running in the Flatpak\'s sandbox. Commands in {folder} are refused until it is seen to '
             'have ended.')


class Way(NamedTuple):
    """How the commands of a service are started and watched (`launch`, `_Command`): whether it says a command
    started (`SpawnStarted`); the words of a connection lost while one runs, and whether its folder is then held;
    the words of a signal not taken, and whether its folder is then held; the words where no connection can be had;
    and those of a start refused, with what the service said (`{said}`)."""
    started: bool
    lost: str
    hold_lost: bool
    not_ended: str
    hold_unended: bool
    unreachable: str
    unstarted: str


PORTAL_WAY = Way(True, LOST_RUNNING, True, NOT_ENDED, True, LOST, 'The Flatpak portal did not start the command: {said}')


def contained_words() -> str:
    """Where commands run in the Flatpak, and what they reach, as `folders/list` says it (CF6)."""
    return _('Commands run in the Flatpak’s own sandbox, in the workspace and in folders you gave Tureen a filesystem '
             'permission for: they can change only those folders, they see neither the rest of your home folder nor '
             'Tureen’s own data, and the network is off unless the folder turns it on. In a folder chosen in the file '
             'dialog there is no shell. Only the Flatpak runtime’s tools are there: a shell, the usual text tools and '
             'Python, but no git and no compiler.') + ' ' + readable_words()


def readable_words() -> str:
    """What a person is told of files that may hold secrets in the Flatpak: nothing is hidden from a command."""
    return _('A command there can read every file of the folders it is given, files that may hold secrets among them, '
             'without asking.')


def network_words() -> str:
    """What a person is told of a folder's network in the Flatpak, on its switch and on every card."""
    return _('With the network on, a command here can reach everything this computer can, services running on it, '
             'a model server among them, included: the Flatpak’s sandbox has the network whole or not at all.')


def dropped_words(folder: str) -> str:
    """What the model is told of a command whose folder the portal did not give the sandbox (`bwrap: Can't chdir`,
    D3): nothing of it ran, and it is never run outside the sandbox (WP-186)."""
    return (f'Commands cannot run in {folder}: the Flatpak portal did not give it to the sandbox for commands (it said '
            '"bwrap: Can\'t chdir"), which happens with a folder Tureen does not see through a real mount of its own. '
            'Nothing of the command ran, and it is not run outside the sandbox. The file tools still work there.')


def _failed(cause: str, reason: str, detail: str = '') -> contain.Check:
    return contain.Check(contain.NO_SHELL, cause, reason + ' ' + _('So the agent has no shell tool here; the file tools '
                                                                   'still work.'), detail, kind=contain.FLATPAK_SANDBOX)


def spawn_params(cwd: bytes, argv: list, fds: dict, env: dict, flags: int, options: dict) -> tuple:
    """(`Spawn`'s parameters as a GLib variant, the descriptors they name): each descriptor appended for each use,
    the output's pipe twice, for standard output and error, since the portal hands each handle on once (one handle
    named for both lost standard error in the trial). Gio and GLib alone, no bus."""
    from gi.repository import Gio, GLib
    listed = Gio.UnixFDList.new()
    handles = {number: listed.append(fd) for number, fd in fds.items()}
    given = {key: GLib.Variant('ah', [listed.append(fd) for fd in found]) for key, found in options.items() if found}
    params = GLib.Variant('(ayaaya{uh}a{ss}ua{sv})',
                          (cwd + b'\0', [word + b'\0' for word in argv], handles, env, flags, given))
    return params, listed


class Bus:
    """The one connection to the session bus for the portal (see the module), or for another `service` that starts
    commands (the host's, `tools.host`). `told(name, values)` is given each signal the service sends (the portal's
    `SpawnStarted` and `SpawnExited`), on the connection's own thread. What making it raised, or TimeoutError, where it
    cannot be made within `CONNECT_SECONDS`."""

    def __init__(self, told: Callable[[str, tuple], None], address: Optional[str] = None,
                 seconds: float = CONNECT_SECONDS, service: Service = PORTAL_SERVICE):
        from gi.repository import Gio, GLib
        self.told = told
        self.service = service
        self.connection: Any = None
        self.loop: Any = None
        self.context: Any = None
        self.lost = False
        ready = threading.Event()
        failure: list = []
        cancellable = Gio.Cancellable.new()
        abandoned = threading.Event()

        def serve():
            context = GLib.MainContext.new()
            context.push_thread_default()
            try:
                try:
                    found = address or Gio.dbus_address_get_for_bus_sync(Gio.BusType.SESSION, cancellable)
                    connection = Gio.DBusConnection.new_for_address_sync(
                        found, Gio.DBusConnectionFlags.AUTHENTICATION_CLIENT
                        | Gio.DBusConnectionFlags.MESSAGE_BUS_CONNECTION, None, cancellable)
                    connection.set_exit_on_close(False)
                    connection.signal_subscribe(service.name, service.interface, None, service.path, None,
                                                Gio.DBusSignalFlags.NONE, self._signalled)
                    connection.connect('closed', self._closed)
                    self.connection, self.context = connection, context
                    self.loop = GLib.MainLoop.new(context, False)
                except Exception as error:
                    failure.append(error)
                finally:
                    ready.set()
                if failure:
                    return
                if abandoned.is_set():  # made after its caller stopped waiting: closed at once
                    self.close()
                self.loop.run()
            finally:
                context.pop_thread_default()
        threading.Thread(target=serve, name='TureenPortal', daemon=True).start()
        if not ready.wait(seconds):
            abandoned.set()
            cancellable.cancel()
            raise TimeoutError(f'the session bus did not answer within {seconds:g} seconds')
        if failure:
            raise failure[0]

    def _signalled(self, _connection, _sender, _path, _interface, name, parameters):
        try:
            self.told(name, tuple(parameters.unpack()))
        except Exception:
            log.exception('What the portal said (%s) could not be taken', name)

    def _closed(self, *_args):
        if not self.lost:  # closed by `close`, nothing to say
            log.warning('The connection to the session bus for %s was closed', self.service.name)
        self.lost = True

    def closed(self) -> bool:
        return self.lost or self.connection is None or self.connection.is_closed()

    def properties(self) -> tuple:
        """(the portal's `version`, its `supports`), 0 for one it does not give."""
        from gi.repository import GLib
        found = self.connection.call_sync(PORTAL, OBJECT, PROPERTIES, 'GetAll', GLib.Variant('(s)', (PORTAL,)),
                                          GLib.VariantType('(a{sv})'), 0, CALL_MS, None).unpack()[0]
        return int(found.get('version', 0)), int(found.get('supports', 0))

    def spawn(self, cwd: bytes, argv: list, fds: dict, env: dict, flags: int, options: dict) -> int:
        """`Spawn`: the portal's number for the command (see the module). Each descriptor is sent, not given up."""
        from gi.repository import Gio, GLib
        params, listed = spawn_params(cwd, argv, fds, env, flags, options)
        result, _fds = self.connection.call_with_unix_fd_list_sync(PORTAL, OBJECT, PORTAL, 'Spawn', params,
                                                                   GLib.VariantType('(u)'), Gio.DBusCallFlags.NONE,
                                                                   CALL_MS, listed, None)
        return int(result.unpack()[0])

    def signal(self, pid: int, number: int, group: bool):
        """The service's call that signals (the portal's `SpawnSignal`): `number` to the command it numbered `pid`, to
        its process group with `group`."""
        from gi.repository import GLib
        service = self.service
        self.connection.call_sync(service.name, service.path, service.interface, service.signal_method,
                                  GLib.Variant('(uub)', (pid, number, group)), None, 0, CALL_MS, None)

    def owned(self, name: str) -> bool:
        """Whether `name` has an owner on the bus, as the bus (or the Flatpak's proxy of it) answers: nothing is
        started."""
        from gi.repository import GLib
        return bool(self.connection.call_sync(BUS_NAME, BUS_OBJECT, BUS_NAME, 'NameHasOwner',
                                              GLib.Variant('(s)', (name,)), GLib.VariantType('(b)'), 0, CALL_MS,
                                              None).unpack()[0])

    def version(self) -> int:
        """The service's property `version`, read; what the bus answered, raised, where the call is not allowed."""
        service = self.service
        return int(self.property(service.name, service.path, service.interface, 'version'))

    def property(self, name: str, path: str, interface: str, key: str) -> Any:
        """The property `key` of `interface` at `name`'s `path`, read by `Properties.Get` within `CALL_MS`; what the
        bus answered, raised, where the call is not allowed or not answered in time."""
        from gi.repository import GLib
        return self.connection.call_sync(name, path, PROPERTIES, 'Get', GLib.Variant('(ss)', (interface, key)),
                                         GLib.VariantType('(v)'), 0, CALL_MS, None).unpack()[0]

    def close(self):
        """Close the connection, where it is open, and end its thread's loop."""
        from gi.repository import GLib
        connection, loop, context = self.connection, self.loop, self.context
        self.lost = True
        if connection is not None and not connection.is_closed():
            try:
                connection.close_sync(None)
            except Exception:
                log.debug('The portal\'s connection did not close cleanly', exc_info=True)
        if loop is not None and context is not None:
            source = GLib.idle_source_new()
            source.set_callback(lambda *_args: loop.quit() or False)
            source.attach(context)


class Portal:
    """The daemon's way to the portal (see the module), or to another service that starts commands (`tools.host`):
    the connection (`Bus`, made by `opener(told)`, which a test replaces) and what the service said of each command,
    by its number, its signals' names read as `events` gives them (`started`, `exited`)."""

    def __init__(self, opener: Optional[Callable[..., Any]] = None, events: Optional[dict] = None):
        self.opener = opener or Bus
        self.names = events or PORTAL_EVENTS
        self.changed = threading.Condition()
        self.bus: Any = None
        self.events: dict = {}  # the portal's number of a command -> {'started': relpid, 'exited': wait status}
        self.live: set = set()  # the numbers waited on
        self.abandoned: set = set()  # numbers given up before their end: what they say is dropped

    def connected(self) -> Any:
        """The connection, a new one where it was lost (the lost one closed); what opening raises where it cannot
        be."""
        with self.changed:
            bus = self.bus
            if bus is not None and not bus.closed():
                return bus
            self.bus = None
        if bus is not None:
            bus.close()
        made = self.opener(self._told)
        with self.changed:
            if self.bus is not None and not self.bus.closed():
                made.close()
                return self.bus
            self.bus = made
            return made

    def _told(self, name: str, values: tuple):
        said = self.names.get(name)
        if said is None or len(values) != 2:
            return
        pid, value = int(values[0]), int(values[1])
        with self.changed:
            if pid in self.abandoned:
                if said == 'exited':
                    self.abandoned.discard(pid)  # its last word: the number may be given again after it
                return
            self.events.setdefault(pid, {})[said] = value
            idle = [number for number in self.events if number not in self.live]
            while len(idle) > MOST_EVENTS:
                del self.events[idle.pop(0)]
            self.changed.notify_all()

    def watching(self, pid: int):
        """`pid` is waited on (see the module)."""
        with self.changed:
            self.live.add(pid)
            self.abandoned.discard(pid)

    def wait(self, pid: int, until: float, started: bool = False, bus: Any = None,
             stop: Optional[Callable[[], bool]] = None) -> dict:
        """What the portal said of `pid` once it has said it ended (or, with `started`, started or ended), or by
        `until`, or once `bus` (the one that started it; the current one when None) is lost, or `stop()` says so; a
        copy."""
        with self.changed:
            while True:
                found = self.events.get(pid, {})
                if 'exited' in found or started and 'started' in found:
                    return dict(found)
                left = until - time.monotonic()
                watched = bus if bus is not None else self.bus
                if left <= 0 or watched is None or watched.closed() or stop is not None and stop():
                    return dict(found)
                self.changed.wait(min(left, runner.LOOK_SECONDS))

    def forget(self, pid: int):
        """`pid` is no longer waited on; where it has not said it ended, what it says later is dropped."""
        with self.changed:
            found = self.events.pop(pid, {})
            self.live.discard(pid)
            if 'exited' not in found:
                self.abandoned.add(pid)

    def close(self):
        with self.changed:
            bus, self.bus = self.bus, None
        if bus is not None:
            bus.close()


_shared: Optional[Portal] = None
_shared_lock = threading.Lock()
# Folders where a command may still be running, unseen (see the module): folder -> (its sandbox's first process and
# what it was, or None where it was never told).
_unended: dict = {}
_unended_lock = threading.Lock()


def shared() -> Portal:
    """The daemon's one `Portal`."""
    global _shared
    with _shared_lock:
        if _shared is None:
            _shared = Portal()
        return _shared


def close():
    """Close the daemon's connection to the portal, where one was made (the daemon's stop)."""
    with _shared_lock:
        found = _shared
    if found is not None:
        found.close()


def _still_unended(folder: str) -> bool:
    """Whether a command that may still be running holds `folder` (see the module); forgotten once seen gone."""
    with _unended_lock:
        if folder not in _unended:
            return False
        held = _unended[folder]
        if held is not None and (_stat(held[0]) is None or _stat(held[0]) != held[1]):
            del _unended[folder]
            return False
        return True


def arguments(command: str, variables: dict) -> list:
    """What the portal is asked to start for `command` (see the module): `env -i`, then `variables` (the runner's
    environment, in its order: `PATH` and `HOME` first, the fixed ones, then the folder's own), then the shell."""
    return [ENV, '-i', *(f'{name}={value}' for name, value in variables.items()), SHELL, '-c', command]


def environment(folder: Optional[dict], secrets: Any, home: str) -> tuple:
    """`runner.environment` for the Flatpak's sandbox: its `PATH` (`PATH`) and `home` given in place of the daemon's,
    no user's names, then the fixed list and the folder's own values (one may set `PATH` itself, as natively)."""
    return runner.environment(folder, secrets, environ={'PATH': PATH, 'HOME': home})


def _status(status: int) -> int:
    """A wait status as the runner keeps a code: the exit status, or the signal that ended it, negative."""
    if os.WIFSIGNALED(status):
        return -os.WTERMSIG(status)
    if os.WIFEXITED(status):
        return os.WEXITSTATUS(status)
    return status


def _said(error: BaseException) -> str:
    """What a call on the bus said, without GDBus's prefix."""
    words = getattr(error, 'message', None) or str(error)
    return words.split(': ', 1)[1] if words.startswith('GDBus.Error:') and ': ' in words else words


def _opened(path: str, expected: Optional[tuple] = None) -> int:
    """An `O_PATH` descriptor of `path`, no link followed at its end, as the portal takes one; OSError (EXDEV) where
    it is not the folder or file of the identity (device, inode) `expected`."""
    fd = os.open(path, getattr(os, 'O_PATH', os.O_RDONLY) | os.O_NOFOLLOW | os.O_CLOEXEC)
    if expected is not None:
        found = os.fstat(fd)
        if (found.st_dev, found.st_ino) != tuple(expected):
            os.close(fd)
            raise OSError(18, 'it is no longer the folder or file that was checked', path)
    return fd


def _stat(pid: int) -> Optional[tuple]:
    """(name, parent, when it started) of process `pid` here, or None once it has gone."""
    try:
        with open(f'/proc/{pid}/stat', encoding='utf-8', errors='replace') as file:
            text = file.read()
    except OSError:
        return None
    name = text[text.index('(') + 1:text.rindex(')')]
    fields = text[text.rindex(')') + 2:].split()
    return (None if fields[0] in ('Z', 'X') else (name, int(fields[1]), fields[19]))


def _below(pid: int) -> list:
    """Every process under `pid`, depth first."""
    found: list = []
    waiting = [pid]
    while waiting and len(found) < 4096:
        kids = reaper.children_of(waiting.pop())
        found += kids
        waiting += kids
    return found


class _Command(runner._Keeping):
    """One command in the Flatpak's sandbox (see the module), or started by another service as its `way` says
    (`tools.host`): started and watched on a thread of its own (`launch`), its output read on another, and how it
    ended; kept running past its call as the runner's are (`runner._Keeping`, WP-266). It has the attributes
    `runner._result` reads."""

    def __init__(self, portal: Portal, bus: Any, cancel: Any, hidden: runner._Hidden,
                 progress: Optional[Callable[[dict], None]], folder: str, way: Way = PORTAL_WAY,
                 stdin: bool = False):
        self._keeping(stdin)
        self.portal, self.bus, self.pid, self.cancel, self.hidden = portal, bus, 0, cancel, hidden
        self.way = way
        self.progress, self.folder = progress, folder
        self.child = self  # `runner._result` names the command by `child.pid`
        self.read = -1
        self.started_at = self.deadline = time.monotonic()
        self.unstarted: Optional[runner.NotRun] = None  # why it was not started, in words
        self.spawned = threading.Event()
        # Whether the service said it started (`SpawnStarted`, or a service that never says so), and that this is
        # known: a command is kept running past its call only once it was seen to start (`launch`).
        self.seen_start = False
        self.start_known = threading.Event()
        self.output = runner._Output()
        self.code: Optional[int] = None
        self.stage: Optional[str] = None
        self.timed_out = self.cancelled = self.failed = self.held_open = self.left_ended = False
        self.unended = ''
        self.given_up: Optional[str] = None
        self.left: tuple = ()
        self.ended_at = 0.0
        self.relpid: Optional[int] = None
        self.first: Optional[tuple] = None
        self._stop = threading.Event()
        self._read = threading.Event()
        self.reader = threading.Thread(target=self._reading, name='TureenPortal-output', daemon=True)

    def launch(self, spawn: Callable[[Any, dict], int], seconds: float):
        """Start it on a thread of its own (see `launch`), which then watches it for at most `seconds` from its
        start; what starting the thread raises is the caller's."""
        threading.Thread(target=self._run, args=(spawn, seconds), name='TureenPortal', daemon=True).start()

    def _run(self, spawn: Callable[[Any, dict], int], seconds: float):
        try:
            if not self._started_by(spawn, seconds):
                return
            threading.current_thread().name = f'TureenPortal-{self.pid}'
            self.reader.name = f'TureenPortal-{self.pid}-output'
            self.spawned.set()
            self.watch()
        finally:
            self.spawned.set()
            self.start_known.set()
            if self.unstarted is not None:
                self.close_input()
                self.done.set()
            else:
                self._ended()

    def _started_by(self, spawn: Callable[[Any, dict], int], seconds: float) -> bool:
        """`spawn(bus, fds)` with standard input `/dev/null` (a pipe where kept open) and standard output and error
        one pipe: whether it gave the service's number for the command; else why not is `unstarted`."""
        try:
            given = self._input_pipe() if self.stdin else os.open(os.devnull, os.O_RDONLY | os.O_CLOEXEC)
        except OSError as error:
            self.unstarted = runner.NotRun(self.way.unstarted.format(said=_said(error)), runner.UNSTARTED)
            return False
        try:
            read, write = os.pipe()
        except OSError as error:
            os.close(given)
            self.unstarted = runner.NotRun(self.way.unstarted.format(said=_said(error)), runner.UNSTARTED)
            return False
        try:
            began_at = time.monotonic()
            try:
                self.pid = spawn(self.bus, {0: given, 1: write, 2: write})
            except runner.NotRun as exc:
                os.close(read)
                self.unstarted = exc
                return False
            except Exception as error:
                os.close(read)
                self.unstarted = runner.NotRun(self.way.unstarted.format(said=_said(error)), runner.UNSTARTED)
                return False
            self.portal.watching(self.pid)
        finally:
            os.close(write)
            os.close(given)
        self.read, self.started_at, self.deadline = read, began_at, began_at + seconds
        return True

    def _reading(self):
        looked = select.poll()
        looked.register(self.read, select.POLLIN | select.POLLHUP | select.POLLERR)
        try:
            while not self._stop.is_set():
                if not looked.poll(runner.LOOK_SECONDS * 1000):
                    continue
                try:
                    data = os.read(self.read, runner.READ_BYTES)
                except OSError:
                    data = b''
                if not data:
                    break
                self.output.feed(self.hidden.feed(data))
        except Exception:
            log.exception('The output of the portal\'s command %s could not be read', self.pid)
        finally:
            try:
                self.output.feed(self.hidden.flush())
            finally:
                os.close(self.read)
                self._read.set()

    def _signal_group(self) -> Optional[str]:
        """`SpawnSignal(pid, SIGKILL, group)` on the connection that started it; None where the portal took it, else
        why not."""
        try:
            if self.bus.closed():
                return 'the connection to the session bus was lost'
            self.bus.signal(self.pid, signal.SIGKILL, True)
            return None
        except Exception as error:
            log.warning('The portal did not take SIGKILL for its command %s: %s', self.pid, _said(error))
            return _said(error)

    def _wait(self, until: float, started: bool = False, stop: Optional[Callable[[], bool]] = None) -> dict:
        return self.portal.wait(self.pid, until, started, self.bus, stop)

    def _tell(self, size: int):
        progress = self.progress
        if progress is None:
            return
        shown, _cut = runner._lines(self.output.last(runner.ACTIVITY_BYTES), runner.ACTIVITY_LINES,
                                    runner.ACTIVITY_BYTES)
        try:
            progress({'progress': size, 'output': shown})
        except Exception:
            log.debug('The output of the portal\'s command %s could not be told', self.pid, exc_info=True)

    def _unseen(self, words: str, hold: bool = True):
        """It may still be running (see the module): said, and its folder held where `hold`."""
        self.unended = words.format(folder=self.folder)
        if not hold:
            return
        with _unended_lock:
            _unended[self.folder] = (self.relpid, self.first) if self.relpid else None

    def watch(self):
        """Watch the command to its end, and end it at its limit or a stop (see the module); a fault here ends it and
        says so, never raised."""
        self.reader.start()
        found: dict = {}
        try:
            found = self._watch()
        except Exception:
            log.exception('The portal\'s command %s could not be watched', self.pid)
            self.failed = True
            found = self.portal.events.get(self.pid, {}) or {}
            if 'exited' not in found:
                self.close_input()
                why = self._signal_group()
                found = self._wait(time.monotonic() + KILL_SECONDS) if why is None else found
                if 'exited' in found:
                    self.stage = runner.KILLED
                else:
                    self._unseen(self.way.not_ended.replace('{why}', why or 'no end was seen after it'),
                                 self.way.hold_unended)
        self.ended_at = self.ended_at or time.monotonic()
        if 'exited' in found and self.code is None:
            self.code = _status(found['exited'])
        self._drain()
        self.portal.forget(self.pid)

    def _watch(self) -> dict:
        try:
            found, done = self._started() if self.way.started else ({}, False)
            self.seen_start = not done
        finally:
            self.start_known.set()
        if done:
            return found
        if 'started' in found:
            self.relpid = found['started']
            self.first = _stat(self.relpid)
        shown, last = 0, 0.0
        while 'exited' not in found:
            if self.bus.closed():
                self._unseen(self.way.lost, self.way.hold_lost)
                break
            self.cancelled = self._stopping()
            self.timed_out = not self.cancelled and self._over_time()
            if self.cancelled or self.timed_out:
                self.close_input()
                why = self._signal_group()
                found = self._wait(time.monotonic() + KILL_SECONDS)
                if 'exited' not in found:
                    if why is None:
                        self.stage = reaper.STUCK
                        self._unseen(self.way.not_ended.replace('{why}', 'SIGKILL was sent, and no end was seen'),
                                     self.way.hold_unended)
                        self.unended = ''  # said as STUCK; its folder is held all the same
                    else:
                        self._unseen(self.way.not_ended.replace('{why}', why), self.way.hold_unended)
                elif why is None:
                    self.stage = runner.KILLED
                else:  # it ended by itself, as the signal was refused: not ended by Tureen
                    self.timed_out = self.cancelled = False
                log.info('The command %s was ended (%s): %s', self.pid, self._reason(), self.stage or 'unended')
                break
            now = time.monotonic()
            every = (runner.ACTIVITY_SECONDS if now - self.started_at < runner.ACTIVITY_FAST_SECONDS
                     else runner.ACTIVITY_SLOW_SECONDS)
            if self.progress is not None and self.output.size != shown and now - last >= every:
                shown, last = self.output.size, now
                self._tell(shown)
            found = self._wait(now + runner.LOOK_SECONDS)
        self.ended_at = time.monotonic()
        if 'exited' in found:
            self.code = _status(found['exited'])
            self._end_left()
        return found

    def _started(self) -> tuple:
        """Wait for the portal's `SpawnStarted` (see the module): (what it said, whether the command was given up
        before it said it started, so that nothing more is watched)."""
        start_by = min(self.started_at + START_SECONDS, self.deadline)
        def stop() -> bool:
            return self._stopping() or self.expired.is_set()
        found = self._wait(start_by, started=True, stop=stop)
        if 'started' not in found and 'exited' not in found:
            if self.bus.closed():
                self._unseen(LOST_RUNNING)
                return found, True
            self.cancelled = self._stopping()
            self.timed_out = not self.cancelled and (self.expired.is_set() or self.deadline <= start_by)
            self.close_input()
            why = self._signal_group()
            found = self._wait(time.monotonic() + KILL_SECONDS) if why is None else found
            if 'exited' not in found:
                self._unseen(NOT_ENDED.replace('{why}', why or 'no end was seen after it'))
                return found, True
            if self.cancelled or self.timed_out:
                self.stage = runner.KILLED
            else:
                self.given_up = 'ended'
            return found, True
        return found, False

    def _end_left(self):
        """After `SpawnExited` alone: one SIGKILL to the sandbox's first process where it is still there, is still the
        one that started, and is a `bwrap` whose parent is process 1 here, by a pidfd opened before it is looked at;
        what it held is named (see the module)."""
        relpid = self.relpid
        if relpid is None or self.first is None:
            return
        try:
            handle = os.pidfd_open(relpid)
        except OSError:
            return  # gone
        try:
            now = _stat(relpid)
            if now is None or now != self.first or now[0] != 'bwrap' or now[1] != 1:
                return
            left = tuple(pid for pid in _below(relpid) if (_stat(pid) or ('bwrap',))[0] != 'bwrap')
            try:
                signal.pidfd_send_signal(handle, signal.SIGKILL)
            except OSError:
                return
        finally:
            os.close(handle)
        self.left, self.left_ended = left, True
        log.info('The portal\'s command %s ended and left processes (%s); its sandbox %s was ended', self.pid,
                 ', '.join(str(pid) for pid in left) or 'unseen', relpid)
        settle = time.monotonic() + runner.SETTLE_SECONDS
        while _stat(relpid) is not None and time.monotonic() < settle:
            time.sleep(runner.LOOK_SECONDS)

    def _drain(self):
        if not self._read.wait(runner.DRAIN_SECONDS):
            self.held_open = True
            self._stop.set()
        self.reader.join()


def run(command: str, folder: str, *, where: str, cwd: Optional[str] = None,
        seconds: float = runner.COMMAND_SECONDS, variables: Optional[dict] = None, hidden: Iterable[str] = (),
        cancel: Any = None, progress: Optional[Callable[[dict], None]] = None,
        store: Optional[Callable[..., str]] = None, network: bool = False, writable: Iterable[str] = (),
        read_only: Iterable[str] = (), started: Optional[Callable[[], None]] = None,
        portal: Optional[Portal] = None, expected: Optional[dict] = None, keep: Optional[Callable[[Any], str]] = None,
        life: Optional[float] = None, stdin: bool = False) -> runner.Ran:
    """Run `command` in the Flatpak's sandbox in the working folder `folder` (see the module), and say how it went as
    `runner.run` does: `where` it runs, in words; the folders it is given, `writable` and `read_only` (resolved, each
    shown at its own path), each checked against its identity in `expected` (path -> (device, inode)) where given;
    its `network`; the rest (`keep`, `life` and `stdin` among them, WP-266) as `runner.run`'s. NotRun when it was not started, in words; ValueError for `seconds` that
    is not a finite number above 0."""
    if not runner._fits(seconds):
        raise ValueError(f'A time limit is a finite number of seconds above 0, not {seconds!r}')
    portal = portal or shared()
    began = time.monotonic()
    folder = os.path.realpath(folder)
    writable, read_only = list(writable), list(read_only)
    if variables is None:
        variables = environment(None, None, os.path.expanduser('~'))[0]
    if '\0' in command or any('\0' in f'{name}{value}' for name, value in variables.items()):
        raise runner.NotRun('The command, or a value it would be given, holds a NUL character, which no command line '
                            'can carry; it was not run.', runner.UNFIT)
    if len(writable) + len(read_only) > MOST_EXPOSED:
        raise runner.NotRun(f'This command would give the Flatpak\'s sandbox {len(writable) + len(read_only)} folders '
                            f'({len(writable)} writable, {len(read_only)} read-only: the .git folders, folders of '
                            f'skills and folders of linked files in its folders), more than the {MOST_EXPOSED} one start '
                            'can carry over the session bus, so it was not run. Fewer folders, repositories, folders of '
                            'skills or linked files let it run.', runner.UNSTARTED)
    if _still_unended(folder):
        raise runner.NotRun(f'A command in {folder} may still be running in the Flatpak\'s sandbox, unseen since '
                            'Tureen lost sight of it, so no other command runs there until it is seen to have ended'
                            ' (or Tureen starts again, where it was never seen to start).', runner.BUSY)

    given_variables = variables

    def spawn(bus: Any, fds: dict) -> int:
        opened: list = []
        try:
            exposed: dict = {EXPOSE: [], EXPOSE_RO: []}
            for key, given in ((EXPOSE, writable), (EXPOSE_RO, read_only)):
                for path in given:
                    try:
                        opened.append(_opened(path, (expected or {}).get(path)))
                    except OSError as error:
                        raise runner.NotRun(f'{path} could not be given to the sandbox ({error.strerror}); the command '
                                            'was not run.', runner.UNSTARTED) from None
                    exposed[key].append(opened[-1])
            flags = SANDBOX | EXPOSE_PIDS | NOTIFY_START | (0 if network else NO_NETWORK)
            return bus.spawn(os.fsencode(cwd or folder),
                             [os.fsencode(word) for word in arguments(command, given_variables)], fds, {}, flags,
                             exposed)
        finally:
            for fd in opened:
                os.close(fd)
    running = launch(portal, folder, began, seconds, cancel, hidden, progress, started, spawn, PORTAL_WAY, keep, life,
                     stdin)
    said = runner._text(running.output.last(runner.TAIL_BYTES)).strip().splitlines()
    if running.relpid is None and any(CHDIR in line for line in said[-3:]):
        raise runner.NotRun(dropped_words(folder), DROPPED)  # the check's cause, as the result's code
    if running.given_up is not None:
        raise runner.NotRun('The Flatpak\'s sandbox did not say the command had started within '
                            f'{START_SECONDS:g} seconds, so it was ended'
                            + (f'; it said: {said[-1]}' if said else '') + '.', runner.UNSTARTED)
    form = runner.Form((), where)
    return runner._result(running, command, folder, form, seconds,
                          (running.ended_at or time.monotonic()) - running.started_at, running.started_at - began,
                          store, running.handle is not None)


def launch(holder: Portal, folder: str, began: float, seconds: float, cancel: Any, hidden: Iterable[str],
           progress: Optional[Callable[[dict], None]], started: Optional[Callable[[], None]],
           spawn: Callable[[Any, dict], int], way: Way = PORTAL_WAY, keep: Optional[Callable[[Any], str]] = None,
           life: Optional[float] = None, stdin: bool = False) -> '_Command':
    """What starting a command through a service on the session bus shares (the portal's `run`, and `tools.host`'s):
    within the folder's turn (`runner.turns`, until `began` + `seconds`), unless stopped first, `started()` called,
    the connection had (`holder.connected`), and on the command's own thread `spawn(bus, fds)` called with standard
    input `/dev/null` (a pipe with `stdin`) and standard output and error one pipe (`fds`, by number), which gives the
    service's number for the command; the command then watched there to its end (`_Command`, as `way` says), its
    output read, and waited for here for `seconds`, then kept with `keep` for at most `life` from its start or ended
    (`runner.handed`, WP-266). NotRun, in words, where it was not started."""
    with runner.turns([folder], began + seconds, cancel):
        if runner._cancelled(cancel):
            raise runner.NotRun('The command was stopped before it started; it was not run.', runner.STOPPED)
        if started is not None:
            started()
        try:
            bus = holder.connected()
        except Exception as error:
            log.warning('The session bus could not be reached to start a command: %s', _said(error))
            raise runner.NotRun(way.unreachable, runner.UNSTARTED) from None
        running = _Command(holder, bus, cancel, runner._Hidden(hidden), progress, folder, way, stdin)
        lasts = max(seconds, life) if keep is not None and life is not None and runner._fits(life) else seconds
        running.life = lasts
        try:
            running.launch(spawn, lasts)
        except Exception as error:  # no thread to be had: nothing was started
            raise runner.NotRun(way.unstarted.format(said=_said(error)), runner.UNSTARTED) from None
        running.spawned.wait()
        if running.unstarted is not None:
            raise running.unstarted
        until = running.started_at + seconds
        if keep is not None and not running.done.wait(max(0.0, until - time.monotonic())):
            # Kept only once the service said it started: one given up before then is never left under a handle
            # nobody was told of, and is ended and said as one not started.
            running.start_known.wait(max(0.0, running.started_at + START_SECONDS - time.monotonic()) + KILL_SECONDS)
            if not running.seen_start:
                keep = None
        runner.handed(running, until, keep)
    return running


def check(workspaces: str, folder: Optional[str] = None, portal: Optional[Portal] = None,
          seconds: float = CHECK_SECONDS) -> contain.Check:
    """The start-up check in the Flatpak (see the module): `true`, started in a folder made for it in `workspaces`
    (made where it is not there) and removed after, or in `folder` where one is given; the mode, with the cause and
    words of a failure."""
    portal = portal or shared()
    try:
        bus = portal.connected()
    except Exception as error:
        return _no_bus(error)
    try:
        version, supports = bus.properties()
    except Exception as error:
        return _refused(error)
    if version < LEAST_VERSION or not supports & SUPPORTS_EXPOSE_PIDS:
        return _failed(PORTAL_OLD, _('Commands cannot run: the system’s Flatpak is too old for the sandbox Tureen '
                                     'starts commands in (its portal is version {version}). Update Flatpak to run '
                                     'commands.').format(version=version), f'version {version}, supports {supports}')
    made = None
    try:
        if folder is None:
            os.makedirs(workspaces, 0o700, exist_ok=True)
            folder = made = tempfile.mkdtemp(prefix='.check-', dir=workspaces)
        return _checked(portal, bus, folder, seconds)
    except OSError as error:
        return _failed(FOLDER, _('Commands cannot run: the folder for the check could not be given to the sandbox '
                                 '({error}).').format(error=error.strerror or error), str(error))
    finally:
        if made is not None:
            shutil.rmtree(made, ignore_errors=True)


def _no_bus(error: Any) -> contain.Check:
    return _failed(NO_BUS, _('Commands cannot run: Tureen cannot reach the session bus, through which the Flatpak’s '
                             'sandbox for commands is started.'), _said(error) if isinstance(error, BaseException)
                   else str(error))


def _refused(error: BaseException) -> contain.Check:
    said = _said(error)
    if any(name in str(getattr(error, 'message', error)) for name in MISSING_NAMES):
        return _failed(PORTAL_MISSING, _('Commands cannot run: the Flatpak portal (flatpak-portal) is not running on '
                                         'this system.'), said)
    return _failed(PORTAL_REFUSED, _('Commands cannot run: the Flatpak portal refused to start the sandbox for '
                                     'commands ({said}).').format(said=said), said)


def _checked(portal: Portal, bus: Any, folder: str, seconds: float) -> contain.Check:
    """`true` in `folder`, in the sandbox, without exposed PIDs (see the module)."""
    given = _opened(folder)
    read, write = os.pipe()
    null = os.open(os.devnull, os.O_RDONLY | os.O_CLOEXEC)
    try:
        variables = environment(None, None, os.path.expanduser('~'))[0]
        try:
            pid = bus.spawn(os.fsencode(folder), [os.fsencode(word) for word in arguments('true', variables)],
                            {0: null, 1: write, 2: write}, {}, SANDBOX | NO_NETWORK, {EXPOSE: [given]})
        except Exception as error:
            os.close(read)
            return _refused(error)
        portal.watching(pid)
    finally:
        for fd in (given, write, null):
            os.close(fd)
    try:
        found = portal.wait(pid, time.monotonic() + seconds, bus=bus)
        if 'exited' not in found and bus.closed():
            return _no_bus('the connection to the session bus was lost during the check')
        if 'exited' not in found:
            try:
                bus.signal(pid, signal.SIGKILL, True)
            except Exception as error:
                log.warning('The check\'s sandbox %s could not be signalled: %s', pid, _said(error))
            portal.wait(pid, time.monotonic() + KILL_SECONDS, bus=bus)
            return _failed(TIMED_OUT, _('The sandbox for commands did not start within {seconds} seconds.').format(
                seconds=f'{seconds:g}'), f'no exit within {seconds:g} seconds')
        said = b''
        if select.select([read], [], [], runner.DRAIN_SECONDS)[0]:
            os.set_blocking(read, False)
            try:
                said = os.read(read, 4096)
            except OSError:
                said = b''
    finally:
        os.close(read)
        portal.forget(pid)
    code = _status(found['exited'])
    if code == 0:
        return contain.Check(contain.CONTAINED, sentence=contained_words(), kind=contain.FLATPAK_SANDBOX)
    lines = [line.strip() for line in said.decode('utf-8', 'replace').splitlines() if line.strip()]
    line = lines[-1] if lines else f'exit status {code}'
    detail = f'the sandbox exited with {code}: {line}'
    if 'Can\'t chdir' in line:
        return _failed(DROPPED, _('Commands cannot run in this folder: the Flatpak’s sandbox can be given only folders '
                                  'Tureen sees through a real mount, not folders picked in the file chooser.'), detail)
    return _failed(OTHER, _('Commands cannot run: the Flatpak’s sandbox for commands failed with “{line}”.')
                   .format(line=line), detail)


__all__ = ['Bus', 'NETWORK_WHERE', 'NO_NETWORK_WHERE', 'Portal', 'TOOLS', 'arguments', 'check', 'close',
           'contained_words', 'environment', 'network_words', 'readable_words', 'run', 'shared', 'spawn_params']
