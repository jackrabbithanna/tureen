"""The window's tests as the application runs: its views reach sessions, history, drafts, artifacts, hosts, models,
settings and the knowledge library through the engine's calls alone, made over a real socket, for the window is always
a client of the daemon's.

A window's test case calls `connect(self)` as it sets up, once its runtime (or its context with an engine) is made and
before any view is; `test_ui.UITests.setUp` does, and most cases set up by it. The engine (`self.runtime.engine`, or
`self.context.engine` for a case with no runtime) is then a `SocketEngine` whose calls an `EngineClient` makes over a
Unix socket to a `Server` serving the engine in this process (`engine.inner`), `self.context.directory` follows that
client, and `self.context` is a guard: of the context a view gets only `CONTEXT_IN_VIEWS` (the store not at all), of the
services only `SERVICES_IN_VIEWS`, each with its owner; anything else a view asks fails the test. A window gets the
window's context over that client (`runtime.window_context()`), as the application's has. The test's own `self.storage`
stays the store, to set up and check what it reads, and the test itself reaches the context and services whole. What a
test writes straight to the store with no notice, the window learns by `self.context.directory.load()`.
"""
import os
import shutil
import sys
import tempfile

import test_architecture as architecture
from engine_modes import CALLS, SocketEngine
from src.engine.calls import EngineService
from src.engine import client as client_module
from src.engine.client import EngineClient
from src.engine.connection import Connection, hello
from src.engine.server import Server
from src.directory import Directory
from src.window_context import WindowContext

# The files of the view side, whose reach the guards hold to the tables.
VIEWS = {str(path) for path in architecture.view_modules()}


TESTS = os.path.dirname(os.path.abspath(__file__))
# The window's context itself, which holds the services it lends the views: what it asks of them is its own.
CONTEXT = str(architecture.ROOT / 'src' / 'window_context.py')


def _from_a_view(depth=2):
    """Whether a view is asking: a view's frame between the guarded object and the test, however many helpers
    outside the views it went through."""
    frame = sys._getframe(depth)
    while frame is not None:
        name = frame.f_code.co_filename
        if name == CONTEXT:
            return False
        if name in VIEWS:
            return True
        if os.path.dirname(os.path.abspath(name)) == TESTS:
            return False
        frame = frame.f_back
    return False


class GuardedServices:
    """The services as a view meets them here: what `SERVICES_IN_VIEWS` lists. A test reaches all of them."""

    def __init__(self, services, faults):
        object.__setattr__(self, '_services', services)
        object.__setattr__(self, '_faults', faults)

    def __getattr__(self, name):
        if name not in architecture.SERVICES_IN_VIEWS and _from_a_view():
            self._faults.append(f'services.{name}')
            raise AttributeError(f'A view used services.{name}, which is the engine\'s')
        return getattr(self._services, name)


class _Engine(SocketEngine):
    """The engine over the socket, as a view meets it: what a client has. A member the client does not mirror
    (the engine's store, its writer, its tables) is the test's own to reach, never the application's."""

    def __getattr__(self, name):
        if name in client_module.NOT_MIRRORED and os.sep + 'src' + os.sep in sys._getframe(1).f_code.co_filename:
            faults = object.__getattribute__(self, 'faults')
            faults.append(f'engine.{name}')
            raise AttributeError(f'A view used engine.{name}, which a client of the daemon has not')
        return super().__getattr__(name)

    @property
    def stopped(self):  # as the window asks its client: the connection gone
        return self.client.stopped


def _call(name):
    def made(self, *args, **kwargs):
        return getattr(self.client, name)(*args, **kwargs)
    made.__name__ = name
    return made


# Each call is a method of the class as well, for a test that patches it there.
for _name in CALLS:
    setattr(_Engine, _name, _call(_name))


class _Context:
    """The application's context as a view meets it here: the services guarded, the engine over the socket and its
    directory, and of the rest what `CONTEXT_IN_VIEWS` lists."""

    def __init__(self, context, faults, **given):
        object.__setattr__(self, '_context', context)
        object.__setattr__(self, '_faults', faults)
        for name, value in given.items():
            object.__setattr__(self, name, value)

    def __getattr__(self, name):
        if name not in architecture.CONTEXT_IN_VIEWS and _from_a_view():
            self._faults.append(f'context.{name}')
            raise AttributeError(f'A view used context.{name}, which is the engine\'s')
        return getattr(self._context, name)

    def __setattr__(self, name, value):
        setattr(self._context, name, value)

    def __delattr__(self, name):  # a patch of the test's ending
        delattr(self._context, name)


class _Runtime:
    """The runtime with its engine reached over the socket, and a window's context over it."""

    def __init__(self, runtime, engine):
        object.__setattr__(self, '_runtime', runtime)
        object.__setattr__(self, 'engine', engine)

    @property
    def context(self):
        return self._context

    def window_context(self):
        """The window's context, its directory read as a window reads it where it attaches: what a test has written or
        patched since `connect` is in it."""
        self._window.directory.load()
        return self._window

    def __getattr__(self, name):
        return getattr(self._runtime, name)


def connect(case):
    """Have `case` reach its engine over a socket from here on, as the application's window does. Called before a case adds
    the cleanup that closes its views, so that what is made here ends after it."""
    case.faults = []
    made: list = []
    case.addCleanup(_end, case, made)
    runtime = getattr(case, 'runtime', None)
    inner = runtime.engine if runtime is not None else case.context.engine
    folder = tempfile.mkdtemp(prefix='tw')
    made.append(lambda: shutil.rmtree(folder, True))
    path = os.path.join(folder, 's')
    server = Server(path, EngineService(inner, f'unix:{path}', '0.0-test'), marks=lambda _sock: False).start()
    made.append(server.stop)
    client = EngineClient(Connection.open(path, hello('test', '0', 'window')))
    made.append(client.close)
    engine = _Engine(inner, client)
    object.__setattr__(engine, 'faults', case.faults)
    services = GuardedServices(case.context.services, case.faults)
    directory = Directory(engine, services).start()
    made.append(directory.stop)
    directory.load()
    case.context = _Context(case.context, case.faults, services=services, engine=engine, directory=directory)
    if runtime is not None:
        case.runtime = _Runtime(runtime, engine)
        object.__setattr__(case.runtime, '_context', case.context)
        object.__setattr__(case.runtime, '_window', WindowContext(engine, close=runtime.stop, services=services,
                                                                  directory=directory))


def _end(case, made):
    for end in reversed(made):
        end()
    case.assertEqual(case.faults, [], 'A view used the store, the services or the context for what the engine\'s '
                                      'calls do')
