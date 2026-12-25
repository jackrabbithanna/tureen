"""The database file: schema, upgrades, and the repositories that share its connections."""
import os
import sqlite3
from datetime import datetime
from gettext import gettext as _
from pathlib import Path
from typing import Callable, List, Optional, Union

from . import legacy_tables
from .agent_folders import (AgentFolderDatabase, migrate_folder_instructions, migrate_folder_repositories,
                            migrate_folder_secrets, migrate_folder_seen, migrate_folder_skill_choices,
                            migrate_folder_skills)
from .agent_store import AgentDatabase, migrate_agents
from .artifact_store import ArtifactDatabase
from .collections_store import MIGRATION as COLLECTIONS_MIGRATION
from .connections import ConnectionProvider
from .file_changes import FileChangeDatabase, migrate_file_changes
from .host_store import HostDatabase
from .knowledge_store import KnowledgeDatabase, MIGRATION as KNOWLEDGE_MIGRATION, MEDIA_MIGRATION
from .legacy_tables import (DECISION_MIGRATION, IMAGE_MIGRATION, NoticeDatabase, drop_legacy, migrate_model_conversations,
                            migrate_workspace)
from .mcp_servers import (McpServerDatabase, migrate_accepted_definitions, migrate_mcp_servers, migrate_server_network,
                          migrate_server_roots, migrate_server_sandbox, migrate_tool_names)
from .recipe_store import RecipeDatabase, migrate_recipes
from .rule_store import RuleDatabase, migrate_rules
from .run_store import (CONDUCTOR_MARKS, RunDatabase, migrate_artifact_pages, migrate_approved_documents,
                        migrate_plan_approval, migrate_plan_documents,
                        migrate_quick_origin, migrate_runs)
from .settings_store import SettingsDatabase, migrate_planner, migrate_refusal_fallback, migrate_roles, migrate_settings
from .skill_store import SkillDatabase, migrate_skills, migrate_skills_installed, migrate_skills_updates
from .vectors import load_extension, migrate_vectors, preflight_legacy_vectors
from .web_store import MIGRATION as WEB_MIGRATION

# Sequential migrations list
# Add SQL scripts or functions accepting (conn, progress=None) to run sequentially.
# E.g. MIGRATIONS = ["ALTER TABLE chats ADD COLUMN is_pinned INTEGER DEFAULT 0;"]
# Versions 1 to 16 run before version 17 renames `messages`, `drafts`, `title_search` and
# `message_search` to `legacy_…`, so there those four names mean today's tables. From version 17
# on, and in every store's live SQL, they mean the run store's tables. Version 19 drops the old ones.
MIGRATIONS: List[Union[str, Callable[..., None]]] = [
    # Version 2: Add indexes for faster foreign key queries and cascades
    """
    CREATE INDEX IF NOT EXISTS idx_messages_chat_id ON messages(chat_id);
    CREATE INDEX IF NOT EXISTS idx_message_images_message_id ON message_images(message_id);
    """,
    # Version 3: Add is_pinned to chats table
    """
    ALTER TABLE chats ADD COLUMN is_pinned INTEGER DEFAULT 0;
    """,
    # Version 4: Preserve response outcomes and generation statistics.
    "ALTER TABLE messages ADD COLUMN response_metadata TEXT;",
    # Version 5: Native tool calls and manually supplied results.
    """
    ALTER TABLE messages ADD COLUMN tool_calls TEXT;
    ALTER TABLE messages ADD COLUMN tool_name TEXT;
    ALTER TABLE messages ADD COLUMN tool_call_id TEXT;
    """,
    KNOWLEDGE_MIGRATION,
    migrate_vectors,
    COLLECTIONS_MIGRATION,
    WEB_MIGRATION,
    # Version 10: Cloud host configuration; secrets stay in the desktop keyring.
    """
    ALTER TABLE hosts ADD COLUMN provider TEXT NOT NULL DEFAULT 'ollama';
    ALTER TABLE hosts ADD COLUMN credential_id TEXT;
    """,
    migrate_workspace,
    migrate_model_conversations,
    # Version 13: An embedding host is its type and address; every earlier row was built on an Ollama host.
    """
    ALTER TABLE knowledge_collections ADD COLUMN host_kind TEXT NOT NULL DEFAULT 'ollama';
    ALTER TABLE knowledge_indexes ADD COLUMN host_kind TEXT NOT NULL DEFAULT 'ollama';
    """,
    DECISION_MIGRATION,
    IMAGE_MIGRATION,
    MEDIA_MIGRATION,
    # Version 17: the run store's tables, beside the old ones.
    migrate_runs,
    # Version 18: the settings tables, and the indexes the artifact store found missing.
    migrate_settings,
    # Version 19: the old sessions' tables dropped; the backup keeps them.
    drop_legacy,
    # Version 20: `approval_rules` made again, for a site and a tool that uses no model.
    migrate_rules,
    # Version 21: the orchestrator role.
    migrate_roles,
    # Version 22: the recipes.
    migrate_recipes,
    # Version 23: outside MCP servers, required and answered by the model, and each one's tool list.
    migrate_mcp_servers,
    # Version 24: the name each outside tool is registered under, kept with it.
    migrate_tool_names,
    # Version 25: the definition the user accepted of each outside tool, beside its fingerprint.
    migrate_accepted_definitions,
    # Version 26: what the file tools changed, kept with the run so that it can be put back.
    migrate_file_changes,
    # Version 27: the repositories each granted folder held when it was looked at, for the git tool.
    migrate_folder_repositories,
    # Version 28: whether commands in each granted folder may read its files that may hold secrets.
    migrate_folder_secrets,
    # Version 29: whether each outside MCP server started over stdio runs in a sandbox, and its sandbox's folders.
    migrate_server_sandbox,
    # Version 30: the path a granted folder is opened at where it is not its real one (the Flatpak's file dialog).
    migrate_folder_seen,
    # Version 31: a session's fourth origin, `quick`, a quick ask's, which no list shows.
    migrate_quick_origin,
    # Version 32: whether a contained outside MCP server's sandbox has the network, on for every server kept before.
    migrate_server_network,
    # Version 33: whether an outside MCP server is told the folders of an agent's run, off for every server kept
    # before.
    migrate_server_roots,
    # Version 34: whether a host lets another of its models answer a request its model declines, on for every host.
    migrate_refusal_fallback,
    # Version 35: a PDF's pages, kept with its artifact; null for every other artifact and every one kept before.
    migrate_artifact_pages,
    # Version 36: whether an agent's run in each granted folder reads its AGENTS.md; asked for every folder.
    migrate_folder_instructions,
    # Version 37: an agent session or draft that names no preset and no tools marked with Conductor's preset, the
    # default it had (`run_store.CONDUCTOR_MARKS`).
    CONDUCTOR_MARKS,
    # Version 38: the saved agents.
    migrate_agents,
    # Version 39: a session's approval of its plan, which the engine alone writes.
    migrate_plan_approval,
    # Version 40: the planner, a built-in role, unbound (WP-289).
    migrate_planner,
    # Version 41: what the person said of each skill outside a project (WP-296).
    migrate_skills,
    # Version 42: whether an agent's run in each granted folder is offered its project's skills; asked for every folder.
    migrate_folder_skills,
    # Version 43: what each granted folder keeps of skills by name; nothing for every folder.
    migrate_folder_skill_choices,
    # Version 44: what each skill Tureen installed was as it was installed (WP-307); nothing for every row.
    migrate_skills_installed,
    # Version 45: what the last check for an update of each skill found (WP-310); nothing for every row.
    migrate_skills_updates,
    # Version 46: the versions of each session's plan document (WP-330); none for every session.
    migrate_plan_documents,
    # Version 47: the text of each approval kept as version 1 of its session's plan document (WP-331).
    migrate_approved_documents,
]
# The migrations that make again a table other tables' foreign keys name: run with foreign keys off, so that dropping
# the old table deletes nothing that names it. Each checks the keys that name it before it commits.
REBUILDS = (migrate_quick_origin,)


class DatabaseUpgradeError(RuntimeError):
    def __init__(self, message, backup_path=None):
        super().__init__(message)
        self.backup_path = backup_path


class DatabaseManager:
    """Opens and upgrades the database, then hands out its repositories."""

    def __init__(self, db_path: str, progress=None) -> None:
        self.db_path: str = db_path
        # The copy made before this start upgraded the file, and the version it had then (0 for a new file);
        # both None when it was already up to date.
        self.backup_path: Optional[str] = None
        self.upgraded_from: Optional[int] = None
        # Whether this start dropped the old sessions' tables from a database that had them (version 19).
        # The warning it owes the user is kept in `notices` until it is read.
        self.removed_old_sessions = False
        self.progress = progress or (lambda message: None)
        self.connections = ConnectionProvider(db_path)
        self.hosts = HostDatabase(self.connections)
        self.notices = NoticeDatabase(self.connections)
        self.knowledge = KnowledgeDatabase(self.connections)
        self.artifacts = ArtifactDatabase(self.connections, os.path.join(os.path.dirname(db_path), 'artifacts'))
        self.settings = SettingsDatabase(self.connections)
        self.rules = RuleDatabase(self.connections, self.settings)
        self.runs = RunDatabase(self.connections, self.artifacts, self.settings)
        self.recipes = RecipeDatabase(self.connections)
        self.agents = AgentDatabase(self.connections)
        self.servers = McpServerDatabase(self.connections, self.settings)
        self.folders = AgentFolderDatabase(self.connections, os.path.dirname(os.path.abspath(db_path)))
        self.skills = SkillDatabase(self.connections, os.path.dirname(os.path.abspath(db_path)))
        self.changes = FileChangeDatabase(self.connections, self.artifacts)
        try:
            self._prepare_upgrade()
            self._init_db()
            self._run_migrations()
            if self.removed_old_sessions:
                self._reclaim()
        except Exception as exc:
            self.connections.close()
            raise DatabaseUpgradeError(str(exc), self.backup_path) from exc
        finally:
            # A startup progress callback can own the temporary GTK window.
            self.progress = lambda message: None

    def _reclaim(self):
        """After the old sessions are dropped: give their space back, and make the folder artifacts are kept in.

        Neither is needed to open the database, so a failure is logged and the start goes on.
        """
        try:
            with self._get_conn() as conn:
                self._vacuum(conn)
        except sqlite3.Error as exc:
            print(f"Could not compact the database after the upgrade: {exc}")
        try:
            self.artifacts.make_folder()
        except OSError as exc:
            print(f"Could not create the artifacts folder: {exc}")

    @staticmethod
    def _vacuum(conn):
        conn.execute('VACUUM')
        # In WAL mode the file shrinks when the log is written back.
        conn.execute('PRAGMA wal_checkpoint(TRUNCATE)')

    def _get_conn(self):
        """This thread's connection, with foreign keys, WAL, and sqlite-vec set up."""
        return self.connections.connection()

    def close(self) -> None:
        self.connections.close()

    def _prepare_upgrade(self):
        if not os.path.exists(self.db_path) or not os.path.getsize(self.db_path):
            return
        source = sqlite3.connect(Path(self.db_path).resolve().as_uri() + '?mode=ro', uri=True)
        try:
            version = self._get_version(source)
            target = len(MIGRATIONS) + 1
            if version > target:
                raise ValueError(_('This database was created by a newer Tureen version. Update Tureen to open it.'))
            if version == target:
                return
            # Check the native dependency and limits before changing an old schema.
            load_extension(source)
            if version == 6:
                preflight_legacy_vectors(source)
            self.progress(_('Backing up the database…'))
            stamp = datetime.now().strftime('%Y%m%d-%H%M%S-%f')
            backup = self.db_path + f'.pre-v{target}-{stamp}.bak'
            # Exclusive creation avoids overwriting an earlier recovery copy.
            fd = os.open(backup, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
            os.close(fd)
            destination = None
            try:
                destination = sqlite3.connect(backup)
                source.backup(destination, pages=256)
                destination.close()
                destination = None
                self.backup_path = backup
            except Exception:
                if destination is not None:
                    destination.close()
                os.unlink(backup)
                raise
        finally:
            source.close()

    def _init_db(self) -> None:
        """Create version 1's tables in a new database; the migrations take it from there.

        An existing database is left alone: there `messages` may already be the run store's table.
        """
        with self._get_conn() as conn:
            if self._get_version(conn):
                return
            # Create hosts table
            conn.execute("""
                CREATE TABLE IF NOT EXISTS hosts (
                    id TEXT PRIMARY KEY,
                    name TEXT NOT NULL,
                    hostname TEXT NOT NULL,
                    is_default INTEGER NOT NULL DEFAULT 0
                )
            """)

            # Create chats table
            conn.execute("""
                CREATE TABLE IF NOT EXISTS chats (
                    id TEXT PRIMARY KEY,
                    title TEXT NOT NULL,
                    created_at REAL NOT NULL,
                    updated_at REAL NOT NULL,
                    model TEXT,
                    system_prompt TEXT,
                    host_id TEXT,
                    options TEXT,
                    FOREIGN KEY(host_id) REFERENCES hosts(id) ON DELETE SET NULL
                )
            """)

            # Version 1's messages, renamed to legacy_messages by version 17
            conn.execute("""
                CREATE TABLE IF NOT EXISTS messages (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    chat_id TEXT NOT NULL,
                    role TEXT NOT NULL,
                    content TEXT NOT NULL,
                    model TEXT,
                    thinking_content TEXT,
                    api_details TEXT,
                    order_index INTEGER NOT NULL,
                    FOREIGN KEY(chat_id) REFERENCES chats(id) ON DELETE CASCADE
                )
            """)

            # Create message_images table
            conn.execute("""
                CREATE TABLE IF NOT EXISTS message_images (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    message_id INTEGER NOT NULL,
                    image_data BLOB NOT NULL,
                    FOREIGN KEY(message_id) REFERENCES messages(id) ON DELETE CASCADE
                )
            """)
            conn.commit()

    def _get_version(self, conn: sqlite3.Connection) -> int:
        """Retrieves the current schema version from SQLite header."""
        cursor = conn.execute("PRAGMA user_version;")
        return cursor.fetchone()[0]

    def _set_version(self, conn: sqlite3.Connection, version: int) -> None:
        """Sets the schema version in SQLite header."""
        conn.execute(f"PRAGMA user_version = {version};")

    def _run_migrations(self) -> None:
        """Sequential migration runner using SQLite PRAGMA user_version."""
        target_version = len(MIGRATIONS) + 1  # Base schema is Version 1

        with self._get_conn() as conn:
            current_version = self._get_version(conn)

            if current_version > target_version:
                raise ValueError(_('This database requires a newer Tureen version.'))
            if current_version == target_version:
                return  # Database is up-to-date

            print(f"Database migration needed: current version {current_version}, target version {target_version}")
            self.upgraded_from = current_version

            # Base case: Fresh database starts at 0. We set it to 1 immediately
            # because _init_db() has already created the baseline schema.
            if current_version == 0:
                self._set_version(conn, 1)
                current_version = 1

            # Apply missing migrations sequentially
            for ver in range(current_version, target_version):
                migration_idx = ver - 1  # 0-indexed MIGRATIONS list
                migration_sql = MIGRATIONS[migration_idx]
                # A new database had no sessions to remove.
                removing = ver + 1 == legacy_tables.DROPPED_AT and bool(self.upgraded_from)

                rebuilding = migration_sql in REBUILDS
                try:
                    print(f"Applying database migration to Version {ver + 1}...")
                    self.progress(_('Upgrading the database to version {0}…').format(ver + 1))
                    if rebuilding:
                        conn.execute('PRAGMA foreign_keys = OFF;')  # outside a transaction, or it does nothing
                    conn.execute("BEGIN IMMEDIATE;")

                    if isinstance(migration_sql, str):
                        statement = ''
                        for fragment in migration_sql.split(';'):
                            statement += fragment + ';'
                            if sqlite3.complete_statement(statement):
                                conn.execute(statement)
                                statement = ''
                        if statement.strip(' \n\t;'):
                            raise ValueError('Incomplete migration statement')
                    else:
                        migration_sql(conn, progress=self.progress)
                    if removing:
                        legacy_tables.owe_notice(conn, self.backup_path)

                    self._set_version(conn, ver + 1)
                    conn.commit()
                    if removing:
                        self.removed_old_sessions = True
                    print(f"Migration to Version {ver + 1} succeeded.")
                except Exception as e:
                    conn.rollback()
                    print(f"CRITICAL: Migration to Version {ver + 1} failed: {e}")
                    raise e
                finally:
                    if rebuilding:
                        conn.execute('PRAGMA foreign_keys = ON;')
