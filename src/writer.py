"""Ordered database jobs that remain retryable after a write failure, and a job run on them guarded
(`write_guarded`)."""
import time
from collections import deque
from concurrent.futures import Future, ThreadPoolExecutor
from threading import Lock
from typing import Any, Callable, Optional


class OrderedWriter:
    def __init__(self, on_error=None):
        self._executor = ThreadPoolExecutor(max_workers=1, thread_name_prefix='TureenStorage')
        self._lock = Lock()
        self._jobs: deque = deque()
        self._running = False
        self._closed = False
        self.error = None
        self.on_error = on_error

    def submit(self, fn, *args, **kwargs):
        future: Future = Future()
        with self._lock:
            if self._closed:
                raise RuntimeError('Storage is closed')
            self._jobs.append([fn, args, kwargs, future])
            self._start()
        return future

    def _start(self):
        # Called with the lock held.
        if self._jobs and not self._running and self.error is None:
            self._running = True
            self._executor.submit(self._drain)

    def _drain(self):
        while True:
            with self._lock:
                if not self._jobs:
                    self._running = False
                    return
                fn, args, kwargs, future = self._jobs[0]
            try:
                result = fn(*args, **kwargs)
            except Exception as exc:
                with self._lock:
                    self.error = exc
                    self._running = False
                future.set_exception(exc)
                if self.on_error:
                    self.on_error(exc)
                return
            with self._lock:
                self._jobs.popleft()
            future.set_result(result)

    @property
    def closed(self):
        with self._lock:
            return self._closed

    @property
    def waiting(self):
        """How many writes are not made yet."""
        with self._lock:
            return len(self._jobs)

    @property
    def idle(self):
        with self._lock:
            return not self._jobs and not self._running

    def retry(self):
        with self._lock:
            if self.error is not None:
                self.error = None
                self._jobs[0][3] = Future()
                self._start()

    def flush(self):
        return self.submit(lambda: None)

    def shutdown(self):
        with self._lock:
            if self._jobs or self._running:
                raise RuntimeError('Storage still has unsaved changes')
            self._closed = True
        self._executor.shutdown(wait=False)


class WriteRefused(RuntimeError):
    """The writer did not run a guarded job: it was stopped by another job's failure or closed, or the wait ran out
    while the job was still queued (then it never runs, even after a retry)."""


def write_guarded(writer: OrderedWriter, job: Callable[[], Any], timeout: Optional[float] = None) -> Any:
    """Run `job` on `writer` and wait for it, as `Engine.write` does: its exception is handed back, so the writer is
    left running; refused at once (`WriteRefused`) while the writer is stopped or closed; a job still queued when the
    writer stops or closes, or when `timeout` seconds pass, is abandoned and never runs. One already running is
    waited for."""
    if writer.error is not None:
        raise WriteRefused(f'The storage is not taking writes: {writer.error}')
    deadline = None if timeout is None else time.monotonic() + timeout
    guard, state = Lock(), ['queued']

    def guarded():
        with guard:
            if state[0] == 'abandoned':
                return False, WriteRefused('The write was abandoned')
            state[0] = 'running'
        try:
            return True, job()
        except Exception as exc:
            return False, exc
    try:
        future = writer.submit(guarded)
    except Exception as exc:
        raise WriteRefused(f'The storage did not take the write: {exc}') from exc
    while True:
        try:
            ok, value = future.result(0.05)
            break
        except TimeoutError:
            pass
        late = deadline is not None and time.monotonic() > deadline
        if writer.error is not None or writer.closed or late:
            with guard:
                if state[0] == 'queued':
                    state[0] = 'abandoned'
                    reason = writer.error if writer.error is not None else 'no time was left' if late else 'it is closed'
                    raise WriteRefused(f'The storage did not take the write: {reason}')
    if not ok:
        raise value
    return value
