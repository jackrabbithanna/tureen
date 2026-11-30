"""`tureen daemon` for the daemon's tests: `src.daemon.main` with `socket_daemon`'s scripted kinds, in a process of
its own, as a client starts it.

    python3 tests/daemon_child.py [--life SECONDS] [--listen-fd FD [--listen-pid self|other]]
        [--start-delay SECONDS] [--stop-delay SECONDS] DAEMON-OPTIONS

It ends itself after `--life` seconds whatever happens (`signal.alarm`). With `--listen-fd`, it plays systemd:
the descriptor becomes 3 and `LISTEN_PID` names this process (or another, with `other`). The delays hold the
opening of the stores (as a long migration would) and their closing. Three calls are added to the table:
`test/state` says how the daemon is, `test/orphan` starts a child that leaves an orphan, and `test/hold`
starts a child that connects to the daemon and holds its connection until the daemon closes it.
A session whose id begins `gated:` works until a file `open` is made in the data folder.
"""
import argparse
import ctypes
import os
import subprocess
import sys
import threading
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if __name__ == '__main__':
    sys.path[:0] = [str(ROOT), str(ROOT / 'tests')]

import socket_daemon  # noqa: E402
from src.engine.run import Finish  # noqa: E402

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
data = ''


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


socket_daemon.SCRIPTS['gated'] = gated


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
                'reaped': daemon.reaper.reaped, 'log': daemon.log_path}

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

    def hold(_caller, _params):
        child = reaper.spawn([sys.executable, '-c', HOLD, str(ROOT), daemon.path], stdin=subprocess.DEVNULL,
                             stdout=subprocess.PIPE)
        said = child.stdout.readline()
        child.stdout.close()
        threading.Thread(target=reaper.wait, args=(child,), daemon=True).start()
        return {'pid': child.pid, 'said': said.decode().strip()}

    return [Method('test/state', READ, state), Method('test/orphan', WRITE, orphan),
            Method('test/hold', READ, hold)]


def main(argv):
    global data
    parser = argparse.ArgumentParser()
    parser.add_argument('--life', type=float, default=LIFE)
    parser.add_argument('--listen-fd', type=int)
    parser.add_argument('--listen-pid', default='self')
    parser.add_argument('--reap', type=float, default=0.1)
    parser.add_argument('--start-delay', type=float, default=0.0)
    parser.add_argument('--stop-delay', type=float, default=0.0)
    options, rest = parser.parse_known_args(argv)
    from src import daemon
    from src.runtime import Runtime
    if options.start_delay:
        Runtime.start = _delayed(Runtime.start, options.start_delay)
    if options.stop_delay:
        Runtime.stop = _delayed(Runtime.stop, options.stop_delay)
    import signal
    signal.alarm(int(options.life))
    if options.listen_fd is not None:
        if options.listen_fd != 3:
            os.dup2(options.listen_fd, 3)
            os.close(options.listen_fd)
        os.environ['LISTEN_FDS'] = '1'
        os.environ['LISTEN_PID'] = str(os.getpid() + (0 if options.listen_pid == 'self' else 1))
    if '--data' in rest:
        data = rest[rest.index('--data') + 1]
    return daemon.main(rest, '0.0-test', kinds=socket_daemon.kinds(), methods=methods, reap_seconds=options.reap)


if __name__ == '__main__':
    sys.exit(main(sys.argv[1:]))
