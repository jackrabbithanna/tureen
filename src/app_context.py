"""The application's services, created together and shut down in order."""
from .chatgpt_lines import Lines
from .credentials import CredentialStore
from .knowledge_service import KnowledgeService
from .providers import ProviderRegistry, Transport
from .services import Services
from .storage import ChatStorage
from .tools import ToolRegistry
from .tools.executor import Executor
from .tools.mcp import OutsideTools
from .writer import write_guarded


class AppContext:
    """Peers handed to windows and controllers; none of them owns another."""

    def __init__(self, storage_dir=None, progress=None, credentials=None):
        self.credentials = credentials if credentials is not None else CredentialStore()
        self.storage = ChatStorage(storage_dir, progress=progress, credentials=self.credentials)
        self.chatgpt = self.storage.chatgpt
        self.services = Services()
        self.transport = Transport()
        self.lines = Lines()  # the connections kept for runs on a ChatGPT plan, each closed with its sign-in
        self.chatgpt.ended = self.lines.sign_in_ended
        self.providers = ProviderRegistry(self.transport, self.credentials)
        self.storage.hosts_changed = lambda host_id=None: self.services.catalog.invalidate()
        self.knowledge = KnowledgeService(self.storage.library, self.services, self.providers)
        # Every tool the app has, by source, and the one way a call of any of them is run: what the kinds made from
        # this context take a tool set from and hand their calls to.
        self.tools = ToolRegistry()
        db = self.storage.db
        self.executor = Executor(db.settings, db.rules, db.runs, self.services, db.hosts, self.providers.connection,
                                 db.folders, db.skills, db.projects, db.plan_work)
        # The outside MCP servers' tools in that registry, registered by `Runtime` as it starts and called over the
        # daemon's connections once it attaches them.
        self.outside_tools = OutsideTools(self.tools, db.servers, lambda job: write_guarded(self.storage.writer, job),
                                          self._setting)
        # The engine, set by `Runtime`; and, for a window over it in process (tests and tools alone), that window's
        # copy of its hosts.
        self.engine = None
        self._directory = None

    @property
    def directory(self):
        """A window's `Directory` over `engine` in process (`Runtime.window_context`), following its notices;
        loaded where it was not yet. The daemon makes none."""
        if self._directory is None:
            from .directory import Directory
            self._directory = Directory(self.engine, self.services).start()
        self._directory.ensure_loaded()
        return self._directory

    def _setting(self, key: str):
        """A setting's value as it is now, through the engine once there is one; None before, or when it fails."""
        if self.engine is None:
            return None
        try:
            return self.engine.get_settings({'keys': [key]})['values'][key]['value']
        except Exception:
            return None

    def connection(self, host):
        """Snapshot a host's destination without retrieving its secret."""
        return self.providers.connection(host)

    def capabilities(self, host):
        return self.providers.capabilities(host)

    @property
    def idle(self):
        return self.services.idle and self.knowledge.idle and not self.storage.pending_callbacks

    def cancel_requests(self):
        """Stop active work and keep queued work from starting."""
        self.knowledge.cancel_all()
        self.chatgpt.close()
        self.lines.close()
        self.transport.cancel_all()

    def shutdown(self, wait=False):
        """Close everything; the writer refuses while changes are unsaved."""
        if self._directory is not None:
            self._directory.stop()
        self.knowledge.cancel_all()
        self.lines.shut_down()
        if not self.storage.writer.closed:
            self.storage.writer.shutdown()
        self.knowledge.shutdown()
        self.services.shutdown(wait=wait)
        # Work still finishing on a worker opens a connection of its own.
        self.storage.close()
