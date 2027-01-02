"""A client for the socket's tests, run as a process of its own.

    python3 tests/socket_probe.py SOCKET MODE OUT TASK_ID

`child`: connect, say it is the window, try each call that writes and each that reads, and write what each
answered to OUT as JSON, with this process's id and its parent's. `grandchild`: the same from the orphan of a
double fork with `setsid`, whose middle process exits first. `who` and `who-alone`: what the daemon found the
connection to be (`test/who`), as the process started and from such an orphan. `follow`: follow the run's events, print
`following` at the first, and read on until the stream ends or the process is killed. Every mode ends
itself after `LIFE` seconds.
"""
import json
import os
import signal
import sys
import time
import uuid
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT), str(ROOT / 'tests')]

from src.engine import records as rec  # noqa: E402
from src.engine.connection import Connection, hello  # noqa: E402
from src.engine.errors import EngineError  # noqa: E402

LIFE = 60


def _parent():
    with open(f'/proc/{os.getpid()}/status', encoding='utf-8') as file:
        return int(next(line.split()[1] for line in file if line.startswith('PPid:')))


def _tries(task_id):
    """Every call worth trying: (method, params, streams)."""
    start = rec.send_params(rec.message(str(uuid.uuid4()), rec.ROLE_USER, [rec.text_part('Go')],
                                        context_id=f'reply:{uuid.uuid4()}'), {'kind': 'tool', 'name': 'echo'})
    steer = {'message': rec.message(str(uuid.uuid4()), rec.ROLE_USER, [rec.text_part('More')], task_id=task_id)}
    answer = {'message': rec.resume_message(str(uuid.uuid4()), task_id, [])}
    return [
        ('SendMessage', start, False), ('SendMessage#steer', steer, False), ('SendMessage#answer', answer, False),
        ('CancelTask', {'id': task_id}, False), ('runs/pause', {'taskId': task_id}, False),
        ('runs/stopSubagent', {'taskId': task_id, 'subagentRunId': 'm1'}, False),
        ('sessions/delete', {'contextId': 'reply:none'}, False),
        ('GetTask', {'id': task_id}, False), ('ListTasks', {}, False), ('runs/get', {'taskId': task_id}, False),
        ('events/read', {'taskId': task_id}, False), ('sessions/read', {'contextId': 'reply:none'}, False),
        ('sessions/get', {'contextId': 'reply:none'}, False),
        ('events/subscribe', {'taskId': task_id}, True), ('SubscribeToTask', {'id': task_id}, True),
    ]


def probe(path, out, task_id):
    found = {'pid': os.getpid(), 'ppid': _parent(), 'answers': {}}
    connection = Connection.open(path, hello('probe', '0', 'window'))
    try:
        for name, params, streams in _tries(task_id):
            method = name.split('#')[0]
            try:
                if streams:
                    stream = connection.stream(method, params)
                    stream.wait(10)
                    answer = stream.result['reason']
                else:
                    connection.call(method, params, 10)
                    answer = 'ok'
            except EngineError as error:
                answer = error.code
            found['answers'][name] = answer
    finally:
        connection.close()
    found['done'] = True
    Path(out + '.part').write_text(json.dumps(found))
    os.replace(out + '.part', out)


def who(path, out):
    connection = Connection.open(path, hello('probe', '0', 'window'))
    try:
        found = {'ppid': _parent(), **connection.call('test/who', {}, 10)}
    finally:
        connection.close()
    Path(out + '.part').write_text(json.dumps(found))
    os.replace(out + '.part', out)


def follow(path, task_id):
    connection = Connection.open(path, hello('follower', '0', 'command'))
    stream = connection.stream('events/subscribe', {'taskId': task_id})
    stream.next(10)
    print('following', flush=True)
    stream.wait(LIFE)


def main(path, mode, out, task_id):
    signal.alarm(LIFE)
    if mode == 'child':
        probe(path, out, task_id)
    elif mode == 'who':
        who(path, out)
    elif mode in ('grandchild', 'who-alone'):
        middle = os.fork()
        if middle == 0:
            os.setsid()
            if os.fork() == 0:
                try:
                    signal.alarm(LIFE)  # an alarm is not inherited across fork
                    middle, end = os.getppid(), time.monotonic() + 10
                    while os.getppid() == middle and time.monotonic() < end:
                        time.sleep(0.01)  # an orphan once its middle has exited
                    who(path, out) if mode == 'who-alone' else probe(path, out, task_id)
                finally:
                    os._exit(0)
            os._exit(0)
        os.waitpid(middle, 0)
    elif mode == 'follow':
        follow(path, task_id)


if __name__ == '__main__':
    main(*sys.argv[1:])
