"""The database file: schema, upgrades, and the repositories that share its connections."""
import os
import sqlite3
from datetime import datetime
from gettext import gettext as _
from pathlib import Path
from typing import Callable, List, Optional, Union

from . import agent_store, file_changes, legacy_tables, mcp_servers, recipe_store, rule_store, run_store, settings_store
from . import run_costs, skill_store
from .agent_folders import AgentFolderDatabase
from .agent_store import AgentDatabase
from .artifact_store import ArtifactDatabase
from .collections_store import MIGRATION as COLLECTIONS_MIGRATION
from .connections import ConnectionProvider
from .diagram_store import MIGRATION as DIAGRAM_MIGRATION, NamedDiagramDatabase
from .file_changes import FileChangeDatabase
from .host_store import HostDatabase
from .knowledge_store import KnowledgeDatabase, MIGRATION as KNOWLEDGE_MIGRATION, MEDIA_MIGRATION
from .legacy_tables import (DECISION_MIGRATION, IMAGE_MIGRATION, NoticeDatabase, migrate_model_conversations,
                            migrate_workspace)
from .mcp_servers import TRUSTED_MIGRATION, McpServerDatabase
from .notes_store import MIGRATION as NOTES_MIGRATION, NoteDatabase, PROJECT_MIGRATION as PROJECT_NOTES_MIGRATION
from .origin_store import MIGRATION as ORIGIN_MIGRATION
from .plan_work_store import BEGAN_MIGRATION, MAY_CHANGE_MIGRATION, MIGRATION as PLAN_WORK_MIGRATION, SENT_MIGRATION, PlanWorkDatabase
from .project_comment_store import MIGRATION as PROJECT_COMMENTS_MIGRATION, ProjectCommentDatabase
from .project_diagram_store import MIGRATION as PROJECT_DIAGRAMS_MIGRATION, ProjectDiagramDatabase
from .project_plan_store import MIGRATION as PROJECT_PLANS_MIGRATION, ProjectPlanDatabase
from .project_store import MIGRATION as PROJECT_MIGRATION, ProjectDatabase
from .project_task_store import MIGRATION as PROJECT_TASKS_MIGRATION, ProjectTaskDatabase
from .project_text_store import MIGRATION as PROJECT_TEXTS_MIGRATION, ProjectTextDatabase
from .recipe_store import RecipeDatabase
from .rule_store import PROJECT_MIGRATION as PROJECT_RULES_MIGRATION, RuleDatabase
from .run_instructions import InstructionsDatabase, MIGRATION as INSTRUCTIONS_MIGRATION
from .run_store import RunDatabase
from .session_states import MIGRATION as SESSION_STATES_MIGRATION
from .settings_store import SettingsDatabase
from .skill_store import SkillDatabase
from .vectors import load_extension, migrate_vectors, preflight_legacy_vectors
from .web_store import MIGRATION as WEB_MIGRATION


def migrate_engine(conn, progress=None):
    """Version 47: the old sessions' tables dropped (the backup keeps them), and every table of the engine made as its
    store writes it: sessions, runs and artifacts, settings, hosts' new columns, rules, outside servers, folders,
    recipes, saved agents, skills and plan documents, with the rows they begin with. It is one step from version 16,
    0.21.0's: development builds came here by thirty versions between, which no release had (`version_of`)."""
    legacy_tables.drop_sessions(conn)
    for schema in (run_store.SCHEMA, settings_store.SCHEMA):
        for statement in schema.split(';'):
            if statement.strip():
                conn.execute(statement)
    for statement in (run_store.PLAN_DOCUMENTS, *file_changes.SCHEMA, rule_store.TABLE, rule_store.INDEX,
                      mcp_servers.TOOL_LIST, mcp_servers.TOOL_LIST_INDEX, recipe_store.TABLE, recipe_store.INDEX,
                      agent_store.TABLE, agent_store.INDEX, skill_store.TABLE):
        conn.execute(statement)
    settings_store.first_rows(conn)


# Sequential migrations list
# Add SQL scripts or functions accepting (conn, progress=None) to run sequentially.
# E.g. MIGRATIONS = ["ALTER TABLE chats ADD COLUMN is_pinned INTEGER DEFAULT 0;"]
# In versions 1 to 16 `messages`, `drafts`, `title_search` and `message_search` are the old sessions' tables. Version 47
# drops those and makes the run store's under the same names, which every store's live SQL means.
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
    # Version 47: the engine's tables, in place of the old sessions'.
    migrate_engine,
    # Version 48: a host's switch for keeping what an agent's run caches there an hour, where its type can
    # (`Capabilities.cache_hour`); off.
    "ALTER TABLE hosts ADD COLUMN cache_hour INTEGER NOT NULL DEFAULT 0;",
    # Version 49: which providers a gateway's host may route a request to, where its type can say
    # (`Capabilities.privacy_switches`, `Capabilities.regions`): two switches, off, and a region, none for any.
    """
    ALTER TABLE hosts ADD COLUMN keep_nothing INTEGER NOT NULL DEFAULT 0;
    ALTER TABLE hosts ADD COLUMN no_training INTEGER NOT NULL DEFAULT 0;
    ALTER TABLE hosts ADD COLUMN region TEXT;
    """,
    # Version 50: the most US dollars a million input and a million output tokens of a chat model may cost on a host whose
    # type can hold a request to it (`Capabilities.price_ceiling`), none for no ceiling.
    """
    ALTER TABLE hosts ADD COLUMN max_input_price REAL;
    ALTER TABLE hosts ADD COLUMN max_output_price REAL;
    """,
    # Version 51: signing in to an outside MCP server over HTTP (`mcp_servers`): the client id the person was given for it,
    # none; whether the keyring keeps its secret; and how the sign-in is, as JSON with nothing secret in it.
    """
    ALTER TABLE mcp_servers ADD COLUMN client_id TEXT;
    ALTER TABLE mcp_servers ADD COLUMN client_secret INTEGER NOT NULL DEFAULT 0;
    ALTER TABLE mcp_servers ADD COLUMN sign_in TEXT;
    """,
    # Version 52: an outside MCP server's switch for its resources and prompts (`mcp_servers`), off for every server.
    """
    ALTER TABLE mcp_servers ADD COLUMN resources INTEGER NOT NULL DEFAULT 0;
    """,
    # Version 53: where a document of the library came from (`origin_store`), nothing for those there are.
    ORIGIN_MIGRATION,
    # Version 54: what a `write` or an `edit` wrote, kept from then on, and what commands and git changed in a run's
    # repository (`file_changes`).
    file_changes.MIGRATION,
    # Version 55: the notes agents keep between sessions (`notes_store`).
    NOTES_MIGRATION,
    # Version 56: the versions of a session's named diagrams (`diagram_store`).
    DIAGRAM_MIGRATION,
    # Version 57: projects, and which of them each session, run, draft and collection is in: none (`project_store`).
    PROJECT_MIGRATION,
    # Version 58: when a session's tab was last in view with its run ended: for each there is, now, so that it counts as read
    # (`session_states`).
    SESSION_STATES_MIGRATION,
    # Version 59: a note may be a project's, and goes with it (`notes_store`).
    PROJECT_NOTES_MIGRATION,
    # Version 60: an approval rule may be a project's, and goes with it (`rule_store`).
    PROJECT_RULES_MIGRATION,
    # Version 61: what each run cost, kept as it ends, and worked out here for those that have (`run_costs`).
    run_costs.migrate,
    # Version 62: what instructions each run was sent, from then on (`run_instructions`).
    INSTRUCTIONS_MIGRATION,
    # Version 63: what each run cost, worked out again where nothing of it was said to be not known (`run_costs`).
    run_costs.again,
    # Version 64: the tools of outside servers the person trusts as read-only in chats, none (`mcp_servers`).
    TRUSTED_MIGRATION,
    # Version 65: the plans of a project with their versions, and which one each session, draft and run works on: none
    # (`project_plan_store`).
    PROJECT_PLANS_MIGRATION,
    # Version 66: the tasks of a project's plan: none (`project_task_store`).
    PROJECT_TASKS_MIGRATION,
    # Version 67: what the work on a plan is for, for each session, draft and run: the plan as a whole; and what a run goes by of its tasks,
    # none (`plan_work_store`).
    PLAN_WORK_MIGRATION,
    # Version 68: whether a run began to work on the task it was to do: none of those there are (`plan_work_store`).
    BEGAN_MIGRATION,
    # Version 69: whether the person lets a review of a task change files: none of those there are (`plan_work_store`).
    MAY_CHANGE_MIGRATION,
    # Version 70: how the plan a run works on is sent to its agent: of those there are, as when nobody chose (`plan_work_store`).
    SENT_MIGRATION,
    # Version 71: the named diagrams of a project with their versions: none (`project_diagram_store`).
    PROJECT_DIAGRAMS_MIGRATION,
    # Version 72: the text of a project plan's document that is not saved yet: none (`project_text_store`).
    PROJECT_TEXTS_MIGRATION,
    # Version 73: the comments on a project plan's document that no agent has read yet: none (`project_comment_store`). The next is version 74.
    PROJECT_COMMENTS_MIGRATION,
]
# The last version a release had, 0.21.0's. Versions 17 to 46 were development builds' alone, and are now one step with
# version 47, whose number stays so that a database at it, as every such build's last made it, opens as it is.
RELEASED = 16
MERGED = 47


def version_of(index: int) -> int:
    """The version the migration at `index` of the list makes; the first makes version 2."""
    version = index + 2
    return version if version <= RELEASED else version + MERGED - RELEASED - 1


def target_version() -> int:
    return version_of(len(MIGRATIONS) - 1)


def refuse_between(version: int) -> None:
    """A database of a development build between the two is not upgraded: refused before anything is written."""
    if RELEASED < version < MERGED:
        raise ValueError(f'This database is at version {version}, of a development build older than this one can upgrade. '
                         f'Open it once with a build that has version {MERGED}.')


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
        # Whether this start dropped the old sessions' tables from a database that had them (version 47).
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
        self.notes = NoteDatabase(self.connections)
        self.diagrams = NamedDiagramDatabase(self.connections)
        self.projects = ProjectDatabase(self.connections)
        self.project_plans = ProjectPlanDatabase(self.connections)
        self.project_tasks = ProjectTaskDatabase(self.connections)
        self.project_texts = ProjectTextDatabase(self.connections)
        self.project_comments = ProjectCommentDatabase(self.connections)
        self.project_diagrams = ProjectDiagramDatabase(self.connections)
        self.plan_work = PlanWorkDatabase(self.connections)
        self.instructions = InstructionsDatabase(self.connections)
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
            target = target_version()
            if version > target:
                raise ValueError(_('This database was created by a newer Tureen version. Update Tureen to open it.'))
            if version == target:
                return
            refuse_between(version)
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

            # Version 1's messages, which version 47 drops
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
        target = target_version()

        with self._get_conn() as conn:
            current_version = self._get_version(conn)

            if current_version > target:
                raise ValueError(_('This database requires a newer Tureen version.'))
            if current_version == target:
                return  # Database is up-to-date

            print(f"Database migration needed: current version {current_version}, target version {target}")
            self.upgraded_from = current_version

            # Base case: Fresh database starts at 0. We set it to 1 immediately
            # because _init_db() has already created the baseline schema.
            if current_version == 0:
                self._set_version(conn, 1)
                current_version = 1

            # Apply missing migrations sequentially
            for index, migration_sql in enumerate(MIGRATIONS):
                version = version_of(index)
                if version <= current_version:
                    continue
                # A new database had no sessions to remove.
                removing = version == legacy_tables.DROPPED_AT and bool(self.upgraded_from)
                try:
                    print(f"Applying database migration to Version {version}...")
                    self.progress(_('Upgrading the database to version {0}…').format(version))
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

                    self._set_version(conn, version)
                    conn.commit()
                    if removing:
                        self.removed_old_sessions = True
                    print(f"Migration to Version {version} succeeded.")
                except Exception as e:
                    conn.rollback()
                    print(f"CRITICAL: Migration to Version {version} failed: {e}")
                    raise e
