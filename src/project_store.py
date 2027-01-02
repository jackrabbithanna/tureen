"""The projects a person makes (step 23, WP-432): each a name no other has, case set aside and the archived among them, a
description, a main folder and further ones, and the collections of the library that are in it. No widgets, and nothing of the
engine. This is no folder's own `project`, whose skills and instructions are read (`skills.project`).

A folder is kept by its real path alone, and grants nothing. `defaults` is what a new session of the project takes (step 23,
WP-436; its form and its checks are `engine.project_defaults`'), a JSON object as it was checked, `{}` for nothing.
`archived_at` is null while the project is active. An id is never used again, so a project made anew under an old name starts
with nothing.

**What belongs to a project** says so in its own row, null for none: a session (`sessions.project_id`); a run, which keeps
the project its session was in as it began (`runs.project_id`, written once, by `RunDatabase.start_run`), however the session
is moved after; and a draft with no session yet (`drafts.project_id`: a session's draft is in its session's project and has
none of its own, which the table holds to). Deleting a project makes each null, takes its rows of `project_collections`
and deletes the notes (`notes_store`), the approval rules (`rule_store`), the plans (`project_plan_store`) and the diagrams (`project_diagram_store`) that are its own, each by the table, and deletes nothing else. One that a run began in which is not finished (`records.OPEN`) is not deleted.

**The project plan a session works on** (step 25, WP-465; `sessions.plan_id`, null for none, and `plan_sent`, how it is sent, one of
`SENT`) is one of the project it is in (`check_plan`), so that moving the session to another project, or out of its own, takes it away in
the same transaction. A draft with no session has the two likewise, and a run keeps the plan its session worked on as it began (`runs.plan_id`).

**What the work on it is for** (`Work`; `plan_purpose`, one of `PURPOSES`, `plan_task`, the number of a task of that plan, and `plan_may_change`, whether the person lets a
review change files) goes with the plan: taken away
with it, and the work on the plan as a whole where another is chosen. The columns say nothing where there is no plan (`work_of`). A draft has besides the revision of
the task as it was opened, and the words of that one where they were still known (`plan_task_revision`, `plan_task_was`). A run's is `plan_work_store`'s.

**The working folder of a session** (`folders_used`, `make_of_folder`: projects made of the folders used already, WP-433) is
the one its agent works in next, as its tab shows it: `request.folder` of the session's settings (`presets.requested`). A run's
own request has the folder that run was in, which may be another. Only an agent's session (`agent`) keeps one: a recipe's is
chosen for each run, and `tureen run` keeps none.

Callers write on the writer thread, which writes every run's start too."""
import json
import time
import uuid
from typing import Any, Callable, Iterable, List, NamedTuple, Optional

from .engine.events import ACTIVITY_SNAPSHOT
from .engine.names import MCP, SESSION_PAUSED
from .engine.records import OPEN
from .hidden_text import visible_line
from .history import HISTORY, QUICK
from .project_words import told
from .session_states import STATE, project_counts
from .store_common import NameTaken, Repository

# `sessions_of_project` gives a project's sessions with the one last active first, and when that was; `runs_of_project` those
# that began in one, by time. `drafts` are few and have none.
MIGRATION = '''
CREATE TABLE projects(
    id TEXT PRIMARY KEY,
    name TEXT NOT NULL CHECK(length(trim(name)) > 0),
    description TEXT NOT NULL DEFAULT '',
    folder TEXT,
    folders TEXT NOT NULL DEFAULT '[]',
    defaults TEXT NOT NULL DEFAULT '{}',
    created_at REAL NOT NULL,
    updated_at REAL NOT NULL,
    archived_at REAL);
CREATE UNIQUE INDEX projects_folded_name ON projects(casefold(name));
CREATE TABLE project_collections(
    project_id TEXT NOT NULL REFERENCES projects(id) ON DELETE CASCADE,
    collection_id TEXT NOT NULL REFERENCES knowledge_collections(id) ON DELETE CASCADE,
    PRIMARY KEY(project_id, collection_id)) WITHOUT ROWID;
CREATE INDEX project_collections_by_collection ON project_collections(collection_id);
ALTER TABLE sessions ADD COLUMN project_id TEXT REFERENCES projects(id) ON DELETE SET NULL;
CREATE INDEX sessions_of_project ON sessions(project_id, updated_at DESC, id);
ALTER TABLE runs ADD COLUMN project_id TEXT REFERENCES projects(id) ON DELETE SET NULL;
CREATE INDEX runs_of_project ON runs(project_id, created_at DESC);
ALTER TABLE drafts ADD COLUMN project_id TEXT REFERENCES projects(id) ON DELETE SET NULL
    CHECK(project_id IS NULL OR session_id IS NULL);
'''
FIELDS = ('name', 'description', 'folder', 'folders')
_COLUMNS = '''SELECT p.*, (SELECT max(s.updated_at) FROM sessions s WHERE s.project_id=p.id) AS last_active_at
    FROM projects p'''
# How a project plan is sent to the runs of the session that works on it: by what a run is for, whole, or its sections.
AUTOMATIC, WHOLE, SECTIONS = SENT = ('automatic', 'whole', 'sections')
# What the work on it is for: the plan as a whole, one task that is to be done, or one that is to be reviewed.
ON_PLAN, DO_TASK, REVIEW = PURPOSES = ('plan', 'task', 'review')
# The origins whose sessions are in no project, ever (`sessions/update` refuses to move one).
APART = (QUICK, MCP)
# The agents' sessions in no project that have a working folder, and may be moved to one.
_FOLDER = "json_extract(settings, '$.request.folder')"
_LOOSE = f"""FROM sessions INDEXED BY sessions_of_project WHERE project_id IS NULL AND kind='agent'
    AND origin NOT IN {APART} AND json_type(settings, '$.request.folder')='text'"""


class ProjectError(Exception):
    """What a project cannot be used for, or done to."""


class ProjectGone(ProjectError):
    """No project of that id: `id`."""

    def __init__(self, project_id: str):
        super().__init__(project_id)
        self.id = project_id


class ProjectArchived(ProjectError):
    """The project is archived, and takes no session: its `id` and `name`."""

    def __init__(self, project_id: str, name: str):
        super().__init__(name)
        self.id, self.name = project_id, name


class ProjectBusy(ProjectError):
    """Runs that began in the project are not finished: `runs`, as `ProjectDatabase.unfinished` gives them."""

    def __init__(self, project_id: str, runs: List[dict]):
        super().__init__(project_id)
        self.id, self.runs = project_id, runs


class CollectionGone(ProjectError):
    """No collection of that id: `id`."""

    def __init__(self, collection_id: str):
        super().__init__(collection_id)
        self.id = collection_id


class PlanGone(ProjectError):
    """No project plan of that id: `id`, None where a run was sent for a task of one and its session works on none now (`plan_work_store.start`)."""

    def __init__(self, plan_id: Optional[str]):
        super().__init__(plan_id)
        self.id = plan_id


class PlanElsewhere(ProjectError):
    """The plan is another project's than the one that is to work on it, or that is in none: the plan's `id`."""

    def __init__(self, plan_id: str):
        super().__init__(plan_id)
        self.id = plan_id


class PlanFinished(ProjectError):
    """The plan is finished, and takes this of no agent: its `id` and `name`."""

    def __init__(self, plan_id: str, name: str):
        super().__init__(name)
        self.id, self.name = plan_id, name


class TaskGone(ProjectError):
    """The plan has no task of that `number`, and had none."""

    def __init__(self, number: int):
        super().__init__(number)
        self.number = number


class NoPlan(ProjectError):
    """The work is to be for a task, and there is no plan it is of."""


class NotForTask(ProjectError):
    """The work is to be for a task, and what is to do it is no agent's session or draft: nothing else has a tab that asks about a task that changed."""


class VersionGone(ProjectError):
    """No version of that number is kept of a plan's document: `version`."""

    def __init__(self, version: int):
        super().__init__(version)
        self.version = version


class Work(NamedTuple):
    """What the work on a project plan is for: a `purpose` of `PURPOSES`, and the number of the `task` it is of, None for `ON_PLAN`; `may_change`, for a `REVIEW` alone, whether the
    person lets it change files (May Change Files)."""
    purpose: str = ON_PLAN
    task: Optional[int] = None
    may_change: bool = False


def check_open(conn, project_id: str) -> None:
    """In a caller's transaction: that a session may be put in the project, which is there (`ProjectGone`) and active
    (`ProjectArchived`)."""
    found = conn.execute('SELECT name, archived_at FROM projects WHERE id=?', (project_id,)).fetchone()
    if found is None:
        raise ProjectGone(project_id)
    if found['archived_at'] is not None:
        raise ProjectArchived(project_id, found['name'])


def check_plan(conn, plan_id: str, project_id: Optional[str]) -> None:
    """In a caller's transaction: that what is in the project, null for none, may work on the plan, which is there (`PlanGone`) and
    of that project (`PlanElsewhere`). One marked as finished too."""
    found = conn.execute('SELECT project_id FROM project_plans WHERE id=?', (plan_id,)).fetchone()
    if found is None:
        raise PlanGone(plan_id)
    if found[0] != project_id:
        raise PlanElsewhere(plan_id)


def diagrams_there(conn, project_id: str) -> int:
    """How many named diagrams of the project are not removed: those whose newest version has a source (`project_diagram_store`)."""
    return conn.execute('''SELECT count(*) FROM project_diagrams d WHERE d.project_id=? AND (SELECT size FROM project_diagram_versions
        WHERE diagram_id=d.id ORDER BY version DESC LIMIT 1)>0''', (project_id,)).fetchone()[0]


def unfinished(conn, where: str, value: str) -> List[dict]:
    """The runs `r` that are not finished and of which `where`, a condition with `value` as its `?1`, holds, each once: see `ProjectDatabase.unfinished`."""
    return [dict(row) for row in conn.execute(f'''SELECT r.id, r.session_id, r.state, s.title, s.kind, s.origin,
        ({STATE}) IS '{SESSION_PAUSED}' AS paused FROM runs r JOIN sessions s ON s.id=r.session_id WHERE ({where}) AND r.state IN {OPEN}
        ORDER BY r.created_at, r.id''', (value,))]


def how_sent(old: Any, plan_id: Optional[str], sent: Optional[str]) -> str:
    """How `plan_id` is sent from now on: as given, else as the row `old` of a session or a draft has it for the same plan; and
    `AUTOMATIC` for another plan and for none."""
    if plan_id is None:
        return AUTOMATIC
    return sent or (old['plan_sent'] if old is not None and old['plan_id'] == plan_id else AUTOMATIC)


def check_work(conn, plan_id: Optional[str], work: Work, kind: str) -> None:
    """In a caller's transaction: that the task the work is of is one of the plan (`TaskGone`), one that is done or taken out too; `NoPlan` where there is none, and `NotForTask` where the
    `kind` of the session, or the mode of the draft, is not an agent's. Any may work on a plan as a whole."""
    if work.task is None:
        return
    if kind != 'agent':
        raise NotForTask(kind)
    if plan_id is None:
        raise NoPlan(work.task)
    if not conn.execute('SELECT 1 FROM project_tasks WHERE plan_id=? AND number=?', (plan_id, work.task)).fetchone():
        raise TaskGone(work.task)


def work_of(row: Any) -> Work:
    """What the row of a session, a draft or a run says its work is for."""
    return Work(row['plan_purpose'], row['plan_task'], bool(row['plan_may_change'])) if row['plan_id'] is not None else Work()


def reviewed(row: Any) -> Optional[Work]:
    """`work_of` a row whose work is the review of a task; None for any other."""
    work = work_of(row)
    return work if work.purpose == REVIEW else None


def how_worked(old: Any, plan_id: Optional[str], work: Optional[Work]) -> Work:
    """What the work on `plan_id` is for from now on: as given, else as the row `old` of a session or a draft has it for the same plan; and the plan as a
    whole for another one."""
    return work or (work_of(old) if old is not None and old['plan_id'] == plan_id else Work())


def further(folder: Optional[str], folders: Iterable[str]) -> List[str]:
    """The further folders in the order given, each once, and the main one not among them."""
    return [path for path in dict.fromkeys(folders) if path != folder]


def _text(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, separators=(',', ':'))


def _row(row) -> dict:
    # What the number of its next plan is, is the store's own (`project_plan_store`).
    return {name: value for name, value in dict(row, folders=json.loads(row['folders']), defaults=json.loads(row['defaults'])).items()
            if name != 'next_plan'}


class ProjectDatabase(Repository):
    """The tables `projects` and `project_collections`, and which project a session is in."""

    def projects(self) -> List[dict]:
        """Every project, the active ones by name, case aside, and then the archived so: its row, with `last_active_at`, when a
        session of it was last active, or None, `collections`, the ids of the collections in it by their names (every project's in one
        read), and how many of its sessions are `waiting` and `working`
        (`session_states.project_counts`)."""
        with self._get_conn() as conn:
            rows = conn.execute(f'{_COLUMNS} ORDER BY p.archived_at IS NOT NULL, casefold(p.name), p.name').fetchall()
            counts = project_counts(conn)
            held: dict = {}
            for pair in conn.execute('''SELECT p.project_id, p.collection_id FROM project_collections p
                    JOIN knowledge_collections c ON c.id=p.collection_id ORDER BY casefold(c.name), c.id'''):
                held.setdefault(pair['project_id'], []).append(pair['collection_id'])
        return [{**_row(row), 'collections': held.get(row['id'], []), 'waiting': 0, 'working': 0, **counts.get(row['id'], {})}
                for row in rows]

    @staticmethod
    def _whole(conn, where: str, value: str) -> Optional[dict]:
        row = conn.execute(f'{_COLUMNS} WHERE {where}', (value,)).fetchone()
        if row is None:
            return None
        held = conn.execute('''SELECT c.id FROM project_collections p JOIN knowledge_collections c ON c.id=p.collection_id
            WHERE p.project_id=? ORDER BY casefold(c.name), c.id''', (row['id'],)).fetchall()
        sessions, drafts, notes, rules, plans = (conn.execute(f'SELECT count(*) FROM {table} WHERE project_id=?', (row['id'],)).fetchone()[0]
                                                 for table in ('sessions', 'drafts', 'notes', 'approval_rules', 'project_plans'))
        return {**_row(row), 'collections': [found[0] for found in held], 'sessions': sessions, 'drafts': drafts, 'notes': notes, 'rules': rules, 'plans': plans,
                'diagrams': diagrams_there(conn, row['id']),
                'waiting': 0, 'working': 0, **project_counts(conn, row['id']).get(row['id'], {})}

    def get(self, project_id: str) -> Optional[dict]:
        """A project's row, with `collections`, the ids of the collections in it by their names, and how many `sessions` and
        `drafts` (those with no session) are in it and how many `notes` (`notes_store`), approval `rules` (`rule_store`), `plans` (`project_plan_store`) and `diagrams` that are not removed (`project_diagram_store`) are its own; None for none."""
        with self._get_conn() as conn:
            return self._whole(conn, 'p.id=?', project_id)

    def collections_told(self, session_id: str, project_id: Optional[str]) -> Optional[dict]:
        """What a run about to be stored is told of the collections of its project (`project_words.told`), the one its session is in
        now, or `project_id` where it makes its session; None where that has none. On the writer, so that no move comes between."""
        with self._get_conn() as conn:
            row = conn.execute('SELECT project_id FROM sessions WHERE id=?', (session_id,)).fetchone()
            rows = conn.execute('''SELECT p.name AS project, c.id, c.name FROM projects p
                JOIN project_collections m ON m.project_id=p.id JOIN knowledge_collections c ON c.id=m.collection_id
                WHERE p.id=? ORDER BY casefold(c.name), c.id''', (row[0] if row is not None else project_id,)).fetchall()
        return told(rows[0]['project'], [(each['id'], visible_line(each['name'].strip())) for each in rows]) if rows else None

    def spending(self, project_id: str, since: Iterable[Optional[float]]) -> List[dict]:
        """What the runs that began in a project cost (`run_costs`), for each time of `since` those begun from then on, None
        for all: `runs`, how many have ended; the sum `known` of `priced` of them, 0 for none; and how many are `unknown` in whole or in
        part, and `on_plan` so. One statement each, over the index alone: no log is read."""
        with self._get_conn() as conn:
            return [dict(conn.execute('''SELECT count(cost_unknown) AS runs, count(cost) AS priced, total(cost) AS known,
                    coalesce(sum(cost_unknown), 0) AS unknown, coalesce(sum(on_plan), 0) AS on_plan
                FROM runs INDEXED BY runs_of_project WHERE project_id=? AND created_at>=?''',
                                      (project_id, begun or 0)).fetchone()) for begun in since]

    def newest_plans(self, project_id: str, most: int) -> List[dict]:
        """The `most` agents' sessions of a project the history lists that were last active, that one first: each its `id`, its `title`
        and the `content` of its plan, the newest its first agent wrote in a run that holds messages it has now, as
        `RunDatabase.newest_activity` finds one; None for none. One statement, however many sessions there are; no log is folded."""
        with self._get_conn() as conn:
            rows = conn.execute('''WITH newest AS (SELECT id, title, updated_at FROM sessions INDEXED BY sessions_of_project
                    WHERE project_id=? AND kind='agent' AND origin=? ORDER BY updated_at DESC, id LIMIT ?)
                SELECT id, title, (SELECT json_extract(e.event, '$.content') FROM run_events e
                    JOIN runs r ON r.session_id=e.session_id AND r.ordinal=e.ordinal
                    WHERE e.session_id=newest.id AND e.type=? AND json_extract(e.event, '$.activityType')='plan'
                      AND json_extract(e.event, '$.subagentRunId') IS NULL
                      AND r.id IN (SELECT DISTINCT run_id FROM messages WHERE session_id=newest.id AND is_current)
                    ORDER BY e.ordinal DESC, e.sequence DESC LIMIT 1) AS content
                FROM newest ORDER BY updated_at DESC, id''', (project_id, HISTORY, most, ACTIVITY_SNAPSHOT)).fetchall()
        return [{'id': row['id'], 'title': row['title'],
                 'content': json.loads(row['content']) if isinstance(row['content'], str) else None} for row in rows]

    # The project of a run's row, or for a run not there the one named, which a preview's would begin in.
    _RUN_BEGAN_IN = 'p.id=CASE WHEN EXISTS(SELECT 1 FROM runs WHERE id=?1) THEN (SELECT project_id FROM runs WHERE id=?1) ELSE ?2 END'

    def of_run(self, run_id: str, project_id: Optional[str] = None) -> Optional[dict]:
        """The project a run began in, `id` and `name`, wherever its session is now; None for none, and for one deleted since. Of a
        run that is not there, a preview's (`agent.preview`), `project_id`, the one it would begin in."""
        with self._get_conn() as conn:
            row = conn.execute(f'SELECT p.id, p.name FROM projects p WHERE {self._RUN_BEGAN_IN}', (run_id, project_id)).fetchone()
        return None if row is None else dict(row)

    def working_run(self, run_id: str, project_id: Optional[str] = None) -> Optional[dict]:
        """The project a run began in as its approvals go by it: `id`, `name`, and `folders`, those it has now, the main one
        first; None, and `project_id`, as `of_run`."""
        with self._get_conn() as conn:
            row = conn.execute(f'SELECT p.id, p.name, p.folder, p.folders FROM projects p WHERE {self._RUN_BEGAN_IN}',
                               (run_id, project_id)).fetchone()
        return None if row is None else {'id': row['id'], 'name': row['name'], 'folders': [
            *([row['folder']] if row['folder'] is not None else []), *json.loads(row['folders'])]}

    def named(self, name: str) -> Optional[dict]:
        """The project of this name, case set aside, as `get` gives it."""
        with self._get_conn() as conn:
            return self._whole(conn, 'casefold(p.name)=casefold(?)', name)

    def put(self, fields: dict, project_id: Optional[str] = None, archived: Optional[bool] = None,
            collections: Optional[Iterable[str]] = None, at: Optional[float] = None,
            defaults: Optional[Callable[[dict], dict]] = None,
            folders: Optional[Callable[[Optional[str], List[str]], List[str]]] = None,
            added: Iterable[str] = (), removed: Iterable[str] = ()) -> tuple:
        """Keep a project, new, or with `project_id` that one changed, in one transaction: `fields` are those of `FIELDS` that
        are given, checked already, a new one's `name` among them, and the rest stays as it is; `archived`, given, archives
        it or makes it active again; `collections`, given, are all that are in it, and else those `removed` are taken out of it and
        then those `added` put in it, one that is not there or is already changing nothing; `defaults`, given, makes what it is to have of
        the defaults it has as this is written, and `folders` its further folders, of its main one as it is to be and those it has: what
        either raises stops the put. Returns (the project, as `get` gives it;
        whether it is new). `ProjectGone` for an id no project has, `NameTaken` for a name another one holds, case set aside,
        and `CollectionGone`: nothing is written."""
        with self._get_conn() as conn:
            conn.execute('BEGIN IMMEDIATE')
            row, created = self._put(conn, fields, project_id, archived, collections, time.time() if at is None else at,
                                     defaults, folders, added, removed)
            conn.commit()
        return row, created

    def _put(self, conn, fields: dict, project_id: Optional[str], archived: Optional[bool],
             collections: Optional[Iterable[str]], at: float,
             defaults: Optional[Callable[[dict], dict]] = None,
             folders: Optional[Callable[[Optional[str], List[str]], List[str]]] = None,
             added: Iterable[str] = (), removed: Iterable[str] = ()) -> tuple:
        """`put`, in a caller's transaction."""
        old = None if project_id is None else self._whole(conn, 'p.id=?', project_id)
        if project_id is not None and old is None:
            raise ProjectGone(project_id)
        held = old or {'description': '', 'folder': None, 'folders': [], 'archived_at': None, 'defaults': {}}
        made = {**{field: held.get(field) for field in FIELDS}, **fields}
        taken = conn.execute('SELECT id, name FROM projects WHERE casefold(name)=casefold(?)', (made['name'],)).fetchone()
        if taken is not None and taken['id'] != project_id:
            raise NameTaken(taken['name'], taken['id'])
        archived_at = held['archived_at']
        if archived is not None:
            archived_at = None if not archived else at if archived_at is None else archived_at
        if folders is not None:
            made['folders'] = folders(made['folder'], made['folders'])
        values = (made['name'], made['description'], made['folder'], _text(further(made['folder'], made['folders'])),
                  _text(held['defaults'] if defaults is None else defaults(held['defaults'])), at, archived_at)
        if project_id is None:
            project_id = str(uuid.uuid4())
            conn.execute('INSERT INTO projects(name, description, folder, folders, defaults, updated_at, archived_at, id, '
                         'created_at) VALUES (?,?,?,?,?,?,?,?,?)', (*values, project_id, at))
        else:
            conn.execute('UPDATE projects SET name=?, description=?, folder=?, folders=?, defaults=?, updated_at=?, '
                         'archived_at=? WHERE id=?', (*values, project_id))
        if collections is not None:
            conn.execute('DELETE FROM project_collections WHERE project_id=?', (project_id,))
            added, removed = collections, ()
        conn.executemany('DELETE FROM project_collections WHERE project_id=? AND collection_id=?',
                         [(project_id, each) for each in removed])
        for collection_id in added:
            if conn.execute('SELECT 1 FROM knowledge_collections WHERE id=?', (collection_id,)).fetchone() is None:
                raise CollectionGone(collection_id)
            conn.execute('INSERT INTO project_collections(project_id, collection_id) VALUES (?,?) ON CONFLICT DO NOTHING',
                         (project_id, collection_id))
        return self._whole(conn, 'p.id=?', project_id), old is None

    def folders_used(self) -> List[dict]:
        """The working folders of the agents' sessions that are in no project and may be put in one, the one used last first:
        `folder`, as the sessions have it (one folder may be written in two ways, by a link), and how many `sessions` have
        it."""
        with self._get_conn() as conn:
            rows = conn.execute(f'''SELECT {_FOLDER} AS folder, count(*) AS sessions {_LOOSE}
                GROUP BY 1 ORDER BY max(updated_at) DESC, 1''').fetchall()
        return [dict(row) for row in rows]

    def make_of_folder(self, fields: dict, holds: Callable[[str], bool], at: Optional[float] = None) -> tuple:
        """Make a project of `fields`, as `put` does, and put in it each agent's session that is in no project as this is
        written and whose working folder is the project's (`holds`, given the folder as a session has it), in one
        transaction. Returns (the project, as `get` gives it; the ids of the sessions moved). `NameTaken` as `put`: nothing is
        written."""
        with self._get_conn() as conn:
            conn.execute('BEGIN IMMEDIATE')
            project_id = self._put(conn, fields, None, None, None, time.time() if at is None else at)[0]['id']
            moved = [row['id'] for row in conn.execute(f'SELECT id, {_FOLDER} AS folder {_LOOSE}').fetchall()
                     if holds(row['folder'])]
            conn.executemany('UPDATE sessions SET project_id=? WHERE id=?', [(project_id, each) for each in moved])
            row = self._whole(conn, 'p.id=?', project_id)
            conn.commit()
        return row, moved

    def unfinished(self, project_id: str) -> List[dict]:
        """The runs that began in the project and are not finished, wherever their sessions are now, the oldest first: `id`,
        `session_id` and `state`, and the session's `title`, `kind` and `origin`. A paused run waits for its answer in the
        state of any other that does (`TASK_STATE_INPUT_REQUIRED`), and is told apart by `paused`."""
        with self._get_conn() as conn:
            return unfinished(conn, 'r.project_id=?1', project_id)

    def delete(self, project_id: str) -> bool:
        """Delete a project; whether there was one. `ProjectBusy` where a run that began in it is not finished, looked for in
        the transaction that deletes, so that none begins in between: nothing is written."""
        with self._get_conn() as conn:
            conn.execute('BEGIN IMMEDIATE')
            runs = unfinished(conn, 'r.project_id=?1', project_id)
            if runs:
                raise ProjectBusy(project_id, runs)
            deleted = conn.execute('DELETE FROM projects WHERE id=?', (project_id,)).rowcount > 0
            conn.commit()
        return deleted

    def sessions_in(self, project_id: str) -> List[str]:
        """The ids of every session in the project."""
        with self._get_conn() as conn:
            return [row[0] for row in conn.execute('SELECT id FROM sessions WHERE project_id=?', (project_id,))]

    def check_open(self, project_id: str) -> None:
        """That a session may be put in the project (`check_open`)."""
        with self._get_conn() as conn:
            check_open(conn, project_id)

    def check_plan(self, plan_id: str, project_id: Optional[str], work: Work, kind: str) -> None:
        """That a session of that `kind` in the project may work on the plan (`check_plan`), and for that (`check_work`)."""
        with self._get_conn() as conn:
            check_plan(conn, plan_id, project_id)
            check_work(conn, plan_id, work, kind)

    def move(self, session_id: str, project_id: Optional[str]) -> bool:
        """Put a session in a project (`ProjectGone`, `ProjectArchived`), or with None in none; whether there is such a
        session. It works on no plan then, unless it was there already. No run of it is changed."""
        with self._get_conn() as conn:
            conn.execute('BEGIN IMMEDIATE')
            if project_id is not None:
                check_open(conn, project_id)
            moved = conn.execute(f'''UPDATE sessions SET project_id=?1, plan_id=CASE WHEN project_id IS ?1 THEN plan_id END,
                plan_sent=CASE WHEN project_id IS ?1 THEN plan_sent ELSE '{AUTOMATIC}' END,
                plan_purpose=CASE WHEN project_id IS ?1 THEN plan_purpose ELSE '{ON_PLAN}' END,
                plan_task=CASE WHEN project_id IS ?1 THEN plan_task END,
                plan_may_change=CASE WHEN project_id IS ?1 THEN plan_may_change ELSE 0 END WHERE id=?2''', (project_id, session_id)).rowcount > 0
            conn.commit()
        return moved

    def work_on(self, session_id: str, plan_id: Optional[str], sent: Optional[str] = None, work: Optional[Work] = None) -> bool:
        """Have a session work on a plan of its project (`PlanGone`, `PlanElsewhere`), or with None on none; whether there is such a
        session. `sent`, how the plan is sent, and `work`, what the work is for (`TaskGone`, `NotForTask`); None leaves either as it is, or for another plan than it had
        makes it `AUTOMATIC` and the plan as a whole."""
        with self._get_conn() as conn:
            conn.execute('BEGIN IMMEDIATE')
            found = conn.execute('SELECT kind, project_id, plan_id, plan_sent, plan_purpose, plan_task, plan_may_change FROM sessions WHERE id=?', (session_id,)).fetchone()
            if found is None:
                return False
            if plan_id is not None:
                check_plan(conn, plan_id, found['project_id'])
            work = how_worked(found, plan_id, work)
            check_work(conn, plan_id, work, found['kind'])
            conn.execute('UPDATE sessions SET plan_id=?, plan_sent=?, plan_purpose=?, plan_task=?, plan_may_change=? WHERE id=?',
                         (plan_id, how_sent(found, plan_id, sent), *work, session_id))
            conn.commit()
        return True


__all__ = ['APART', 'AUTOMATIC', 'CollectionGone', 'DO_TASK', 'MIGRATION', 'NameTaken', 'NoPlan', 'NotForTask', 'ON_PLAN', 'PURPOSES', 'PlanElsewhere', 'PlanFinished', 'PlanGone',
           'ProjectArchived', 'ProjectBusy', 'ProjectDatabase', 'ProjectError', 'ProjectGone', 'REVIEW', 'SECTIONS', 'SENT', 'TaskGone', 'VersionGone', 'WHOLE',
           'Work', 'check_open', 'check_plan', 'check_work', 'further', 'how_sent', 'how_worked', 'reviewed', 'unfinished', 'work_of']
