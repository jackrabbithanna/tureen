"""The window's tests with no database connection: the views reach sessions, history, drafts, artifacts, hosts,
models, settings and the knowledge library through the engine's calls alone, made over a real socket.

`no_database(namespace, included, excluded)` makes, for each case class `included` names, its twin
`<Class>NoDatabase`: the engine (`self.runtime.engine`, or `self.context.engine` for a case with no runtime) is a
`SocketEngine` whose calls an `EngineClient` makes over a Unix socket to a `Server` serving the engine in this
process, `self.context.directory` follows that client, and `self.context` is a guard: of the store a view gets only
what `test_architecture.STILL_ON_STORAGE` lists, of the context only `CONTEXT_IN_VIEWS`, of the services only
`SERVICES_IN_VIEWS`, each with its owner; anything else a view asks fails the test. The test's own `self.storage`
stays the store, to set up and check what it reads, and the test itself reaches the context and services whole. A
case whose `setUp` makes views splits it into `prepare` and `make_views`, which its twin calls with the guards in
between. A twin runs the tests `included` names (all of the class's for ALL, less those `excluded` names, each with why);
`test_window_modes` holds the tables to the tests they name.
"""
import os
import shutil
import sys
import tempfile
import unittest

import test_architecture as architecture
from engine_modes import SocketEngine
from src.engine.calls import EngineService
from src.engine import client as client_module
from src.engine.client import EngineClient
from src.engine.connection import Connection, hello
from src.engine.server import Server
from src.directory import Directory

SUFFIX = 'NoDatabase'
ALL = 'all'
# The modules that make twins, for `test_window_modes` to read their tables.
MODULES = ('test_history_sidebar', 'test_chat_view', 'test_comparison_view', 'test_decision_view',
           'test_image_view', 'test_model_conversation', 'test_cloud', 'test_ui', 'test_preferences', 'test_knowledge',
           'test_collections', 'test_knowledge_hosts', 'test_usability', 'test_web_import')
# The files of the view side, whose reach the guards hold to the tables.
VIEWS = {str(path) for path in architecture.view_modules()}


TESTS = os.path.dirname(os.path.abspath(__file__))


def _from_a_view(depth=2):
    """Whether a view is asking: a view's frame between the guarded object and the test, however many helpers
    outside the views it went through."""
    frame = sys._getframe(depth)
    while frame is not None:
        name = frame.f_code.co_filename
        if name in VIEWS:
            return True
        if os.path.dirname(os.path.abspath(name)) == TESTS:
            return False
        frame = frame.f_back
    return False


class Guarded:
    """The store as a view meets it here: what the table lists, and nothing else."""

    def __init__(self, storage, faults):
        object.__setattr__(self, '_storage', storage)
        object.__setattr__(self, '_faults', faults)

    def _allowed(self, name):
        if name not in architecture.STILL_ON_STORAGE:
            self._faults.append(name)
            raise AttributeError(f'A view used storage.{name}, which goes through the engine\'s calls')

    def __getattr__(self, name):
        self._allowed(name)
        return getattr(self._storage, name)

    def __setattr__(self, name, value):
        self._allowed(name)
        setattr(self._storage, name, value)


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


class _Context:
    """The application's context as a view meets it here: the store and services guarded, the engine over the
    socket and its directory, and of the rest what `CONTEXT_IN_VIEWS` lists."""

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


class _Runtime:
    """The runtime with its engine reached over the socket."""

    def __init__(self, runtime, engine):
        object.__setattr__(self, '_runtime', runtime)
        object.__setattr__(self, 'engine', engine)

    @property
    def context(self):
        return self._context

    def __getattr__(self, name):
        return getattr(self._runtime, name)


class NoDatabase:
    mode = 'no-database'

    def setUp(self):
        self.faults = []
        made = []
        self.addCleanup(self._end_no_database, made)  # first, so it runs after every other cleanup
        # A case that makes its views as it sets up makes them after the guards are in place.
        self.prepare() if hasattr(self, 'make_views') else super().setUp()
        runtime = getattr(self, 'runtime', None)
        inner = runtime.engine if runtime is not None else self.context.engine
        folder = tempfile.mkdtemp(prefix='tw')
        made.append(lambda: shutil.rmtree(folder, True))
        path = os.path.join(folder, 's')
        server = Server(path, EngineService(inner, f'unix:{path}', '0.0-test'), marks=lambda _sock: False).start()
        made.append(server.stop)
        client = EngineClient(Connection.open(path, hello('test', '0', 'window')))
        made.append(client.close)
        engine = _Engine(inner, client)
        object.__setattr__(engine, 'faults', self.faults)
        services = GuardedServices(self.context.services, self.faults)
        directory = Directory(engine, services).start()
        made.append(directory.stop)
        directory.load()
        self.context = _Context(self.context, self.faults, storage=Guarded(self.context.storage, self.faults),
                                services=services, engine=engine, directory=directory)
        if runtime is not None:
            self.runtime = _Runtime(runtime, engine)
            object.__setattr__(self.runtime, '_context', self.context)
        if hasattr(self, 'make_views'):
            self.make_views()

    def _end_no_database(self, made):
        for end in reversed(made):
            end()
        self.assertEqual(self.faults, [], 'A view used the store, the services or the context for what the '
                                          'engine\'s calls do')


def no_database(namespace, included, excluded):
    """Put each `included` case class's twin in `namespace`, running the tests it names (`ALL`: every one, less
    those `excluded` names as `Class.test: why`)."""
    for name, tests in included.items():
        case = namespace[name]
        every = unittest.defaultTestLoader.getTestCaseNames(case)
        kept = [test for test in every if f'{name}.{test}' not in excluded] if tests == ALL else list(tests)
        body = {'__module__': namespace['__name__'], '__qualname__': name + SUFFIX}
        body.update({test: None for test in every if test not in kept})
        namespace[name + SUFFIX] = type(name + SUFFIX, (NoDatabase, case), body)
