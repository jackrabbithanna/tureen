import os
import base64
import copy
import uuid
from gettext import gettext as _
from threading import RLock
from typing import List, Dict, Any, Optional
from gi.repository import GLib

from .database import DatabaseManager
from .artifact_store import ArtifactError
from .history import is_listed
from .image_generation import media_type
from .writer import OrderedWriter
from .credentials import CredentialStore, CredentialError
from .providers import provider_class, validate_url
from .settings_descriptors import SettingRefused

class ChatStorage:
    """Handles persistence for chat history and host configurations using SQLite."""

    def __init__(self, storage_dir=None, progress=None, credentials=None) -> None:
        self.credentials = credentials if credentials is not None else CredentialStore()
        # Called after any host record changes, so discovery caches can be dropped.
        self.hosts_changed = lambda: None
        self._host_lock = RLock()
        self.storage_dir: str = storage_dir or os.path.join(GLib.get_user_data_dir(), "tureen")
        if not os.path.exists(self.storage_dir):
            os.makedirs(self.storage_dir)
            
        self.history_file: str = os.path.join(self.storage_dir, "history.json")
        self.hosts_file: str = os.path.join(self.storage_dir, "hosts.json")
        self.db_path: str = os.path.join(self.storage_dir, "tureen.db")

        # Initialize SQLite Database Manager
        self.db = DatabaseManager(self.db_path, progress=progress)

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
        self.db.hosts.set_default_host(host_id)

    # --- Settings ---

    @property
    def settings(self):
        """The settings store, to read and subscribe to. Preferences writes through `set_setting` and `clear_setting`."""
        return self.db.settings

    def set_setting(self, key, value, on_done=None):
        """On the writer: a value for every profile, set in Preferences. `on_done(refusal)` is called on the main
        loop with the store's refusal, or None; a refusal leaves the writer running."""
        return self._setting_write(self.db.settings.set, (key, value), on_done)

    def clear_setting(self, key, on_done=None):
        """On the writer: remove the value for every profile, so its default applies again."""
        return self._setting_write(self.db.settings.clear, (key,), on_done)

    def _setting_write(self, write, args, on_done):
        refused: list = []
        def job():
            try:
                return write(*args)
            except SettingRefused as exc:
                refused.append(exc)
                return False
        return self.submit(job, on_done=on_done and (lambda: on_done(refused[0] if refused else None)))

    def add_host(self, name: str, hostname: str, is_default: bool = False) -> Optional[Dict[str, Any]]:
        """Adds a new host configuration."""
        self.hosts_changed()
        host_id = str(uuid.uuid4())
        self.db.hosts.add_host(host_id, name, hostname, is_default)
        if is_default:
            self.db.hosts.set_default_host(host_id)
        return self.db.hosts.get_host(host_id)

    def update_host(self, host_id: str, name: str, hostname: str, is_default: bool = False) -> Optional[Dict[str, Any]]:
        """Updates an existing host configuration."""
        self.hosts_changed()
        self.db.hosts.update_host(host_id, name, hostname, is_default)
        if is_default:
            self.db.hosts.set_default_host(host_id)
        return self.db.hosts.get_host(host_id)

    def delete_host(self, host_id: str) -> None:
        """Deletes a host configuration."""
        self.hosts_changed()
        with self._host_lock:
            host = self.get_host(host_id)
            if host:
                self.credentials.clear(host.get('credential_id'))
            self.db.hosts.delete_host(host_id)
            self.credentials.forget_session(host_id)

    def save_host(self, name, hostname, is_default=False, *, host_id=None,
                  provider='ollama', api_key='', session_only=False, clear_key=False):
        """Save from a worker; a keyring failure leaves the host unchanged.

        A blank `api_key` keeps the key the host has, where `Provider.keeps_key`
        allows. `clear_key` removes it from a host whose type works without one.
        """
        self.hosts_changed()
        with self._host_lock:
            previous = self.get_host(host_id) if host_id else None
            if host_id and previous is None:
                raise ValueError(_('This host was removed.'))
            host_id = host_id or str(uuid.uuid4())
            reference = previous.get('credential_id') if previous else None
            hostname = validate_url(hostname)
            kind = provider_class(provider)
            if not name.strip():
                raise ValueError(_('Enter a name for this server.'))
            kind.check_url(hostname)
            keyed = kind.requires_key or kind.key_optional
            api_key = self.credentials.validate(api_key) if keyed and api_key else ''
            # A key follows a host to another type only at the same address.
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

    # --- History: the run store's listed sessions and drafts ---

    def get_chat(self, chat_id: str) -> Optional[Dict[str, Any]]:
        """A session the history lists, or None; its tab reads the runs from the engine."""
        session = self.db.runs.get_session(chat_id)
        return session if is_listed(session) else None

    def conversation_page(self, id, match_uid=None):
        """A listed session as its tab opens it, with the message a search found; or None."""
        session = self.get_chat(id)
        return None if session is None else dict(session, match_uid=match_uid)

    def export_snapshot(self, id):
        """What export writes of a listed session, by its kind's `snapshot` over its runs; or None."""
        from . import chat_run, comparison, decision_run, image_run, model_conversation
        session = self.get_chat(id)
        if session is None:
            return None
        exports = {'decision': decision_run.snapshot, 'image': image_run.snapshot, 'comparison': comparison.snapshot,
                   'conversation': model_conversation.snapshot, 'chat': chat_run.snapshot}
        runs, _before = self.db.runs.read_session(id)
        def host_name(host_id):
            return (self.get_host(host_id) or {}).get('name')
        return exports[session['kind']](session, runs, self.db.artifacts.read, host_name)

    def sidebar_snapshot(self, query='', expanded=(), kinds=None, modes=None):
        from .history import sidebar_snapshot
        return sidebar_snapshot(self.db.connections, query, expanded, kinds, modes)

    def listed_sessions(self, on_done=None):
        """On the writer, after every write queued before it: the ids of every listed session."""
        from .history import listed_sessions
        return self.submit(listed_sessions, self.db.connections, on_done=on_done)

    def get_draft(self, id):
        found = self.db.runs.get_draft(id)
        if found is None:
            return None
        files = found.pop('files')
        return dict(found, chat_id=found.pop('session_id'),
                    images=[base64.b64encode(file['data']).decode('ascii') for file in files])

    def save_draft(self, draft, on_done=None):
        return self.submit(self._save_draft, copy.deepcopy(draft), on_done=on_done)

    def _save_draft(self, draft):
        return self.db.runs.save_draft(dict(draft, session_id=draft.get('chat_id')), _files(draft.get('images', [])))

    def delete_draft(self, id, revision=None, on_done=None):
        return self.submit(self.db.runs.delete_draft, id, revision, on_done=on_done)

    def update_title(self, chat_id, title, on_done=None):
        return self.submit(self.db.runs.rename_session, chat_id, title, on_done=on_done)

    def update_chat_pinned(self, chat_id, is_pinned, on_done=None):
        from .history import pin_session
        return self.submit(pin_session, self.db.connections, chat_id, is_pinned, on_done=on_done)

    def chat_context(self, session_id):
        """The messages a chat's next turn is sent after, as `chat_run.context_of` reads them: for an estimate."""
        from .chat_run import context_of
        messages, _found = context_of(self.db.runs.context_details(session_id))
        return messages

    def sessions_of(self, kind):
        """The ids of the run store's sessions of an engine kind."""
        from .history import sessions_of
        return sessions_of(self.db.connections, kind)

    def read_artifact(self, artifact_id):
        """An artifact's bytes. Raises KeyError for one there is none of, or whose file is missing or damaged."""
        try:
            return self.db.artifacts.read(artifact_id)
        except ArtifactError as exc:
            raise KeyError(artifact_id) from exc

    def attach(self, images, session_id=None, draft_id=None):
        """On the writer: base64 images as artifacts a request names, as (id, media type); see `RunDatabase.attach`."""
        return self.submit(self.db.runs.attach, _files(images), session_id, draft_id)

    def _write_failed(self, error):
        def notify():
            if self.on_error:
                self.on_error(error)
            return False
        GLib.idle_add(notify)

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

    def after_pending_writes(self, callback):
        """Call back on the main context once every earlier write has been saved."""
        return self.submit(lambda: None, on_done=callback)

    def close(self):
        """Release the database connections, once the writer has shut down."""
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


def _files(images):
    """Base64 images, a data URL's or bare, as (bytes, media type)."""
    files = []
    for image in images:
        data = image.split(',', 1)[-1]
        files.append((base64.b64decode(data, validate=True), media_type(data)))
    return files
