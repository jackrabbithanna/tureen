import os
import base64
import copy
import uuid
import time
from gettext import gettext as _
from threading import RLock
from typing import List, Dict, Any, Optional
from gi.repository import GLib

from .database import DatabaseManager
from .artifact_store import ArtifactError
from .history import MOVED, STORED_MOVED, category_of
from .image_generation import media_type
from .writer import OrderedWriter
from .credentials import CredentialStore, CredentialError
from .providers import provider_class, validate_url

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
        if not self.db.chats.get_all_hosts():
            self.db.chats.add_host(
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
        return self.db.chats.get_all_hosts()

    def get_host(self, host_id: str) -> Optional[Dict[str, Any]]:
        """Returns a specific host by its ID."""
        return self.db.chats.get_host(host_id)

    def set_default_host(self, host_id: str) -> None:
        """Sets a host as the default."""
        self.db.chats.set_default_host(host_id)

    def add_host(self, name: str, hostname: str, is_default: bool = False) -> Optional[Dict[str, Any]]:
        """Adds a new host configuration."""
        self.hosts_changed()
        host_id = str(uuid.uuid4())
        self.db.chats.add_host(host_id, name, hostname, is_default)
        if is_default:
            self.db.chats.set_default_host(host_id)
        return self.db.chats.get_host(host_id)

    def update_host(self, host_id: str, name: str, hostname: str, is_default: bool = False) -> Optional[Dict[str, Any]]:
        """Updates an existing host configuration."""
        self.hosts_changed()
        self.db.chats.update_host(host_id, name, hostname, is_default)
        if is_default:
            self.db.chats.set_default_host(host_id)
        return self.db.chats.get_host(host_id)

    def delete_host(self, host_id: str) -> None:
        """Deletes a host configuration."""
        self.hosts_changed()
        with self._host_lock:
            host = self.get_host(host_id)
            if host:
                self.credentials.clear(host.get('credential_id'))
            self.db.chats.delete_host(host_id)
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
                self.db.chats.update_host(host_id, name.strip(), hostname, is_default, provider, reference)
            else:
                try:
                    self.db.chats.add_host(host_id, name.strip(), hostname, is_default, provider, reference)
                except Exception:
                    if reference:
                        self.credentials.clear(reference)
                    raise
            if api_key and session_only:
                self.credentials.set_session(host_id, api_key)
            elif drop or api_key:
                self.credentials.forget_session(host_id)
            if is_default:
                self.db.chats.set_default_host(host_id)
            return self.get_host(host_id)

    # --- Chats Management ---

    def get_all_chats(self) -> List[Dict[str, Any]]:
        """Returns all chats, sorted by last update time (descending)."""
        return self.db.chats.get_all_chats()

    def export_snapshot(self, id):
        session = self.moved_session(id)
        if session is not None:
            return self._moved_snapshot(session)
        return _unmoved(self.db.workspace.export_snapshot(id))

    def chat_title(self, id):
        return self.db.workspace.chat_title(id)

    def conversation_page(self, id, match_uid=None):
        session = self.moved_session(id)
        if session is not None:
            # Its tab reads the runs from the engine.
            return dict(session, match_uid=match_uid)
        return _unmoved(self.db.workspace.conversation_page(id, match_uid))

    def list_history(self, query='', limit=100, offset=0):
        return self.db.workspace.list_history(query, limit, offset)

    def sidebar_snapshot(self, query='', expanded=(), kinds=None, modes=None):
        from .history import sidebar_snapshot
        return sidebar_snapshot(self.db.connections, query, expanded, kinds, modes)

    def list_drafts(self, limit=100, offset=0):
        return self.db.workspace.list_drafts(limit, offset)

    def get_draft(self, id):
        found = self.db.runs.get_draft(id)
        if found is None:
            return self.db.workspace.get_draft(id)
        files = found.pop('files')
        return dict(found, chat_id=found.pop('session_id'),
                    images=[base64.b64encode(file['data']).decode('ascii') for file in files])

    def save_draft(self, draft, on_done=None):
        return self.submit(self._save_draft, copy.deepcopy(draft), on_done=on_done)

    def _save_draft(self, draft):
        if draft.get('mode') not in MOVED:
            return self.db.workspace.save_draft(draft)
        return self.db.runs.save_draft(dict(draft, session_id=draft.get('chat_id')), _files(draft.get('images', [])))

    def delete_draft(self, id, revision=None, on_done=None):
        def delete():
            self.db.runs.delete_draft(id, revision)
            self.db.workspace.delete_draft(id, revision)
        return self.submit(delete, on_done=on_done)

    # --- Sessions of the kinds moved to the run store ---
    # WP-36: until history, search and export read the run store for every kind, this seam routes the sessions
    # and drafts of the kinds in `history.MOVED` there, and every other kind to the workspace's tables.

    def moved_session(self, id):
        """The run store's session of a moved kind, or None; its `kind` the sidebar's category of it."""
        session = self.db.runs.get_session(id)
        if session is None or session['kind'] not in STORED_MOVED:
            return None
        return dict(session, kind=category_of(session['kind']))

    def _moved_snapshot(self, session):
        from . import comparison, decision_run, image_run, model_conversation
        # Each moved kind's export, by its session's kind.
        exports = {'decision': decision_run.snapshot, 'image': image_run.snapshot, 'comparison': comparison.snapshot,
                   'model_conversation': model_conversation.snapshot}
        runs, _before = self.db.runs.read_session(session['id'])
        def host_name(host_id):
            return (self.get_host(host_id) or {}).get('name')
        return exports[session['kind']](session, runs, self.db.artifacts.read, host_name)

    def read_artifact(self, artifact_id):
        """An artifact's bytes. Raises KeyError for one there is none of, or whose file is missing or damaged."""
        try:
            return self.db.artifacts.read(artifact_id)
        except ArtifactError as exc:
            raise KeyError(artifact_id) from exc

    def attach(self, images, session_id=None, draft_id=None):
        """On the writer: base64 images as artifacts a request names, as (id, media type); see `RunDatabase.attach`."""
        return self.submit(self.db.runs.attach, _files(images), session_id, draft_id)

    def get_messages(self, id, limit=None, offset=0, include_ids=False):
        return self.db.chats.get_messages(id, limit, offset, include_ids)

    def save_chat_delta(self, chat_id, messages, start, *, draft_id=None, draft_revision=None, on_done=None, **settings):
        snapshot = copy.deepcopy(messages)
        for message in snapshot:
            message.setdefault('uid', str(uuid.uuid4()))
        return self.submit(self.db.chats.save_chat, chat_id, snapshot, start=start, draft_id=draft_id,
                            draft_revision=draft_revision, on_done=on_done, **copy.deepcopy(settings))

    def get_chat(self, chat_id: str) -> Optional[Dict[str, Any]]:
        """Returns a specific chat by its ID."""
        return self.moved_session(chat_id) or self.db.chats.get_chat(chat_id)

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

    def create_chat(self, model=''):
        chat_id = str(uuid.uuid4())
        timestamp = time.time()
        self.submit(self.db.chats.create_chat, chat_id, 'New Chat', timestamp, timestamp, model)
        return {'id': chat_id, 'title': 'New Chat', 'created_at': timestamp,
                'updated_at': timestamp, 'model': model, 'messages': [], 'options': {}}

    def save_chat(self, chat_id, messages, model=None, options=None, system=None,
                  host=None, on_done=None):
        return self.submit(self.db.chats.save_chat, chat_id, copy.deepcopy(messages), model,
                            copy.deepcopy(options), system, host, on_done=on_done)

    def update_title(self, chat_id, title, on_done=None):
        def rename():
            if not self.db.runs.rename_session(chat_id, title):
                self.db.chats.update_chat_title(chat_id, title, time.time())
        return self.submit(rename, on_done=on_done)

    def save_tool_state(self, chat_id, messages=None, options=None, on_done=None):
        return self.submit(self.db.chats.save_tool_state, chat_id, copy.deepcopy(messages),
                            copy.deepcopy(options), on_done=on_done)

    def update_chat_pinned(self, chat_id, is_pinned, on_done=None):
        from .history import pin_session
        def pin():
            if not pin_session(self.db.connections, chat_id, is_pinned):
                self.db.chats.update_chat_pinned(chat_id, is_pinned)
        return self.submit(pin, on_done=on_done)

    def delete_chat(self, chat_id, on_done=None):
        """Delete a session of a kind not moved; a moved kind's is deleted by `Engine.delete_session` (WP-36)."""
        return self.submit(self.db.chats.delete_chat, chat_id, on_done=on_done)

    def cleanup_empty_chats(self, on_done=None):
        return self.submit(self.db.chats.cleanup_empty_chats, on_done=on_done)

    def cleanup_empty_chat(self, chat_id, on_done=None):
        return self.submit(self.db.chats.cleanup_empty_chats, chat_id, on_done=on_done)

    def clear_all_chats(self, on_done=None):
        """Delete every session of a kind not moved; `moved_session_ids` names the others, for the engine (WP-36)."""
        return self.submit(self.db.chats.clear_all_chats, on_done=on_done)

    def moved_session_ids(self):
        """The ids of every session of a moved kind (WP-36)."""
        from .history import moved_sessions
        return moved_sessions(self.db.connections)


def _unmoved(chat):
    """A workspace session, unless it is of a moved kind: those stored before the move are not read (WP-40)."""
    return None if chat is None or chat.get('kind') in MOVED else chat


def _files(images):
    """Base64 images, a data URL's or bare, as (bytes, media type)."""
    files = []
    for image in images:
        data = image.split(',', 1)[-1]
        files.append((base64.b64decode(data, validate=True), media_type(data)))
    return files
