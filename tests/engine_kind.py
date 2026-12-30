"""The run kind for tests only: a scripted kind that plays what it is told through the real engine.

A script is a list of stretches, each a list of actions; an action is a function of the run's context that
returns None to go on or an outcome to end the stretch. The kind picks the stretch from the log (how many
stretches it holds), so after a wait or a restart it carries on from what the log says. `script_from` turns
one of `walkthroughs`' walks into a script. Also the readers the tests follow runs with, and the comparison
of streams with their ids set aside.
"""
import json
import re
import threading
import time
import uuid

from src.engine import events as ev
from src.engine import records as rec
from src.engine.feed import ENDS, PIECES, key_of
from src.engine.run import Finish, RunKind

WAIT = 10.0  # every wait in these tests fails after this, rather than hang
UUID = re.compile(r'[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}')


class Gate:
    """Something a script waits on until the test opens it. The run's stop opens it too, as a cancel hook."""

    def __init__(self):
        self.opened = threading.Event()
        self.reached = threading.Event()

    def open(self):
        self.opened.set()

    def wait_reached(self, timeout=WAIT):
        if not self.reached.wait(timeout):
            raise AssertionError('The script did not reach the gate')

    def __call__(self, context):
        context.on_cancel(self.opened.set)
        self.reached.set()
        if not self.opened.wait(WAIT):
            raise AssertionError('The gate was never opened')


class Deaf(Gate):
    """A gate that takes no notice of a stop, as a kind that ignores its cancel hook would."""

    def __call__(self, context):
        self.reached.set()
        if not self.opened.wait(WAIT):
            raise AssertionError('The gate was never opened')


def _swapped(value, swap):
    text = json.dumps(value)
    for old, new in swap.items():
        text = text.replace(old, new)
    return json.loads(text)


class Emit:
    """Write one event. Ids in `swap` are replaced first: an artifact the script wrote under a new id."""

    def __init__(self, event, swap=None):
        self.event, self.swap = event, {} if swap is None else swap

    def __call__(self, context):
        context.emit(_swapped(self.event, self.swap))


class EmitWithImage(Emit):
    """Write the bytes of the image the event names, then the event naming them by the new artifact's id."""

    def __call__(self, context):
        old = re.search(r'tureen:artifact/(' + UUID.pattern + ')', json.dumps(self.event)).group(1)
        file = context.write_artifact(b'\x89PNG\r\n\x1a\n' + b'lighthouse', 'image/png', 'image')
        self.swap[old] = file.id
        context.emit(_swapped(self.event, self.swap), [file])


def emit(event, artifacts=()):
    return lambda context: (context.emit(event, artifacts), None)[1]


def returns(outcome):
    return lambda context: outcome(context) if callable(outcome) else outcome


def safe_point(context):
    context.safe_point()


def steer(context):
    context.steering()


def raises(error):
    def action(context):
        raise error
    return action


class ScriptedKind(RunKind):
    """A kind under any of the request record's names, playing the script given for the run's session."""

    def __init__(self, name):
        self.name = name
        self.scripts: dict = {}
        self.contexts: list = []  # every stretch's context, for the tests to look at

    def script(self, context_id, stretches):
        self.scripts[context_id] = stretches

    def run(self, context):
        self.contexts.append(context)
        index = sum(1 for _s, event in context.history() if event['type'] == ev.RUN_STARTED) - 1
        stretches = self.scripts[context.context_id]
        for action in stretches[min(index, len(stretches) - 1)]:
            outcome = action(context)
            if outcome is not None:
                return outcome
        return Finish()


KINDS = tuple(rec.KINDS)


def kinds(leave_out=()):
    return [ScriptedKind(name) for name in KINDS if name not in leave_out]


# Walks as scripts.

def fresh(walk):
    """The walk with every id it made from a name replaced by a new one, so one database can hold it twice."""
    text = json.dumps({'events': walk.events, 'changes': walk.changes, 'sent': walk.sent, 'request': walk.request,
                       'timeline': walk.timeline, 'stretches': walk.stretches, 'task_seen': walk.task_seen,
                       'thread': walk.thread_id, 'task': walk.task_id})
    mapping: dict = {}
    text = UUID.sub(lambda match: mapping.setdefault(match.group(0), str(uuid.uuid4())), text)
    made = json.loads(text)
    walk.events = [tuple(item) for item in made['events']]
    walk.changes, walk.sent, walk.request = made['changes'], made['sent'], made['request']
    walk.timeline = [tuple(item) for item in made['timeline']]
    walk.stretches = [tuple(item) for item in made['stretches']]
    walk.task_seen, walk.thread_id, walk.task_id = made['task_seen'], made['thread'], made['task']
    return walk


def _restated(run_started):
    return {message['id'] for message in run_started['input']['messages'] if message.get('role') == 'tool'}


def _ask(interrupts):
    def outcome(context):
        asked = []
        for item in interrupts:
            ours = item.get('metadata', {}).get(ev.TUREEN, {})
            asked.append(context.interrupt(item['reason'], item.get('message'), item.get('toolCallId'),
                                           item.get('responseSchema'), ours.get('options'), ours.get('risk'),
                                           interrupt_id=item['id']))
        return context.ask(asked)
    return outcome


def script_from(walk, gates=None, swap=None):
    """The kind's side of a walk: each stretch's events between the ones the engine writes, and its outcome.

    `gates` maps a position, (stretch index, number of the stretch's actions before it), to a gate. A stretch
    the walk ends with a pause waits for the test to ask for one, at a safe point at its end.
    """
    gates = gates or {}
    swap = {} if swap is None else swap
    stretches, actions, restated = [], None, set()
    artifacts: list = []
    pending_outcome = None

    def close(outcome):
        actions.append(outcome)
        stretches.append(actions)

    for entry in walk.timeline:
        if entry[0] == 'change':
            item = entry[1]
            if 'artifactUpdate' in item:
                artifacts.append(item['artifactUpdate']['artifact'])
            continue
        _kind, sequence, event = entry
        kind = event['type']
        if kind == ev.RUN_STARTED:
            if pending_outcome is not None:
                close(pending_outcome)
                pending_outcome = None
            actions, restated = [], _restated(event)
            continue
        if kind == ev.TOOL_CALL_RESULT and event['messageId'] in restated:
            continue
        if kind == ev.RUN_FINISHED:
            outcome = event['outcome']
            if outcome['type'] == 'interrupt' and outcome['interrupts'][0]['reason'] == ev.PAUSED:
                close(safe_point)
                stretches[-1].append(returns(lambda context: context.fail('The pause was not taken')))
            elif outcome['type'] == 'interrupt':
                close(_ask(outcome['interrupts']))
            elif outcome.get('pendingToolCallIds'):
                close(returns(lambda context, ids=outcome['pendingToolCallIds']: context.pending(ids)))
            else:
                artifacts = []
                pending_outcome = _finish(event, artifacts, swap)
            continue
        if kind == ev.RUN_ERROR:
            close(returns(lambda context, e=event: context.fail(e['message'], e.get('code'))))
            continue
        actions.append(Emit(event, swap))
    if pending_outcome is not None:
        close(pending_outcome)
    for (index, position), gate in sorted(gates.items(), key=lambda item: (item[0][0], -item[0][1])):
        stretches[index].insert(position, gate)
    return stretches


def _finish(event, artifacts, swap):
    return returns(lambda context: context.finish(_swapped(list(artifacts), swap), event.get('usage'),
                                                  event.get('metadata'), event.get('result')))


def sends(walk, task_id):
    """The walk's later messages, sent to the task the engine made."""
    return [json.loads(json.dumps(params).replace(walk.task_id, task_id)) for params in walk.sent[1:]]


# Comparing with the ids set aside.

ID_KEYS = {'threadId', 'runId', 'messageId', 'toolCallId', 'parentMessageId', 'id', 'interruptId', 'taskId',
           'contextId', 'artifactId', 'entityId'}
TIME_KEYS = {'expiresAt', 'timestamp', 'createdAt', 'updatedAt'}


def normal(value, names=None):
    """`value` with each id replaced by its order of first appearance and each time by `T`, and the settings a
    run started with, the profile it started from and what it kept of its models' hosts left out of its request record."""
    names = {} if names is None else names

    def name(found):
        return names.setdefault(found, f'#{len(names)}')

    def walk_value(item, key=None):
        if isinstance(item, dict):
            made = {}
            for field, inner in item.items():
                if field in ('settings', 'profile', 'sentFor') and key == 'request':
                    continue
                made[field] = walk_value(inner, field)
            return made
        if isinstance(item, (list, tuple)):
            return [walk_value(inner, key) for inner in item]
        if isinstance(item, str):
            if key in TIME_KEYS:
                return 'T'
            if key in ID_KEYS:
                return name(item)
            return UUID.sub(lambda match: name(match.group(0)), item)
        return item
    return walk_value(value)


# Readers.

class Reader:
    """A reader of a run's events that keeps the run as a frontend would: its stored events and each thing's text.

    A passing event is appended to the text of what it belongs to. On subscribing again, the reader drops what
    it holds of anything still open, then appends as always. `block` makes `deliver` wait on a gate.
    """

    def __init__(self, engine, task_id, after=None, block=None, raises_at=None):
        self.engine, self.task_id = engine, task_id
        self.items: list = []
        self.stored: list = []
        self.texts: dict = {}
        self.closed = threading.Event()
        self.reasons: list = []
        self.block, self.raises_at = block, raises_at
        self.open: set = set()  # what has started and not ended, by (start type, key)
        self.subscription = None
        self.last = 0
        self.join(after)

    def join(self, after=None):
        self.closed.clear()
        for key in self.open:
            self.texts.pop(key, None)
        self.last = after or 0
        params = {'taskId': self.task_id}
        if after is not None:
            params['lastSeenSequence'] = after
        self.subscription = self.engine.subscribe_events(params, self.deliver, self.close)
        return self

    def rejoin(self):
        """Join again after the last numbered event this reader has."""
        return self.join(self.stored[-1][0] if self.stored else None)

    def deliver(self, item):
        if self.block is not None:
            self.block.reached.set()
            self.block.opened.wait(WAIT)
            self.block = None
        if self.raises_at is not None and len(self.items) == self.raises_at:
            raise RuntimeError('A reader that fails')
        self.items.append(item)
        event = item['event']
        if 'sequence' in item:
            if item['sequence'] != self.last + 1:
                raise AssertionError(f"Event {item['sequence']} after {self.last}: a gap or a repeat")
            self.last = item['sequence']
            self.stored.append((item['sequence'], event))
            if event['type'] in ev.CONTENT:
                self.open.add((event['type'], key_of(event)))
            elif event['type'] in ENDS:
                self.open.discard((ENDS[event['type']], key_of(event)))
            elif event['type'] == ev.RUN_ERROR:
                self.open.clear()
        else:
            key = (PIECES[event['type']], key_of(event))
            self.texts[key] = self.texts.get(key, '') + event['delta']

    def close(self, record):
        self.reasons.append(record['reason'])
        self.closed.set()

    def wait(self, reason='finished', timeout=WAIT):
        if not self.closed.wait(timeout):
            raise AssertionError(f'The stream did not end; it has {len(self.stored)} stored events')
        if self.reasons[-1] != reason:
            raise AssertionError(f'The stream ended {self.reasons}, not {reason}')
        return self

    def events(self):
        return [(item.get('sequence'), item['event']) for item in self.items]


def texts_of(events):
    """Each thing's whole text in a stream of (sequence, event)."""
    found: dict = {}
    for sequence, event in events:
        if sequence is None:
            key = (PIECES[event['type']], key_of(event))
            found[key] = found.get(key, '') + event['delta']
    return found


def between(events):
    """The text appended after each numbered event, before the next one: what every reader must agree on."""
    found: dict = {}
    last = 0
    for sequence, event in events:
        if sequence is not None:
            last = sequence
        else:
            found[last] = found.get(last, '') + event['delta']
    return found


def until(predicate, timeout=WAIT, message='The condition was not met'):
    """Wait for `predicate`, looking every few milliseconds, and fail when it does not come."""
    deadline = time.monotonic() + timeout
    while True:
        value = predicate()
        if value:
            return value
        if time.monotonic() > deadline:
            raise AssertionError(message)
        time.sleep(0.005)


def stored_result(folder, result, text='Question'):
    """A session the engine keeps in `folder`'s database, through a runtime of its own: one run whose tool call
    gave `result` (JSON), as a chat run keeps what its search found. Returns the task's id once it has finished."""
    from src.runtime import Runtime
    found = {kind.name: kind for kind in kinds()}
    context_id = str(uuid.uuid4())

    def answer(context):
        call = context.tool_call('search', {'query': text})
        context.emit(ev.tool_call_result(context.new_id(), call, json.dumps(result)))
    found['tool'].script(context_id, [[answer]])
    runtime = Runtime(folder, kinds=found.values()).start()
    try:
        message = rec.message(str(uuid.uuid4()), rec.ROLE_USER, [rec.text_part(text)], context_id=context_id)
        task = runtime.engine.send(rec.send_params(message, {'kind': 'tool', 'name': 'echo'}))
        until(lambda: runtime.engine.get_task({'id': task['id']})['status']['state'] == rec.COMPLETED)
        return task['id']
    finally:
        runtime.stop()


def result_of(db, task_id):
    """What the tool call of a run `stored_result` made gave, as its log keeps it."""
    events = [row['event'] for row in db.runs.read_events(task_id)]
    return json.loads(next(event['content'] for event in events if event['type'] == ev.TOOL_CALL_RESULT))
