"""The engine's tests in two modes: against the in-process engine, and over the socket. In the second, `self.engine`
is a `SocketEngine`: the engine's calls go through an `EngineClient` connected over a real Unix socket to a
`Server` serving the same engine in this process, and everything else (the scripted kinds, patches, `stop`,
`idle`, the store, the engine's tables) is the engine's own, so a test reads the same either way.

`over_socket` makes, for every case class of a module, its twin in the socket mode, named `<Class>OverSocket`, so
a test added to a case class runs in both. A test that cannot apply over the socket is named in the module's
`EXCLUDED` as `Class.test: (mark, why)`, and skipped in the twin. Each is a test that fails over the socket for
that reason, or would by a race (a hold the test waits for out, a timeout), so it is not run to be seen to
fail; `mark` is what in its source the reason rests on, and `test_client` fails when an entry names no test or
its test no longer holds its mark, as when a listed test is rewritten so that it could pass.
"""
import os
import shutil
import tempfile
import threading
import unittest
import uuid

from src.engine import client as client_module
from src.engine import own
from src.engine.calls import EngineService
from src.engine.client import EngineClient
from src.engine.connection import Connection, hello
from src.engine.server import Server

# The engine's calls a client has: these go through the socket.
CALLS = frozenset(client_module.MIRRORED) - {'queue_limit', 'stopped'}
SUFFIX = 'OverSocket'


class SocketEngine:
    """The engine as a test drives it in the socket mode: its calls are `client`'s; `queue_limit`, the bound on a
    subscriber's waiting items, is the client's too; every other member is the engine's. A call patched on it
    (`patch.object(self.engine, 'subscribe_events', ...)`) is patched here."""

    def __init__(self, engine, client: EngineClient):
        object.__setattr__(self, 'inner', engine)
        object.__setattr__(self, 'client', client)

    def __getattr__(self, name):
        if name in CALLS or name == 'queue_limit':
            return getattr(self.client, name)
        return getattr(self.inner, name)

    def __setattr__(self, name, value):
        if name in CALLS:
            object.__setattr__(self, name, value)
        elif name == 'queue_limit':
            self.client.queue_limit = value
        else:
            setattr(self.inner, name, value)

    def __delattr__(self, name):
        if name in CALLS:
            object.__delattr__(self, name)
        else:
            delattr(self.inner, name)


class OverSocket:
    """The socket mode of a case class whose `open` starts a runtime and sets `self.engine`: a server for that
    engine on a socket in a short temporary folder, nothing marked, and a client of it as `self.engine`."""

    mode = 'socket'

    def open(self):
        runtime = super().open()
        engine = runtime.engine
        folder = tempfile.mkdtemp(prefix='tc')
        self.addCleanup(shutil.rmtree, folder, True)
        path = os.path.join(folder, 's')
        server = Server(path, EngineService(engine, f'unix:{path}', '0.0-test'), marks=lambda _sock: False).start()
        self.addCleanup(server.stop)
        made = EngineClient(Connection.open(path, hello('test', '0', 'window')))
        self.addCleanup(made.close)
        self.engine = SocketEngine(engine, made)
        return runtime


def heard(engine, wait: float) -> list:
    """The engine's change notices from now on, in the list returned. A write made before (a setUp's) may still be
    on its way over the socket, so a fence is told after it, and only what comes after the fence is kept: the
    notices of a connection come in the order they were told."""
    fence = {'method': own.SETTINGS_CHANGED, 'params': {'keys': [f'test.fence.{uuid.uuid4()}']}}
    found: list = []
    passed = threading.Event()

    def deliver(notice):
        if passed.is_set():
            found.append(notice)
        elif notice == fence:
            passed.set()
    engine.listen_changes(deliver)
    engine._changed(fence['method'], fence['params'])
    if not passed.wait(wait):
        raise AssertionError('The fence was not told')
    return found


def cases(namespace, base):
    """The case classes a module defines on `base`, by name."""
    return {name: case for name, case in namespace.items()
            if isinstance(case, type) and issubclass(case, base) and case.__module__ == namespace['__name__']
            and not name.endswith(SUFFIX) and unittest.defaultTestLoader.getTestCaseNames(case)}


def over_socket(namespace, base, excluded):
    """Put each case class's socket twin in `namespace`; the tests `excluded` names are skipped there."""
    for name, case in cases(namespace, base).items():
        twin = type(name + SUFFIX, (OverSocket, case), {'__module__': namespace['__name__'],
                                                        '__qualname__': name + SUFFIX})
        for test in unittest.defaultTestLoader.getTestCaseNames(case):
            if f'{name}.{test}' in excluded:
                _mark, why = excluded[f'{name}.{test}']
                setattr(twin, test, unittest.skip(f'Not over the socket: {why}')(getattr(case, test)))
        namespace[twin.__name__] = twin
