"""The notes an agent keeps between sessions (step 17, WP-374; `tools.memory`, `agent.notes`): one row each, for one
granted folder (`folder`, its real path) or for every folder (NULL). No widgets, and nothing of the engine.

`id` is a number no later note is given again. `words` are one line. `author` says who wrote it as it stands: `person`, or
`agent`, with the `agent`'s name (NULL for one with none) and the `session_id` and `run_id` it wrote it in, which are kept
as they were: a session or a run may be deleted, and its notes stay. `made_at` and `changed_at` are when it was first
written and when its words last were, and the order of a list is by the latter, the newest first.

At most `MOST` for a folder, and `MOST` for every folder: one more is refused (`TooMany`), never an old one dropped. What
words a note may hold is `tools.memory`'s to say; that a folder's notes reach no run elsewhere, the callers', who ask
for one place's by its path as it is, never by what holds it or lies in it. Callers write on the writer thread."""
import time
from typing import Any, Optional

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


class NoteDatabase(Repository):
    def add(self, words: str, folder: Optional[str], author: str, agent: Optional[str] = None,
            session_id: Optional[str] = None, run_id: Optional[str] = None, at: Optional[float] = None) -> dict:
        """Keep a new note; its row. TooMany where its place is full."""
        at = time.time() if at is None else at
        with self._get_conn() as conn:
            conn.execute('BEGIN IMMEDIATE')
            held = conn.execute('SELECT count(*) FROM notes WHERE folder IS ?', (folder,)).fetchone()[0]
            if held >= MOST:
                raise TooMany(folder or '')
            made = conn.execute('INSERT INTO notes (words, folder, author, agent, session_id, run_id, made_at, changed_at) '
                                'VALUES (?, ?, ?, ?, ?, ?, ?, ?)',
                                (words, folder, author, agent, session_id, run_id, at, at)).lastrowid
            row = dict(conn.execute('SELECT * FROM notes WHERE id=?', (made,)).fetchone())
            conn.commit()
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
        return row

    def forget(self, note_id: int, before: str) -> bool:
        """Delete a note whose words still are `before`: whether it was."""
        with self._get_conn() as conn:
            gone = conn.execute('DELETE FROM notes WHERE id=? AND words=?', (note_id, before)).rowcount
            conn.commit()
        return bool(gone)
