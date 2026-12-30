"""`tureen daemon` for the daemon's tests: `src.daemon.main` with `socket_daemon`'s scripted kinds, in a process of
its own, as a client starts it.

    python3 tests/daemon_child.py [--life SECONDS] [--listen-fd FD [--listen-pid self|other]]
        [--start-delay SECONDS] [--stop-delay SECONDS] [--version VERSION] [--build STAMP] [--ignore-exit] [--run-user FOLDER]
        DAEMON-OPTIONS

It ends itself after `--life` seconds whatever happens (`signal.alarm`). With `--listen-fd`, it plays systemd:
the descriptor becomes 3 and `LISTEN_PID` names this process (or another, with `other`). The delays hold the
opening of the stores (as a long migration would) and their closing. Calls are added to the table:
`test/state` says how the daemon is, `test/orphan` starts a child that leaves an orphan, and `test/hold`
starts a child that connects to the daemon and holds its connection until the daemon closes it; `test/failWrites`
makes the store's next write fail `times` times, as a full disk would; `test/askExit` starts a child that asks the
daemon to exit for a later version (`daemon/exit`), as a window or as the `kind` given, and says what it was
answered; `test/command` runs `tureen tools list` (or the command `argv` names) of the `version` (and the `build`) given as a child
of the daemon (so marked) and says how it ended; `test/job` starts a job that works until a file `job-open` is made in the data folder.
A session whose id begins `gated:` works until a file `open` is made in the data folder; one whose id begins
`pauses:` says a word and waits for an answer; one whose id begins `asks:` asks a question that expires
(`approval.wait_seconds`, which `test/setting` sets), and once moved on finishes saying how: `answered`, or
`unanswered` with `unattended` when it was closed at once. `test/setting` sets a setting as the window's preferences do.
`test/mcpStart` starts the scripted MCP server (`tests/mcp_server_script.py`) with the `script` given, as the server
`id`, through the daemon's own holder of its stdio servers (`Daemon.servers`), with the waits of the ending `ending`
gives (two numbers), and says its process and log, whether it probed the server's form and the revision agreed;
with `stored`, the server is kept in the store first and started from its row there, and with `tools` its tool list
is read through the holder, so kept by the daemon, and its names said;
`test/keptLine` leaves a ChatGPT connection at rest to the server `url` names (`chatgpt_lines`);
`test/mcpEnd` ends it there and says how it ended. `test/mcpAccept` reads a stored server's tool list through the
holder, accepts its tools (all, or those `tools` names) and says which are registered.
Its notifications (`Daemon.notify_waiting`, `notifications`) go to the bus `--bus` names, a test's own with a fake
notification service (`tests/notify_service.py`); without it, to no bus at all, so that no test's daemon ever reaches
a desktop's.
With `--http-token` MCP over HTTP takes the token given (`daemon.HTTP_TOKEN`), a test's own; without it the token is
the one kept in memory for the keyring, made as HTTP is switched on (`mcp.http_token`), which a test reads as the window
does (`daemon/httpToken`), never on a command line.
With `--github PORT:CERTIFICATE` a skill's fetch from GitHub goes to that server of the test's own (`github_kit.GitHub.option`);
without it, nowhere: it connects to nothing (`skills.reaching.TESTS`). With `--skillsmp PORT:CERTIFICATE` a search of
SkillsMP goes to that one (`skillsmp_kit.SkillsMP.option`), and without it nowhere.

`--version` is the version the daemon says it is: a test's "old" daemon is this one with an earlier version, as
there is no earlier release with a daemon. `--build` is the stamp of its build (`attach.BUILD`), none without. With `--ignore-exit` it answers `daemon/exit` as accepted and does
nothing, as a daemon that hangs would.

`--run-user` is where it looks for the user's runtime folder when `XDG_RUNTIME_DIR` is not set, in place of
`/run/user`: a test names a folder of its own, never the real one.

With `--app` it serves the application's own kinds (`runtime.APP_KINDS`), as `tureen daemon` does, for a window
of the application to attach to: every Ollama host lists one model, `test`, whose chat says `Partial`, then waits
for the file `open` in the data folder (`GATE_SECONDS` at most) before it says ` answer` and ends (while it holds
`halfway`, it waits for `go-on` first and says ` meanwhile`, `gated_chat`); while the data
folder holds `chat.json`, its chat gives the replies scripted there instead, and it calls tools. A host is told
apart by its address (`listed_models`): one holding `down` fails every request, one holding `hostile` lists a model
whose name holds an escape sequence and a line break, one holding `many` lists `MANY` models, and `EMBED_HOST` lists the embedding model of the collection
`test/collection` makes, whose embedding is patched (`embedded`: it fails, or waits at a gate, while the data folder
holds `embed-fails`, `embed-gate` or `embed-stuck`, a stuck one making `embed-cancelled` once asked to stop), and a
document's import waits, once written, while it holds `import-gate` (`held_import`); `test/allowed` sets a profile's allowed models.
Whatever its kinds, its keys are kept in memory (`host_kit.MemoryKeys`, `keys_in_memory`): no test reaches the desktop's
keyring, and `--keyring locked` or `absent` says the keyring was last found so, MCP over HTTP's token then neither read
nor kept until `test/keyring` says otherwise. With `--fail-open` its engine cannot open
the data folder, as a database that cannot be upgraded; with `--migrate SECONDS` opening it says what an upgrade
says, as it would, and takes that long. With `--kit` the test tools (`tool_kit.kit_tools`) are registered beside the
product's as it starts (with `--kit-preset`, also in the preset a new agent session and a command's recipe run
use), and `test/rule` adds a rule to its store as the window's answers would (`RuleStore.add`'s
arguments, as `{args, named}`). With `--models` every host also makes decisions and images (`models_patched`):
`decide` answers with `decided.json` in the data folder when there is one, else the fixture's answer, and writes
what it was sent to `decide-call.json` there; `generate_image` answers with two images when the prompt holds `two`,
else one, and writes what it was sent to `image-call.json`; while the data folder holds `models-gate`, either first
waits at the gate `open`. It is not in the Flatpak (CF4), though the tests run in its build folder, unless
`--flatpak` says it is: then no server is started over stdio.
"""
import argparse
import ctypes
import json
import os
import subprocess
import sys
import threading
import time
from pathlib import Path
from typing import Optional

ROOT = Path(__file__).resolve().parents[1]
if __name__ == '__main__':
    sys.path[:0] = [str(ROOT), str(ROOT / 'tests')]

import runner_home  # noqa: E402
import socket_daemon  # noqa: E402
from src.engine import events as ev  # noqa: E402
from src.engine.run import Finish, Paused  # noqa: E402

LIFE = 60
TOOLKIT = ('gi.repository.Gtk', 'gi.repository.Adw', 'gi.repository.Gdk')
# The orphan sleeps this long; the child that leaves it exits with ORPHANING, waited for by the call itself.
ORPHAN_SECONDS, ORPHANING = 3.0, 7
ORPHAN = ('import os, sys, time\n'
          'pid = os.fork()\n'
          'if pid:\n'
          '    print(pid, flush=True)\n'
          '    os._exit(%d)\n'
          'devnull = os.open(os.devnull, os.O_WRONLY)\n'
          'os.dup2(devnull, 1)\n'
          'time.sleep(%s)\n' % (ORPHANING, ORPHAN_SECONDS))
HOLD = ('import sys\n'
        'sys.path[:0] = [sys.argv[1], sys.argv[1] + "/tests"]\n'
        'from src.engine.connection import Connection, hello\n'
        'connection = Connection.open(sys.argv[2], hello("holder", "0", "window"))\n'
        'print("held", flush=True)\n'
        'connection.closed.wait(30)\n')
ASK_EXIT = ('import sys\n'
            'sys.path[:0] = [sys.argv[1], sys.argv[1] + "/tests"]\n'
            'from src.engine.connection import Connection, hello\n'
            'from src.engine.errors import EngineError\n'
            'connection = Connection.open(sys.argv[2], hello("asker", "9.9", sys.argv[3]))\n'
            'try:\n'
            '    connection.call("daemon/exit", {"version": "9.9", "reason": "update"}, 10)\n'
            '    print("accepted", flush=True)\n'
            'except EngineError as error:\n'
            '    print(error.code, flush=True)\n'
            'connection.close()\n')
# A command (`cli.main`) run by the daemon, and so marked, against the daemon's own folders: what it ended with.
COMMAND = ('import io, json, sys\n'
           'sys.path[:0] = [sys.argv[1], sys.argv[1] + "/tests"]\n'
           'from contextlib import redirect_stderr, redirect_stdout\n'
           'from src.cli import main as cli\n'
           'out, err = io.StringIO(), io.StringIO()\n'
           'with redirect_stdout(out), redirect_stderr(err):\n'
           '    status = cli.main(json.loads(sys.argv[5]), sys.argv[4], runtime=sys.argv[2], data=sys.argv[3],\n'
           '                      command=["false"], deadline=10, build=sys.argv[6] or None)\n'
           'print(json.dumps({"status": status, "out": out.getvalue(), "err": err.getvalue()}), flush=True)\n')
data = ''
GATE_SECONDS = 30.0
# The replies of the model `test`, while the data folder holds this file; the model then calls tools too.
SCRIPT = 'chat.json'
# While the data folder holds this file, a decision and an image wait at the gate too (`at_the_gate`).
MODELS_GATE = 'models-gate'
# While the data folder holds the first, the chat that waits says more once the second is made, and then makes the
# third (`gated_chat`).
HALFWAY, GO_ON, SAID_MEANWHILE = 'halfway', 'go-on', 'said-meanwhile'
# The embedding host and model of `test/collection`'s collection (`test_tureen_tools.add_collection`).
EMBED_HOST = 'http://embed:11434'
EMBED_TAG = {'name': 'embed:latest', 'digest': 'digest-one'}
# What makes the embedding fail, wait, and go on (`embedded`).
EMBED_FAILS, EMBED_GATE, EMBED_STUCK, EMBED_OPEN = 'embed-fails', 'embed-gate', 'embed-stuck', 'embed-open'
EMBED_GONE = 'embed-gone'
# Made once a stuck embedding was asked to stop (`embedded`).
EMBED_CANCELLED = 'embed-cancelled'
# What holds a document's import after it was written, deaf to its cancel (`held_import`), what it makes while it
# waits, and what lets it go on.
IMPORT_GATE, IMPORT_HELD, IMPORT_OPEN = 'import-gate', 'import-held', 'import-open'
# The model a host whose address holds `hostile` lists.
HOSTILE_MODEL = 'evil\x1b[2J\nforged\tmodel'
# How many models a host whose address holds `many` lists: more than `list_models` gives at once.
MANY = 300


def gated_chat(*args, cancellable=None, **named):
    """A chat answer that waits at the gate (`open` in the data folder), or for its cancel; or, while the data folder
    holds `chat.json` (a list of replies, each a list of the host's chunks), its first reply, taken from the file.
    While the data folder holds `HALFWAY`, it waits after `Partial` for `GO_ON` too, says ` meanwhile`, and makes
    `SAID_MEANWHILE` once that was taken."""
    scripted = os.path.join(data, SCRIPT)
    if os.path.exists(scripted):
        with open(scripted, encoding='utf-8') as file:
            replies = json.load(file)
        if replies:
            with open(scripted, 'w', encoding='utf-8') as file:
                json.dump(replies[1:], file)
            yield from replies[0]
            return
    yield {'message': {'role': 'assistant', 'content': 'Partial'}, 'done': False}
    if os.path.exists(os.path.join(data, HALFWAY)):
        waited(GO_ON, cancellable)
        yield {'message': {'role': 'assistant', 'content': ' meanwhile'}, 'done': False}
        Path(data, SAID_MEANWHILE).touch()
    waited('open', cancellable)
    yield {'message': {'role': 'assistant', 'content': ' answer'}, 'done': True}


def waited(name, cancellable=None):
    """Wait for the file `name` in the data folder (`GATE_SECONDS` at most), or for the cancel."""
    from src.providers import RequestCancelled
    end = time.monotonic() + GATE_SECONDS
    while not os.path.exists(os.path.join(data, name)) and time.monotonic() < end:
        if cancellable is not None and cancellable.is_cancelled():
            raise RequestCancelled()
        time.sleep(0.05)


def _address(args, named) -> str:
    provider = args[0] if args else named.get('host')
    return str(getattr(provider, 'url', ''))


def listed_models(*args, **named):
    """A host's models, by its address: `test` on any; the embedding model on `EMBED_HOST` (none while the data
    folder holds `embed-gone`); a name that holds an
    escape sequence and a line break on a host whose address holds `hostile`; `MANY`, `many-000` on, on one whose
    address holds `many`; none on one whose address holds `down`, which fails."""
    from src.providers import ProviderError
    address = _address(args, named)
    if 'down' in address:
        raise ProviderError('The host is down.')
    if address.rstrip('/') == EMBED_HOST:
        # Its model taken off the host while the data folder holds `embed-gone`.
        return [] if os.path.exists(os.path.join(data, EMBED_GONE)) else [dict(EMBED_TAG)]
    if 'hostile' in address:
        return [{'name': HOSTILE_MODEL}]
    if 'many' in address:
        return [{'name': f'many-{number:03d}'} for number in range(MANY)]
    return [{'name': 'test'}]


def shown_model(*args, **named):
    """What a host says of its model: it writes text; and calls tools too while the chat is scripted (`SCRIPT`). The
    model of `EMBED_HOST` embeds too, so that it is listed as an embedding model."""
    if _address(args, named).rstrip('/') == EMBED_HOST:
        return {'capabilities': ['completion', 'embedding']}
    scripted = os.path.exists(os.path.join(data, SCRIPT))
    return {'capabilities': ['completion', 'tools'] if scripted else ['completion']}


def embedded(*args, cancellable=None, **named):
    """An embedding: a vector for each text. While the data folder holds `embed-fails`, a failure; while it holds
    `embed-gate`, each waits for the file `embed-open` there (`GATE_SECONDS` at most), or for its cancel; while it
    holds `embed-stuck`, for the file alone, as a host that does not see a cancel."""
    from src.providers import ProviderError, RequestCancelled
    if os.path.exists(os.path.join(data, EMBED_FAILS)):
        raise ProviderError('The embedding failed on purpose.')
    stuck = os.path.exists(os.path.join(data, EMBED_STUCK))
    if stuck or os.path.exists(os.path.join(data, EMBED_GATE)):
        end = time.monotonic() + GATE_SECONDS
        while not os.path.exists(os.path.join(data, EMBED_OPEN)) and time.monotonic() < end:
            if cancellable is not None and cancellable.is_cancelled():
                if not stuck:
                    raise RequestCancelled()
                Path(data, EMBED_CANCELLED).touch()  # seen, and not heeded
            time.sleep(0.05)
    texts = [arg for arg in args if isinstance(arg, (str, list))][-1:] or [named.get('input', '')]
    count = len(texts[0]) if isinstance(texts[0], list) else 1
    return {'embeddings': [[1, 0]] * count}


def held_import(write):
    """`write` (the library's `import_collection_document`), after which, while the data folder holds
    `import-gate`, the import waits for `import-open` (`GATE_SECONDS` at most), its cancel unheeded, having made
    `import-held`: an import that ends cancelled with its document written."""
    def held(*args, **named):
        made = write(*args, **named)
        if os.path.exists(os.path.join(data, IMPORT_GATE)):
            Path(data, IMPORT_HELD).touch()
            end = time.monotonic() + GATE_SECONDS
            while not os.path.exists(os.path.join(data, IMPORT_OPEN)) and time.monotonic() < end:
                time.sleep(0.05)
        return made
    return held


def version(*args, **named):
    """The server's version, or a failure for a host whose address holds `down`."""
    from src.providers import ProviderError
    if 'down' in _address(args, named):
        raise ProviderError('The host is down.')
    return '0.0'


FIXTURES = ROOT / 'tests' / 'fixtures'
DECISION_MODELS = [{'name': 'seeing', 'capabilities': ['decision', 'vision']},
                   {'name': 'blind', 'capabilities': ['decision']}]
IMAGE_MODELS = [{'name': 'painter', 'capabilities': ['image'], 'image_parameters': {
    'n': {'type': 'range', 'min': 1, 'max': 4}, 'input_references': {'type': 'range', 'min': 0, 'max': 2}}}]


def _kept(name: str, what: dict):
    with open(os.path.join(data, name), 'w', encoding='utf-8') as file:
        json.dump(what, file)


def at_the_gate(cancellable=None):
    """While the data folder holds `MODELS_GATE`, wait for the gate (`open` there), or for the cancel."""
    if os.path.exists(os.path.join(data, MODELS_GATE)):
        waited('open', cancellable)


def decided(*args, images=None, cancellable=None, **named):
    """A decision host's answer: `decided.json` in the data folder, else the fixture's; what it was sent kept. It
    waits at the gate first while the data folder holds `MODELS_GATE`."""
    import base64
    import hashlib
    said = [arg for arg in args if isinstance(arg, str)]  # the model and the state, after the provider
    asked = next((arg for arg in args if isinstance(arg, dict)), None)  # the questions, as the host is sent them
    _kept('decide-call.json', {'model': said[0] if said else None, 'state': said[1] if len(said) > 1 else None,
                               'questions': asked, 'images': [hashlib.sha256(base64.b64decode(image)).hexdigest()
                                                              for image in images or []]})
    at_the_gate(cancellable)
    path = os.path.join(data, 'decided.json')
    if os.path.exists(path):
        with open(path, encoding='utf-8') as file:
            return json.load(file)
    return json.loads((FIXTURES / 'systemone_ollama.json').read_text())


def painted(*args, cancellable=None, **named):
    """An image host's answer: one image, or two when the prompt holds `two`; what it was sent kept. It waits at the
    gate first while the data folder holds `MODELS_GATE`."""
    said = [arg for arg in args if isinstance(arg, str)]  # the model and the prompt, after the provider
    _kept('image-call.json', {'model': said[0] if said else None, 'prompt': said[1] if len(said) > 1 else None})
    at_the_gate(cancellable)
    prompt = said[1].lower() if len(said) > 1 else ''
    image = json.loads((FIXTURES / 'images_openrouter.json').read_text())['answer']['data'][0]['b64_json']
    return {'data': [{'b64_json': image}] * (2 if 'two' in prompt else 1), 'usage': {'cost': 0.01}}


def models_patched():
    """Every host also makes decisions and images, answered by `decided` and `painted`."""
    from dataclasses import replace
    from unittest.mock import patch
    from provider_fixture import provider_patch
    from src.providers import OllamaProvider
    patch.object(OllamaProvider, 'capabilities', replace(OllamaProvider.capabilities, image_generation=True,
                                                         image_references=True)).start()
    provider_patch('decide', side_effect=decided).start()
    provider_patch('generate_image', side_effect=painted).start()
    provider_patch('list_decision_models', return_value=DECISION_MODELS).start()
    provider_patch('list_image_models', return_value=IMAGE_MODELS).start()


def keys_in_memory(keyring: Optional[str] = None):
    """Every runtime's keys kept in memory (`host_kit.MemoryKeys`), whatever the kinds: no daemon of the tests reads
    or writes the desktop's keyring, MCP over HTTP's token and SkillsMP's among them. `keyring` is what it was last found to be;
    locked or absent, the token can be neither read nor kept (`MemoryKeys.refusing`) until `test/keyring` says."""
    from host_kit import MemoryKeys
    from src.runtime import Runtime
    made = Runtime.__init__

    def kept_in_memory(self, *args, credentials=None, **named):
        if credentials is None:
            credentials = MemoryKeys()
            if keyring is not None:
                credentials.keyring = keyring  # as the keyring was last found: locked, or absent
                credentials.refusing = keyring if keyring != 'available' else None
        made(self, *args, credentials=credentials, **named)
    Runtime.__init__ = kept_in_memory


def as_the_application(fail_open: bool, migrate: float = 0.0, kit: bool = False, kit_preset: bool = False):
    """The application's kinds, over providers patched in this process: no host is asked anything. With `kit`, the
    test tools beside the product's; with `kit_preset`, in the one default too, with none of the loop's own."""
    from provider_fixture import provider_patch
    from src.runtime import Runtime
    if kit_preset:
        from src.agent import presets
        agent = presets.PRESETS[presets.AGENT]
        presets.PRESETS[presets.AGENT] = presets.Preset(agent.name, (*agent.sources, 'kit'), agent.prompt)
    if kit:
        from tool_kit import kit_tools
        begun = Runtime.start

        def with_the_kit(self):
            begun(self)
            self.context.tools.register('kit', kit_tools())
            return self
        Runtime.start = with_the_kit
    if migrate:
        opened = Runtime.start

        def migrating(self):
            for message in ('Backing up the database…', 'Upgrading the database to version 20…'):
                self.progress(message)
                time.sleep(migrate / 2)
            return opened(self)
        Runtime.start = migrating
    for name, value in [('list_decision_models', []), ('list_image_models', []), ('running', [])]:
        provider_patch(name, return_value=value).start()
    provider_patch('show_model', side_effect=shown_model).start()
    provider_patch('list_models', side_effect=listed_models).start()
    provider_patch('version', side_effect=version).start()
    provider_patch('embed', side_effect=embedded).start()
    from src.library_repository import LibraryRepository
    LibraryRepository.import_collection_document = held_import(LibraryRepository.import_collection_document)
    provider_patch('chat', side_effect=gated_chat).start()
    if fail_open:
        from src.database import DatabaseUpgradeError
        from src.runtime import Runtime

        def refused(self):
            raise DatabaseUpgradeError('The database could not be upgraded.', os.path.join(data, 'tureen.db.bak'))
        Runtime.start = refused


def gated(context):
    stopped = threading.Event()
    context.on_cancel(stopped.set)
    with context.text() as message:
        message.write('Waiting for the gate')
        end = time.monotonic() + socket_daemon.PROBE_SECONDS
        while not os.path.exists(os.path.join(data, 'open')) and not stopped.is_set():
            if time.monotonic() > end:
                break
            stopped.wait(0.05)
    return Finish()


def pauses(context):
    with context.text() as message:
        message.write('Asked')
    raise Paused()


def asks(context):
    if context.resume:
        unattended = any(((entry.get('metadata') or {}).get(ev.TUREEN) or {}).get('unattended')
                         for entry in context.resume)
        said = 'answered' if context.resume[0].get('status') != ev.CANCELLED else \
            'unanswered unattended' if unattended else 'unanswered'
        with context.text() as message:
            message.write(said)
        return Finish()
    return context.ask([context.interrupt(ev.QUESTION, 'Which?')])


socket_daemon.SCRIPTS['gated'] = gated
socket_daemon.SCRIPTS['pauses'] = pauses
socket_daemon.SCRIPTS['asks'] = asks


def _fds() -> list:
    with open('/proc/self/maps', encoding='utf-8', errors='replace') as file:
        mapped = {line.split(None, 5)[5].strip() for line in file if len(line.split(None, 5)) == 6}
    found = []
    for name in os.listdir('/proc/self/fd'):
        try:
            target = os.readlink(f'/proc/self/fd/{name}')
            with open(f'/proc/self/fdinfo/{name}', encoding='ascii') as file:
                flags = next(int(line.split()[1], 8) for line in file if line.startswith('flags:'))
        except OSError:
            continue  # the listing's own descriptor, closed by now
        found.append({'fd': int(name), 'target': target, 'cloexec': bool(flags & os.O_CLOEXEC),
                      'mapped': target.startswith('/') and target in mapped})
    return found


def _umask() -> int:
    mask = os.umask(0)
    os.umask(mask)
    return mask


def _delayed(function, seconds):
    def delayed(*args, **kwargs):
        time.sleep(seconds)
        return function(*args, **kwargs)
    return delayed


class _Waited(threading.Condition):
    """The condition of MCP over HTTP's door (`src.mcp.http.Door`), which also says whether the door's thread waits in
    it: waiting with no poke kept, the door has looked at all it was asked to and is idle. Both are read and written
    with the condition held."""
    waiting = False

    def wait(self, timeout=None):
        self.waiting = True
        try:
            return super().wait(timeout)
        finally:
            self.waiting = False


# The settings' keys the daemon was told a change of (`Daemon._settings_changed`), each with how often.
_TOLD = threading.Condition()
_told: dict = {}


def door_watched(daemon_module):
    """So that a test can change the keyring with nothing still on its way to the door: the door's condition says when
    it is idle, and each change of a setting the daemon was told is counted once the daemon has acted on it. Else a
    look asked for by a setting's change and not yet made would find the keyring as the test left it a moment later
    (CI on `bf66a68`, `test_a_keyring_that_answers_again…`)."""
    from src.mcp import http as mcp_http
    made, told = mcp_http.Door.__init__, daemon_module.Daemon._settings_changed

    def init(self, *args, **kwargs):
        made(self, *args, **kwargs)
        self._cond = _Waited()  # before `start`: the thread reads it as it runs

    def settings_changed(self, item):
        try:
            told(self, item)
        finally:
            with _TOLD:
                for key in (item.get('params') or {}).get('keys') or ():
                    _told[key] = _told.get(key, 0) + 1
                _TOLD.notify_all()
    mcp_http.Door.__init__ = init
    daemon_module.Daemon._settings_changed = settings_changed


def _told_of(key, before, seconds=5.0):
    """Wait until the daemon has acted on a change of `key` told after `before` of them; no longer than `seconds`,
    for a value that was the one stored already."""
    with _TOLD:
        _TOLD.wait_for(lambda: _told.get(key, 0) > before, seconds)


def _door_idle(daemon, seconds=5.0):
    """Wait until the daemon's door, if it has one, has looked at all it was asked to."""
    door = getattr(daemon, 'door', None)
    if door is None or not isinstance(door._cond, _Waited):
        return
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline:
        with door._cond:
            if door._cond.waiting and not door._poked:
                return
        time.sleep(0.005)


def methods(daemon):
    from src.daemon import PR_GET_DUMPABLE
    from src.engine import reaper
    from src.engine.server import READ, WRITE, Method
    libc = ctypes.CDLL(None, use_errno=True)

    def state(_caller, _params):
        return {'pid': os.getpid(), 'dumpable': libc.prctl(PR_GET_DUMPABLE, 0, 0, 0, 0) == 1,
                'adopts': daemon.adopts, 'attached': daemon.life.attached, 'passed': daemon.passed,
                'connections': daemon.server.connections, 'umask': _umask(),
                'toolkit': [name for name in TOOLKIT if name in sys.modules], 'fds': _fds(),
                'reaped': daemon.reaper.reaped, 'log': daemon.log_path,
                'keys': type(daemon.runtime.credentials).__name__ if daemon.runtime.credentials is not None else None}

    def fail_writes(_caller, params):
        # A write of the store that fails `times` times (the disk full), holding every write after it.
        left = {'times': params.get('times', 1)}

        def failing():
            if left['times'] > 0:
                left['times'] -= 1
                raise OSError('The disk is full')
        daemon.runtime.context.storage.submit(failing)
        return {}

    def orphan(_caller, _params):
        child = reaper.spawn([sys.executable, '-c', ORPHAN], stdin=subprocess.DEVNULL, stdout=subprocess.PIPE)
        try:
            grandchild = int(child.stdout.readline())
            # Left unwaited for over several of the reaper's looks: it must still be this call's to wait for.
            time.sleep(daemon.reap_seconds * 4)
            code = reaper.wait(child, 10)
        finally:
            child.stdout.close()
        return {'orphan': grandchild, 'child': child.pid, 'code': code}

    def ask_exit(_caller, params):
        child = reaper.spawn([sys.executable, '-c', ASK_EXIT, str(ROOT), daemon.path, params.get('kind', 'window')],
                             stdin=subprocess.DEVNULL, stdout=subprocess.PIPE)
        said = child.stdout.readline()
        child.stdout.close()
        reaper.wait(child, 10)
        return {'said': said.decode().strip()}

    def command(_caller, params):
        child = reaper.spawn([sys.executable, '-c', COMMAND, str(ROOT), daemon.runtime_folder, daemon.data,
                              params['version'], json.dumps(params.get('argv', ['tools', 'list'])), params.get('build', '')],
                             stdin=subprocess.DEVNULL, stdout=subprocess.PIPE)
        said = child.stdout.readline()
        child.stdout.close()
        reaper.wait(child, 20)
        return json.loads(said)

    def job(_caller, _params):
        # A job that works until the file `job-open` is made in the data folder, or it is cancelled.
        def work(job):
            end = time.monotonic() + GATE_SECONDS
            while not os.path.exists(os.path.join(daemon.data, 'job-open')) and time.monotonic() < end:
                if job.cancel.is_cancelled():
                    return None
                time.sleep(0.05)
            return None
        return {'id': daemon.runtime.engine.start_job('test', 'A test job', work)}

    def hold(_caller, _params):
        child = reaper.spawn([sys.executable, '-c', HOLD, str(ROOT), daemon.path], stdin=subprocess.DEVNULL,
                             stdout=subprocess.PIPE)
        said = child.stdout.readline()
        child.stdout.close()
        threading.Thread(target=reaper.wait, args=(child,), daemon=True).start()
        return {'pid': child.pid, 'said': said.decode().strip()}

    def rule(_caller, params):
        # A rule, as an answer of always or never would make it.
        return {'id': daemon.runtime.context.storage.db.rules.add(*params.get('args', []), **params.get('named', {}))}

    def collection(_caller, params):
        # A collection of one document over the embedding host, its index complete: what the knowledge tests make.
        from test_tureen_tools import add_collection
        return {'id': add_collection(daemon.runtime.context.storage, params.get('name', 'Notes'))}

    def allowed(_caller, params):
        # The models a profile allows, in place of its rows: each `{hostId, model}`, either null for any.
        store = daemon.runtime.context.storage.db.settings
        profile = params.get('profile', 'cli')
        for row in store.allowed_models(profile):
            store.remove_allowed_model(profile, row['host_id'], row['model'])
        for row in params.get('rows', []):
            store.add_allowed_model(profile, row.get('hostId'), row.get('model'))
        return {}

    def setting(_caller, params):
        # A setting, as the window's preferences set it. One of MCP over HTTP's is answered once the daemon has
        # poked its door for it, so that what the test does next comes after.
        from src.settings_registry import MCP_HTTP, MCP_HTTP_PORT
        key = params['key']
        with _TOLD:
            before = _told.get(key, 0)
        daemon.runtime.context.storage.db.settings.set(key, params['value'])
        if key in (MCP_HTTP, MCP_HTTP_PORT):
            _told_of(key, before)
        return {}

    def keyring(_caller, params):
        # The keyring found locked, absent or available from now on, by MCP over HTTP's token; `token` says whether
        # it keeps one (never what), `skillsmp` whether one of SkillsMP's.
        keys = daemon.runtime.context.credentials
        state = params.get('state')
        if state is not None:
            _door_idle(daemon)  # nothing asked of the door before is still to be looked at
            keys.refusing = None if state == 'available' else state
        return {'reads': keys.token_reads, 'kept': keys.token is not None, 'skillsmp': keys.skillsmp is not None}

    def mcp_start(_caller, params):
        row = {'id': params['id'], 'name': params.get('name', 'scripted'), 'transport': 'stdio',
               'command': sys.executable, 'arguments': [str(ROOT / 'tests' / 'mcp_server_script.py'),
                                                        json.dumps(params['script'])],
               'working_folder': None, 'environment': {}, 'start_seconds': None}
        if 'ending' in params:  # the waits of the ending, a test's own
            daemon.servers.options.update(ending=tuple(params['ending']))
        if params.get('stored'):  # kept in the store first, and started from its row as kept there
            engine = daemon.runtime.engine
            store = engine.server_store
            if store.get(params['id']) is None:
                fields = {key: row[key] for key in ('name', 'transport', 'command', 'arguments')}
                engine.write(lambda: store.add(fields, params['id']))
            row = store.get(params['id'])
        made = daemon.servers.connection(row)
        found = {'pid': made.pid, 'log': made.log.path, 'probed': made.probed, 'revision': made.revision}
        if params.get('tools'):  # and its tool list read, through the holder, and so kept
            found['tools'] = sorted(daemon.servers.tools(row))
        return found

    def mcp_accept(_caller, params):
        # A stored server's tool list read through the outside tools (so kept, its tools registered as it says, and
        # its connection ended when idle), then its tools accepted as the user would, all or those `tools` names,
        # and registered again: the names now registered for it.
        engine = daemon.runtime.engine
        store = engine.server_store
        row = store.get(params['id'])
        listed = sorted(daemon.runtime.context.outside_tools.tools(row))
        engine.write(lambda: store.accept(params['id'], params.get('tools', listed)))
        return {'listed': listed, 'registered': daemon.runtime.context.outside_tools.refresh(params['id'])}

    def mcp_end(_caller, params):
        ended = daemon.servers.end(params['id'])
        return {'code': ended.code, 'stage': ended.stage} if ended is not None else None

    def role(_caller, params):
        # A role the user added, which no call adds.
        daemon.runtime.context.storage.db.settings.add_role(params['name'], params.get('kind', 'chat'))
        return {}

    def kept_line(_caller, params):
        """A ChatGPT connection to `url`, a server of the test's own, at rest after a run of a window's."""
        from gi.repository import Gio
        from src import chatgpt_lines, chatgpt_reasons
        from src.engine.engine import Holder
        lines = daemon.runtime.context.lines
        seat = chatgpt_lines.Seat(lines, chatgpt_lines.Key('host', 1, 'session', 'one', None), {}, lambda: True, str,
                                  Holder('window'))
        lines.rest(lines.take(seat, 'secret', params['url'], lambda *_args: 'secret', Gio.Cancellable()))
        lines.run_ended('one', chatgpt_reasons.RUN_ENDED)
        return {'kept': [key.task for key in lines._table]}

    return [Method('test/keptLine', WRITE, kept_line), Method('test/rule', WRITE, rule), Method('test/collection', WRITE, collection), Method('test/role', WRITE, role),
            Method('test/allowed', WRITE, allowed), Method('test/state', READ, state), Method('test/orphan', WRITE, orphan),
            Method('test/hold', READ, hold), Method('test/failWrites', WRITE, fail_writes),
            Method('test/askExit', READ, ask_exit), Method('test/command', READ, command),
            Method('test/job', WRITE, job), Method('test/setting', WRITE, setting),
            Method('test/keyring', WRITE, keyring), Method('test/mcpStart', WRITE, mcp_start),
            Method('test/mcpEnd', WRITE, mcp_end), Method('test/mcpAccept', WRITE, mcp_accept)]


def main(argv):
    global data
    parser = argparse.ArgumentParser()
    parser.add_argument('--life', type=float, default=LIFE)
    parser.add_argument('--listen-fd', type=int)
    parser.add_argument('--listen-pid', default='self')
    parser.add_argument('--reap', type=float, default=0.1)
    parser.add_argument('--start-delay', type=float, default=0.0)
    parser.add_argument('--stop-delay', type=float, default=0.0)
    parser.add_argument('--app', action='store_true')
    parser.add_argument('--fail-open', action='store_true')
    parser.add_argument('--kit', action='store_true')
    parser.add_argument('--kit-preset', dest='kit_preset', action='store_true')
    parser.add_argument('--models', action='store_true')
    parser.add_argument('--version', default='0.0-test')
    parser.add_argument('--build')
    parser.add_argument('--migrate', type=float, default=0.0)
    parser.add_argument('--ignore-exit', action='store_true')
    parser.add_argument('--run-user')
    parser.add_argument('--keyring', choices=('available', 'locked', 'absent'))
    parser.add_argument('--bus', default='')
    parser.add_argument('--http-token')
    parser.add_argument('--flatpak', action='store_true')
    parser.add_argument('--github')
    parser.add_argument('--skillsmp')
    options, rest = parser.parse_known_args(argv)
    # Not in the Flatpak (CF4) though the tests run in its build folder, unless `--flatpak` says it is.
    from src import flatpak
    here = os.path.abspath(__file__)
    flatpak.FLATPAK_INFO = here if options.flatpak else os.path.join(os.path.dirname(here), 'no-flatpak-info')
    if options.run_user:
        from src.engine import attach
        attach.RUN_USER = options.run_user
    from src import daemon
    door_watched(daemon)
    daemon.attach.BUILD = options.build
    if options.ignore_exit:
        daemon.Daemon.exit_asked = lambda self, caller, params: {'exiting': True, 'version': self.version,
                                                                 'working': 0}
    daemon.NOTIFY_BUS = options.bus
    if options.http_token:
        daemon.HTTP_TOKEN = lambda: options.http_token
    from src.runtime import Runtime
    if options.start_delay:
        Runtime.start = _delayed(Runtime.start, options.start_delay)
    if options.stop_delay:
        Runtime.stop = _delayed(Runtime.stop, options.stop_delay)
    import signal
    signal.alarm(int(options.life))
    runner_home.skills_of_a_child()
    if options.github:
        import github_kit
        github_kit.aim(options.github)
    if options.skillsmp:
        import skillsmp_kit
        skillsmp_kit.aim(options.skillsmp)
    if options.listen_fd is not None:
        if options.listen_fd != 3:
            os.dup2(options.listen_fd, 3)
            os.close(options.listen_fd)
        os.environ['LISTEN_FDS'] = '1'
        os.environ['LISTEN_PID'] = str(os.getpid() + (0 if options.listen_pid == 'self' else 1))
    if '--data' in rest:
        data = rest[rest.index('--data') + 1]
    keys_in_memory(options.keyring)
    if options.app or options.fail_open:
        as_the_application(options.fail_open, options.migrate, options.kit, options.kit_preset)
        if options.models:
            models_patched()
    kinds = None if options.app or options.fail_open else socket_daemon.kinds()
    return daemon.main(rest, options.version, kinds=kinds, methods=methods, reap_seconds=options.reap)


if __name__ == '__main__':
    sys.exit(main(sys.argv[1:]))
