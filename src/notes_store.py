"""The notes an agent keeps between sessions (step 17, WP-374; `tools.memory`, `agent.notes`): one row each, for one place.
No widgets, and nothing of the engine.

**A place** (`Place`) is one of three: everywhere (`EVERYWHERE`), a granted folder by its real path (`in_folder`), or a project a
person made by its id (`in_project`, step 23, WP-438). In the table, everywhere has neither `folder` nor `project_id`, and no row may
have both. So a row with no folder may be a project's: every statement that asks for a place's notes asks by both columns
(`_OF_PLACE`), and nothing here takes a folder alone. Deleting a project deletes its notes, by the table, and none becomes one for
everywhere.

`id` is a number no later note is given again. `words` are one line. `author` says who wrote it as it stands: `person`, or
`agent`, with the `agent`'s name (NULL for one with none) and the `session_id` and `run_id` it wrote it in, which are kept
as they were: a session or a run may be deleted, and its notes stay. `made_at` and `changed_at` are when it was first
written and when its words last were, and the order of a list is by the latter, the newest first.

At most `MOST` for a place: one more is refused (`TooMany`), never an old one dropped. What
words a note may hold is `tools.memory`'s to say; that a place's notes reach no run elsewhere, the callers', who ask
for a folder's by its path as it is, never by what holds it or lies in it; `every` is the person's own page's and command's
(`engine.notes`, WP-375). Callers write on the writer thread. `changed` is told, there, once a note was kept, changed, moved
or forgotten, whoever did it: the engine's, which tells the windows."""
import time
from dataclasses import dataclass
from typing import Any, Callable, Optional

from .store_common import Repository

PERSON, AGENT = 'person', 'agent'
# The most characters of one note, and the most notes of one place.
CHARACTERS = 500
MOST = 200
MIGRATION = f'''
CREATE TABLE notes (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    words TEXT NOT NULL CHECK(length(words) BETWEEN 1 AND {CHARACTERS}),
    folder TEXT,
    author TEXT NOT NULL CHECK(author IN ('person', 'agent')),
    agent TEXT, session_id TEXT, run_id TEXT,
    made_at REAL NOT NULL, changed_at REAL NOT NULL
);
CREATE INDEX notes_folder ON notes(folder, changed_at);
'''
# Version 59: a note may be a project's. The notes there are keep their places, their ids and their times.
PROJECT_MIGRATION = '''
ALTER TABLE notes ADD COLUMN project_id TEXT REFERENCES projects(id) ON DELETE CASCADE
    CHECK(project_id IS NULL OR folder IS NULL);
CREATE INDEX notes_project ON notes(project_id, changed_at);
'''
# The highest id a row may have.
_LAST = 2 ** 63 - 1
# The notes of one place, by both columns (`Place.columns`).
_OF_PLACE = 'folder IS ? AND project_id IS ?'


@dataclass(frozen=True)
class Place:
    """Where a note belongs (see the module): `EVERYWHERE`, or made by `in_folder` or `in_project`. ValueError for any other, one
    that names no folder or no project among them, so that none is taken for everywhere."""
    folder: Optional[str]
    project_id: Optional[str]
    everywhere: bool = False

    def __post_init__(self) -> None:
        named = [name for name in (self.folder, self.project_id) if name is not None]
        if len(named) != (0 if self.everywhere else 1) or not all(isinstance(name, str) and name for name in named):
            raise ValueError('A note belongs to one folder, to one project or everywhere')

    @property
    def columns(self) -> tuple:
        """What `_OF_PLACE` is given, and what a row of the place has in `folder` and `project_id`."""
        return self.folder, self.project_id


EVERYWHERE = Place(None, None, everywhere=True)


def in_folder(path: str) -> Place:
    return Place(path, None)


def in_project(project_id: str) -> Place:
    return Place(None, project_id)


def place_of(row: Any) -> Place:
    """The place of a note's row."""
    folder, project_id = row['folder'], row['project_id']
    return Place(folder, project_id, everywhere=folder is None and project_id is None)


class TooMany(ValueError):
    """The place holds as many notes as it may (`MOST`)."""


class NoProject(ValueError):
    """There is no project of the place's id."""


def _room(conn, place: Place) -> None:
    """TooMany where the place is full, NoProject where its project is gone."""
    if place.project_id is not None and conn.execute('SELECT 1 FROM projects WHERE id=?', (place.project_id,)).fetchone() is None:
        raise NoProject(place.project_id)
    if conn.execute(f'SELECT count(*) FROM notes WHERE {_OF_PLACE}', place.columns).fetchone()[0] >= MOST:
        raise TooMany(place)


class NoteDatabase(Repository):
    def __init__(self, connections):
        super().__init__(connections)
        self.changed: Callable[[], None] = lambda: None

    def add(self, words: str, place: Place, author: str, agent: Optional[str] = None,
            session_id: Optional[str] = None, run_id: Optional[str] = None, at: Optional[float] = None) -> dict:
        """Keep a new note; its row. TooMany where its place is full, NoProject where its project is gone."""
        at = time.time() if at is None else at
        with self._get_conn() as conn:
            conn.execute('BEGIN IMMEDIATE')
            _room(conn, place)
            made = conn.execute('INSERT INTO notes (words, folder, project_id, author, agent, session_id, run_id, made_at, '
                                'changed_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)',
                                (words, *place.columns, author, agent, session_id, run_id, at, at)).lastrowid
            row = dict(conn.execute('SELECT * FROM notes WHERE id=?', (made,)).fetchone())
            conn.commit()
        self.changed()
        return row

    def get(self, note_id: int) -> Optional[dict]:
        if not 0 < note_id <= _LAST:
            return None
        with self._get_conn() as conn:
            row = conn.execute('SELECT * FROM notes WHERE id=?', (note_id,)).fetchone()
        return None if row is None else dict(row)

    def of(self, place: Place) -> list:
        """The notes of one place, the newest first."""
        with self._get_conn() as conn:
            return [dict(row) for row in conn.execute(
                f'SELECT * FROM notes WHERE {_OF_PLACE} ORDER BY changed_at DESC, id DESC', place.columns)]

    def every(self) -> list:
        """Every note of every place, the newest first, each with `is_open`, whether the session it was written in, if any,
        is still there, and for a project's note the project's name (`project`) and whether it is `archived`."""
        with self._get_conn() as conn:
            return [dict(row, is_open=bool(row['is_open']), archived=bool(row['archived'])) for row in conn.execute(
                'SELECT n.*, EXISTS(SELECT 1 FROM sessions WHERE id=n.session_id) AS is_open, p.name AS project, '
                'p.archived_at IS NOT NULL AS archived FROM notes n LEFT JOIN projects p ON p.id=n.project_id '
                'ORDER BY n.changed_at DESC, n.id DESC')]

    def change(self, note_id: int, place: Place, before: str, words: str, author: str, agent: Optional[str] = None,
               session_id: Optional[str] = None, run_id: Optional[str] = None, at: Optional[float] = None) -> Optional[dict]:
        """Give a note of this place, whose words still are `before`, these `words`, its place kept; its row, or None: one moved
        meanwhile is not there."""
        with self._get_conn() as conn:
            conn.execute('BEGIN IMMEDIATE')
            changed: Any = conn.execute('UPDATE notes SET words=?, author=?, agent=?, session_id=?, run_id=?, changed_at=? '
                                        f'WHERE id=? AND words=? AND {_OF_PLACE}',
                                        (words, author, agent, session_id, run_id, time.time() if at is None else at,
                                         note_id, before, *place.columns))
            if not changed.rowcount:
                return None
            row = dict(conn.execute('SELECT * FROM notes WHERE id=?', (note_id,)).fetchone())
            conn.commit()
        self.changed()
        return row

    def correct(self, note_id: int, before: str, words: str, place: Optional[Place], at: Optional[float] = None) -> Optional[dict]:
        """The person's correction of a note, of any place, whose words still are `before`: these `words`, and this place, or with
        None the one it has as this is written; its row, or None. New words are the person's from now on, with no session; a note only moved stays whose it was and as old. TooMany
        where the place it is moved to is full, NoProject where that is a project that is gone."""
        with self._get_conn() as conn:
            conn.execute('BEGIN IMMEDIATE')
            found = conn.execute('SELECT * FROM notes WHERE id=? AND words=?', (note_id, before)).fetchone()
            if found is None:
                return None
            if place is not None and place_of(found) != place:
                _room(conn, place)
                conn.execute('UPDATE notes SET folder=?, project_id=? WHERE id=?', (*place.columns, note_id))
            if words != before:
                conn.execute('UPDATE notes SET words=?, author=?, agent=NULL, session_id=NULL, run_id=NULL, changed_at=? '
                             'WHERE id=?', (words, PERSON, time.time() if at is None else at, note_id))
            row = dict(conn.execute('SELECT * FROM notes WHERE id=?', (note_id,)).fetchone())
            conn.commit()
        self.changed()
        return row

    def forget(self, note_id: int, before: str, place: Optional[Place] = None) -> bool:
        """Delete a note whose words still are `before`: whether it was. Given `place`, as an agent's forgetting is, only where
        the note still is of that place; the person's own reaches a note wherever it is."""
        with self._get_conn() as conn:
            where, given = ('', ()) if place is None else (f' AND {_OF_PLACE}', place.columns)
            gone = conn.execute(f'DELETE FROM notes WHERE id=? AND words=?{where}', (note_id, before, *given)).rowcount
            conn.commit()
        if gone:
            self.changed()
        return bool(gone)

    def forget_all(self, place: Place, shown: Optional[list] = None) -> int:
        """Delete every note of one place: how many. Given `shown`, `(id, words)` of each, only those of them that still read
        so and are of that place."""
        return self._forget_all(_OF_PLACE, place.columns, shown)

    def forget_everything(self, shown: Optional[list] = None) -> int:
        """Delete every note there is, whatever its place: how many; given `shown`, as `forget_all`."""
        return self._forget_all('1', (), shown)

    def _forget_all(self, where: str, given: tuple, shown: Optional[list]) -> int:
        with self._get_conn() as conn:
            conn.execute('BEGIN IMMEDIATE')
            if shown is None:
                gone = conn.execute(f'DELETE FROM notes WHERE {where}', given).rowcount
            else:
                gone = sum(conn.execute(f'DELETE FROM notes WHERE id=? AND words=? AND {where}',
                                        (note_id, words, *given)).rowcount for note_id, words in shown)
            conn.commit()
        if gone:
            self.changed()
        return gone
