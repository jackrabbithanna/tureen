"""A session's named diagrams (step 20, WP-401): every version an agent drew with `draw_diagram` (`agent.draw_diagram`), kept
as the plan document's are (`run_store`, WP-330). No widgets, and nothing of the engine. A project's are `project_diagram_store`'s, which
has the form of a name (`is_name`) and the bounds from here.

A version is of one name of one session, numbered from 1 in its name, a number never used again, and is kept with the run
that wrote it: `agent_id` and `agent_name` say which sub-agent of the run did, both NULL for its first agent. It is
superseded where that run holds none of the session's current messages (its turn was edited or made again): kept, and not the
diagram's newest. A version with no source is one that removed the diagram: while it is the newest the session has no diagram
of the name, whose next version goes on from its number. It keeps the title the diagram had.

At most `MOST_BYTES` and `MOST_CHARACTERS` of one source, `MOST_VERSIONS` of one name, the oldest removed as a newer is
written, and `MOST_DIAGRAMS` that are not removed in a session. Callers write on the writer thread."""
import re
import time
from typing import Any, Callable, Container, Iterable, List, Optional

from .diagrams.settings import SOURCE_LIMIT
from .store_common import Repository

MOST_CHARACTERS = SOURCE_LIMIT
MOST_BYTES = 64 * 1024
MOST_VERSIONS = 50
MOST_DIAGRAMS = 50
NAME_MOST = 64
_NAME = re.compile(r'[a-z][a-z0-9-]*')
MIGRATION = '''
CREATE TABLE named_diagrams(
    session_id TEXT NOT NULL REFERENCES sessions(id) ON DELETE CASCADE,
    name TEXT NOT NULL,
    version INTEGER NOT NULL,
    run_id TEXT NOT NULL REFERENCES runs(id) ON DELETE CASCADE,
    agent_id TEXT,
    agent_name TEXT,
    at REAL NOT NULL,
    title TEXT NOT NULL,
    size INTEGER NOT NULL,
    source TEXT NOT NULL,
    PRIMARY KEY(session_id, name, version));
CREATE INDEX named_diagrams_run ON named_diagrams(run_id);
'''


def is_name(name: Any) -> bool:
    """Whether a value has the form of a diagram's name."""
    return isinstance(name, str) and len(name) <= NAME_MOST and _NAME.fullmatch(name) is not None


class SourceTooLong(ValueError):
    """A source over `MOST_CHARACTERS` or `MOST_BYTES`: its `characters` and its `size` in bytes."""

    def __init__(self, characters: int, size: int):
        super().__init__(characters, size)
        self.characters, self.size = characters, size


class TooManyDiagrams(ValueError):
    """The session holds `MOST_DIAGRAMS` that are not removed."""


class NamedDiagramDatabase(Repository):
    _ROWS = '''SELECT name, version, run_id, agent_id, agent_name, at, title, size, {source}run_id NOT IN (
        SELECT run_id FROM messages WHERE session_id=? AND is_current) AS superseded
        FROM named_diagrams WHERE session_id=? {where}'''

    def _rows(self, conn, session_id: str, where: str = '', values: tuple = (), source: bool = False) -> List[dict]:
        rows = conn.execute(self._ROWS.format(source='source, ' if source else '', where=where),
                            (session_id, session_id, *values)).fetchall()
        return [dict(row, superseded=bool(row['superseded'])) for row in rows]

    def _current(self, conn, session_id: str, name: str) -> Optional[dict]:
        # The versions newest first without their sources, then the one's alone.
        found = next((row for row in self._rows(conn, session_id, 'AND name=? ORDER BY version DESC', (name,))
                      if not row['superseded']), None)
        return self._rows(conn, session_id, 'AND name=? AND version=?', (name, found['version']), True)[0] \
            if found and found['size'] else None

    def write(self, session_id: str, run_id: str, name: str, make: Callable[[Optional[dict]], tuple],
              agent_id: Optional[str] = None, agent_name: Optional[str] = None, keep: Iterable[int] = (),
              at: Optional[float] = None) -> tuple:
        """Write the next version of the session's diagram `name`, by its run `run_id` and that run's sub-agent `agent_id`
        (None: its first agent), in one transaction: `make(newest)` is given the newest version that is not superseded, as
        `get` gives it (None where there is none, or it was removed), and gives (title, source); what it raises is raised.
        `SourceTooLong`, or `TooManyDiagrams` for a new one: nothing is written. The oldest versions past `MOST_VERSIONS`
        are removed, but none whose number is in `keep`. The title and source the newest one has, which this run wrote, make
        no version. Returns (the version, without its source; whether it was written now)."""
        with self._get_conn() as conn:
            conn.execute('BEGIN IMMEDIATE')
            try:
                newest = self._current(conn, session_id, name)
                title, source = make(newest)
                size = len(source.encode('utf-8'))
                if len(source) > MOST_CHARACTERS or size > MOST_BYTES:
                    raise SourceTooLong(len(source), size)
                if newest is not None and (newest['title'], newest['source'], newest['run_id']) == (title, source, run_id):
                    conn.rollback()
                    return {key: value for key, value in newest.items() if key != 'source'}, False
                if newest is None and source and len(self._listed(conn, session_id)) >= MOST_DIAGRAMS:
                    raise TooManyDiagrams(session_id)
                numbers = [row[0] for row in conn.execute(
                    'SELECT version FROM named_diagrams WHERE session_id=? AND name=? ORDER BY version', (session_id, name))]
                row = {'name': name, 'version': (numbers[-1] if numbers else 0) + 1, 'run_id': run_id, 'agent_id': agent_id,
                       'agent_name': agent_name, 'at': time.time() if at is None else at, 'title': title, 'size': size}
                conn.execute('INSERT INTO named_diagrams(name, version, run_id, agent_id, agent_name, at, title, size, '
                             'session_id, source) VALUES (?,?,?,?,?,?,?,?,?,?)', (*row.values(), session_id, source))
                held = set(keep)
                over = len(numbers) + 1 - MOST_VERSIONS
                removed = [number for number in numbers if number not in held][:max(over, 0)]
                conn.executemany('DELETE FROM named_diagrams WHERE session_id=? AND name=? AND version=?',
                                 [(session_id, name, number) for number in removed])
            except BaseException:
                conn.rollback()
                raise
            conn.commit()
        return {**row, 'superseded': False}, True

    def _listed(self, conn, session_id: str) -> List[dict]:
        versions: dict = {}
        for row in self._rows(conn, session_id, 'ORDER BY version DESC'):
            versions.setdefault(row['name'], []).append(row)
        found = []
        for rows in versions.values():
            newest: Any = next((row for row in rows if not row['superseded']), None)
            if newest is not None and newest['size']:
                found.append({**newest, 'versions': rows})
        return sorted(found, key=lambda one: (-one['at'], one['name']))

    def listed(self, session_id: str) -> List[dict]:
        """The session's diagrams that are not removed, the one written last first: each its newest version without its
        source, and `versions`, every one kept, newest first, as rows of the same form."""
        with self._get_conn() as conn:
            return self._listed(conn, session_id)

    def get(self, session_id: str, name: str, version: Optional[int] = None) -> Optional[dict]:
        """A diagram's newest version that is not superseded, with its `source`, or the one numbered `version`, superseded or
        not; None for none, and with no number for a diagram that was removed."""
        with self._get_conn() as conn:
            if version is None:
                return self._current(conn, session_id, name)
            return next(iter(self._rows(conn, session_id, 'AND name=? AND version=?', (name, version), True)), None)

    def among(self, session_id: str, names: Container[str]) -> List[dict]:
        """Those of these names the session has and did not remove, each its newest version as `get` gives it."""
        with self._get_conn() as conn:
            return [found for row in self._listed(conn, session_id) if row['name'] in names
                    and (found := self._current(conn, session_id, row['name'])) is not None]

    def versions(self, session_id: str, name: str) -> List[dict]:
        """Every version kept of a name, removed or not, newest first, without the sources."""
        with self._get_conn() as conn:
            return self._rows(conn, session_id, 'AND name=? ORDER BY version DESC', (name,))


__all__ = ['MIGRATION', 'MOST_BYTES', 'MOST_CHARACTERS', 'MOST_DIAGRAMS', 'MOST_VERSIONS', 'NAME_MOST', 'NamedDiagramDatabase',
           'SourceTooLong', 'TooManyDiagrams', 'is_name']
