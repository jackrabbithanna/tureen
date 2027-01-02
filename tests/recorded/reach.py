"""The one place where the recorder reaches into Tureen: every import of it, every patch, and the reason of each. A package
that moves a file mends the names here and nowhere else in this folder.

The engine side is Tureen's daemon, started as a client starts it and served over its own socket, in a process of its own
(`python3 reach.py DATA RUNTIME`, `daemon_child`). The scenes speak to it through `engine.client.EngineClient`, as the
window does (`connected`), and their requests are made by the builders the window uses (`BUILD`).

**What is patched, and why.** In the daemon's process alone:

1. The clock (`Clock`): `time.time` gives a fixed instant, moved by the scene, so that every time stored is the same.
   `time.monotonic` stays as it is, since waits and deadlines rest on it.
2. The ids (`ids_in_order`): `uuid.uuid4` and the tokens of `secrets` are numbered, so that what is sorted by an id is
   sorted the same way, and carry a mark by which an id Tureen made is told from everything else (`labels`).
3. The companies' addresses (`redirect`): a message to one goes to the scripted host. libsoup's own constructor is patched,
   which every request of Tureen's is made by, and not one of the providers.
4. The keys (`keys_in`): kept in a file of the scene's, never the desktop's keyring. `credentials.CredentialStore` is patched
   in its own module, before any other is imported, so that whoever makes one is given this.
5. `flatpak.FLATPAK_INFO`: the recorder runs in the Flatpak's build folder, which is no Flatpak of Tureen's.
6. `places.BUILTIN_FOLDER`: Tureen's own skills are read from a copy under `/tmp`, for an agent is told where a skill it loads
   lies, and that is to be the same wherever this tree stands.
7. `runner.ACTIVITY_SECONDS`: what a command says while it runs is told to the run's log only where the scene asks for it
   (`recorder/activity`), and its command waits after it has spoken. Of a command that ends at once it is chance whether the
   runner's look comes before its end, and so whether there is an event.
8. Each tool's `run` (`counted`): what it did is counted there, as it is done, and not read from the log.

Calls are added to the daemon's table, as its `methods` are for: `recorder/settled`, answered once nothing is in
progress, `recorder/stored`, once all there is to store is stored, `recorder/ran`, what the tools did, `recorder/signIn`, and `recorder/activity`."""
import json
import mmap
import os
import shutil
import signal
import struct
import sys
import threading
import time
import uuid
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path[:0] = [str(ROOT), str(ROOT / 'tests')]

WINDOW, COMMAND = 'window', 'command'
VERSION = '0.0-recorded'
LIFE = 400  # seconds a daemon lives at most, whatever happens
# The instant a scene begins, and the data folder before it: 2031-03-04 05:00 and the day before, 09:00, UTC.
BEGIN, BEFORE = 1930366800, 1930294800
MARK, MARK_OF_FOLDER = 'c0de', 'f01d'  # what an id begins with: one a scene made, and one of the data folder


class Clock:
    """A time in a file both processes have: whole minutes since `BEGIN`, moved by the scene alone. Each look at it in
    between is a millisecond later than the one before, so that what is sorted by time has one order."""

    def __init__(self, path, begin=BEGIN):
        if not os.path.exists(path):
            with open(path, 'wb') as file:
                file.write(struct.pack('<qq', begin, 0))
        with open(path, 'r+b') as file:
            self._shared = mmap.mmap(file.fileno(), 16)
        self._lock, self._minute, self._looks = threading.Lock(), -1, 0

    def forward(self, minutes=1):
        begin, now = struct.unpack('<qq', self._shared[:])
        self._shared[:] = struct.pack('<qq', begin, now + minutes)

    def time(self):
        begin, minute = struct.unpack('<qq', self._shared[:])
        with self._lock:
            if minute != self._minute:
                self._minute, self._looks = minute, 0
            self._looks += 1
            # Never a whole second, which another look might be: that one is stored as it is a label's to tell.
            return begin + minute * 60 + min(self._looks + (self._looks - 1) // 999, 59999) / 1000

    def taken(self):
        """Have this process read the time here."""
        time.time = self.time
        time.time_ns = lambda: int(self.time() * 1e9)
        # Both look at the system's clock where they are given no time.
        localtime, strftime = time.localtime, time.strftime
        # `staticmethod`, for `logging.Formatter` has the first as its own member, where a plain function would be given it too.
        time.localtime = staticmethod(lambda seconds=None: localtime(self.time() if seconds is None else seconds))
        time.strftime = staticmethod(lambda form, at=None: strftime(form, time.localtime() if at is None else at))


def ids_in_order(first, mark=MARK):
    """Number the ids this process makes from `first` on, each told as one by `mark`."""
    import itertools
    import secrets
    numbers = itertools.count(first)
    lock = threading.Lock()

    def number():
        with lock:
            return f'{mark}{next(numbers):04x}'

    def token_hex(size=32):
        return (number() + 'e' * 2 * size)[:2 * size]
    uuid.uuid4 = lambda: uuid.UUID(f'{number()}-{mark}-4{mark[1:]}-8{mark[1:]}-{mark}00000000')
    secrets.token_hex = token_hex
    secrets.token_urlsafe = lambda size=32: token_hex(size)


def redirect():
    """Lead what is sent to a company's address to the scripted host's port for it."""
    import gi
    gi.require_version('Soup', '3.0')
    from gi.repository import Soup

    from host import PORTS
    made = Soup.Message.new

    def new(method, address):
        for origin, port in PORTS.items():
            for real, here in ((origin, 'http'), (origin.replace('http', 'ws', 1), 'ws')):
                if address == real or address.startswith(real + '/'):
                    address = f'{here}://127.0.0.1:{port}{address[len(real):]}'
        return made(method, address)
    Soup.Message.new = new


def keys_in(path):
    """A store of keys whose content is the file `path`, written as the daemon ends."""
    from host_kit import MemoryKeys
    keys = MemoryKeys()
    kept = {}
    if os.path.exists(path):
        with open(path, encoding='utf-8') as file:
            kept = json.load(file)
    keys.saved.update(kept.get('hosts', {}))
    keys.server_secrets.update({tuple(key): value for key, value in kept.get('servers', [])})
    keys.chatgpt.update({tuple(key): value for key, value in kept.get('chatgpt', [])})

    def save():
        with open(path, 'w', encoding='utf-8') as file:
            json.dump({'hosts': keys.saved, 'servers': [[list(key), value] for key, value in keys.server_secrets.items()],
                       'chatgpt': [[list(key), value] for key, value in keys.chatgpt.items()]}, file, indent=1)
    return keys, save


def refused(*_args, **_named):
    raise AssertionError("The desktop's keyring is never to be reached here")


def signed_in(folder, keys, host_id):
    """A sign-in to a ChatGPT plan, as its end leaves it: no browser is opened and nobody is asked."""
    from src.chatgpt_oauth import PLAN, Tokens
    from src.chatgpt_records import Records, Registration
    records = Records(Path(folder), keys, host_id)
    tokens = Tokens('made-up-identity', 'made-up-key-of-the-plan', 'made-up-refresh', (PLAN,), time.time(), 40 * 86400, None)
    records.save(records.slot, Registration(subject='made-up-person', client_id='made-up-client', tokens=tokens))
    records.grant(True)
    records.mark('signedIn')


def counted(ran):
    """Count in `ran` what each tool does, where it does it: in its own `run`, and once where that calls a parent's."""
    import functools

    from src.tools import Tool
    inside = threading.local()
    lock = threading.Lock()

    def wrapped(run):
        @functools.wraps(run)
        def counting(self, *args, **named):
            held = getattr(inside, 'tools', ())
            if self in held:
                return run(self, *args, **named)
            with lock:
                ran[self.name] = ran.get(self.name, 0) + 1
            inside.tools = (*held, self)
            try:
                return run(self, *args, **named)
            finally:
                inside.tools = held
        return counting

    def every(kind):
        for child in kind.__subclasses__():
            if 'run' in vars(child):
                child.run = wrapped(child.run)
            every(child)
    every(Tool)


def daemon_child(data, runtime, first, mark):
    signal.alarm(LIFE)
    sys.path.insert(0, str(Path(__file__).parent))
    Clock(os.environ['RECORDED_CLOCK']).taken()
    ids_in_order(first, mark)
    redirect()
    keys, save = keys_in(os.environ['RECORDED_KEYS'])
    from src import credentials
    # Before anything takes it from there; and whoever had the real one all the same could not make one with it.
    credentials.CredentialStore.__init__ = refused
    credentials.CredentialStore = lambda: keys
    from src import daemon, flatpak
    from src.engine.server import WINDOW as ACCESS
    from src.engine.server import Method
    from src.skills import places
    from src.tools import runner
    told, runner.ACTIVITY_SECONDS = runner.ACTIVITY_SECONDS, float('inf')
    flatpak.FLATPAK_INFO = os.path.join(runtime, 'no-flatpak-info')
    skills = os.path.join(os.path.dirname(data), 'built-in-skills')
    if not os.path.isdir(skills):
        shutil.copytree(places.BUILTIN_FOLDER, skills)
    places.BUILTIN_FOLDER = skills
    ran = {}

    def methods(served):
        counted(ran)
        context, engine = served.runtime.context, served.runtime.engine

        def once(quiet_now):
            """A call answered once `quiet_now()` holds at several looks running."""
            def settled(_caller, _params):
                quiet, until = 0, time.monotonic() + 30
                while quiet < 4:
                    if time.monotonic() > until:
                        return {'settled': False}
                    quiet = quiet + 1 if quiet_now() else 0
                    time.sleep(0.01)
                return {'settled': True}
            return settled
        stored = context.storage.writer

        def sign_in(_caller, params):
            signed_in(data, keys, params['id'])
            return {}

        def activity(_caller, _params):
            runner.ACTIVITY_SECONDS = told
            return {}
        return [Method('recorder/activity', ACCESS, activity), Method('recorder/settled', ACCESS, once(lambda: engine.idle and stored.idle and context.idle)),
                Method('recorder/stored', ACCESS, once(lambda: stored.idle)), Method('recorder/ran', ACCESS, lambda *_args: dict(ran)),
                Method('recorder/signIn', ACCESS, sign_in)]
    try:
        return daemon.main(['--data', data, '--runtime', runtime], VERSION, methods=methods)
    finally:
        save()


def connected(path, kind, tap):
    """A client of the daemon at the socket `path`, as the window or a command is one; `tap` is told all that crosses."""
    from src.engine.client import EngineClient
    from src.engine.connection import Connection, hello
    return EngineClient(Connection.open(path, hello('recorder', VERSION, kind), timeout=20, tap=tap))


def socket_path(runtime):
    from src.engine import attach
    return attach.socket_path(runtime)


def calling(client, method):
    """The client's function for the protocol's call `method`."""
    from src.engine import own
    if method.startswith('recorder/'):
        return lambda params: client.connection.call(method, params, 60)
    return getattr(client, own.CALLS.get(method) or {
        'SendMessage': 'send', 'GetTask': 'get_task', 'ListTasks': 'list_tasks', 'CancelTask': 'cancel_task',
        'runs/pause': 'pause', 'runs/stopSubagent': 'stop_subagent', 'runs/get': 'get_run', 'events/read': 'read_events',
        'sessions/get': 'get_session', 'sessions/read': 'read_session', 'sessions/delete': 'delete_session'}[method])


def refusals():
    """What a call is refused with, as the client raises it."""
    from src.engine.errors import EngineError
    return EngineError


def build():
    """The builders of requests the window uses, by kind, and the records they are made of."""
    from types import SimpleNamespace

    from src import chat_run, comparison, decision_run, generate_run, image_run, model_conversation, plan_comments, records, tool_run
    from src.agent import request as agent_request
    from src.engine import events, records as engine_records
    return SimpleNamespace(
        chat=chat_run, comparison=comparison, decision=decision_run, generate=generate_run, image=image_run,
        conversation=model_conversation, tool=tool_run, agent=agent_request, comments=plan_comments, settings=records,
        events=events, records=engine_records)


if __name__ == '__main__':
    sys.exit(daemon_child(sys.argv[1], sys.argv[2], int(sys.argv[3]), sys.argv[4]))
