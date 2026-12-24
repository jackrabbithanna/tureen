"""What the person, or the Skill Manager, has said of each skill outside a project (step 13, WP-296): the table
`skills`, which version 41 makes. The folder is the skill; a row is found again by the skill's place (`skills.places`),
its name and, for one in a further folder the person named, that folder's path. It keeps whether the skill is on and
when the person last said so; whether its scripts may run; the hash of its files as they were when the person last said
yes to them (`skills.files`), which a skill changed since no longer has. Of a skill Tureen installed (WP-307) it keeps
where it came from, what the check found and the check's version, and, by columns version 44 adds, the hash of its files as
they were installed and when: `hash` moves on with each yes, and that one stays. And by one version 45 adds (WP-310), what
the last check for an update found of it, which goes with an install, a replacement or a removal. A skill with no row is on or off by its
place's rule: a listing writes nothing here.

Callers write on the writer thread."""
import json
import os
import time
from typing import Mapping, Optional, Sequence

from .store_common import Repository

TABLE = '''CREATE TABLE skills(
    place TEXT NOT NULL CHECK(place IN ('library', 'agents', 'claude', 'codex', 'system', 'folder', 'builtin')),
    path TEXT NOT NULL DEFAULT '',
    name TEXT NOT NULL CHECK(name <> ''),
    is_on INTEGER NOT NULL CHECK(is_on IN (0, 1)),
    switched_at REAL,
    scripts INTEGER NOT NULL DEFAULT 0 CHECK(scripts IN (0, 1)),
    hash TEXT NOT NULL DEFAULT '' CHECK(length(hash) IN (0, 64)),
    source TEXT NOT NULL DEFAULT '{}' CHECK(json_valid(source)),
    findings TEXT NOT NULL DEFAULT '[]' CHECK(json_valid(findings)),
    check_version INTEGER NOT NULL DEFAULT 0 CHECK(check_version >= 0),
    PRIMARY KEY(place, path, name),
    CHECK((place = 'folder') = (path <> '')),
    CHECK(scripts = 0 OR hash <> ''))'''


def migrate_skills(conn, progress=None):
    """Version 41: the skills' table."""
    conn.execute(TABLE)


def migrate_skills_installed(conn, progress=None):
    """Version 44: what a skill was as it was installed; nothing for every row kept before."""
    conn.execute("ALTER TABLE skills ADD COLUMN installed_hash TEXT NOT NULL DEFAULT '' "
                 "CHECK(length(installed_hash) IN (0, 64))")
    conn.execute('ALTER TABLE skills ADD COLUMN installed_at REAL')


def migrate_skills_updates(conn, progress=None):
    """Version 45: what the last check for an update of a skill found; nothing, for never checked, for every row kept
    before."""
    conn.execute('ALTER TABLE skills ADD COLUMN update_state TEXT CHECK(update_state IS NULL OR json_valid(update_state))')


def _row(row) -> dict:
    made = {**dict(row), 'is_on': bool(row['is_on']), 'scripts': bool(row['scripts']),
            'source': json.loads(row['source']), 'findings': json.loads(row['findings'])}
    if made.get('update_state') is not None:
        made['update_state'] = json.loads(made['update_state'])
    return made


class SkillDatabase(Repository):
    """The `skills` table, and the folder of Tureen's library, `skills` in the store's own folder `data`. `environ`
    gives the home folder the other places are in (`os.environ` when None; a test sets its own)."""

    def __init__(self, connections, data: str):
        super().__init__(connections)
        self.library = os.path.join(data, 'skills')
        self.environ: Optional[Mapping[str, str]] = None

    def rows(self) -> list:
        """Every row, by place, path and name."""
        with self._get_conn() as conn:
            return [_row(row) for row in conn.execute('SELECT * FROM skills ORDER BY place, path, name')]

    def say(self, place: str, name: str, path: str = '', *, on: Optional[bool] = None,
            scripts: Optional[bool] = None, files: str = '', unsaid: bool = False, at: Optional[float] = None) -> dict:
        """Keep what the person said of a skill, on or off, its scripts allowed or not, or both; what is not given
        stays, `unsaid` being whether a skill with no row is on. The hash of its `files` today is kept where the person
        says yes, on or its scripts allowed: switching it off, or taking its scripts' allowance away, says nothing of
        files changed since. Scripts allowed for files that have changed are not allowed for the new ones unless that
        is what is said."""
        at = time.time() if at is None else at
        with self._get_conn() as conn:
            conn.execute('BEGIN IMMEDIATE')
            key = (place, path, name)
            row = conn.execute('SELECT * FROM skills WHERE place=? AND path=? AND name=?', key).fetchone()
            is_on = on if on is not None else bool(row['is_on']) if row else unsaid
            before = row['hash'] if row else ''
            kept = files if on or scripts else before
            allowed = scripts if scripts is not None else bool(row and row['scripts'] and before == kept)
            switched_at = at if on is not None else row['switched_at'] if row else None
            conn.execute('''INSERT INTO skills(place, path, name, is_on, switched_at, scripts, hash)
                            VALUES(?, ?, ?, ?, ?, ?, ?)
                            ON CONFLICT(place, path, name) DO UPDATE SET is_on=excluded.is_on,
                            switched_at=excluded.switched_at, scripts=excluded.scripts, hash=excluded.hash''',
                         (*key, int(is_on), switched_at, int(allowed), kept))
            made = conn.execute('SELECT * FROM skills WHERE place=? AND path=? AND name=?', key).fetchone()
            conn.commit()
        return _row(made)

    def installed(self, name: str, *, files: str, scripts: bool, source: Mapping, findings: Sequence[Mapping],
                  check_version: int, replaced: bool, at: Optional[float] = None) -> dict:
        """Keep a skill just put in the library, in one transaction: the hash of its `files`, whether the person let its
        scripts run, where it came from and what the check found. It is on; one that `replaced` another keeps the switch
        that one's row had, and one that replaced a folder with no row is off and was never switched, as that one: a folder
        put there by hand is off until the person switches it on. Nothing else of a row that was there stays, what a check
        for an update found least of all."""
        at = time.time() if at is None else at
        with self._get_conn() as conn:
            conn.execute('BEGIN IMMEDIATE')
            key = ('library', '', name)
            row = conn.execute('SELECT * FROM skills WHERE place=? AND path=? AND name=?', key).fetchone()
            is_on, switched_at = (1, at) if not replaced else (row['is_on'], row['switched_at']) if row else (0, None)
            conn.execute('''INSERT OR REPLACE INTO skills(place, path, name, is_on, switched_at, scripts, hash, source,
                            findings, check_version, installed_hash, installed_at)
                            VALUES(?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)''',
                         (*key, is_on, switched_at, int(scripts), files, json.dumps(dict(source)),
                          json.dumps(list(findings)), check_version, files, at))
            made = conn.execute('SELECT * FROM skills WHERE place=? AND path=? AND name=?', key).fetchone()
            conn.commit()
        return _row(made)

    def checked(self, name: str, source: Mapping, update: Optional[Mapping] = None,
                path_commit: Optional[str] = None) -> Optional[dict]:
        """Keep what was asked of GitHub about a skill of the library: what a check found (`update`: `state`, `checked` and
        the newer `commit`), and `pathCommit` in its source where that was not known. `source` is what was asked about:
        where the row has another by now, or is gone, nothing is written and None is given."""
        with self._get_conn() as conn:
            conn.execute('BEGIN IMMEDIATE')
            key = ('library', '', name)
            row = conn.execute('SELECT * FROM skills WHERE place=? AND path=? AND name=?', key).fetchone()
            if row is None or json.loads(row['source']) != dict(source):
                conn.rollback()
                return None
            if path_commit is not None:
                conn.execute('UPDATE skills SET source=? WHERE place=? AND path=? AND name=?',
                             (json.dumps({**source, 'pathCommit': path_commit}), *key))
            if update is not None:
                conn.execute('UPDATE skills SET update_state=? WHERE place=? AND path=? AND name=?',
                             (json.dumps(dict(update)), *key))
            made = conn.execute('SELECT * FROM skills WHERE place=? AND path=? AND name=?', key).fetchone()
            conn.commit()
        return _row(made)

    def forget(self, place: str, name: str, path: str = '') -> bool:
        """Drop what the person said of a skill that was removed, so that a folder of its name put there later is as one
        never seen; whether there was anything."""
        with self._get_conn() as conn:
            count = conn.execute('DELETE FROM skills WHERE place=? AND path=? AND name=?', (place, path, name)).rowcount
            conn.commit()
        return count > 0
