"""The plans of a project (step 25, WP-465): each a name, a document with its versions, and what the person said of it. No widgets, and
nothing of the engine. They are the project's, not a session's: a session's own plan is `RunDatabase.write_plan_document`'s, and a
project's goes with its project alone.

**A plan** has an id, which is never used again, and a number in its project, given as it is made and never again there either, also once
the plan with the highest was deleted (`projects.next_plan`). Its name is no other plan's of the project, case set aside, the finished
among them. At most `MOST_PLANS` of a project are not finished. A finished one refuses an agent's writing (`PlanFinished`) until the
person opens it again, and nothing else.

**A version** of its document has at most `MOST_DOCUMENT_BYTES`, and is numbered from 1 in its plan, a number never used again. The
newest `MOST_DOCUMENT_VERSIONS` are kept, and besides them, whatever their age, those a caller names as in use and the approved one. `author` says who wrote
it: `AGENT`, `PERSON`, `COPIED` from a session's plan, or `FILE`, read from the file `file_name`. `session_id` and `run_id` are where, and
are empty once those are deleted: the version stays. It is not superseded by a turn made again. `seen` says that the person saw it on a card
before it was written. `links` are the numbers of the plans it links to (`plan_sections.links`), as they stand in the text: one may be of no plan, or of the
plan itself. A version of no bytes is one that cleared the document, and a plan may have none.

**The approval** is the person's, of one version, or none: `version`, `at`, the version of each diagram it shows (`diagrams`, by name) and the
revision of each task there was (`tasks`, by number), both kept and given as they were written. No later version takes it away.

**The sections for every agent** (`marked`) are kept by their headings, as `plan_sections.Sections.keep` does, in the order they were marked, and are no
part of the approval.

Callers write on the writer thread, which writes every run's start too."""
import json
import time
import uuid
from typing import Any, Callable, Iterable, List, Optional

from .plan_sections import links
from .project_store import PlanGone, ProjectError, check_open, unfinished
from .run_store import MOST_DOCUMENT_BYTES, MOST_DOCUMENT_VERSIONS, DocumentTooLarge
from .store_common import NameTaken, Repository

AGENT, PERSON, COPIED, FILE = AUTHORS = ('agent', 'person', 'copied', 'file')
# The most plans of a project that are not finished.
MOST_PLANS = 50
# Version 65. How a plan is sent is `project_store.SENT`'s, written out. The indexes on what a deletion empties hold only the rows that name one.
MIGRATION = '''
CREATE TABLE project_plans(
    id TEXT PRIMARY KEY,
    project_id TEXT NOT NULL REFERENCES projects(id) ON DELETE CASCADE,
    number INTEGER NOT NULL,
    name TEXT NOT NULL CHECK(length(trim(name)) > 0),
    marked TEXT NOT NULL DEFAULT '[]',
    created_at REAL NOT NULL,
    updated_at REAL NOT NULL,
    finished_at REAL,
    approved_version INTEGER,
    approved_at REAL,
    approved_diagrams TEXT NOT NULL DEFAULT '{}',
    approved_tasks TEXT NOT NULL DEFAULT '{}',
    UNIQUE(project_id, number));
CREATE UNIQUE INDEX project_plans_folded_name ON project_plans(project_id, casefold(name));
CREATE TABLE project_plan_versions(
    plan_id TEXT NOT NULL REFERENCES project_plans(id) ON DELETE CASCADE,
    version INTEGER NOT NULL,
    at REAL NOT NULL,
    size INTEGER NOT NULL,
    author TEXT NOT NULL CHECK(author IN ('agent', 'person', 'copied', 'file')),
    file_name TEXT,
    session_id TEXT REFERENCES sessions(id) ON DELETE SET NULL,
    run_id TEXT REFERENCES runs(id) ON DELETE SET NULL,
    seen INTEGER NOT NULL DEFAULT 0,
    links TEXT NOT NULL DEFAULT '[]',
    text TEXT NOT NULL,
    PRIMARY KEY(plan_id, version));
CREATE INDEX project_plan_versions_session ON project_plan_versions(session_id) WHERE session_id IS NOT NULL;
CREATE INDEX project_plan_versions_run ON project_plan_versions(run_id) WHERE run_id IS NOT NULL;
ALTER TABLE projects ADD COLUMN next_plan INTEGER NOT NULL DEFAULT 1;
ALTER TABLE sessions ADD COLUMN plan_id TEXT REFERENCES project_plans(id) ON DELETE SET NULL;
ALTER TABLE sessions ADD COLUMN plan_sent TEXT NOT NULL DEFAULT 'automatic' CHECK(plan_sent IN ('automatic', 'whole', 'sections'));
CREATE INDEX sessions_of_plan ON sessions(plan_id) WHERE plan_id IS NOT NULL;
ALTER TABLE drafts ADD COLUMN plan_id TEXT REFERENCES project_plans(id) ON DELETE SET NULL
    CHECK(plan_id IS NULL OR session_id IS NULL);
ALTER TABLE drafts ADD COLUMN plan_sent TEXT NOT NULL DEFAULT 'automatic' CHECK(plan_sent IN ('automatic', 'whole', 'sections'));
ALTER TABLE runs ADD COLUMN plan_id TEXT REFERENCES project_plans(id) ON DELETE SET NULL;
CREATE INDEX runs_of_plan ON runs(plan_id) WHERE plan_id IS NOT NULL;
'''
_VERSION = 'version, at, size, author, file_name, session_id, run_id, seen, links'


class TooManyPlans(ProjectError):
    """The project has `MOST_PLANS` that are not finished."""


class PlanFinished(ProjectError):
    """The plan is finished, and no agent writes a version of it: its `id` and `name`."""

    def __init__(self, plan_id: str, name: str):
        super().__init__(name)
        self.id, self.name = plan_id, name


class PlanBusy(ProjectError):
    """Runs that work on the plan are not finished: `runs`, as `ProjectPlanDatabase.unfinished` gives them."""

    def __init__(self, plan_id: str, runs: List[dict]):
        super().__init__(plan_id)
        self.id, self.runs = plan_id, runs


class VersionGone(ProjectError):
    """No version of that number is kept: `version`."""

    def __init__(self, version: int):
        super().__init__(version)
        self.version = version


class VersionEmpty(ProjectError):
    """The version has no text, for it cleared the document: `version`."""

    def __init__(self, version: int):
        super().__init__(version)
        self.version = version


def _text(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, separators=(',', ':'))


def _version(row) -> dict:
    return dict(row, seen=bool(row['seen']), links=json.loads(row['links']))


def _plan(conn, row) -> dict:
    made = dict(row)
    version, at, diagrams, tasks = (made.pop(f'approved_{name}') for name in ('version', 'at', 'diagrams', 'tasks'))
    newest = conn.execute('SELECT version, at, size FROM project_plan_versions WHERE plan_id=? ORDER BY version DESC LIMIT 1',
                          (made['id'],)).fetchone()
    return {**made, 'marked': json.loads(made['marked']), 'newest': None if newest is None else dict(newest),
            'approved': None if version is None else {'version': version, 'at': at, 'diagrams': json.loads(diagrams),
                                                      'tasks': json.loads(tasks)},
            'sessions': conn.execute('SELECT count(*) FROM sessions WHERE plan_id=?', (made['id'],)).fetchone()[0]}


class ProjectPlanDatabase(Repository):
    """The tables `project_plans` and `project_plan_versions`."""

    @staticmethod
    def _row(conn, plan_id: str) -> Any:
        """A plan's own row. `PlanGone`."""
        row = conn.execute('SELECT * FROM project_plans WHERE id=?', (plan_id,)).fetchone()
        if row is None:
            raise PlanGone(plan_id)
        return row

    @staticmethod
    def _versions(conn, plan_id: str, where: str = '', values: tuple = (), text: bool = False) -> List[dict]:
        return [_version(row) for row in conn.execute(
            f"SELECT {_VERSION}{', text' if text else ''} FROM project_plan_versions WHERE plan_id=? {where}", (plan_id, *values))]

    def _newest(self, conn, plan_id: str) -> Optional[dict]:
        return next(iter(self._versions(conn, plan_id, 'ORDER BY version DESC LIMIT 1', text=True)), None)

    def plans(self, project_id: str) -> List[dict]:
        """The project's plans, those that are not finished first, by their numbers: each its row, with `marked`, the sections for every
        agent as they are kept; `newest`, the `version`, `at` and `size` of the newest version, None for none; `approved`, the approval (see the
        module), None for none; and how many `sessions` work on it. No text is read."""
        with self._get_conn() as conn:
            return [_plan(conn, row) for row in conn.execute(
                'SELECT * FROM project_plans WHERE project_id=? ORDER BY finished_at IS NOT NULL, number', (project_id,)).fetchall()]

    def ids(self, project_id: str) -> List[str]:
        """The ids of the project's plans, by their numbers."""
        with self._get_conn() as conn:
            return [row[0] for row in conn.execute('SELECT id FROM project_plans WHERE project_id=? ORDER BY number', (project_id,))]

    @staticmethod
    def _leads(conn, plan: dict) -> dict:
        """Of a plan, `links_to`, the plans its newest version links to, and `linked_from`, those whose newest version links to it, each its
        `id`, `number` and `name`, by number: those there are now, and never itself."""
        linked: dict = {}
        others: dict = {}
        for row in conn.execute('''SELECT p.id, p.number, p.name, v.links FROM project_plans p LEFT JOIN project_plan_versions v
                ON v.plan_id=p.id AND v.version=(SELECT max(version) FROM project_plan_versions WHERE plan_id=p.id)
                WHERE p.project_id=? ORDER BY p.number''', (plan['project_id'],)):
            others[row['number']] = {key: row[key] for key in ('id', 'number', 'name')}
            linked[row['number']] = json.loads(row['links'] or '[]')
        own = plan['number']
        return {'links_to': [others[number] for number in sorted(linked[own]) if number in others and number != own],
                'linked_from': [others[number] for number, to in linked.items() if own in to and number != own]}

    def get(self, plan_id: str) -> Optional[dict]:
        """A plan as `plans` gives it, with `versions`, every one kept, newest first and without their texts, and the plans it links to and
        those that lead to it (`links_to`, `linked_from`); None for none."""
        with self._get_conn() as conn:
            row = conn.execute('SELECT * FROM project_plans WHERE id=?', (plan_id,)).fetchone()
            if row is None:
                return None
            plan = _plan(conn, row)
            return {**plan, 'versions': self._versions(conn, plan_id, 'ORDER BY version DESC'), **self._leads(conn, plan)}

    def version(self, plan_id: str, version: Optional[int] = None) -> Optional[dict]:
        """The version numbered so, or the newest, with its `text`; None for none."""
        with self._get_conn() as conn:
            if version is None:
                return self._newest(conn, plan_id)
            return next(iter(self._versions(conn, plan_id, 'AND version=?', (version,), text=True)), None)

    @staticmethod
    def _named(conn, project_id: str, name: str, plan_id: Optional[str] = None) -> None:
        """That no other plan of the project has this name. `NameTaken`."""
        taken = conn.execute('SELECT id, name FROM project_plans WHERE project_id=? AND casefold(name)=casefold(?)',
                             (project_id, name)).fetchone()
        if taken is not None and taken['id'] != plan_id:
            raise NameTaken(taken['name'], taken['id'])

    @staticmethod
    def _room(conn, project_id: str) -> None:
        if conn.execute('SELECT count(*) FROM project_plans WHERE project_id=? AND finished_at IS NULL',
                        (project_id,)).fetchone()[0] >= MOST_PLANS:
            raise TooManyPlans(project_id)

    def make(self, project_id: str, name: str, at: Optional[float] = None) -> str:
        """Make a plan of an active project, with no document, under a name that was checked; its id. `ProjectGone`, `ProjectArchived`,
        `NameTaken` and `TooManyPlans`: nothing is written."""
        with self._get_conn() as conn:
            conn.execute('BEGIN IMMEDIATE')
            plan_id = self._make(conn, project_id, name, time.time() if at is None else at)
            conn.commit()
        return plan_id

    def _make(self, conn, project_id: str, name: str, at: float) -> str:
        """`make`, in a caller's transaction."""
        check_open(conn, project_id)
        self._named(conn, project_id, name)
        self._room(conn, project_id)
        number = conn.execute('SELECT next_plan FROM projects WHERE id=?', (project_id,)).fetchone()[0]
        conn.execute('UPDATE projects SET next_plan=? WHERE id=?', (number + 1, project_id))
        plan_id = str(uuid.uuid4())
        conn.execute('INSERT INTO project_plans(id, project_id, number, name, created_at, updated_at) VALUES (?,?,?,?,?,?)',
                     (plan_id, project_id, number, name, at, at))
        return plan_id

    def change(self, plan_id: str, name: Optional[str] = None, finished: Optional[bool] = None, mark: Callable[[List[dict]], Iterable[dict]] = lambda _marks: (),
               unmark: Iterable[dict] = (), at: Optional[float] = None) -> None:
        """Change a plan, in one transaction: its `name`, checked already; whether it is `finished`; and its sections for every agent, of
        which those of `unmark` are taken out and then those of `mark` put after the others, each as `plan_sections.Sections.keep` gives
        it, one that is there or is not there already changing nothing. `mark` is given those that are left, in that transaction, so that it sees what
        another change wrote just before. `PlanGone`, `NameTaken`, and `TooManyPlans` for one opened again: nothing is written."""
        at = time.time() if at is None else at
        with self._get_conn() as conn:
            conn.execute('BEGIN IMMEDIATE')
            row = self._row(conn, plan_id)
            if name is not None:
                self._named(conn, row['project_id'], name, plan_id)
            finished_at = row['finished_at']
            if finished is False and finished_at is not None:
                self._room(conn, row['project_id'])
                finished_at = None
            elif finished and finished_at is None:
                finished_at = at
            out = list(unmark)
            marked = [each for each in json.loads(row['marked']) if each not in out]
            for each in list(mark(list(marked))):
                if each not in marked:
                    marked.append(each)
            conn.execute('UPDATE project_plans SET name=?, finished_at=?, marked=?, updated_at=? WHERE id=?',
                         (row['name'] if name is None else name, finished_at, _text(marked), at, plan_id))
            conn.commit()

    def write(self, plan_id: str, make: Callable[[Optional[dict]], str], author: str, session_id: Optional[str] = None,
              run_id: Optional[str] = None, seen: bool = False, file_name: Optional[str] = None, keep: Iterable[int] = (),
              at: Optional[float] = None) -> tuple:
        """Write the next version of a plan's document, in one transaction: `make(newest)` is given the newest version, with its `text`
        ('' for one that cleared it), or None for none, and gives the next one's text; what it raises is raised. So of two that change one
        passage, the second is given what the first wrote. A text over the bound raises `DocumentTooLarge`, and a finished plan refuses an agent's
        (`PlanFinished`): nothing is written. Those older than the newest `MOST_DOCUMENT_VERSIONS` are removed, but none whose number is in `keep`, and
        never the approved one. The text the newest one has makes no version, and neither does no text where there is no document. Returns (the version, without
        its text, None for none; whether it was written now)."""
        with self._get_conn() as conn:
            conn.execute('BEGIN IMMEDIATE')
            try:
                found = self._write(conn, plan_id, make, author, session_id, run_id, seen, file_name, keep,
                                    time.time() if at is None else at)
            except BaseException:
                conn.rollback()
                raise
            conn.commit()
        return found

    def _write(self, conn, plan_id: str, make: Callable[[Optional[dict]], str], author: str, session_id: Optional[str],
               run_id: Optional[str], seen: bool, file_name: Optional[str], keep: Iterable[int], at: float) -> tuple:
        """`write`, in a caller's transaction."""
        plan = self._row(conn, plan_id)
        if author == AGENT and plan['finished_at'] is not None:
            raise PlanFinished(plan_id, plan['name'])
        newest = self._newest(conn, plan_id)
        text = make(newest)
        size = len(text.encode('utf-8'))
        if size > MOST_DOCUMENT_BYTES:
            raise DocumentTooLarge(size)
        if text == (newest['text'] if newest is not None else ''):
            return None if newest is None else {key: value for key, value in newest.items() if key != 'text'}, False
        row = {'version': newest['version'] + 1 if newest is not None else 1, 'at': at, 'size': size, 'author': author,
               'file_name': file_name, 'session_id': session_id, 'run_id': run_id, 'seen': seen,
               'links': sorted({link.number for link in links(text)})}
        conn.execute(f'INSERT INTO project_plan_versions(plan_id, text, {_VERSION}) VALUES (?,?,?,?,?,?,?,?,?,?,?)',
                     (plan_id, text, *{**row, 'links': _text(row['links'])}.values()))
        held = {*keep, plan['approved_version']}
        numbers = [each[0] for each in conn.execute('SELECT version FROM project_plan_versions WHERE plan_id=? ORDER BY version', (plan_id,))]
        conn.executemany('DELETE FROM project_plan_versions WHERE plan_id=? AND version=?',
                         [(plan_id, number) for number in numbers[:-MOST_DOCUMENT_VERSIONS] if number not in held])
        conn.execute('UPDATE project_plans SET updated_at=? WHERE id=?', (at, plan_id))
        return row, True

    def restore(self, plan_id: str, version: int, keep: Iterable[int] = (), at: Optional[float] = None) -> tuple:
        """Write the text of a version again as the newest, the person's own; as `write` returns. `VersionGone`, and `VersionEmpty` for one that cleared
        the document."""
        def text(_newest: Optional[dict]) -> str:
            found = self.version(plan_id, version)
            if found is None:
                raise VersionGone(version)
            if not found['size']:
                raise VersionEmpty(version)
            return found['text']
        return self.write(plan_id, text, PERSON, keep=keep, at=at)

    def approve(self, plan_id: str, version: int, diagrams: Optional[dict] = None, tasks: Optional[dict] = None,
                at: Optional[float] = None) -> None:
        """Keep the person's approval of a version, in place of the one there was. `PlanGone`, `VersionGone` and `VersionEmpty`."""
        with self._get_conn() as conn:
            conn.execute('BEGIN IMMEDIATE')
            self._row(conn, plan_id)
            found = conn.execute('SELECT size FROM project_plan_versions WHERE plan_id=? AND version=?', (plan_id, version)).fetchone()
            if found is None:
                raise VersionGone(version)
            if not found[0]:
                raise VersionEmpty(version)
            conn.execute('UPDATE project_plans SET approved_version=?, approved_at=?, approved_diagrams=?, approved_tasks=? WHERE id=?',
                         (version, time.time() if at is None else at, _text(diagrams or {}), _text(tasks or {}), plan_id))
            conn.commit()

    def take_back(self, plan_id: str) -> bool:
        """Take the approval back; whether there was one. `PlanGone`."""
        with self._get_conn() as conn:
            conn.execute('BEGIN IMMEDIATE')
            was = self._row(conn, plan_id)['approved_version'] is not None
            conn.execute("UPDATE project_plans SET approved_version=NULL, approved_at=NULL, approved_diagrams='{}', approved_tasks='{}' "
                         'WHERE id=?', (plan_id,))
            conn.commit()
        return was

    def project_of(self, plan_id: str) -> str:
        """The project a plan is in. `PlanGone`."""
        with self._get_conn() as conn:
            return self._row(conn, plan_id)['project_id']

    def named(self, plan_id: str) -> Optional[dict]:
        """The plan's `id`, `number` and `name`; None for none."""
        with self._get_conn() as conn:
            row = conn.execute('SELECT id, number, name FROM project_plans WHERE id=?', (plan_id,)).fetchone()
            return None if row is None else dict(row)

    def sessions_on(self, plan_id: str) -> List[str]:
        """The ids of the sessions that work on the plan."""
        with self._get_conn() as conn:
            return [row[0] for row in conn.execute('SELECT id FROM sessions WHERE plan_id=? ORDER BY id', (plan_id,))]

    def unfinished(self, plan_id: str) -> List[dict]:
        """The runs that work on the plan and are not finished, whatever their sessions work on now, as `ProjectDatabase.unfinished` gives a project's."""
        with self._get_conn() as conn:
            return unfinished(conn, 'plan_id', plan_id)

    def delete(self, plan_id: str) -> bool:
        """Delete a plan with its versions; whether there was one. The sessions, drafts and runs that worked on it work on none, and the links to it
        stay as they are written. `PlanBusy` where a run that works on it is not finished, looked for in the transaction that deletes, so
        that none begins in between: nothing is written."""
        with self._get_conn() as conn:
            conn.execute('BEGIN IMMEDIATE')
            runs = unfinished(conn, 'plan_id', plan_id)
            if runs:
                raise PlanBusy(plan_id, runs)
            deleted = conn.execute('DELETE FROM project_plans WHERE id=?', (plan_id,)).rowcount > 0
            conn.commit()
        return deleted


__all__ = ['AGENT', 'AUTHORS', 'COPIED', 'DocumentTooLarge', 'FILE', 'MIGRATION', 'MOST_PLANS', 'NameTaken', 'PERSON', 'PlanBusy',
           'PlanFinished', 'ProjectPlanDatabase', 'TooManyPlans', 'VersionEmpty', 'VersionGone']
