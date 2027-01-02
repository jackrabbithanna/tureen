"""The named diagrams of a project (step 25, WP-468): each a name with its versions, which the project's plans show by it. No widgets, and nothing
of the engine. They are the project's, not a session's (`diagram_store`), and go with it alone.

**A diagram** has an id and a name of the same form as a session's (`diagram_store.is_name`), which no other of the project has. Both are its own until the
project is deleted, also while it is removed. `made_in` is the run whose agent made it: the one that drew its first version, or the first after an agent
removed it. It is none where the person removed it, also for what is drawn after that, where a person's copy brought it, and once that run is deleted: so a yes for what a run
makes never brings back what the person took away.

**A version** is numbered from 1 in its diagram, a number never used again. `author` says who wrote it: `AGENT`, in the run `run_id` of the session
`session_id`, and there its sub-agent `agent_id`, `agent_name` (both none for the run's first agent); `COPIED` from that session's diagram; or `PERSON`, who removes
one and draws none. Once the session or the run is deleted the version stays and says no more whose it was: the marks are empty, and a trigger empties the
sub-agent's with the run's. It is not superseded by a turn made again. `seen` says that the person saw it on a card before it was written.

**A version with no source** is one that removed the diagram, with the title it had: while it is the newest the project has no diagram of the name, and the
next one drawn goes on from its number. So a name and a number say one version for good, which is how the approval of a plan names those it shows
(`project_plan_store`, `approved_diagrams`).

**The bounds** are a session's: `MOST_BYTES` and `MOST_CHARACTERS` of a source, `MOST_DIAGRAMS` that are not removed. The newest `MOST_VERSIONS` of each
are kept, and besides them, whatever their age, those the approval of any plan of the project names, looked up as a version would be removed and in
that transaction, and those a caller names as in use.

Callers write on the writer thread."""
import json
import time
import uuid
from functools import partial
from typing import Any, Callable, Collection, Dict, Iterable, List, Mapping, Optional, Tuple

from .diagram_store import MOST_BYTES, MOST_CHARACTERS, MOST_DIAGRAMS, MOST_VERSIONS, SourceTooLong, is_name
from .markdown_syntax import named_anew, named_blocks
from .project_store import ProjectError, check_open, diagrams_there
from .project_task_store import AGENT, COPIED, PERSON
from .store_common import Repository

# Version 71.
MIGRATION = '''
CREATE TABLE project_diagrams(
    id TEXT PRIMARY KEY,
    project_id TEXT NOT NULL REFERENCES projects(id) ON DELETE CASCADE,
    name TEXT NOT NULL,
    made_in TEXT REFERENCES runs(id) ON DELETE SET NULL,
    UNIQUE(project_id, name));
CREATE INDEX project_diagrams_run ON project_diagrams(made_in) WHERE made_in IS NOT NULL;
CREATE TABLE project_diagram_versions(
    diagram_id TEXT NOT NULL REFERENCES project_diagrams(id) ON DELETE CASCADE,
    version INTEGER NOT NULL,
    at REAL NOT NULL,
    title TEXT NOT NULL,
    size INTEGER NOT NULL,
    author TEXT NOT NULL CHECK(author IN ('agent', 'person', 'copied')),
    session_id TEXT REFERENCES sessions(id) ON DELETE SET NULL,
    run_id TEXT REFERENCES runs(id) ON DELETE SET NULL,
    agent_id TEXT,
    agent_name TEXT,
    seen INTEGER NOT NULL DEFAULT 0,
    source TEXT NOT NULL,
    PRIMARY KEY(diagram_id, version));
CREATE INDEX project_diagram_versions_session ON project_diagram_versions(session_id) WHERE session_id IS NOT NULL;
CREATE INDEX project_diagram_versions_run ON project_diagram_versions(run_id) WHERE run_id IS NOT NULL;
CREATE TRIGGER project_diagram_versions_run_gone AFTER UPDATE OF run_id ON project_diagram_versions
WHEN NEW.run_id IS NULL AND (NEW.agent_id IS NOT NULL OR NEW.agent_name IS NOT NULL) BEGIN
    UPDATE project_diagram_versions SET agent_id=NULL, agent_name=NULL WHERE diagram_id=NEW.diagram_id AND version=NEW.version;
END;
'''
_VERSION = 'version, at, title, size, author, session_id, run_id, agent_id, agent_name, seen'


class TooManyDiagrams(ProjectError):
    """The project would hold more than `MOST_DIAGRAMS` that are not removed."""


class NoDiagramName(ProjectError):
    """A name is not of the form a diagram's has: in a copy, the one given for the diagram `name`, else None."""

    def __init__(self, given: str, name: Optional[str] = None):
        super().__init__(given)
        self.name = name


class DiagramsTaken(ProjectError):
    """The project has diagrams of these `names`, which a copy would bring, and nobody said what is to become of each."""

    def __init__(self, names: List[str]):
        super().__init__(names)
        self.names = names


class NewNameTaken(ProjectError):
    """The `new` name for the diagram `name` of a copy is another's: of the project, or in the text that is copied."""

    def __init__(self, name: str, new: str):
        super().__init__(name, new)
        self.name, self.new = name, new


class NotInProject(ProjectError):
    """The project's own diagram `name`, which a copy was to show, is not there."""

    def __init__(self, name: str):
        super().__init__(name)
        self.name = name


def _named(conn, project_id: str, name: str) -> Any:
    return conn.execute('SELECT * FROM project_diagrams WHERE project_id=? AND name=?', (project_id, name)).fetchone()


def _versions(conn, diagram: Any, where: str = 'ORDER BY version DESC', values: tuple = (), source: bool = False) -> List[dict]:
    """Versions of a diagram, given its row, each with the diagram's own columns."""
    return [{**dict(diagram), **dict(row), 'seen': bool(row['seen'])} for row in conn.execute(
        f"SELECT {_VERSION}{', source' if source else ''} FROM project_diagram_versions WHERE diagram_id=? {where}", (diagram['id'], *values))]


def _newest(conn, diagram: Any, source: bool = True) -> dict:
    return _versions(conn, diagram, 'ORDER BY version DESC LIMIT 1', source=source)[0]


def newest_of(conn, project_id: str, names: Collection[str]) -> Dict[str, int]:
    """In a caller's transaction: the number of the newest version of each diagram of these names the project has and that is not removed."""
    found = {}
    for diagram in conn.execute('SELECT * FROM project_diagrams WHERE project_id=? ORDER BY name', (project_id,)).fetchall():
        newest = _newest(conn, diagram, source=False) if diagram['name'] in names else None
        if newest is not None and newest['size']:
            found[diagram['name']] = newest['version']
    return found


def _approved(conn, project_id: str, name: str) -> set:
    """The versions of a diagram that the approvals of the project's plans name."""
    return {row[0] for row in conn.execute('''SELECT shown.value FROM project_plans p, json_each(p.approved_diagrams) shown
        WHERE p.project_id=? AND p.approved_version IS NOT NULL AND shown.key=?''', (project_id, name))}


def _write(conn, project_id: str, name: str, make: Callable[[Optional[dict]], Tuple[str, str]], author: str, session_id: Optional[str],
           run_id: Optional[str], agent_id: Optional[str], agent_name: Optional[str], seen: bool, keep: Iterable[int], at: float) -> tuple:
    """`ProjectDiagramDatabase.write`, in a caller's transaction."""
    if not is_name(name):
        raise NoDiagramName(name)
    diagram = _named(conn, project_id, name)
    newest = None if diagram is None else _newest(conn, diagram)
    there = newest if newest is not None and newest['size'] else None
    title, source = make(newest)
    size = len(source.encode('utf-8'))
    if len(source) > MOST_CHARACTERS or size > MOST_BYTES:
        raise SourceTooLong(len(source), size)
    if there is None and not source or there is not None and (there['title'], there['source']) == (title, source):
        return None if newest is None else {key: value for key, value in newest.items() if key != 'source'}, False
    if there is None:
        made_in = run_id if author == AGENT and (newest is None or newest['author'] != PERSON) else None
        check_open(conn, project_id)
        if diagrams_there(conn, project_id) >= MOST_DIAGRAMS:
            raise TooManyDiagrams(project_id)
        if diagram is None:
            conn.execute('INSERT INTO project_diagrams(id, project_id, name, made_in) VALUES (?,?,?,?)', (str(uuid.uuid4()), project_id, name, made_in))
        else:
            conn.execute('UPDATE project_diagrams SET made_in=? WHERE id=?', (made_in, diagram['id']))
        diagram = _named(conn, project_id, name)
    elif author == PERSON:  # who only removes
        conn.execute('UPDATE project_diagrams SET made_in=NULL WHERE id=?', (diagram['id'],))
        diagram = _named(conn, project_id, name)
    row = {'version': newest['version'] + 1 if newest is not None else 1, 'at': at, 'title': title, 'size': size, 'author': author,
           'session_id': session_id, 'run_id': run_id, 'agent_id': agent_id, 'agent_name': agent_name, 'seen': seen}
    conn.execute(f'INSERT INTO project_diagram_versions(diagram_id, source, {_VERSION}) VALUES (?,?,?,?,?,?,?,?,?,?,?,?)',
                 (diagram['id'], source, *row.values()))
    numbers = [each[0] for each in conn.execute('SELECT version FROM project_diagram_versions WHERE diagram_id=? ORDER BY version', (diagram['id'],))]
    old = {*numbers[:-MOST_VERSIONS]}
    if old:
        old -= _approved(conn, project_id, name)
    if old:  # what is in use is asked for only now, in this transaction, as a plan's is
        conn.executemany('DELETE FROM project_diagram_versions WHERE diagram_id=? AND version=?',
                         [(diagram['id'], number) for number in sorted(old.difference(keep))])
    return {**dict(diagram), **row}, True


def _as_drawn(found: dict, _newest: Optional[dict]) -> Tuple[str, str]:
    return found['title'], found['source']


def copy_named(conn, project_id: str, session_id: str, text: str, drawn: Callable[[Collection[str]], List[dict]], choices: Mapping[str, Optional[str]],
               at: float) -> Tuple[str, List[str]]:
    """In the transaction that copies a session's plan (`ProjectPlanDatabase.copy`): make those of the session's diagrams that its document `text` shows the project's,
    each at its newest version. `drawn(names)` gives them, in that transaction (`NamedDiagramDatabase.among`). Of a name that the project has, `choices` says what becomes:
    another name, which is then put into the text, or None for the project's own, which the text shows from then on. It may give another name to any. A name the session has no diagram of
    stays as it is, and what `choices` says of one is not looked at. A diagram the project removed has no name taken. Returns (the text; the names written). All is looked at before anything is
    written: `DiagramsTaken`, `NotInProject`, `NoDiagramName`, `NewNameTaken` and `TooManyDiagrams`. Of two that would have one name, the refusal is of the one that was given it."""
    shown = list(dict.fromkeys(block.source for block in named_blocks(text)))
    brought = {each['name']: each for each in drawn(set(shown))} if shown else {}
    there = newest_of(conn, project_id, {*brought, *(new for new in choices.values() if new is not None)})
    unsaid = [name for name in shown if name in brought and name in there and name not in choices]
    if unsaid:
        raise DiagramsTaken(unsaid)
    chosen = {name: choices.get(name, name) for name in shown if name in brought}
    # Those that keep their name come first, and so does a block that names none: it would show what came to have its name.
    used = {name for name in shown if chosen.get(name, name) == name}
    names: Dict[str, str] = {}
    for name, new in chosen.items():
        if new is None:
            if name not in there:
                raise NotInProject(name)
            continue
        if not is_name(new):
            raise NoDiagramName(new, name)
        if new in there or new != name and new in used:
            raise NewNameTaken(name, new)
        used.add(new)
        names[name] = new
    if diagrams_there(conn, project_id) + len(names) > MOST_DIAGRAMS:
        raise TooManyDiagrams(project_id)
    for name, new in names.items():
        found = brought[name]
        _write(conn, project_id, new, partial(_as_drawn, found), COPIED, session_id, found['run_id'], None, None, False, (), at)
    return named_anew(text, {name: new for name, new in names.items() if new != name}), list(names.values())


class ProjectDiagramDatabase(Repository):
    """The tables `project_diagrams` and `project_diagram_versions`. A version is given as a row with its diagram's `id`, `project_id`, `name` and `made_in`."""

    def write(self, project_id: str, name: str, make: Callable[[Optional[dict]], Tuple[str, str]], session_id: str, run_id: str, agent_id: Optional[str] = None,
              agent_name: Optional[str] = None, seen: bool = False, keep: Iterable[int] = (), at: Optional[float] = None) -> tuple:
        """Write an agent's next version of the project's diagram `name`, in one transaction: `make(newest)` is given the newest version with its `source`, `size` 0 and ''
        for one that removed the diagram, or None where there never was one, and gives (title, source); what it raises is raised. So of two that change one passage, the second is given what
        the first wrote, and one that did not see a removal is told of it. An empty source removes the diagram. The title and source the newest one has make no version, and neither does no source where there is
        none. Those older than the newest `MOST_VERSIONS` are removed, but none an approval names and none whose number is in `keep`, which is gone through in that
        transaction and only where one would be removed. Returns (the version, without its source, None for none; whether it was written now).
        `NoDiagramName`, `SourceTooLong`, and for one that is made `TooManyDiagrams`, `ProjectGone` and `ProjectArchived`: nothing is written."""
        with self._get_conn() as conn:
            conn.execute('BEGIN IMMEDIATE')
            found = _write(conn, project_id, name, make, AGENT, session_id, run_id, agent_id, agent_name, seen, keep, time.time() if at is None else at)
            conn.commit()
        return found

    def check_new(self, project_id: str) -> None:
        """That the project may have one more diagram: it is there and active (`project_store.check_open`), and has room (`TooManyDiagrams`). `write` looks again."""
        with self._get_conn() as conn:
            check_open(conn, project_id)
            if diagrams_there(conn, project_id) >= MOST_DIAGRAMS:
                raise TooManyDiagrams(project_id)

    def made_by(self, run_id: str) -> int:
        """How many diagrams count as made by a run (`made_in`), those an agent removed since among them."""
        with self._get_conn() as conn:
            return conn.execute('SELECT count(*) FROM project_diagrams WHERE made_in=?', (run_id,)).fetchone()[0]

    def remove(self, diagram_id: str, keep: Iterable[int] = (), at: Optional[float] = None) -> Optional[dict]:
        """Remove a diagram, the person's doing, in one transaction: the version that says so, which has no source, and from then on no run made it (`made_in`); None where it is not
        there or was removed already. The versions kept and `keep` are `write`'s."""
        with self._get_conn() as conn:
            conn.execute('BEGIN IMMEDIATE')
            diagram = conn.execute('SELECT * FROM project_diagrams WHERE id=?', (diagram_id,)).fetchone()
            if diagram is None:
                return None
            row, written = _write(conn, diagram['project_id'], diagram['name'], lambda newest: (newest['title'] if newest is not None else '', ''), PERSON,
                                  None, None, None, None, False, keep, time.time() if at is None else at)
            conn.commit()
        return row if written else None

    def listed(self, project_id: str) -> List[dict]:
        """The project's diagrams that are not removed, by name: each its newest version, and `versions`, every one kept, newest first; no source is read."""
        with self._get_conn() as conn:
            found = [_versions(conn, diagram) for diagram in conn.execute(
                'SELECT * FROM project_diagrams WHERE project_id=? ORDER BY name', (project_id,)).fetchall()]
        return [{**versions[0], 'versions': versions} for versions in found if versions[0]['size']]

    def newest(self, project_id: str, names: Collection[str]) -> Dict[str, int]:
        """The number of the newest version of each diagram of these names that the project has (`newest_of`)."""
        with self._get_conn() as conn:
            return newest_of(conn, project_id, names)

    def names(self, project_id: str) -> List[str]:
        """The names of the project's diagrams that are not removed."""
        return [found['name'] for found in self.listed(project_id)]

    def get(self, diagram: Mapping[str, str], version: Optional[int] = None) -> Tuple[Optional[dict], List[dict]]:
        """Of a diagram, by its `id` or by its `projectId` and `name`: (its newest version with its `source`, None where it was removed, or the one numbered `version`, None
        where that is not kept; every version kept, newest first and without the sources); (None, []) for none."""
        with self._get_conn() as conn:
            row = conn.execute('SELECT * FROM project_diagrams WHERE id=?', (diagram['id'],)).fetchone() if 'id' in diagram else \
                _named(conn, diagram['projectId'], diagram['name'])
            if row is None:
                return None, []
            found = _newest(conn, row) if version is None else next(iter(_versions(conn, row, 'AND version=?', (version,), True)), None)
            return (None if found is not None and version is None and not found['size'] else found), _versions(conn, row)

    def shown_by(self, project_id: str) -> Dict[str, List[dict]]:
        """By the name of each diagram that plans of the project show, in the newest version of their document or in the approved one: those plans, by number, each its `id`,
        `number` and `name`, and `approved`, the version of the diagram its approval names, None for none."""
        found: Dict[str, List[dict]] = {}
        plans: Dict[str, Tuple[dict, dict, set]] = {}
        with self._get_conn() as conn:
            for row in conn.execute('''SELECT p.id, p.number, p.name, p.approved_diagrams, v.text FROM project_plans p JOIN project_plan_versions v ON v.plan_id=p.id
                    WHERE p.project_id=? AND (v.version=p.approved_version OR v.version=(SELECT max(version) FROM project_plan_versions WHERE plan_id=p.id))
                      AND v.text LIKE '%diagram%' ORDER BY p.number''', (project_id,)):
                _plan, _approved_, names = plans.setdefault(row['id'], ({key: row[key] for key in ('id', 'number', 'name')}, json.loads(row['approved_diagrams']), set()))
                names.update(block.source for block in named_blocks(row['text']))
        for plan, approved, names in plans.values():
            for name in names:
                found.setdefault(name, []).append({**plan, 'approved': approved.get(name)})
        return found


__all__ = ['AGENT', 'COPIED', 'DiagramsTaken', 'MIGRATION', 'MOST_DIAGRAMS', 'MOST_VERSIONS', 'NewNameTaken', 'NoDiagramName', 'NotInProject', 'PERSON',
           'ProjectDiagramDatabase', 'SourceTooLong', 'TooManyDiagrams', 'copy_named', 'newest_of']
