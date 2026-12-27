"""The notes an agent keeps between sessions (step 17, WP-374; `tools.memory`, `agent.notes`): one row each, for one
granted folder (`folder`, its real path) or for every folder (NULL). No widgets, and nothing of the engine.

`id` is a number no later note is given again. `words` are one line. `author` says who wrote it as it stands: `person`, or
`agent`, with the `agent`'s name (NULL for one with none) and the `session_id` and `run_id` it wrote it in, which are kept
as they were: a session or a run may be deleted, and its notes stay. `made_at` and `changed_at` are when it was first
written and when its words last were, and the order of a list is by the latter, the newest first.

At most `MOST` for a folder, and `MOST` for every folder: one more is refused (`TooMany`), never an old one dropped. What
words a note may hold is `tools.memory`'s to say; that a folder's notes reach no run elsewhere, the callers', who ask
for one place's by its path as it is, never by what holds it or lies in it; `every` is the person's own page's and command's
(`engine.notes`, WP-375). Callers write on the writer thread. `changed` is told, there, once a note was kept, changed, moved
or forgotten, whoever did it: the engine's, which tells the windows."""
import time
from typing import Any, Callable, Optional

from .store_common import Repository

PERSON, AGENT = 'person', 'agent'
# The most characters of one note, and the most notes of one folder, and of every folder.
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
# The highest id a row may have.
_LAST = 2 ** 63 - 1


class TooMany(ValueError):
    """The place holds as many notes as it may (`MOST`)."""


def _room(conn, folder: Optional[str]) -> None:
    """TooMany where the place is full."""
    if conn.execute('SELECT count(*) FROM notes WHERE folder IS ?', (folder,)).fetchone()[0] >= MOST:
        raise TooMany(folder or '')


class NoteDatabase(Repository):
    def __init__(self, connections):
        super().__init__(connections)
        self.changed: Callable[[], None] = lambda: None

    def add(self, words: str, folder: Optional[str], author: str, agent: Optional[str] = None,
            session_id: Optional[str] = None, run_id: Optional[str] = None, at: Optional[float] = None) -> dict:
        """Keep a new note; its row. TooMany where its place is full."""
        at = time.time() if at is None else at
        with self._get_conn() as conn:
            conn.execute('BEGIN IMMEDIATE')
            _room(conn, folder)
            made = conn.execute('INSERT INTO notes (words, folder, author, agent, session_id, run_id, made_at, changed_at) '
                                'VALUES (?, ?, ?, ?, ?, ?, ?, ?)',
                                (words, folder, author, agent, session_id, run_id, at, at)).lastrowid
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

    def of(self, folder: Optional[str]) -> list:
        """The notes of one place, a folder's by its path or those for every folder (None), the newest first."""
        with self._get_conn() as conn:
            return [dict(row) for row in conn.execute(
                'SELECT * FROM notes WHERE folder IS ? ORDER BY changed_at DESC, id DESC', (folder,))]

    def every(self) -> list:
        """Every note of every place, the newest first, each with `is_open`: whether the session it was written in, if any,
        is still there."""
        with self._get_conn() as conn:
            return [dict(row, is_open=bool(row['is_open'])) for row in conn.execute(
                'SELECT *, EXISTS(SELECT 1 FROM sessions WHERE id=notes.session_id) AS is_open FROM notes '
                'ORDER BY changed_at DESC, id DESC')]

    def change(self, note_id: int, before: str, words: str, author: str, agent: Optional[str] = None,
               session_id: Optional[str] = None, run_id: Optional[str] = None, at: Optional[float] = None) -> Optional[dict]:
        """Put `words` in the place of a note's, its place kept, where they still are `before`; its row, or None."""
        with self._get_conn() as conn:
            conn.execute('BEGIN IMMEDIATE')
            changed: Any = conn.execute('UPDATE notes SET words=?, author=?, agent=?, session_id=?, run_id=?, changed_at=? '
                                        'WHERE id=? AND words=?',
                                        (words, author, agent, session_id, run_id, time.time() if at is None else at,
                                         note_id, before))
            if not changed.rowcount:
                return None
            row = dict(conn.execute('SELECT * FROM notes WHERE id=?', (note_id,)).fetchone())
            conn.commit()
        self.changed()
        return row

    def correct(self, note_id: int, before: str, words: str, folder: Optional[str], at: Optional[float] = None) -> Optional[dict]:
        """The person's correction of a note whose words still are `before`: these `words`, and this place; its row, or None.
        New words are the person's from now on, with no session; a note only moved stays whose it was and as old. TooMany
        where the place it is moved to is full."""
        with self._get_conn() as conn:
            conn.execute('BEGIN IMMEDIATE')
            found = conn.execute('SELECT * FROM notes WHERE id=? AND words=?', (note_id, before)).fetchone()
            if found is None:
                return None
            if found['folder'] != folder:
                _room(conn, folder)
                conn.execute('UPDATE notes SET folder=? WHERE id=?', (folder, note_id))
            if words != before:
                conn.execute('UPDATE notes SET words=?, author=?, agent=NULL, session_id=NULL, run_id=NULL, changed_at=? '
                             'WHERE id=?', (words, PERSON, time.time() if at is None else at, note_id))
            row = dict(conn.execute('SELECT * FROM notes WHERE id=?', (note_id,)).fetchone())
            conn.commit()
        self.changed()
        return row

    def forget(self, note_id: int, before: str) -> bool:
        """Delete a note whose words still are `before`: whether it was."""
        with self._get_conn() as conn:
            gone = conn.execute('DELETE FROM notes WHERE id=? AND words=?', (note_id, before)).rowcount
            conn.commit()
        if gone:
            self.changed()
        return bool(gone)

    def forget_all(self, folder: Optional[str] = None, everything: bool = False, shown: Optional[list] = None) -> int:
        """Delete every note of one place, a folder's or those for every folder (None), or with `everything` every note
        there is: how many. Given `shown`, `(id, words)` of each, only those of them that still read so."""
        where, given = ('1', ()) if everything else ('folder IS ?', (folder,))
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
