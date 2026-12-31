"""Starts and stops Tureen's engine side: in the daemon, and in process for tests and tools. The application's
window never makes one (`window_context`)."""
import logging
import os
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
from .tool_run import ToolKind
from .agent.loop import AgentKind
from .agent.player import RecipeKind
from .agent.compact_run import CompactKind
from .agent.ask_user import ask_tools
from .agent.create_skill import create_tools
from .agent.draw_diagram import diagram_tools
from .agent.plan import plan_tools
from .agent.plan_document import document_tools
from .agent.subagents import agent_tools
from .tools import git as git_tools
from .tools import host_search
from .tools import os as os_tools
from .tools import os_shell
from .tools import os_write
from .tools import running
from .tools import tureen as tureen_tools
from .tools import documents as library_tools
from .tools import web as web_tools
from .tools.registry import AGENTS, CLIENTS, COLLECTIONS, MEMORY, NOTICES, PLANS, SERVERS
from .tools.collections import collection_tools
from .tools.diagram import client_tools
from .tools.memory import memory_tools
from .tools.notify import notify_tools
from .tools.project_plan_changes import plan_changing_tools
from .tools.project_plans import plan_reading_tools
from .tools.resources import resource_tools
from .engine import records as rec
from .engine.engine import Engine
from .engine.lock import FolderInUse, data_lock
from .engine.run import RunKind
from .writer import write_guarded

log = logging.getLogger(__name__)

# The kinds of run the application starts, each made from its context: the window's, the tests', the daemon's.
APP_KINDS = (DecisionKind, ImageKind, ComparisonKind, ConversationKind, ChatKind, GenerateKind, ToolKind, AgentKind,
             RecipeKind, CompactKind)


class Runtime:
    """The one place a process opens the context and its stores, and closes them again."""

    def __init__(self, storage_dir=None, progress=None, credentials=None, kinds=APP_KINDS, lock=None):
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
        # The data folder's lock, taken on start; or given already held (the daemon takes it before it logs).
        self._lock = lock
        self._window = None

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

    def window_context(self):
        """A window's context over this engine, in process: for tests and tools, never the application, whose
        window is a client of the daemon (`window_context.attached`). Closing the window stops this runtime.
        The one made, each time it is asked."""
        if self._window is None:
            from .window_context import LentServices, WindowContext
            context = self.context
            self._window = WindowContext(self.engine, close=self.stop, services=LentServices(context.services),
                                         directory=context.directory)
        return self._window

    def start(self):
        """Take the data folder's lock, open the context, then do what the owner of the stores owes them as it
        opens them. `FolderInUse` when another engine holds the folder."""
        if self._started or self._stopped:
            raise RuntimeError('The runtime can start only once')
        self._started = True
        self._take_lock()
        running.opened()  # commands may be kept again (a test's process starts many runtimes, a daemon one)
        try:
            self._context = AppContext(self.storage_dir, progress=self.progress, credentials=self.credentials)
        except BaseException:
            self._release_lock()
            raise
        self._open_stores(self._context)
        # Tureen's own tools, before the engine re-arms the runs that wait: such a run must find its tool.
        self._context.tools.register(tureen_tools.SOURCE,
                                     [*tureen_tools.tureen_tools(self._context),
                                      *library_tools.document_tools(self._context), *web_tools.web_tools()])
        # The search a model's host runs (WP-254): listed for an agent's run alone, never offered as a function.
        self._context.tools.register(host_search.SOURCE, host_search.host_tools())
        # The placeholders of an agent's loop's own tools (WP-257, WP-265, WP-290, WP-312): the loop puts its own in their place.
        self._context.tools.register(AGENTS, [*plan_tools(), *document_tools(), *diagram_tools(), *ask_tools(), *create_tools(), *agent_tools()])
        # The OS tools (step 7), listed only for a run with a working folder and offered to no MCP client: a typed
        # call reaches them (`ToolRegistry.listed`).
        storage = self._context.storage
        db = storage.db
        context = self._context
        def submit(job):
            return write_guarded(storage.writer, job, os_write.KEEP_SECONDS)
        self._context.tools.register(os_tools.SOURCE, [
            *os_tools.os_tools(),
            *os_write.write_tools(db.changes, submit),
            # `shell` reads the mode the daemon decided on the engine, made below (`Engine.containment`).
            *os_shell.shell_tools(lambda: context.engine.containment if context.engine is not None else None,
                                  db.folders, db.settings, lambda: storage.credentials, db.hosts, submit),
            *git_tools.git_tools(db.folders, submit, db.hosts,
                                 lambda: context.engine.containment if context.engine is not None else None)])
        # The tool that reads what outside MCP servers offer (WP-366), listed for an agent's run alone.
        self._context.tools.register(SERVERS, resource_tools(context.outside_tools, db.runs))
        # The tools that keep something in the library (WP-370), listed for an agent's run and a recipe's.
        self._context.tools.register(COLLECTIONS, collection_tools(context))
        # The tool that sends the person a desktop notification (WP-372), the same but for a sub-agent.
        self._context.tools.register(NOTICES, notify_tools(context, db.settings, db.runs))
        # The tools of the notes an agent keeps between sessions (WP-374), an agent's run's alone.
        self._context.tools.register(MEMORY, memory_tools(context))
        # The tool that reads a project's plans (WP-466), a chat's and an agent's run's that began in a project.
        self._context.tools.register(PLANS, [*plan_reading_tools(context), *plan_changing_tools(context)])
        # The tools for outside MCP clients alone (WP-400).
        self._context.tools.register(CLIENTS, client_tools())
        # And the outside MCP servers' tools the user accepted, from the lists kept: no server is started.
        self._context.outside_tools.register_all()
        kinds = [kind if isinstance(kind, RunKind) else kind(self._context) for kind in self.kinds]
        self._engine = Engine(self._context.storage, kinds, context=self._context).start()
        self._context.engine = self._engine
        self._ready = True
        return self

    def _take_lock(self):
        if self._lock is not None:
            return
        folder = self.storage_dir or os.path.join(GLib.get_user_data_dir(), 'tureen')
        lock = data_lock(folder)
        try:
            taken = lock.take()
        except OSError:
            # A file system with no locks: the engine opens as it did before there was one.
            log.warning('The data folder %s could not be locked', folder, exc_info=True)
            return
        if not taken:
            raise FolderInUse(folder)
        self._lock = lock

    def _release_lock(self):
        lock, self._lock = self._lock, None
        if lock is not None:
            lock.release()

    def delete_single_responses(self):
        """Delete the sessions of single responses left behind (a tab of them keeps nothing, and deletes its
        session as it closes; a crash leaves it). For the daemon to call once, as it starts, before any window
        attaches: no tab holds one yet, and no run of one works, since a run left working was closed as the stores
        opened; one working all the same is left."""
        context = self._context
        assert context is not None, 'started first'
        self._delete_left(lambda: context.storage.sessions_of('generate'), 'of single responses')

    def delete_quick_sessions(self):
        """Delete the quick ask's sessions left behind (origin `quick`: its window deletes its session as it closes,
        and Continue moves it to the history; a crash leaves it). Called beside `delete_single_responses`, as the
        daemon starts, and left alike: one whose run works all the same stays."""
        context = self._context
        assert context is not None, 'started first'
        self._delete_left(context.storage.quick_sessions, 'of the quick ask')

    def _delete_left(self, read, what):
        """Delete each session `read()` names whose runs are none of them working."""
        engine = self._engine
        assert engine is not None, 'started first'
        try:
            left = read()
        except Exception:
            log.exception('The sessions %s left behind could not be read', what)
            return
        for session_id in left:
            try:
                working = engine.list_tasks({'contextId': session_id, 'status': rec.WORKING, 'pageSize': 1})['tasks']
                if not working:
                    engine.delete_session({'contextId': session_id})
            except Exception:
                log.exception('A session %s could not be deleted', what)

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
        A write that failed is raised, and the runtime stays open until it is retried and stop is called again;
        the data folder's lock is let go all the same, so that a start retried in this process is not refused by
        it.
        """
        if self._stopped:
            return
        context = self._context
        try:
            if context is not None:
                context.outside_tools.close()
                if self._engine is not None:
                    # Bounded: working runs are closed as cancelled, waiting ones left, and its threads joined.
                    self._engine.stop()
                # Every command kept running past its call ends, a waiting run's too: each by its PID, on its own
                # thread, waited for together within `running.END_SECONDS` (WP-266).
                running.end_all()
                context.cancel_requests()
                self._settle(context)
                context.shutdown()
            self._stopped = True
        finally:
            self._release_lock()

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
