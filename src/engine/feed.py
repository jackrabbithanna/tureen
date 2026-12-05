"""Following a run: each reader's queue and the thread that delivers it, each run's live side, and the replay
a reader is sent when it joins.

The engine never waits for a reader. It puts an item in the reader's queue and goes on; the reader's own
thread calls its function. A reader that lets `limit` live items pile up is closed with the reason `slow`,
and joins again by number. No lock is held while a reader's function is called.
"""
import logging
import threading
import time
from collections import deque
from typing import Any, Callable, Optional

from gi.repository import GLib

from . import events as ev

log = logging.getLogger(__name__)

# The end event of each start event whose pieces are joined, and the key both carry.
ENDS = {ev.TEXT_MESSAGE_END: ev.TEXT_MESSAGE_START, ev.REASONING_MESSAGE_END: ev.REASONING_MESSAGE_START,
        ev.TOOL_CALL_END: ev.TOOL_CALL_START}
# The start event each passing event is a piece of.
PIECES = {piece: start for start, (piece, _key) in ev.CONTENT.items()}

FINISHED, SLOW, UNSUBSCRIBED, STOPPED, ERROR = 'finished', 'slow', 'unsubscribed', 'stopped', 'error'
# The run could not be closed (the storage took no more writes): its stream ends, and a restart closes it.
UNCLOSED = 'unclosed'
# The run's session was deleted: its log is gone, and nothing more of it will come.
DELETED = 'deleted'
# A client's, never the engine's: the connection to the daemon was lost, so the stream is truncated (AG-UI); the
# run goes on, or not, and the task says which once a connection is had again.
LOST = 'lost'


def key_of(event: dict) -> str:
    """The id an event of something written in pieces names it by."""
    start = ENDS.get(event['type']) or PIECES.get(event['type']) or event['type']
    return event[ev.CONTENT[start][1]]


class Outbox:
    """One reader: a queue the engine puts into, and a thread that hands each item to `deliver` in order.

    When the stream ends, `closed` is called once with a record of why: `finished` after the last item,
    or `slow`, `unsubscribed`, `stopped`, `error` (the reader's function raised), `unclosed` (the run could
    not be closed; a restart closes it).
    """

    def __init__(self, deliver: Callable[[Any], Any], closed: Optional[Callable[[dict], Any]], limit: int,
                 base: dict, name: str):
        self._deliver, self._closed = deliver, closed
        self._limit = limit
        self._base = base
        self._items: deque = deque()  # (live, item)
        self._live = 0
        self._cond = threading.Condition()
        self._ending: Optional[dict] = None
        self._drain = True
        self.thread = threading.Thread(target=self._loop, name=name, daemon=True)

    def start(self):
        self.thread.start()

    def prepend(self, items):
        """Put what the reader is owed from the log ahead of the live items queued since it joined."""
        with self._cond:
            self._items.extendleft((False, item) for item in reversed(list(items)))
            self._cond.notify()

    def put(self, item, live=True) -> bool:
        """Queue an item without waiting; False when the reader is closed, or now closed for being slow. Only a
        live item counts against the limit: one that is not (a replay a client is sent) is held whatever its number,
        as `prepend` holds the log."""
        with self._cond:
            if self._ending is not None:
                return False
            if not live:
                self._items.append((False, item))
                self._cond.notify()
                return True
            if self._live >= self._limit:
                self._end(SLOW, drain=False)
                return False
            self._items.append((True, item))
            self._live += 1
            self._cond.notify()
            return True

    def end(self, reason: str, drain=True):
        """Close the stream: after what is queued when `drain`, at once when not."""
        with self._cond:
            self._end(reason, drain)

    def _end(self, reason, drain):
        if self._ending is None:
            self._ending = {**self._base, 'reason': reason}
            self._drain = drain
            if not drain:
                self._items.clear()
                self._live = 0
            self._cond.notify()

    @property
    def ended(self) -> bool:
        with self._cond:
            return self._ending is not None

    def _loop(self):
        while True:
            with self._cond:
                while not self._items and self._ending is None:
                    self._cond.wait()
                if not self._items or (self._ending is not None and not self._drain):
                    ending: dict = self._ending  # type: ignore[assignment]  # not None: the loop ends only so
                    break
                live, item = self._items.popleft()
                if live:
                    self._live -= 1
            try:
                self._deliver(item)
            except Exception:
                log.exception('A reader of a run raised; it is closed')
                with self._cond:
                    self._ending = ending = {**self._base, 'reason': ERROR}
                    self._items.clear()
                    self._live = 0
                break
        if self._closed is not None:
            try:
                self._closed(ending)
            except Exception:
                log.exception('A reader of a run raised as its stream closed')


class Feed:
    """One run's live side: its readers, the watchers of its task, and the text of what is being written now.

    Every change to it is made by the one thread writing the run (the writer thread, after each commit, or the
    run's thread for a passing event), under `lock`; a reader joins under the same lock, so it takes the log up
    to `last_sequence` and everything after arrives live, with no gap and nothing twice.
    """

    def __init__(self, task_id: str, context_id: str, last_sequence: int, last_generation: int, terminal: bool):
        self.lock = threading.Lock()
        self._published = threading.Condition(self.lock)  # notified when a number is published, and at the end
        self.task_id, self.context_id = task_id, context_id
        self.last_sequence, self.last_generation, self.terminal = last_sequence, last_generation, terminal
        self.open: dict = {}    # sequence of a start event -> [its type, its key, its owner, the pieces so far]
        self.by_key: dict = {}  # (start type, key) -> sequence
        self.readers: dict = {}   # subscription -> (Outbox, requestId), for the events
        self.watchers: dict = {}  # subscription -> (Outbox, requestId), for the task

    def stored(self, sequence: int, event: dict):
        """A stored event has been committed: take it into account and send it."""
        with self.lock:
            self.last_sequence = sequence
            self._published.notify_all()
            kind = event['type']
            if kind in ev.CONTENT:
                key = key_of(event)
                self.open[sequence] = [kind, key, event.get('subagentRunId'), []]
                self.by_key[(kind, key)] = sequence
            elif kind in ENDS:
                self.open.pop(self.by_key.pop((ENDS[kind], key_of(event)), None), None)
            elif kind == ev.RUN_ERROR:
                self.open.clear()
                self.by_key.clear()
            self._send(self.readers, lambda rid: {'requestId': rid, 'taskId': self.task_id, 'sequence': sequence,
                                                  'event': event})

    def passing(self, event: dict):
        """A piece of something being written: kept with its start and sent. Returns (start's sequence, text so far)."""
        with self.lock:
            sequence = self.by_key.get((PIECES[event['type']], key_of(event)))
            text = None
            if sequence is not None:
                pieces = self.open[sequence][3]
                pieces.append(event['delta'])
                text = ''.join(pieces)
                pieces[:] = [text]
            self._send(self.readers, lambda rid: {'requestId': rid, 'taskId': self.task_id, 'event': event})
            return sequence, text

    def content(self, start_type: str, key: str):
        """(sequence, text so far) of an open start event; (None, '') when nothing is open under that key."""
        with self.lock:
            sequence = self.by_key.get((start_type, key))
            return (None, '') if sequence is None else (sequence, ''.join(self.open[sequence][3]))

    def contents(self):
        """Every open start event's (sequence, text so far)."""
        with self.lock:
            return [(sequence, ''.join(entry[3])) for sequence, entry in self.open.items()]

    def change(self, generation: int, item: dict):
        """A change A2A can see has been committed: send it to the watchers of the task."""
        with self.lock:
            self.last_generation = generation
            self._published.notify_all()
            self._send(self.watchers, lambda rid: {'requestId': rid, 'update': item})

    def finish(self, reason: str = FINISHED):
        """The run is terminal and its last event and change are sent: every stream ends after what it has queued.

        `reason` is `unclosed` when the run could not be closed and its last event will never come."""
        with self.lock:
            self.terminal = True
            self._published.notify_all()
            for group in (self.readers, self.watchers):
                for outbox, _rid in group.values():
                    outbox.end(reason)
                group.clear()

    def wait_published(self, sequence: int = 0, generation: int = 0, timeout: float = 0.0) -> bool:
        """Wait, at most `timeout` seconds, until the feed has published `sequence` and `generation`: an event or
        change is committed a moment before it is handed here. False when it has not, or the run ended first."""
        with self.lock:
            return self._published.wait_for(
                lambda: (self.last_sequence >= sequence and self.last_generation >= generation) or self.terminal,
                timeout) and self.last_sequence >= sequence and self.last_generation >= generation

    def leave(self, subscription) -> Optional[Outbox]:
        with self.lock:
            found = self.readers.pop(subscription, None) or self.watchers.pop(subscription, None)
        return None if found is None else found[0]

    @property
    def followed(self) -> bool:
        with self.lock:
            return bool(self.readers or self.watchers)

    def _send(self, group, make):
        dropped = [subscription for subscription, (outbox, rid) in group.items() if not outbox.put(make(rid))]
        for subscription in dropped:
            del group[subscription]


def replay_after(rows: list, after: int, open_text: dict) -> list:
    """What a reader that has seen `after` is sent from the stored rows, as (sequence, event).

    First the whole text so far of whatever was still open at `after`, as one passing event each, in the order
    it was opened. Then each later stored event, a start followed by its text so far. `open_text` is the live
    text of what is open now, by its start's sequence, newer than what the rows keep.

    The reader drops what it holds of anything still open when it subscribes again, then appends every
    passing event as always: the text so far it is sent here takes the place of what it dropped.
    """
    ends: dict = {}
    opened: dict = {}
    for row in rows:
        kind, event = row['type'], row['event']
        if kind in ev.CONTENT:
            opened[(kind, key_of(event))] = row['sequence']
        elif kind in ENDS:
            start = opened.pop((ENDS[kind], key_of(event)), None)
            if start is not None:
                ends[start] = row['sequence']
        elif kind == ev.RUN_ERROR:
            for start in opened.values():
                ends[start] = row['sequence']
            opened.clear()

    def piece(row):
        text = open_text.get(row['sequence'], row['content'] or '')
        if not text:
            return []
        event = row['event']
        return [(None, ev.content_piece(row['type'], key_of(event), text, event.get('subagentRunId')))]

    sent = []
    for row in rows:
        if row['sequence'] <= after and row['type'] in ev.CONTENT and ends.get(row['sequence'], after + 1) > after:
            sent += piece(row)
    for row in rows:
        if row['sequence'] > after:
            sent.append((row['sequence'], row['event']))
            if row['type'] in ev.CONTENT:
                sent += piece(row)
    return sent


class MainLoopReader:
    """A reader whose functions run on a GLib main loop, in the order the items came.

    Give its `deliver` and `closed` to a subscription. Items are handed over in batches; while `limit` of them
    wait for the main loop, `deliver` waits too, for at most `patience` seconds, so a main loop that falls
    behind fills the subscription's queue and the reader is dropped, never the engine held up.
    """

    def __init__(self, deliver: Callable[[Any], Any], closed: Optional[Callable[[dict], Any]] = None,
                 context: Optional[GLib.MainContext] = None, limit=256, patience=2.0):
        self._on_item, self._on_closed = deliver, closed
        self._context = context
        self._limit, self._patience = limit, patience
        self._pending: deque = deque()
        self._cond = threading.Condition()
        self._scheduled = False

    def deliver(self, item):
        with self._cond:
            self._pending.append((True, item))
            self._schedule()
            deadline = time.monotonic() + self._patience
            while len(self._pending) >= self._limit:
                left = deadline - time.monotonic()
                if left <= 0:
                    raise TimeoutError('The main loop is not taking events')
                self._cond.wait(min(left, 0.05))

    def closed(self, record: dict):
        with self._cond:
            self._pending.append((False, record))
            self._schedule()

    def _schedule(self):
        if not self._scheduled:
            self._scheduled = True
            source = GLib.idle_source_new()
            source.set_callback(self._run)
            source.attach(self._context)

    def _run(self, *_args):
        with self._cond:
            batch = list(self._pending)
            self._pending.clear()
            self._scheduled = False
            self._cond.notify_all()
        for is_item, value in batch:
            try:
                if is_item:
                    self._on_item(value)
                elif self._on_closed is not None:
                    self._on_closed(value)
            except Exception:
                log.exception('A reader on the main loop raised')
        return False
