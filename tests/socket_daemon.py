"""A daemon for the socket's tests: a runtime with scripted kinds behind a server, in a process of its own.

    python3 tests/socket_daemon.py FOLDER SOCKET [QUEUE_LIMIT]

It adopts its orphans (only this process, which the test started, ever does), prints `ready` once it listens,
and stops when its standard input closes, printing `stopped` and the threads left. It ends itself after
`LIFE` seconds whatever happens. Two calls are added to its table for the tests, as a later package adds its
own: `test/spawn` starts a probe as this process's child or grandchild, and `test/state` says how it is.

The scripts are chosen by the first part of a session's id, `name:...`; `kinds()` gives the same kinds to a
test's engine in its own process.
"""
import json
import os
import signal
import subprocess
import sys
import threading
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if __name__ == '__main__':
    sys.path[:0] = [str(ROOT), str(ROOT / 'tests')]

from engine_kind import KINDS, ScriptedKind  # noqa: E402
from src.engine import records as rec  # noqa: E402
from src.engine.run import Finish  # noqa: E402

LIFE = 300
PROBE_SECONDS = 30.0
PIECES, PIECE = 1000, 4096


def reply(context):
    with context.text() as message:
        for word in ('The ', 'sky ', 'is ', 'blue', '.'):
            message.write(word)
    return context.finish([context.artifact([rec.text_part('The sky is blue.')], name='text#1')])


def waits(context):
    """Works until it is stopped (or `PROBE_SECONDS` pass)."""
    stopped = threading.Event()
    context.on_cancel(stopped.set)
    with context.text() as message:
        message.write('Working')
        stopped.wait(PROBE_SECONDS)
    return None


def floods(context):
    """Writes `PIECES` pieces of `PIECE` characters, a piece every millisecond or so: faster than a model, slow
    enough for a reader that reads."""
    with context.text() as message:
        for number in range(PIECES):
            message.write(f'{number:08d}' + 'x' * (PIECE - 8))
            time.sleep(0.001)
    return Finish()


def trickles(context):
    """Writes forty pieces over about two seconds."""
    with context.text() as message:
        for number in range(40):
            message.write(f'piece {number} ')
            time.sleep(0.05)
    return Finish()


SCRIPTS = {'reply': reply, 'waits': waits, 'floods': floods, 'trickles': trickles}


class NamedKind(ScriptedKind):
    """The scripted kind, playing the script its session's id names."""

    def run(self, context):
        self.contexts.append(context)
        return SCRIPTS[context.context_id.split(':', 1)[0]](context)


def kinds():
    return [NamedKind(name) for name in KINDS]


def _spawn(socket_path, params, folder):
    """Start a probe as this process's child, or as the orphan of one, and give what it found."""
    mode, task_id = params['mode'], params['taskId']
    out = os.path.join(folder, f'probe-{time.monotonic_ns()}.json')
    child = subprocess.Popen([sys.executable, str(ROOT / 'tests' / 'socket_probe.py'), socket_path, mode, out,
                              task_id], cwd=ROOT, stdin=subprocess.DEVNULL)
    try:
        child.wait(PROBE_SECONDS)
    except subprocess.TimeoutExpired:
        child.kill()
        child.wait()
        raise
    end = time.monotonic() + PROBE_SECONDS
    found = None
    while time.monotonic() < end:
        try:
            found = json.loads(Path(out).read_text())
            break
        except (OSError, ValueError):
            time.sleep(0.02)
    if found is None:
        raise TimeoutError('The probe wrote nothing')
    if found['pid'] != child.pid:
        _reap(found['pid'], end)  # the grandchild: adopted by this process, which reaps it
    return found


def _reap(pid, end):
    # A number read from a file: never one that `waitpid` or `kill` would take for a group or for every process.
    if not isinstance(pid, int) or isinstance(pid, bool) or pid <= 1:
        raise ValueError(f'Not a process to reap: {pid!r}')
    while time.monotonic() < end:
        try:
            done, _status = os.waitpid(pid, os.WNOHANG)
        except ChildProcessError:
            return  # not adopted by this process: its own parent reaps it
        if done:
            return
        time.sleep(0.02)
    os.kill(pid, signal.SIGKILL)
    os.waitpid(pid, 0)


def main(folder, socket_path, queue_limit=None):
    import runner_home
    from src.engine import peer
    from src.engine.calls import EngineService
    from src.engine.server import READ, WRITE, Method, Server
    from src.runtime import Runtime

    signal.alarm(LIFE)
    runner_home.skills_of_a_child()
    adopted = peer.adopt_orphans()
    runtime = Runtime(folder, kinds=kinds()).start()
    service = EngineService(runtime.engine, f'unix:{socket_path}', '0.0-test')
    options = {} if queue_limit is None else {'queue_limit': int(queue_limit)}
    server = Server(socket_path, service, **options)
    service.methods.add(Method('test/spawn', WRITE, lambda _caller, params: _spawn(socket_path, params, folder)))
    service.methods.add(Method('test/state', READ, lambda _caller, _params: {
        'pid': os.getpid(), 'adopts': adopted, 'connections': server.connections,
        'threads': sorted(thread.name for thread in threading.enumerate())}))
    server.start()
    print('ready', flush=True)
    sys.stdin.read()
    left = server.stop()
    runtime.stop()
    print('stopped', json.dumps(left), flush=True)


if __name__ == '__main__':
    main(*sys.argv[1:])
