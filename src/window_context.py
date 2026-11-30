"""What the window holds: an engine, its copy of the hosts and the library (`Directory`), and its own workers.

The shipped window is a client (`attach`): its engine is the daemon's, reached through an `EngineClient`, which
`attach` starts when none serves the data folder. It builds no store, no provider and no service of the engine's, and
holds no lock of the data folder. An earlier version's daemon there is taken over (`engine_of`); a later one's is
left, and said. When the connection is lost it says so (`on_lost`) and attaches again (`reattach`), to the daemon
left or to a new one: the views keep the same `engine`, which now reaches the new connection.

The engine in process (`runtime.Runtime.window_context`) is for tests and tools alone: the application never makes
one. Closing then closes the engine too (`close`), and its runs end with the window (`runs_outlive` is False).

Its names are what the views may read (`tests/test_architecture.py`, CONTEXT_IN_VIEWS): `engine`, `directory`,
`services` (`control` and `lookups` alone), `idle`, `runs_outlive`, `close`, `on_lost`, `reattach` and `took_over`. An engine in
process lends its own workers through `LentServices`, which has those two alone."""
import threading
from gettext import gettext as _
from typing import Any, Callable, Optional

from .directory import Directory
from .engine.attach import TakeOverFailed, compare_versions, take_over
from .lanes import HostLanes, WorkerPool


class WindowServices:
    """The window's own workers: `control` for calls to the engine off the main loop, `lookups` for those about one
    server, a lane for each, so that one that does not answer holds up no other."""

    def __init__(self):
        self.control = WorkerPool(2, 'Control')
        self.lookups = HostLanes(2, 'Lookup')

    @property
    def idle(self) -> bool:
        return self.control.idle and self.lookups.idle

    def shutdown(self, wait=False):
        self.control.shutdown(wait=wait)
        self.lookups.shutdown(wait=wait)


class LentServices:
    """An engine in process's workers, as a window's (`WindowServices`): its `control` and `lookups` alone, which
    the engine shuts down as it stops."""

    def __init__(self, services):
        self.control = services.control
        self.lookups = services.lookups

    @property
    def idle(self) -> bool:
        return self.control.idle and self.lookups.idle

    def shutdown(self, wait=False):
        pass  # the engine's, which stops them


class Switch:
    """The engine the views hold: each call goes to the connection of the moment, which `reattach` replaces.
    `reattaches`: a connection lost is made again, so a write that finds it stopped is to be made later, not
    dropped (an engine in process that has stopped is gone with the window)."""

    def __init__(self, engine, reattaches=False):
        object.__setattr__(self, 'current', engine)
        object.__setattr__(self, 'reattaches', reattaches)

    def __getattr__(self, name: str) -> Any:
        return getattr(object.__getattribute__(self, 'current'), name)

    def __setattr__(self, name: str, value: Any):
        setattr(object.__getattribute__(self, 'current'), name, value)


class WindowContext:
    """See the module. `connect` makes an engine for a new connection (the client's `attached`); None for an engine
    in process, which is never lost. `close` ends what the engine is when the window has closed."""

    def __init__(self, engine, connect: Optional[Callable[[], Any]] = None, close: Optional[Callable[[], Any]] = None,
                 services=None, directory: Optional[Directory] = None):
        self.services = services or WindowServices()
        self.engine = Switch(engine, reattaches=connect is not None)
        self.directory = directory or Directory(self.engine, self.services).start()
        self.runs_outlive = connect is not None
        self._connect, self._close = connect, close
        self._lost_handlers: list = []
        self._lock = threading.Lock()
        self.lost: Optional[str] = None
        self.closed = False
        # What the take-over of an earlier daemon at the start answered (`engine_of`), or None.
        self.took_over: Optional[dict] = None
        self._watch(engine)

    @property
    def idle(self) -> bool:
        """Whether the calls asked of the engine on `control` are made: what the quit waits for. A lookup about a
        server (`lookups`) is a read, which the quit leaves."""
        return self.services.control.idle

    # A lost connection.

    def on_lost(self, handler: Callable[[str], Any]):
        """Call `handler(reason)` from the thread that lost it, each time the connection is lost; not on `close`."""
        self._lost_handlers.append(handler)

    def _watch(self, engine):
        if self._connect is None:
            return

        def lost(reason):
            with self._lock:
                if self.closed or object.__getattribute__(self.engine, 'current') is not engine:
                    return
                self.lost = reason
            for handler in list(self._lost_handlers):
                handler(reason)
        engine.on_lost(lost)

    def reattach(self):
        """Attach again, on the calling thread (never the main loop's): the views' engine reaches the new
        connection, and the directory follows its notices. Raises what attaching raised."""
        assert self._connect is not None, 'an engine in process is never lost'
        engine = self._connect()
        with self._lock:
            if self.closed:
                engine.close()
                return
            previous = object.__getattribute__(self.engine, 'current')
            object.__setattr__(self.engine, 'current', engine)
            self.lost = None
        previous.close()  # lost already; what still waits on it ends now
        self.directory.restart()
        self._watch(engine)  # lost already: told at once

    @property
    def stopped(self) -> bool:
        """Whether the engine of the moment takes no more calls: its connection was lost, or it has stopped."""
        return object.__getattribute__(self.engine, 'current').stopped

    # Closing.

    def close(self):
        """The window has closed: let go of the engine, then of the workers. An engine in process is stopped
        (`close` given), which shuts down the workers it lent."""
        with self._lock:
            if self.closed:
                return
            self.closed = True
        if self._close is not None:
            self._close()
            return
        self.directory.stop()
        object.__getattribute__(self.engine, 'current').close()
        self.services.shutdown(wait=False)


class OtherVersion(RuntimeError):
    """The daemon serving the data folder is another version of Tureen's, which this window does not take over and
    leaves serving: `newer` when it is later than this window's (Tureen was updated while this window was open),
    `unordered` when which is later cannot be told; else it is earlier and refused to make way."""

    def __init__(self, version: str, mine: str = ''):
        super().__init__(f'The daemon serving this data folder is Tureen {version}')
        self.version = version
        order = compare_versions(version, mine)
        self.newer, self.unordered = order == 1, order is None


def _served(engine) -> str:
    return str((engine.connection.server or {}).get('serverInfo', {}).get('version'))


def engine_of(version: str, **options):
    """(engine, took_over): a client of the daemon for the data folder at this window's `version` (`engine.client.
    attached`, whose `options` these are), off the main loop. An earlier daemon is taken over (PM7, C41): asked to
    exit, said in `progress` meanwhile, and attached anew once it has gone; `took_over` is its answer (`working`:
    its runs in progress, now interrupted), else None. `OtherVersion` for a later daemon or one that cannot be
    ordered against this version, and for an earlier one that would not go; `TakeOverFailed` for one that stays.
    Neither is signalled or touched."""
    from .engine.client import attached as client
    engine = client(version, **options)
    served = _served(engine)
    if served == version:
        return engine, None
    if compare_versions(served, version) != -1:
        engine.close()
        raise OtherVersion(served, version)
    progress = options.get('progress')
    if progress is not None:
        progress(_('Tureen was updated: closing the background service of version {0}…').format(served))
    try:
        took_over = take_over(engine.connection, version, served)
    except TakeOverFailed as failed:
        if failed.refused:
            raise OtherVersion(served, version) from failed
        raise
    finally:
        engine.close()
    engine = client(version, **options)
    if _served(engine) != version:
        engine.close()
        raise OtherVersion(_served(engine), version)
    return engine, took_over


def attached(version: str, **options) -> WindowContext:
    """The shipped window's context: a client of the daemon for the data folder, which `attach` starts when none
    serves it and an earlier one is taken over (`engine_of`, whose `options` these are). Called off the main loop:
    it may wait. `took_over` says what the take-over at the start found, for the window to say."""

    def connect():
        return engine_of(version, **options)[0]
    engine, took_over = engine_of(version, **options)
    context = WindowContext(engine, connect=connect)
    context.took_over = took_over
    return context
