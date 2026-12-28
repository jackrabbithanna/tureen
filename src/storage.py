import os
import uuid
from gettext import gettext as _
from threading import RLock
from pathlib import Path
from typing import List, Dict, Any, Optional
from gi.repository import GLib

from .chatgpt_sessions import Sessions
from .chatgpt_oauth import Failed
from .database import DatabaseManager
from .writer import OrderedWriter
from .credentials import CredentialStore, CredentialError
from .providers import provider_class, validate_url

class ChatStorage:
    """Handles persistence for chat history and host configurations using SQLite."""

    def __init__(self, storage_dir=None, progress=None, credentials=None) -> None:
        self.credentials = credentials if credentials is not None else CredentialStore()
        # Called with the host's id once a host record has changed (or a change failed part way), so discovery
        # caches are dropped and every client is told.
        self.hosts_changed = lambda host_id=None: None
        self._host_lock = RLock()
        self.storage_dir: str = storage_dir or os.path.join(GLib.get_user_data_dir(), "tureen")
        if not os.path.exists(self.storage_dir):
            os.makedirs(self.storage_dir)
            
        self.history_file: str = os.path.join(self.storage_dir, "history.json")
        self.hosts_file: str = os.path.join(self.storage_dir, "hosts.json")
        self.db_path: str = os.path.join(self.storage_dir, "tureen.db")

        # Initialize SQLite Database Manager
        self.db = DatabaseManager(self.db_path, progress=progress)
        self.chatgpt = Sessions(Path(self.storage_dir), self.credentials, self.get_host)

        self.chatgpt.changed = lambda host: self.hosts_changed(host)

        from .library_repository import LibraryRepository
        self.library = LibraryRepository(self.db, self.submit, self.get_all_hosts)
        self.on_error = None
        self.pending_callbacks = 0
        self.writer = OrderedWriter(self._write_failed)
        self.db.knowledge.interrupt_knowledge_indexes()

        # Detect legacy JSON files and rename them
        self._handle_legacy_json()

        # Add default host if hosts table is empty
        if not self.db.hosts.get_all_hosts():
            self.db.hosts.add_host(
                host_id=str(uuid.uuid4()),
                name="localhost",
                hostname="http://localhost:11434",
                is_default=True
            )

    def _handle_legacy_json(self) -> None:
        """Renames legacy JSON files to .legacy so they aren't parsed but kept as backups."""
        if os.path.exists(self.history_file):
            try:
                os.rename(self.history_file, self.history_file + ".legacy")
                print(f"Renamed legacy {self.history_file} to history.json.legacy")
            except Exception as e:
                print(f"Error renaming legacy history file: {e}")
                
        if os.path.exists(self.hosts_file):
            try:
                os.rename(self.hosts_file, self.hosts_file + ".legacy")
                print(f"Renamed legacy {self.hosts_file} to hosts.json.legacy")
            except Exception as e:
                print(f"Error renaming legacy hosts file: {e}")

    # --- Hosts Management ---

    def get_all_hosts(self) -> List[Dict[str, Any]]:
        """Returns all configured hosts."""
        return self.db.hosts.get_all_hosts()

    def get_host(self, host_id: str) -> Optional[Dict[str, Any]]:
        """Returns a specific host by its ID."""
        return self.db.hosts.get_host(host_id)

    def set_default_host(self, host_id: str) -> None:
        """Sets a host as the default."""
        try:
            self.db.hosts.set_default_host(host_id)
        finally:
            self.hosts_changed(host_id)

    def add_host(self, name: str, hostname: str, is_default: bool = False) -> Optional[Dict[str, Any]]:
        """Adds a new host configuration."""
        host_id = str(uuid.uuid4())
        try:
            self.db.hosts.add_host(host_id, name, hostname, is_default)
            if is_default:
                self.db.hosts.set_default_host(host_id)
        finally:
            self.hosts_changed(host_id)
        return self.db.hosts.get_host(host_id)

    def update_host(self, host_id: str, name: str, hostname: str, is_default: bool = False) -> Optional[Dict[str, Any]]:
        """Updates an existing host configuration."""
        try:
            with self._host_lock:
                previous = self.get_host(host_id)
                if previous and previous['provider'] == 'chatgpt':
                    provider_class('chatgpt').check_url(hostname)
                self.db.hosts.update_host(host_id, name, hostname, is_default)
            if is_default:
                self.db.hosts.set_default_host(host_id)
        finally:
            self.hosts_changed(host_id)
        return self.db.hosts.get_host(host_id)

    def delete_host(self, host_id: str) -> None:
        """Deletes a host configuration."""
        try:
            with self._host_lock:
                host = self.get_host(host_id)
                if host and host["provider"] == "chatgpt":
                    try:
                        self.chatgpt.delete(host_id)
                    except Failed:
                        raise CredentialError(_("The keyring did not take the change. Unlock it and try again.")) from None
                elif host:
                    self.credentials.clear(host.get('credential_id'))
                self.db.hosts.delete_host(host_id)
                self.credentials.forget_session(host_id)
        finally:
            self.hosts_changed(host_id)

    def save_host(self, name, hostname, is_default=False, *, host_id=None,
                  provider='ollama', api_key='', session_only=False, clear_key=False):
        """Save from a worker; a keyring failure leaves the host unchanged.

        A blank `api_key` keeps the key the host has, where `Provider.keeps_key`
        allows: not at an address of another origin. `clear_key` removes it from
        a host whose type works without one.
        """
        new_id = None if host_id else str(uuid.uuid4())
        try:
            return self._save_host(name, hostname, is_default, host_id, new_id, provider, api_key, session_only,
                                   clear_key)
        finally:
            self.hosts_changed(host_id or new_id)

    def _save_host(self, name, hostname, is_default, host_id, new_id, provider, api_key, session_only, clear_key):
        with self._host_lock:
            previous = self.get_host(host_id) if host_id else None
            if host_id and previous is None:
                raise ValueError(_('This host was removed.'))
            host_id = host_id or new_id
            reference = previous.get('credential_id') if previous else None
            if previous and (previous['provider'] == 'chatgpt') != (provider == 'chatgpt'):
                raise ValueError(_('Add a separate ChatGPT host without an API key.'))
            if provider == 'chatgpt':
                provider_class(provider).check_url(hostname)
                if api_key or clear_key or session_only or reference or self.credentials.has_session(host_id):
                    raise ValueError(_('Add a separate ChatGPT host without an API key.'))
            hostname = validate_url(hostname)
            kind = provider_class(provider)
            if not name.strip():
                raise ValueError(_('Enter a name for this server.'))
            kind.check_url(hostname)
            keyed = kind.requires_key or kind.key_optional
            api_key = self.credentials.validate(api_key) if keyed and api_key else ''
            # A key follows a host to another type only at the same address, and within its type only at the same
            # origin: at another, the saved key is removed and a session key forgotten.
            drop = (not keyed or (clear_key and kind.key_optional) or
                    previous is not None and not kind.keeps_key(previous, hostname))
            if kind.requires_key and not api_key and (
                    drop or not reference and not self.credentials.has_session(host_id)):
                raise CredentialError(_('An API key is required. Edit this host to enter one.'))
            if api_key and not session_only:
                reference = reference or str(uuid.uuid4())
                self.credentials.save(reference, api_key)
            elif drop:
                self.credentials.clear(reference)
                reference = None
            if previous:
                self.db.hosts.update_host(host_id, name.strip(), hostname, is_default, provider, reference)
            else:
                try:
                    self.db.hosts.add_host(host_id, name.strip(), hostname, is_default, provider, reference)
                except Exception:
                    if reference:
                        self.credentials.clear(reference)
                    raise
            if api_key and session_only:
                self.credentials.set_session(host_id, api_key)
            elif drop or api_key:
                self.credentials.forget_session(host_id)
            if is_default:
                self.db.hosts.set_default_host(host_id)
            return self.get_host(host_id)

    # --- History: the engine's calls (`engine.sessions`, `drafts`, `artifacts`) ---

    def sessions_of(self, kind):
        """The ids of the run store's sessions of an engine kind."""
        from .history import sessions_of
        return sessions_of(self.db.connections, kind)

    def quick_sessions(self):
        """The ids of the quick ask's sessions (origin `quick`)."""
        from .history import quick_sessions
        return quick_sessions(self.db.connections)

    def _write_failed(self, error):
        # On the writer's thread: the engine tells its clients (`engine.upkeep`), and needs no main loop to.
        if self.on_error:
            self.on_error(error)

    def submit(self, fn, *args, on_done=None, **kwargs):
        def job():
            result = fn(*args, **kwargs)
            if on_done:
                self.pending_callbacks += 1
                def notify():
                    try:
                        on_done()
                    finally:
                        self.pending_callbacks -= 1
                    return False
                GLib.idle_add(notify)
            return result
        return self.writer.submit(job)

    def close(self):
        """Release the database connections, once the writer has shut down."""
        self.chatgpt.close()
        self.db.close()

    @property
    def backup_path(self):
        return self.db.backup_path

    @property
    def removed_old_sessions(self):
        """Whether this start's upgrade dropped the sessions of earlier versions; the backup still holds them."""
        return self.db.removed_old_sessions

    def owed_notice(self):
        """The warning about the removed sessions while the user has not read it, at this start or an earlier one;
        else None. See `NoticeDatabase.owed`."""
        return self.db.notices.owed()

    def settle_notice(self, on_done=None):
        """The user has read the warning: it is not shown again."""
        return self.submit(self.db.notices.settle, on_done=on_done)

