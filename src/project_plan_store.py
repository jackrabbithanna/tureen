"""The plans of a project (step 25, WP-465): each a name, a document with its versions, and what the person said of it; its tasks are
`project_task_store`'s. No widgets, and nothing of the engine. They are the project's, not a session's: a session's own plan is `RunDatabase.write_plan_document`'s, and a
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

**The approval** is the person's, of one version, or none: `version`, `at`, the version of each of the project's diagrams it shows (`diagrams`, by name, as the person
was shown them: `approve` refuses what is no longer so) and the revision of each task there was (`tasks`, by number), kept as they were then. No later version takes it away, no diagram drawn again or
removed, and no change of a task: what changed since is counted as the plan is read (`since`). The diagrams' versions it names stay while it does (`project_diagram_store`).

**The sections for every agent** (`marked`) are kept by their headings, as `plan_sections.Sections.keep` does, in the order they were marked, and are no
part of the approval.

**A session's plan** becomes a project's by `copy`, whole or not at all.

Callers write on the writer thread, which writes every run's start too."""
import json
import time
import uuid
from typing import Any, Callable, Collection, Iterable, List, Mapping, Optional

from .hidden_text import quoted
from .markdown_syntax import named_blocks
from .plan_sections import links
from .project_diagram_store import copy_named, newest_of
from .project_store import AUTOMATIC, PlanFinished, PlanGone, ProjectError, VersionGone, Work, check_open, unfinished
from .project_task_store import AGENT, COPIED, HOLDS, PERSON, Who, copy_steps, counts, left_without, revisions, since
from .project_text_store import take_away
from .project_words import PLAN_NAME_BYTES, told_plans
from .run_store import MOST_DOCUMENT_BYTES, MOST_DOCUMENT_VERSIONS, DocumentTooLarge, SessionGone
from .store_common import NameTaken, Repository

FILE = 'file'
AUTHORS = (AGENT, PERSON, COPIED, FILE)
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
# Of a run `r`, for `unfinished`: that it works on the plan `?1`, or holds one of its tasks.
_USES = f'r.plan_id=?1 OR {HOLDS}'
# Or that it waits for the answer to a question about a change of it (WP-466): the question names the plan, by its id, in the last event of such a run
# (`tools.executor.CHANGES_PLAN`, written out, since a store loads no tool; a test holds the two together).
_ASKED = '''r.project_id=(SELECT project_id FROM project_plans WHERE id=?1) AND EXISTS(SELECT 1 FROM run_events e
    WHERE e.session_id=r.session_id AND e.ordinal=r.ordinal AND e.sequence=r.last_sequence AND instr(e.event, '"changesPlan"') AND instr(e.event, ?1))'''
_VERSION = 'version, at, size, author, file_name, session_id, run_id, seen, links'


class TooManyPlans(ProjectError):
    """The project has `MOST_PLANS` that are not finished."""


class PlanBusy(ProjectError):
    """Runs that work on the plan or hold one of its tasks are not finished: `runs`, as `ProjectPlanDatabase.unfinished` gives them."""

    def __init__(self, plan_id: str, runs: List[dict]):
        super().__init__(plan_id)
        self.id, self.runs = plan_id, runs


class NoProject(ProjectError):
    """The session is in no project, so that its plan can become none's."""


class DiagramsChanged(ProjectError):
    """What the person was shown of the diagrams of the version is not what is there: `diagrams`, the newest version of each that it shows and that is not removed."""

    def __init__(self, diagrams: dict):
        super().__init__(diagrams)
        self.diagrams = diagrams


class OtherApproved(ProjectError):
    """An approval is to be taken back that is of another version than the person was shown: `version`, the one that is approved."""

    def __init__(self, version: int):
        super().__init__(version)
        self.version = version


class NothingToCopy(ProjectError):
    """The session has neither a plan document nor steps."""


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
    made = {name: value for name, value in dict(row).items() if name != 'next_task'}  # the store's own (`project_task_store`)
    version, at, diagrams, tasks = (made.pop(f'approved_{name}') for name in ('version', 'at', 'diagrams', 'tasks'))
    newest = conn.execute('SELECT version, at, size FROM project_plan_versions WHERE plan_id=? ORDER BY version DESC LIMIT 1',
                          (made['id'],)).fetchone()
    return {**made, 'marked': json.loads(made['marked']), 'newest': None if newest is None else dict(newest),
            'approved': None if version is None else {'version': version, 'at': at, 'diagrams': json.loads(diagrams),
                                                      'tasks': json.loads(tasks), 'since': since(conn, made['id'], json.loads(tasks))},
            'tasks': counts(conn, made['id']),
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
        module) with the tasks that changed `since` (`project_task_store.since`), None for none; how many `tasks` it has, `{count, done}`; and how many `sessions` work on it. No text is read."""
        with self._get_conn() as conn:
            return [_plan(conn, row) for row in conn.execute(
                'SELECT * FROM project_plans WHERE project_id=? ORDER BY finished_at IS NOT NULL, number', (project_id,)).fetchall()]

    def plans_told(self, session_id: str, project_id: Optional[str]) -> Optional[dict]:
        """What a run about to be stored is told of the plans of its project that are not finished (`project_words.told_plans`), by their numbers: of the
        project its session is in now, or `project_id` where it makes its session; None where that has none. On the writer, as `ProjectDatabase.collections_told`."""
        with self._get_conn() as conn:
            row = conn.execute('SELECT project_id FROM sessions WHERE id=?', (session_id,)).fetchone()
            rows = conn.execute('SELECT number, name, approved_version FROM project_plans WHERE project_id=? AND finished_at IS NULL ORDER BY number',
                                (row[0] if row is not None else project_id,)).fetchall()
        return told_plans([{'number': each['number'], 'name': quoted(each['name'], PLAN_NAME_BYTES)[0],
                            'approved': each['approved_version'] is not None} for each in rows])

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

    def linked(self, plan_id: str) -> List[str]:
        """The ids of the plans whose `links_to` or `linked_from` (`get`) has this one; none for a plan that is gone."""
        with self._get_conn() as conn:
            row = conn.execute('SELECT * FROM project_plans WHERE id=?', (plan_id,)).fetchone()
            found = self._leads(conn, dict(row)) if row is not None else {}
        return list(dict.fromkeys(each['id'] for rows in found.values() for each in rows))

    def links_changed(self, plan_id: str, version: int) -> List[str]:
        """The ids of the plans, by their numbers, that this version of the plan's document links to and the one before it did not, or the other way round."""
        with self._get_conn() as conn:
            links = {row['version']: {*json.loads(row['links'])} for row in conn.execute(
                'SELECT version, links FROM project_plan_versions WHERE plan_id=? AND version IN (?, ?)', (plan_id, version, version - 1))}
            changed = links.get(version, set()) ^ links.get(version - 1, set())
            return [row[0] for row in conn.execute(
                '''SELECT id FROM project_plans WHERE project_id=(SELECT project_id FROM project_plans WHERE id=?1) AND id<>?1
                    AND number IN (SELECT value FROM json_each(?2)) ORDER BY number''', (plan_id, _text(sorted(changed))))]

    def get(self, plan_id: str) -> Optional[dict]:
        """A plan as `plans` gives it, with `versions`, every one kept, newest first and without their texts, and the plans it links to and
        those that lead to it (`links_to`, `linked_from`); None for none."""
        with self._get_conn() as conn:
            row = conn.execute('SELECT * FROM project_plans WHERE id=?', (plan_id,)).fetchone()
            if row is None:
                return None
            plan = _plan(conn, row)
            return {**plan, 'versions': self._versions(conn, plan_id, 'ORDER BY version DESC'), **self._leads(conn, plan)}

    def at(self, project_id: str, number: Optional[int] = None, name: Optional[str] = None) -> Optional[str]:
        """The id of the plan of the project with this number, or else with this name, case aside; None for none."""
        with self._get_conn() as conn:
            row = conn.execute('''SELECT id FROM project_plans WHERE project_id=?1 AND (number=?2 OR casefold(name)=casefold(?3))
                ORDER BY number=?2 DESC LIMIT 1''', (project_id, number, name)).fetchone()
        return None if row is None else row['id']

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
        if ProjectPlanDatabase._open(conn, project_id) >= MOST_PLANS:
            raise TooManyPlans(project_id)

    @staticmethod
    def _open(conn, project_id: str) -> int:
        return conn.execute('SELECT count(*) FROM project_plans WHERE project_id=? AND finished_at IS NULL', (project_id,)).fetchone()[0]

    def count_told(self, project_id: str) -> int:
        """How many plans of the project are not finished, which are those a run is told of (`plans_told`)."""
        with self._get_conn() as conn:
            return self._open(conn, project_id)

    def check_new(self, project_id: str) -> None:
        """That the project may have one more plan: it is there and active (`project_store.check_open`), and has room (`TooManyPlans`)."""
        with self._get_conn() as conn:
            check_open(conn, project_id)
            self._room(conn, project_id)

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

    def begin(self, project_id: str, name: str, text: str, session_id: str, run_id: str, seen: bool, at: Optional[float] = None) -> tuple:
        """`make` a plan and `write` an agent's text as the first version of its document, in one transaction or nothing; (the plan's id, the version without its text, None
        for no text). What the two refuse."""
        at = time.time() if at is None else at
        with self._get_conn() as conn:
            conn.execute('BEGIN IMMEDIATE')
            try:
                plan_id = self._make(conn, project_id, name, at)
                row, _written, _left = self._write(conn, plan_id, lambda _newest: text, AGENT, session_id, run_id, seen, None, (), at)
            except BaseException:
                conn.rollback()
                raise
            conn.commit()
        return plan_id, row

    def write(self, plan_id: str, make: Callable[[Optional[dict]], str], author: str, session_id: Optional[str] = None,
              run_id: Optional[str] = None, seen: bool = False, file_name: Optional[str] = None, keep: Iterable[int] = (),
              at: Optional[float] = None, kept_text: Optional[int] = None) -> tuple:
        """Write the next version of a plan's document, in one transaction: `make(newest)` is given the newest version, with its `text`
        ('' for one that cleared it), or None for none, and gives the next one's text; what it raises is raised. So of two that change one
        passage, the second is given what the first wrote. A text over the bound raises `DocumentTooLarge`, and a finished plan refuses an agent's
        (`PlanFinished`): nothing is written. Those older than the newest `MOST_DOCUMENT_VERSIONS` are removed, but none whose number is in `keep`, and
        never the approved one; `keep` is gone through in that transaction, and only where one would be removed. The text the newest one has makes no version, and neither does no text where there is no document. `kept_text` is the revision
        of the text that was not saved and is this one (`project_text_store`): it is taken away, one kept since stays. Returns (the version, without
        its text, None for none; whether it was written now; the tasks it left without their section, `project_task_store.left_without`)."""
        with self._get_conn() as conn:
            conn.execute('BEGIN IMMEDIATE')
            try:
                found = self._write(conn, plan_id, make, author, session_id, run_id, seen, file_name, keep,
                                    time.time() if at is None else at)
                if kept_text is not None:
                    take_away(conn, plan_id, kept_text)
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
            return None if newest is None else {key: value for key, value in newest.items() if key != 'text'}, False, []
        row = {'version': newest['version'] + 1 if newest is not None else 1, 'at': at, 'size': size, 'author': author,
               'file_name': file_name, 'session_id': session_id, 'run_id': run_id, 'seen': seen,
               'links': sorted({link.number for link in links(text)})}
        conn.execute(f'INSERT INTO project_plan_versions(plan_id, text, {_VERSION}) VALUES (?,?,?,?,?,?,?,?,?,?,?)',
                     (plan_id, text, *{**row, 'links': _text(row['links'])}.values()))
        numbers = [each[0] for each in conn.execute('SELECT version FROM project_plan_versions WHERE plan_id=? ORDER BY version', (plan_id,))]
        old = {*numbers[:-MOST_DOCUMENT_VERSIONS]} - {plan['approved_version']}
        if old:  # asked for only now, in this transaction: it may cost a look at the logs of runs
            conn.executemany('DELETE FROM project_plan_versions WHERE plan_id=? AND version=?',
                             [(plan_id, number) for number in sorted(old.difference(keep))])
        conn.execute('UPDATE project_plans SET updated_at=? WHERE id=?', (at, plan_id))
        return row, True, left_without(conn, plan_id, newest['text'] if newest is not None else None, text)

    def copy(self, session_id: str, name: str, read: Callable[[], tuple], drawn: Callable[[Collection[str]], List[dict]],
             choices: Mapping[str, Optional[str]] = {}, at: Optional[float] = None) -> tuple:
        """Make a plan of a session's own, in the project the session is in, under a name that was checked, all of it in one transaction or nothing:
        `read()` gives, in that transaction, (the session's plan document as `RunDatabase.plan_document` does, None for none; its steps, each (its text, its
        status as a task's)). The document is its first version, `COPIED`, the steps its tasks (`project_task_store.copy_steps`), and the
        session works on it from then on. The session's own named diagrams that the document shows, which `drawn(names)` gives in that transaction, become the project's, and `choices` says
        what becomes of a name the project has (`project_diagram_store.copy_named`). The session's own plan and its diagrams stay as they are, and so does its approval, which is not this plan's.
        Returns (the plan's id; that of the plan the session worked on, None for none; the names of the project's diagrams written). `SessionGone`, `NoProject`, `NothingToCopy`, and what
        `make`, `write`, `copy_named` and `copy_steps` refuse."""
        at = time.time() if at is None else at
        with self._get_conn() as conn:
            conn.execute('BEGIN IMMEDIATE')
            session = conn.execute('SELECT project_id, plan_id FROM sessions WHERE id=?', (session_id,)).fetchone()
            if session is None:
                raise SessionGone(session_id)
            if session['project_id'] is None:
                raise NoProject(session_id)
            document, steps = read()
            if document is None and not steps:
                raise NothingToCopy(session_id)
            plan_id = self._make(conn, session['project_id'], name, at)
            diagrams: List[str] = []
            if document is not None:
                text, diagrams = copy_named(conn, session['project_id'], session_id, document['text'], drawn, choices, at)
                self._write(conn, plan_id, lambda _newest: text, COPIED, session_id, document['run_id'], False, None, (), at)
            copy_steps(conn, plan_id, steps, Who(COPIED, session_id, None, at))
            conn.execute('UPDATE sessions SET plan_id=?, plan_sent=?, plan_purpose=?, plan_task=?, plan_may_change=? WHERE id=?', (plan_id, AUTOMATIC, *Work(), session_id))
            conn.commit()
        return plan_id, session['plan_id'], diagrams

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

    def approve(self, plan_id: str, version: int, diagrams: Mapping[str, int] = {}, at: Optional[float] = None) -> None:
        """Keep the person's approval of a version in place of the one there was, with the revision of each task there is and `diagrams`, the version of each of the project's diagrams
        its text shows, by name, as the person was shown them. In this transaction each is the newest that is not removed, or the one this plan's approval of the same version names, which is
        what that is shown with; a name of neither is not given. One that is otherwise, or left out, is `DiagramsChanged`: nothing is written. What is given of a name the text does not show is not looked at.
        `PlanGone`, `VersionGone` and `VersionEmpty`."""
        with self._get_conn() as conn:
            conn.execute('BEGIN IMMEDIATE')
            plan = self._row(conn, plan_id)
            found = conn.execute('SELECT size, text FROM project_plan_versions WHERE plan_id=? AND version=?', (plan_id, version)).fetchone()
            if found is None:
                raise VersionGone(version)
            if not found[0]:
                raise VersionEmpty(version)
            shown = {block.source for block in named_blocks(found[1])}
            newest = newest_of(conn, plan['project_id'], shown)
            held = json.loads(plan['approved_diagrams']) if plan['approved_version'] == version else {}
            given = {name: number for name, number in diagrams.items() if name in shown}
            if {*given} != {*newest, *held} or any(number not in (newest.get(name), held.get(name)) for name, number in given.items()):
                raise DiagramsChanged(newest)
            conn.execute('UPDATE project_plans SET approved_version=?, approved_at=?, approved_diagrams=?, approved_tasks=? WHERE id=?',
                         (version, time.time() if at is None else at, _text(given), _text(revisions(conn, plan_id)), plan_id))
            conn.commit()

    def take_back(self, plan_id: str, version: Optional[int] = None) -> bool:
        """Take the approval back, with `version` only where no other one is approved; whether there was one. `PlanGone`, and `OtherApproved`: nothing is written."""
        with self._get_conn() as conn:
            conn.execute('BEGIN IMMEDIATE')
            approved = self._row(conn, plan_id)['approved_version']
            if version is not None and approved not in (None, version):
                raise OtherApproved(approved)
            conn.execute("UPDATE project_plans SET approved_version=NULL, approved_at=NULL, approved_diagrams='{}', approved_tasks='{}' "
                         'WHERE id=?', (plan_id,))
            conn.commit()
        return approved is not None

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
        """The runs that work on the plan or hold one of its tasks and are not finished, whatever their sessions work on now, as `ProjectDatabase.unfinished` gives a project's."""
        with self._get_conn() as conn:
            return unfinished(conn, _USES, plan_id)

    def delete(self, plan_id: str) -> bool:
        """Delete a plan with its versions and its tasks; whether there was one. The sessions, drafts and runs that worked on it work on none, and the links to it
        stay as they are written. `PlanBusy` where a run that works on it, holds one of its tasks or waits for the answer to a change of it is not finished, looked for in the transaction that deletes, so
        that none begins in between: nothing is written."""
        with self._get_conn() as conn:
            conn.execute('BEGIN IMMEDIATE')
            runs = unfinished(conn, f'{_USES} OR {_ASKED}', plan_id)
            if runs:
                raise PlanBusy(plan_id, runs)
            deleted = conn.execute('DELETE FROM project_plans WHERE id=?', (plan_id,)).rowcount > 0
            conn.commit()
        return deleted


__all__ = ['AGENT', 'AUTHORS', 'COPIED', 'DiagramsChanged', 'DocumentTooLarge', 'FILE', 'MIGRATION', 'MOST_PLANS', 'NameTaken', 'NoProject', 'NothingToCopy', 'OtherApproved', 'PERSON',
           'PlanBusy', 'PlanFinished', 'ProjectPlanDatabase', 'SessionGone', 'TooManyPlans', 'VersionEmpty', 'VersionGone']
