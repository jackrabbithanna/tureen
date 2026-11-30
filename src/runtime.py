"""Starts and stops Tureen's engine side in any process: the window's, or one with no window."""
import logging
import threading
import time
from typing import Optional

from gi.repository import GLib

from .app_context import AppContext
from .chat_run import ChatKind
from .generate_run import GenerateKind
from .comparison import ComparisonKind
from .model_conversation import ConversationKind
from .decision_run import DecisionKind
from .image_run import ImageKind
from .engine import records as rec
from .engine.engine import Engine
from .engine.run import RunKind

log = logging.getLogger(__name__)

# The kinds of run the application starts, each made from its context: the window's, the tests', the daemon's.
APP_KINDS = (DecisionKind, ImageKind, ComparisonKind, ConversationKind, ChatKind, GenerateKind)


class Runtime:
    """The one place a process opens the context and its stores, and closes them again."""

    def __init__(self, storage_dir=None, progress=None, credentials=None, kinds=APP_KINDS):
        self.storage_dir = storage_dir
        self.progress = progress
        self.credentials = credentials
        # The kinds of run the engine can start, known before it re-arms the waiting runs: each a `RunKind`, or
        # a callable that makes one from the `AppContext` once it is open (a class whose `__init__` takes the
        # context), for a kind that needs the application's services. A later one of the same name replaces an
        # earlier. See `engine.run` on what a kind is given and how it reads its artifacts.
        self.kinds = tuple(kinds)
        self._context: Optional[AppContext] = None
        self._engine: Optional[Engine] = None
        self._started = False
        self._ready = False
        self._stopped = False
        self._quitting = threading.Event()
        self._loop = None

    @property
    def context(self) -> AppContext:
        """The storage, services, providers and knowledge, once started."""
        if not self._ready or self._context is None:
            raise RuntimeError('The runtime has not started')
        return self._context

    @property
    def engine(self) -> Engine:
        """Runs and their events, once started."""
        if not self._ready or self._engine is None:
            raise RuntimeError('The runtime has not started')
        return self._engine

    def start(self):
        """Open the context, then do what the owner of the stores owes them as it opens them."""
        if self._started or self._stopped:
            raise RuntimeError('The runtime can start only once')
        self._started = True
        self._context = AppContext(self.storage_dir, progress=self.progress, credentials=self.credentials)
        self._open_stores(self._context)
        kinds = [kind if isinstance(kind, RunKind) else kind(self._context) for kind in self.kinds]
        self._engine = Engine(self._context.storage, kinds).start()
        self._ready = True
        return self

    def delete_single_responses(self):
        """Delete the sessions of single responses left behind (a tab of them keeps nothing, and deletes its
        session as it closes; a crash leaves it). For the application to call once, as it starts, before it has a
        window: no tab holds one yet, and no run of one works, since a run left working was closed as the stores
        opened; one working all the same is left."""
        engine, context = self._engine, self._context
        assert engine is not None and context is not None, 'started first'
        try:
            left = context.storage.sessions_of('generate')
        except Exception:
            log.exception('The sessions of single responses left behind could not be read')
            return
        for session_id in left:
            try:
                working = engine.list_tasks({'contextId': session_id, 'status': rec.WORKING, 'pageSize': 1})['tasks']
                if not working:
                    engine.delete_session({'contextId': session_id})
            except Exception:
                log.exception('A session of single responses could not be deleted')

    @staticmethod
    def _open_stores(context):
        db = context.storage.db

        def opening():
            # The error is handed back rather than raised, so the writer is left clean for stop.
            try:
                db.runs.close_interrupted()
                db.artifacts.sweep()
            except Exception as exc:
                return exc
            return None
        error = context.storage.writer.submit(opening).result()
        if error is not None:
            raise error

    def stop(self):
        """Cancel what is running, wait for it and for unsaved changes, and close everything.

        Call it on the thread that runs the main loop. Safe after a failed start, and again after it has stopped.
        A write that failed is raised, and the runtime stays open until it is retried and stop is called again.
        """
        if self._stopped:
            return
        context = self._context
        if context is not None:
            if self._engine is not None:
                # Bounded: working runs are closed as cancelled, waiting ones left, and its threads joined.
                self._engine.stop()
            context.cancel_requests()
            self._settle(context)
            context.shutdown()
        self._stopped = True

    @staticmethod
    def _settle(context):
        main = GLib.MainContext.default()
        writer = context.storage.writer
        while not (context.idle and writer.idle):
            if writer.error is not None:
                raise writer.error
            # Results come back on the main loop; deliver them if this thread may.
            if main.acquire():
                try:
                    while main.pending():
                        main.iteration(False)
                finally:
                    main.release()
            time.sleep(0.01)

    @property
    def stopped(self):
        return self._stopped

    def run(self):
        """For a process with no window: run a main loop until `quit`, then stop."""
        if not self._ready or self._stopped:
            raise RuntimeError('The runtime is not running')
        self._loop = GLib.MainLoop()
        try:
            if not self._quitting.is_set():
                self._loop.run()
        finally:
            self._loop = None
            self.stop()

    def quit(self):
        """End `run`, from any thread."""
        self._quitting.set()
        GLib.idle_add(self._end_loop)

    def _end_loop(self):
        if self._loop is not None:
            self._loop.quit()
        return False
