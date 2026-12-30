"""The WebSockets that runs on a ChatGPT plan keep for their replies (step 21, WP-406 and WP-407): which run has one, when
a new one is opened, how long one rests, and when each closes. OpenAI finds what a plan's earlier request sent only on the
connection that sent it.

**One `Lines` for the application** (`AppContext.lines`), beside its `Sessions` and its `Transport`. It owns one
`sockets.Sockets`, whose thread reads every connection, and a table with one `Line` for each `Key`: the host, the
sign-in's generation, the session, the run, and the sub-agent, or None for the run's first agent. A run's stretches come
and go, one at each wait for the person; the line stays in the table, and the next stretch finds it by the same key.

**After a run its first agent's line, or the chat's, is kept for the session's next one** (`run_ended`), where the run ended
by itself and the window that started it is still there. It is then in the table under the same key with the window in the
run's place (`Key.kept`), so no other window's run finds it, nor a terminal's. The next run's first request takes it (`take`)
and puts it back under a run's key. A sub-agent's line and a terminal command's close with the run.

**A rest ends:** 15 minutes after the last reply within a run, 10 after the run (`Line.until`, on a clock that counts the
time the computer slept). `take` gives no line past it, and one timer for all lines closes them: a thread of this object's
(`_time`) that is there only while a line rests, and waits for the earliest end.

**What a run holds** is a `Seat`, made by `engine.plans.Access` with each provider it gives: the key, and how to ask
whether the stretch still works. `ChatGPTProvider` takes the seat's line for one request, on the run's worker, and hands
it back: `rest` once the reply's last event is read, `end` where the reply was not read to its end. Between the two the
line is in use, and no second request gets it (`take` gives None: HTTP).

**A line permits nothing.** The provider makes every check of a request, the token's reading among them, before it asks
for the line. A line keeps a digest of the token it was opened with, to see that another came since; the token itself is
where `sockets` has to cut it out of an error.

**Who closes one.** Whoever ends a thing says so here: the engine as a run ends (`run_ended`) or its window goes
(`run_left`, and `window_gone` for those kept after a run), a session's deletion (`session_deleted`), a sub-agent's end
(`agent_ended`), the sign-in's (`sign_in_ended`), a host's record that changed (`hosts_changed`), the application
(`close`). A line at rest closes then and there. One in use is only marked, and its worker closes it when its reply
ends. What ends the run or the sign-in cancels that reply as well, which ends at once and in the words it always had. A
host's change cancels nothing, and the provider's guard refuses the reply's next event; a sub-agent's end and the way
back to HTTP cancel nothing either, and another agent's reply is read to its end. `close` alone cuts one in use, and too
many at rest closes only one that rests.

**No close is waited for:** it cancels the socket's own cancellable, and the sockets' thread does the rest, which takes
OpenAI about two seconds. Only `shut_down` waits, for a bounded time, and it gives the server a moment instead of those two
seconds: the data folder's lock is let go after it, and the daemon of another build waits for that.

**HTTP for the rest of a run.** Where a connection cannot be opened, the run is remembered here and none of its agents
tries again.

**Locks.** `_lock` holds the table and each line's marks. Nothing waits under it: no socket is opened, closed or sent on.
The timer waits on `_changed`, a condition of that lock, which lets go of it meanwhile.
`Seat.alive` is asked under it, so that a run which ends either finds the line in the table or keeps it from being made;
it may take the engine's lock, so nothing here is called with that lock held."""
import hashlib
import logging
import threading
import time
from collections.abc import Callable
from dataclasses import dataclass
from gettext import gettext as _
from typing import Any, NamedTuple

from gi.repository import Gio, GObject

from . import chatgpt_reasons as reasons
from .providers.sockets import Sockets
from .providers.transport import ProviderError, RequestCancelled

log = logging.getLogger(__name__)

RENEW_SECONDS = 55 * 60  # OpenAI ends a connection at 60 minutes
OPEN_SECONDS = 10
# How long a line rests, within a run and after one: the plan's figures, which WP-404's run on the plan may move.
RUN_REST_SECONDS = 15 * 60
KEPT_REST_SECONDS = 10 * 60
LOOK_SECONDS = 60  # the most the timer waits at once: its wait does not count the computer's sleep, a rest does
GOODBYE_SECONDS = 0.2  # for the server to answer a close as the application ends
TIMER, TIMER_SECONDS = 'TureenChatGPTRests', 1  # the timer's thread, and the most `shut_down` waits for it
RESTING = 8  # the most connections open that no request uses


def _now() -> float:
    """The clock of a rest, which goes on while the computer sleeps, as `Socket.age` does."""
    return time.clock_gettime(time.CLOCK_BOOTTIME)


class Key(NamedTuple):
    """Whose a connection is: a run's, or, once that has ended, the window's that started it (`task` empty)."""
    host: str
    generation: int
    context: str
    task: str
    agent: str | None
    window: Any = None

    def kept(self, window: Any) -> 'Key':
        return self._replace(task='', window=window)


@dataclass(frozen=True)
class Seat:
    """One agent's place in the table, for one stretch of its run."""
    lines: 'Lines'
    key: Key
    row: dict  # the host's record as the run began with it
    alive: Callable[[], bool]  # whether the stretch still works
    why: Callable[[], str]  # why a reply of it was cancelled, for the log
    window: Any = None  # the window's connection that started the run (an `engine.Holder`); None for a terminal's


class Line:
    """One connection of the table. `busy` and `ending` are held by the lock of `Lines`."""

    def __init__(self, seat: Seat, digest: bytes):
        self.key, self.row, self.digest = seat.key, seat.row, digest
        self.task, self.window = seat.key.task, seat.window  # of the latest run that has or had it
        self.cancel = Gio.Cancellable()  # the socket's for its whole life: cancelled, it closes with no wait
        self.socket: Any = None
        self.busy = True
        self.rested = self.until = 0.0  # since when it is unused, and when its rest is over (`_now`)
        self.ending: str | None = None  # why it is to close, told while it was in use


class Lines:
    def __init__(self) -> None:
        self._sockets = Sockets()
        self._lock = threading.Lock()
        self._changed = threading.Condition(self._lock)  # told to the timer: which lines rest, or until when
        self._timer: threading.Thread | None = None
        self._table: dict[Key, Line] = {}
        self._http: set[str] = set()  # the runs whose requests go over HTTP
        self._closed = False

    # For one request, on the run's worker.

    def over_http(self, seat: Seat) -> bool:
        """Whether the seat's run goes over HTTP: asked first, so that its requests read the token once."""
        with self._lock:
            return seat.key.task in self._http

    def take(self, seat: Seat, secret: str, url: str, prepare: Callable, cancel: Gio.Cancellable,
             why: str | None = None) -> Line | None:
        """The seat's line, in use from now on: the run's own, the one an earlier run of the session left to the same
        window, or one opened to `url` where neither can serve. None where the request goes over HTTP. `secret` is the
        request's token, which `prepare` puts into the handshake; `why` says what became of the connection the request
        was given before."""
        digest = hashlib.sha256(secret.encode()).digest()
        with self._lock:
            if self._closed or not seat.alive():
                raise RequestCancelled(_('Request stopped'))
            if seat.key.task in self._http:
                return None
            old, unfit, left_by = self._table.get(seat.key), None, None
            if old is None and seat.key.agent is None and seat.window is not None:
                old = self._table.get(seat.key.kept(seat.window))
                left_by = old and old.task
            second = old is not None and old.busy
            if not second:
                if old is not None:
                    del self._table[old.key]
                    unfit = self._unfit(old, seat, digest)
                    why = unfit or why
                    self._changed.notify()
                line = old if old is not None and unfit is None else Line(seat, digest)
                line.key, line.task, line.window, line.busy = seat.key, seat.key.task, seat.window, True
                self._table[seat.key] = line
        if second:
            log.warning('A second request came for the ChatGPT connection of run %s in use: it goes over HTTP',
                        seat.key.task)
            return None
        if line is old:
            if left_by is not None:
                log.info('ChatGPT connection taken for %s: left by run %s; %d seconds old, %d requests', self._whose(line),
                         left_by, line.socket.age, line.socket.sent)
            return line
        if old is not None:
            self._close_rested(old, why)
        return self._open(line, seat, url, prepare, cancel, why or reasons.NEW)

    @staticmethod
    def _unfit(line: Line, seat: Seat, digest: bytes) -> str | None:
        """Why a line at rest cannot take another request."""
        if not line.socket.open:
            return reasons.FOUND_CLOSED
        if line.row != seat.row:
            return reasons.HOST_CHANGED
        if _now() >= line.until:
            return reasons.RESTED
        if line.socket.age >= RENEW_SECONDS:
            return reasons.AGED
        return reasons.RENEWED if line.digest != digest else None

    def _open(self, line, seat, url, prepare, cancel, why) -> Line | None:
        # The socket keeps the cancellable it is opened with, and a request's lasts no longer than its reply.
        watch = GObject.Object.connect(cancel, 'cancelled', lambda *_args: line.cancel.cancel())
        try:
            if cancel.is_cancelled():
                line.cancel.cancel()
            line.socket = self._sockets.open(url, OPEN_SECONDS, line.cancel, prepare)
        except RequestCancelled:
            self._forget(line)
            raise
        except ProviderError as error:
            self._forget(line)
            self._go_over_http(seat, error)
            return None
        except BaseException:
            self._forget(line)
            raise
        finally:
            cancel.handler_disconnect(watch)
        log.info('ChatGPT connection opened for %s: %s', self._whose(line), why)
        return line

    def _forget(self, line: Line) -> None:
        with self._lock:
            if self._table.get(line.key) is line:
                del self._table[line.key]

    def _go_over_http(self, seat: Seat, error: ProviderError) -> None:
        task = seat.key.task
        with self._lock:
            first = task not in self._http and seat.alive()  # not kept for a run that has ended meanwhile
            if first:
                self._http.add(task)
        if first:
            log.warning('No ChatGPT connection could be opened for run %s (%s, status %s): its requests go over HTTP',
                        task, error.kind, error.status)
            self.run_left(task, reasons.HTTP)

    def rest(self, line: Line) -> None:
        """The reply on `line` is read to its end: it waits for the next request, or closes if it was told to."""
        timer = None
        with self._lock:
            line.busy, line.rested = False, _now()
            line.until = line.rested + RUN_REST_SECONDS
            closing, why = None, line.ending
            if why is not None:
                closing = line
            else:
                resting = [each for each in self._table.values() if not each.busy]
                if len(resting) > RESTING:
                    closing, why = min(resting, key=lambda each: each.rested), reasons.CROWDED
            if closing is not None:
                self._table.pop(closing.key, None)
            if closing is not line:
                if self._timer is None:
                    timer = self._timer = threading.Thread(target=self._time, name=TIMER, daemon=True)
                self._changed.notify()
        if timer is not None:
            timer.start()
        if closing is not None:
            self._close_rested(closing, why)

    def end(self, line: Line, why: str | None = None) -> None:
        """Close `line`, which its request had in use. Without `why`, what its socket says of its loss."""
        with self._lock:
            if self._table.get(line.key) is not line:
                return
            del self._table[line.key]
            why = line.ending or why
        self._close(line, why or self._lost(line))

    def _time(self) -> None:
        """The timer: close each line whose rest is over, until none rests."""
        while True:
            with self._lock:
                now, resting = _now(), [line for line in self._table.values() if not line.busy]
                over = [line for line in resting if line.until <= now]
                for line in over:
                    del self._table[line.key]
                if not resting:
                    self._timer = None
                    return
                if not over:
                    self._changed.wait(min(LOOK_SECONDS, min(line.until for line in resting) - now))
            for line in over:
                self._close_rested(line, reasons.RESTED)

    # For whoever ends what a connection belongs to, on any thread.

    def run_ended(self, task: str, why: str) -> None:
        """**A connection closes with its run, or is kept for the session's next one,** and here alone: the engine calls
        this as each run ends (`Engine._released`). Kept is the first agent's, at rest, where the run just ended (`why`
        says nothing else) and its window is still there."""
        replaced = None
        with self._lock:
            self._http.discard(task)
            line = next((line for line in self._table.values() if line.key.task == task and line.key.agent is None), None)
            if (line is not None and not line.busy and why == reasons.RUN_ENDED
                    and line.window is not None and not line.window.gone):
                del self._table[line.key]
                line.key, line.until = line.key.kept(line.window), _now() + KEPT_REST_SECONDS
                replaced = self._table.get(line.key)
                self._table[line.key] = line
                self._changed.notify()
        if replaced is not None:
            self._close_rested(replaced, reasons.REPLACED)
        self.run_left(task, why)

    def run_left(self, task: str, why: str) -> None:
        """The run may go on, and without the connections it has."""
        self._end_those(lambda line: line.key.task == task, why)

    def window_gone(self, window: Any) -> None:
        """Close what runs of `window`, an `engine.Holder` that is `gone`, left for its next ones."""
        self._end_those(lambda line: line.key.window is window, reasons.LEFT)

    def session_deleted(self, context: str) -> None:
        self._end_those(lambda line: line.key.context == context, reasons.SESSION_DELETED)

    def agent_ended(self, task: str, agent: str) -> None:
        self._end_those(lambda line: line.key.task == task and line.key.agent == agent, reasons.AGENT_ENDED)

    def sign_in_ended(self, host: str, why: str) -> None:
        self._end_those(lambda line: line.key.host == host, why)

    def hosts_changed(self, get_host: Callable) -> None:
        """Close those whose host's record, as `get_host` gives it, is not the one their run began with."""
        with self._lock:
            hosts = {line.key.host for line in self._table.values()}
        now = {host: get_host(host) for host in hosts}
        self._end_those(lambda line: line.key.host in now and line.row != now[line.key.host], reasons.HOST_CHANGED)

    def _end_those(self, chosen: Callable[[Line], bool], why: str) -> None:
        with self._lock:
            found = [line for line in self._table.values() if chosen(line)]
            for line in found:
                if line.busy:
                    line.ending = line.ending or why
                else:
                    del self._table[line.key]
            rested = [line for line in found if not line.busy]
            self._changed.notify()
        for line in rested:
            self._close_rested(line, why)

    # The application's end.

    def close(self) -> None:
        """Close every connection, a reply under way included, and open none from now on."""
        with self._lock:
            self._closed = True
            busy = [line for line in self._table.values() if line.busy]
        self._end_those(lambda line: True, reasons.ENDING)
        for line in busy:
            line.cancel.cancel()

    def shut_down(self) -> None:
        """`close`, then wait a few seconds at most for the two threads to end."""
        self.close()
        self._sockets.shut_down(GOODBYE_SECONDS)
        with self._lock:
            timer = self._timer
        if timer is not None and timer.is_alive():
            timer.join(TIMER_SECONDS)

    # Closing one that is out of the table.

    def _close_rested(self, line: Line, why: str | None) -> None:
        self._close(line, (why or reasons.ENDING) if line.socket.open else self._lost(line))

    def _close(self, line: Line, why: str) -> None:
        socket = line.socket
        log.info('ChatGPT connection closed for %s: %s; %d seconds old, %d requests', self._whose(line), why,
                 socket.age, socket.sent)
        line.cancel.cancel()

    @staticmethod
    def _lost(line: Line) -> str:
        code = line.socket.close_code
        return 'lost' if code is None else f'the server closed it with code {code}'

    @staticmethod
    def _whose(line: Line) -> str:
        return f'run {line.task}' + (f', sub-agent {line.key.agent}' if line.key.agent else '')
