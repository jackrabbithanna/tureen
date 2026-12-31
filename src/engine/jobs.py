"""Jobs: long work the engine does for a client that is not a run, such as a model being pulled. A job has a
thread of its own and outlives the call that began it and the connection that made that call; it is kept, in
memory only, until the engine stops, which cancels the jobs still working.

`start_job(kind, title, work)` begins one: `work(job)` reports with `job.progress(done, total, status)`, watches
`job.cancel` (a `Gio.Cancellable`, for the transport), and returns the job's `result`; what it raises fails the job
with its message (and, for skills not brought in, the error's `data`, or what a `JobFailed` says, as `errorData`), and a
cancel it ends on cancels it. Every listener of `listen_changes` is told
`notifications/jobs/list_changed` when a job begins and ends, and `notifications/jobs/progress` as it moves: no
oftener than `PROGRESS_SECONDS`, but always for a new status and for its end. A client that attaches later reads
`jobs/list` and follows the notices from there. A working or queued job keeps the engine from being idle.

At most `limit` jobs of a kind work at once (two pulls, as the window's transfer pool allowed); the others wait
`queued`, in order, and a queued job cancelled ends at once. `ended()`, given with the work, is called after the
job's end has been told, whether its work ran or not (a job cancelled while queued, or when the engine stops). The
job's `cancel` may be given, for work begun outside the engine that keeps it (the knowledge library's), and what the
job is `about` (the document, index or collection it works on), for a client to show it with them. The last
`KEPT` jobs that have ended are kept, each without its work once it has ended; older ones are forgotten."""
from collections import deque
import logging
import threading
import time
import uuid
from gettext import gettext as _
from typing import Any, Callable, Optional

from gi.repository import Gio

from ..providers import RequestCancelled
from . import own
from . import records as rec
from .errors import JobNotFoundError, SkillRefusedError

PROGRESS_SECONDS = 0.1
QUEUED, WORKING, COMPLETED, FAILED, CANCELED = own.JOB_STATES
KEPT = 100
log = logging.getLogger(__name__)


class JobFailed(Exception):
    """A job's work failed: why in words, and beside them `data`, for a client that acts on why (`errorData`)."""

    def __init__(self, words: str, data: dict):
        super().__init__(words)
        self.data = data


class Job:
    """One job, as `jobs/get` gives it (`record`)."""

    def __init__(self, engine, kind, title, host_id=None, model=None, cancel=None, about=None):
        self.engine = engine
        self.about: Optional[dict] = about
        self.id, self.kind, self.title = str(uuid.uuid4()), kind, title
        self.host_id, self.model = host_id, model
        self.state, self.done, self.total, self.status = QUEUED, 0, 0, ''
        self.error: Optional[str] = None
        self.error_data: Optional[dict] = None  # why, where the work failed with an error of the engine's that says
        self.result: Any = None
        self.created_at = time.time()
        self.cancel = cancel if cancel is not None else Gio.Cancellable()
        self.thread: Optional[threading.Thread] = None
        self.work: Optional[Callable] = None
        self.ended: Optional[Callable] = None
        self._lock = threading.Lock()
        self._sent = 0.0

    def record(self) -> dict:
        with self._lock:
            made = {'id': self.id, 'kind': self.kind, 'title': self.title, 'state': self.state, 'done': self.done,
                    'total': self.total, 'createdAt': rec.timestamp(self.created_at), 'status': self.status}
            for name, value in (('hostId', self.host_id), ('model', self.model), ('error', self.error),
                                ('errorData', self.error_data), ('result', self.result), ('about', self.about)):
                if value is not None:
                    made[name] = value
        return made

    def progress(self, done=None, total=None, status=None):
        """Where the work is; told to the listeners as `PROGRESS_SECONDS` allows, a new status at once."""
        with self._lock:
            if self.state != WORKING:
                return
            moved = status is not None and status != self.status
            self.done = self.done if done is None else max(0, int(done))
            self.total = self.total if total is None else max(0, int(total))
            self.status = self.status if status is None else str(status)
            now = time.monotonic()
            if not moved and now - self._sent < PROGRESS_SECONDS:
                return
            self._sent = now
            notice = self._notice()
        self.engine._changed(own.JOB_PROGRESS, notice)

    def _notice(self) -> dict:
        made = {'id': self.id, 'state': self.state, 'done': self.done, 'total': self.total, 'status': self.status}
        if self.error is not None:
            made['error'] = self.error
        return made

    def _end(self, state, error=None, result=None, data=None):
        with self._lock:
            self.state, self.error, self.error_data, self.result = state, error, data, result
            notice = self._notice()
        self.engine._changed(own.JOB_PROGRESS, notice)
        self.engine._changed(own.JOBS_CHANGED, {'id': self.id})
        if self.ended is not None:
            try:
                self.ended()
            except Exception:
                log.exception('A job\'s end could not be told')
        # What its work held (a document's text) is let go: an ended job keeps only its record.
        self.work = self.ended = None
        if self.thread is not None and self.thread.ident is None:  # never started: it holds the work to run
            self.thread = None

    def run(self, work: Callable):
        with self._lock:
            self.state = WORKING
        self.engine._changed(own.JOB_PROGRESS, self._notice())
        try:
            result = work(self)
        except RequestCancelled:
            self._end(CANCELED)
        except Exception as exc:
            if self.cancel.is_cancelled():
                self._end(CANCELED)
            else:
                self._end(FAILED, str(exc) or _('Error occurred.'),
                          data=exc.data if isinstance(exc, (SkillRefusedError, JobFailed)) else None)
        else:
            self._end(CANCELED if self.cancel.is_cancelled() else COMPLETED, result=result)
        finally:
            self.engine._job_ended(self)


class JobCalls(own.Part):
    """The engine's jobs and its calls on them (`Engine` is made of this). Its state: every job since it started."""

    def _init_jobs(self):
        self._jobs: dict = {}  # id -> Job, in the order begun
        self._working_jobs = 0  # working or queued
        self._queued: dict = {}  # kind -> the jobs waiting, in order
        self._ended: deque = deque()

    def start_job(self, kind: str, title: str, work: Callable, host_id=None, model=None, limit=None,
                  ended: Optional[Callable] = None, cancel=None, about=None) -> str:
        """Begin a job running `work(job)` on a thread of its own, or queue it while `limit` of its kind work; its
        id. `cancel` is the job's `Gio.Cancellable`, made here when none is given."""
        self._check_open()
        job = Job(self, kind, title, host_id, model, cancel, about)
        job.work, job.ended = work, ended
        job.thread = threading.Thread(target=job.run, args=(work,), name=f'TureenJob-{kind}', daemon=True)
        with self._lock:
            self._jobs[job.id] = job
            self._working_jobs += 1
            working = sum(1 for other in self._jobs.values() if other.kind == kind and other.state == WORKING
                          and other is not job)
            waiting = self._queued.setdefault(kind, deque())
            start = limit is None or (working < limit and not waiting)
            if start:
                job.state = WORKING
            else:
                waiting.append((job, limit))
        self._changed(own.JOBS_CHANGED, {'id': job.id})
        if start:
            job.thread.start()
        return job.id

    def find_job(self, kind, host_id, model) -> Optional[str]:
        """The id of a queued or working job of `kind` for the model on the host, or None."""
        with self._lock:
            return next((job.id for job in self._jobs.values() if (job.kind, job.host_id, job.model)
                         == (kind, host_id, model) and job.state in (QUEUED, WORKING)), None)

    def _job_ended(self, job, worked=True):
        with self._lock:
            self._working_jobs -= 1
            self._ended.append(job.id)
            while len(self._ended) > KEPT:
                self._jobs.pop(self._ended.popleft(), None)
            waiting = self._queued.get(job.kind) if worked else None
            following = None
            while waiting:
                candidate, _limit = waiting.popleft()
                if candidate.state == QUEUED:
                    candidate.state = WORKING
                    following = candidate
                    break
        if following is not None:
            following.thread.start()

    def list_jobs(self, params: Any = None) -> dict:
        """`jobs/list`: every job since the engine started, the oldest first."""
        own.params('jobs/list', self._in(params or {}))
        with self._lock:
            jobs = list(self._jobs.values())
        return self._out({'jobs': [job.record() for job in jobs]})

    def get_job(self, params: Any) -> Optional[dict]:
        """`jobs/get`: the job, or None."""
        params = own.params('jobs/get', self._in(params))
        with self._lock:
            job = self._jobs.get(params['id'])
        return self._out(None if job is None else job.record())

    def cancel_job(self, params: Any) -> dict:
        """`jobs/cancel`: ask a working job to stop; whether it was working. It ends `canceled` once its work
        sees the cancel, told as any end is."""
        params = own.params('jobs/cancel', self._in(params))
        with self._lock:
            job = self._jobs.get(params['id'])
        if job is None:
            raise JobNotFoundError(_('There is no such job.'), {'id': params['id']})
        with self._lock:
            queued = job.state == QUEUED
            if queued:
                job.state = CANCELED  # it never starts
        working = queued or job.state == WORKING
        job.cancel.cancel()
        if queued:
            job._end(CANCELED)
            self._job_ended(job, worked=False)
        return self._out({'canceled': working})

    def _stop_jobs(self) -> list:
        """Cancel every working job; their threads, for the stop to wait for."""
        with self._lock:
            jobs = list(self._jobs.values())
        for job in jobs:
            with self._lock:
                queued = job.state == QUEUED
                if queued:
                    job.state = CANCELED
            job.cancel.cancel()
            if queued:
                job._end(CANCELED)
                self._job_ended(job, worked=False)
        return [job.thread for job in jobs if job.thread is not None and job.thread.is_alive()]
