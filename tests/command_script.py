"""A command for the runner's tests (step 7, WP-175): does one harmless thing in the folder it is run in, and ends by
itself at its deadline whatever happens, by an alarm and a timer that each call `os._exit`. It reaches no network and
writes only the files it is told to, in the test's own folder.

    python3 tests/command_script.py PIDFILE WHAT [ARGUMENTS]

It writes its own number to PIDFILE first. WHAT is one of:

- `both`: three lines on standard output and two on standard error, in turn, each flushed.
- `lots BYTES`: numbered lines on standard output, BYTES in all.
- `bad`: bytes that are not UTF-8, and a control character, between two lines.
- `hang SECONDS`: a line, then nothing for SECONDS (at most `LIFE`), then exit 0.
- `deaf SECONDS`: SIGTERM ignored; a line, then nothing for SECONDS (at most `LIFE`), then exit 0.
- `child LIFE CHILDFILE`: start a child that writes its number to CHILDFILE, keeps this command's output open and
  ends by itself after LIFE seconds (at most `LIFE`); then exit 3 at once.
- `parent LIFE CHILDFILE`: as `child`, the child's output not this command's; then nothing until the deadline.
- `environ`: its environment, as JSON, on standard output.
- `say NAME`: the value of the variable NAME on standard output in two writes, split in its middle, with a pause
  between them, so that the reader takes them in two reads.
- `chatter SECONDS`: a line each tenth of a second for SECONDS.
- `ids`: its own number, session and process group, as JSON, on standard output.
- `where`: the folder it runs in, on standard output.
"""
import json
import os
import signal
import subprocess
import sys
import threading
import time

LIFE = 10.0
DEADLINE = 70  # the exit status at the deadline
CHILD = ('import os, sys, time\n'
         'import signal\n'
         'signal.alarm(int(float(sys.argv[1])) + 2)\n'
         'open(sys.argv[2], "w").write(str(os.getpid()))\n'
         'time.sleep(float(sys.argv[1]))\n'
         'os._exit(0)\n')


def _deadline(life: float):
    signal.signal(signal.SIGALRM, lambda *_: os._exit(DEADLINE))
    signal.alarm(int(life) + 1)
    timer = threading.Timer(life, os._exit, (DEADLINE,))
    timer.daemon = True
    timer.start()


def _out(data: bytes, stream=None):
    stream = stream or sys.stdout.buffer
    stream.write(data)
    stream.flush()


def _child(life: str, path: str, inherit: bool):
    out = None if inherit else subprocess.DEVNULL
    subprocess.Popen([sys.executable, '-c', CHILD, str(min(float(life), LIFE)), path], stdin=subprocess.DEVNULL,
                     stdout=out, stderr=out)
    while not os.path.exists(path) or not open(path).read():
        time.sleep(0.02)


def main(pidfile: str, what: str, *arguments: str):
    _deadline(LIFE)
    with open(pidfile, 'w') as file:
        file.write(str(os.getpid()))
    if what == 'both':
        for number in range(3):
            _out(f'out {number}\n'.encode())
            if number < 2:
                _out(f'err {number}\n'.encode(), sys.stderr.buffer)
            time.sleep(0.05)
    elif what == 'lots':
        size, number, block = int(arguments[0]), 0, []
        while size > 0:
            line = (f'line {number:09d} ' + 'x' * 64 + '\n')[:size]
            block.append(line)
            size -= len(line)
            number += 1
            if len(block) == 1000 or size <= 0:
                _out(''.join(block).encode())
                block = []
    elif what == 'bad':
        _out(b'before\n\xff\xfe\xc3 bytes \x1b[31mred\n after\n')
    elif what in ('hang', 'deaf'):
        if what == 'deaf':
            signal.signal(signal.SIGTERM, signal.SIG_IGN)
        _out(b'waiting\n')
        time.sleep(min(float(arguments[0]), LIFE))
    elif what in ('child', 'parent'):
        _child(arguments[0], arguments[1], what == 'child')
        if what == 'child':
            os._exit(3)
        _out(b'started\n')
        time.sleep(LIFE)
    elif what == 'environ':
        _out(json.dumps(dict(os.environ)).encode())
    elif what == 'say':
        value = os.environ[arguments[0]].encode()
        half = len(value) // 2
        _out(b'value: ' + value[:half])
        time.sleep(0.3)
        _out(value[half:] + b' end\n')
    elif what == 'ids':
        _out(json.dumps({'pid': os.getpid(), 'sid': os.getsid(0), 'pgid': os.getpgrp()}).encode())
    elif what == 'where':
        _out(os.getcwd().encode())
    elif what == 'chatter':
        end = time.monotonic() + min(float(arguments[0]), LIFE)
        number = 0
        while time.monotonic() < end:
            _out(f'tick {number}\n'.encode())
            number += 1
            time.sleep(0.1)
    os._exit(0)


if __name__ == '__main__':
    main(*sys.argv[1:])
