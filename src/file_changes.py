"""What the file tools changed, kept so that it can be put back (step 7, WP-174) and compared (step 17, WP-376): the
store over `file_changes`, and over what else changed in a run's repository (`run_repositories`, `outside_changes`).

A change is one call's (`tools.os_write`): its run and its call, the path it wrote (resolved), what the file held
before (an artifact the run has taken, with no handle, of the type `BEFORE_MEDIA`; none: the file did not exist), the
file's permission bits then, the sha256 of what was written, what was written (an artifact as the other; none for a
change made before version 54 of the database, whose text only the file may still hold, `after`), whether the call's own
card held the file back as one that may hold secrets (`guarded`), when, and when it was put back. The row and its
artifacts are made in one transaction before the new content is renamed into place, and dropped if that fails; what a
file held, and what was written, are kept whole, up to the tools' own bound (`os_write.FILE_BYTES`). The artifact store
shares no bytes: what one call wrote and the next replaced is on the disk twice.

**How long.** As long as the run's session: deleting the session removes the run's artifacts with their files, and the
rows go with the run by cascade.

**Putting back** (`revert`): one change, or every change of a run, or of a session, not yet put back, of every file or of
one, the last first. A run's file that a later run changed too has changed since, as one anything else changed; a
session's changes are put back over all its runs, so that there it has not. Putting back one
change puts its file back to what it held before that change: the later changes of the same path in the run not put
back yet are put back with it, the last first, and all are marked. A file is put back only while it holds what the last
of those changes wrote (the sha256 kept); a file changed since by anything else (`changedSince`) is not put back unless
told (`force`), and without it nothing at all is, the answer naming those files. A file larger than `files.FILE_BYTES`
is not read to tell: it counts as changed since. A file the change made is removed, and only
while it holds what was written, told or not. Each file is put back as the tools write (`tools.files`: under the path's
lock, through no link, a temporary file renamed into place, the old permission bits), after checking again that its
path is not protected (`.git`, Tureen's own folders) and still resolves to itself. What is not put back says why
(`REASONS`): put back already, its content lost, protected, its path now through a link, a made file changed since
(kept), or a failure of the file system (one that cannot be read, or is no longer a file, among them). Left as they are: folders `write` made on the way, a file's owner and
extended attributes, and anything a command changed.

**What commands and git changed** (`begin_outside`, `end_outside`, `outside`): named and never kept or compared. For a
run in a repository, `run_repositories` holds the files that differed as the run began, each with a mark of what it was
(`tools.git.Git.differing`), and `outside_changes` the paths that differ as its last stretch ended and did not then, or
differ otherwise, but for those that hold what a `write` or an `edit` of the run left in them: the first `OUTSIDE_MOST`
by name, and how many more. `unread` says the repository could not be read in time, or at all, and that it is not
looked at again for the run. A file that a file tool of another run changed while the run worked is among them, and that
run is named with it (`outside`), which does not say that it alone changed the file."""
import hashlib
import json
import os
import stat
import time
from typing import Any, Callable, Iterable, Optional

from .artifact_ids import ArtifactFileError
from .artifact_store import ArtifactFile
from .store_common import Repository
from .tools import files, paths

BEFORE_MEDIA = 'application/octet-stream'
SCHEMA = (
    '''CREATE TABLE file_changes(
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        run_id TEXT NOT NULL REFERENCES runs(id) ON DELETE CASCADE,
        tool_call_id TEXT,
        path TEXT NOT NULL,
        before_artifact TEXT REFERENCES artifacts(id) ON DELETE SET NULL,
        before_mode INTEGER,
        after_sha256 TEXT NOT NULL,
        changed_at REAL NOT NULL,
        reverted_at REAL)''',
    'CREATE INDEX file_changes_by_run ON file_changes(run_id, id)',
    # Deleting an artifact sets its changes' `before_artifact` to NULL: found by this, not by a scan.
    'CREATE INDEX file_changes_by_artifact ON file_changes(before_artifact)',
)
# Version 54: what was written, for the changes made from then on; and what else changed in a run's repository.
MIGRATION = '''
ALTER TABLE file_changes ADD COLUMN after_artifact TEXT REFERENCES artifacts(id) ON DELETE SET NULL;
ALTER TABLE file_changes ADD COLUMN guarded INTEGER NOT NULL DEFAULT 0;
CREATE INDEX file_changes_by_after ON file_changes(after_artifact);
CREATE TABLE run_repositories(
    run_id TEXT PRIMARY KEY REFERENCES runs(id) ON DELETE CASCADE,
    before TEXT NOT NULL,
    looked_at REAL,
    unread INTEGER NOT NULL DEFAULT 0,
    more INTEGER NOT NULL DEFAULT 0);
CREATE TABLE outside_changes(
    run_id TEXT NOT NULL REFERENCES runs(id) ON DELETE CASCADE,
    path TEXT NOT NULL,
    PRIMARY KEY(run_id, path)) WITHOUT ROWID;
'''
# The most paths a run keeps of what commands and git changed; the rest are counted.
OUTSIDE_MOST = 2000
# Why a change was not put back: put back already; what the file held is gone; its path is protected; its path now
# goes through a link, or is no longer a file; a file it made has changed since, and is kept; the file system refused.
REVERTED, LOST, PROTECTED, MOVED, KEPT, FAILED = 'reverted', 'lost', 'protected', 'moved', 'kept', 'failed'
REASONS = (REVERTED, LOST, PROTECTED, MOVED, KEPT, FAILED)
# A file's state that no hash equals: its path goes through a link now; it cannot be read, or is not a file; it is
# larger than the file tools write.
_MOVED, _UNREADABLE, _LARGE = 'moved', 'unreadable', files.LARGE
_COLUMNS = '''f.id, f.run_id, r.session_id, f.tool_call_id, f.path, f.before_artifact, f.before_mode, a.sha256 AS
              before_sha256, f.after_artifact, f.after_sha256, f.guarded, f.changed_at, f.reverted_at'''
_JOINED = 'file_changes f JOIN runs r ON r.id=f.run_id LEFT JOIN artifacts a ON a.id=f.before_artifact'


def state(path: str) -> Optional[str]:
    """What the resolved `path` holds now: the sha256 of its content, None for no file, or a mark no hash equals
    (its path now goes through a link; not a file, or not readable; larger than `files.FILE_BYTES`, not read)."""
    return _read(path, lambda _piece: None)


def _read(path: str, take: Callable[[bytes], Any]) -> Optional[str]:
    """`state`, each piece of the content given to `take` as it is read."""
    try:
        if paths.resolve(path) != path:
            return _MOVED
        fd = paths.open_checked(path, os.O_RDONLY | os.O_NONBLOCK)
    except FileNotFoundError:
        return None
    except (paths.PathChanged, paths.PathError, NotADirectoryError):
        return _MOVED
    except OSError:
        return _UNREADABLE
    try:
        info = os.fstat(fd)
        if not stat.S_ISREG(info.st_mode):
            return _UNREADABLE
        if info.st_size > files.FILE_BYTES:
            return _LARGE
        digest = hashlib.sha256()
        while chunk := os.read(fd, 1024 * 1024):
            digest.update(chunk)
            take(chunk)
        return digest.hexdigest()
    except OSError:
        return _UNREADABLE
    finally:
        os.close(fd)


def protected(path: str, own: Iterable[str], workspace: Optional[str] = None) -> bool:
    """Whether `path` is in a `.git` or in Tureen's `own` folders, the Flatpak's `workspace` (WP-185) not among
    them."""
    return paths.is_git(path) or paths.owned(path, tuple(own), workspace)


class FileChangeDatabase(Repository):
    """The `file_changes` table over the shared connections, with what files held kept in the artifact store."""

    def __init__(self, connections, artifacts):
        super().__init__(connections)
        self.artifacts = artifacts

    # Keeping.

    def keep_file(self, data: bytes) -> ArtifactFile:
        """Write what a file holds as an artifact's file, synced, waiting for `add`; no SQL."""
        return self.artifacts.write(data, BEFORE_MEDIA)

    def discard(self, file: ArtifactFile) -> None:
        """Remove a kept file whose row was never made."""
        self.artifacts.remove_files([file.id])

    def add(self, run_id: str, call_id: Optional[str], path: str, file: Optional[ArtifactFile], mode: Optional[int],
            after: str, at: Optional[float] = None, written: Optional[ArtifactFile] = None,
            guarded: bool = False) -> int:
        """Keep a change of the run's call: what the file held (`file`, None: there was none) and what is written
        (`written`, of the sha256 `after`), each taken by the run, and the row; its id. `guarded`: the call's card
        shows no line of it."""
        at = time.time() if at is None else at
        with self._get_conn() as conn:
            conn.execute('BEGIN IMMEDIATE')
            for kept in (file, written):
                if kept is not None:
                    self.artifacts.add(kept, run_id=run_id, conn=conn)
            change_id = conn.execute('''INSERT INTO file_changes(run_id, tool_call_id, path, before_artifact,
                                        before_mode, after_artifact, after_sha256, guarded, changed_at)
                                        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)''',
                                     (run_id, call_id, path, file.id if file is not None else None, mode,
                                      written.id if written is not None else None, after, int(guarded),
                                      at)).lastrowid
            conn.commit()
        return change_id

    def drop(self, change_id: int) -> None:
        """Forget a change that was not made, with what it kept: the row and the artifacts, then their files."""
        with self._get_conn() as conn:
            conn.execute('BEGIN IMMEDIATE')
            found = conn.execute('SELECT before_artifact, after_artifact FROM file_changes WHERE id=?',
                                 (change_id,)).fetchone()
            conn.execute('DELETE FROM file_changes WHERE id=?', (change_id,))
            ids = self.artifacts.delete_rows(conn, [each for each in found or () if each])
            conn.commit()
        self.artifacts.remove_files(ids)

    # Reading.

    def get(self, change_id: int) -> Optional[dict]:
        with self._get_conn() as conn:
            row = conn.execute(f'SELECT {_COLUMNS} FROM {_JOINED} WHERE f.id=?', (change_id,)).fetchone()
        return dict(row) if row is not None else None

    def changes(self, run_id: Optional[str] = None, session_id: Optional[str] = None) -> list:
        """A run's changes, or a session's, in the order they were made."""
        column, value = ('f.run_id', run_id) if run_id is not None else ('r.session_id', session_id)
        with self._get_conn() as conn:
            rows = conn.execute(f'SELECT {_COLUMNS} FROM {_JOINED} WHERE {column}=? ORDER BY f.id', (value,)).fetchall()
        return [dict(row) for row in rows]

    def changed_by(self, path: str, since: float, holds: str, run_id: Optional[str], mine: Any) -> Optional[dict]:
        """Whose the newest change of `path` is that was made since an agent of the run `run_id` saw it hold `holds`
        (`tools.files.holds`), at `since` or after, and not put back (WP-440): `{run_id, session_id, another_session}`,
        another agent's of the run or one of another session's. None where none is kept; where the newest is one of the
        agent's own calls (`mine`, their ids), wrote what it saw, or is of this session and not of the run: no older one is
        named in its place."""
        with self._get_conn() as conn:
            row = conn.execute("""SELECT f.run_id, f.tool_call_id, f.after_sha256, r.session_id,
                    r.session_id IS NOT (SELECT session_id FROM runs WHERE id=?) AS another_session
                FROM file_changes f JOIN runs r ON r.id=f.run_id
                WHERE f.path=? AND f.changed_at>=? AND f.reverted_at IS NULL ORDER BY f.id DESC LIMIT 1""",
                               (run_id, path, since)).fetchone()
        if row is None or row['after_sha256'] == holds or row['run_id'] == run_id and row['tool_call_id'] in mine:
            return None
        if row['run_id'] != run_id and not row['another_session']:
            return None
        return {'run_id': row['run_id'], 'session_id': row['session_id'], 'another_session': bool(row['another_session'])}

    def before(self, row: dict) -> Optional[bytes]:
        """What the file held before the change, read whole and checked; None when it is lost."""
        return self._kept(row['before_artifact'])

    def after(self, row: dict) -> Optional[bytes]:
        """What the change wrote, read whole and checked: as it was kept, else what the file holds while that is what
        was written (its sha256); None when it is lost."""
        kept = self._kept(row['after_artifact'])
        if kept is not None:
            return kept
        pieces: list = []
        return b''.join(pieces) if _read(row['path'], pieces.append) == row['after_sha256'] else None

    def _kept(self, artifact_id: Optional[str]) -> Optional[bytes]:
        if artifact_id is None:
            return None
        try:
            return self.artifacts.read_piece(artifact_id)[1]
        except (KeyError, OSError, ArtifactFileError):
            return None

    # What commands and git changed.

    def begin_outside(self, run_id: str, before: Optional[dict]) -> None:
        """Keep the files that differ in a run's repository as it begins, `{path: mark}`; None: it could not be
        read."""
        with self._get_conn() as conn:
            conn.execute('BEGIN IMMEDIATE')
            conn.execute('INSERT OR REPLACE INTO run_repositories(run_id, before, unread) VALUES (?, ?, ?)',
                         (run_id, json.dumps(before or {}), int(before is None)))
            conn.commit()

    def follows_outside(self, run_id: str) -> bool:
        """Whether the run's repository is to be looked at as a stretch ends: it was read as the run began, and each
        time since."""
        with self._get_conn() as conn:
            return conn.execute('SELECT 1 FROM run_repositories WHERE run_id=? AND unread=0',
                                (run_id,)).fetchone() is not None

    def outside_paths(self, run_id: str, after: dict) -> list:
        """The paths of `after` (the files that differ now, `{path: mark}`) that commands or git changed in the run
        (see the module), by name. It reads the files the run's tools changed, so it is not the writer's to do."""
        with self._get_conn() as conn:
            row = conn.execute('SELECT before FROM run_repositories WHERE run_id=?', (run_id,)).fetchone()
        before = json.loads(row['before']) if row is not None else {}
        left: dict = {}  # a path the run's tools changed: the sha256 of what they left in it, None for no file
        for change in self.changes(run_id=run_id):
            if change['reverted_at'] is None:
                left[change['path']] = change['after_sha256']
            else:  # put back: what it held before the first of its changes
                left.setdefault(change['path'], change['before_sha256'])
        return sorted(path for path, mark in after.items() if before.get(path) != mark
                      and not (path in left and state(path) == left[path]))

    def end_outside(self, run_id: str, paths: Optional[list], at: Optional[float] = None) -> None:
        """Keep the paths commands and git changed, as a stretch of the run ends, in place of those kept before; None:
        the repository could not be read."""
        with self._get_conn() as conn:
            conn.execute('BEGIN IMMEDIATE')
            conn.execute('DELETE FROM outside_changes WHERE run_id=?', (run_id,))
            conn.executemany('INSERT INTO outside_changes(run_id, path) VALUES (?, ?)',
                             [(run_id, path) for path in (paths or ())[:OUTSIDE_MOST]])
            conn.execute('UPDATE run_repositories SET looked_at=?, unread=?, more=? WHERE run_id=?',
                         (time.time() if at is None else at, int(paths is None),
                          max(0, len(paths or ()) - OUTSIDE_MOST), run_id))
            conn.commit()

    def outside(self, run_id: str) -> Optional[dict]:
        """What is kept of a run's repository: `{paths, more, unread, looked_at, changed_by}` (`looked_at` None until a
        stretch of the run has ended); None for a run with none. `changed_by` names, of the paths, those that a file tool
        of another run changed while this one worked, each with that run and its session, `{path: {run_id, session_id}}`
        (WP-440, `_changed_meanwhile`): not that it alone did, since a command may have changed the file too. Of any other,
        nothing is known of who changed it."""
        with self._get_conn() as conn:
            row = conn.execute('SELECT looked_at, unread, more FROM run_repositories WHERE run_id=?',
                               (run_id,)).fetchone()
            if row is None:
                return None
            paths = [found['path'] for found in conn.execute(
                'SELECT path FROM outside_changes WHERE run_id=? ORDER BY path', (run_id,))]
            changed_by = self._changed_meanwhile(conn, run_id, row['looked_at'])
        return {'paths': paths, 'more': row['more'], 'unread': bool(row['unread']), 'looked_at': row['looked_at'],
                'changed_by': changed_by}

    @staticmethod
    def _changed_meanwhile(conn, run_id: str, until: Optional[float]) -> dict:
        """Of the paths kept of what else changed in a run's repository, those whose newest change by a file tool, from the
        run's start to its last look, `until`, was another run's: that run and its session. It says that its file
        tool changed the path while the run worked, not that it alone did, nor that the file still held what it wrote. One
        that this run's own file tools changed after is left out."""
        if until is None:
            return {}
        found: dict = {}
        for row in conn.execute("""SELECT f.path, f.run_id, r.session_id
                FROM file_changes f JOIN outside_changes o ON o.run_id=? AND o.path=f.path JOIN runs r ON r.id=f.run_id
                WHERE f.changed_at<=? AND (f.reverted_at IS NULL OR f.reverted_at>?)
                  AND f.changed_at>=(SELECT min(e.at) FROM run_events e JOIN runs w ON w.session_id=e.session_id
                                     AND w.ordinal=e.ordinal WHERE w.id=?)
                ORDER BY f.id""", (run_id, until, until, run_id)):
            found[row['path']] = {'run_id': row['run_id'], 'session_id': row['session_id']}
        return {path: by for path, by in found.items() if by['run_id'] != run_id}

    # Putting back.

    def revert(self, change_id: Optional[int] = None, run_id: Optional[str] = None, force: bool = False,
               own: Iterable[str] = (), submit: Optional[Callable] = None,
               forced: Optional[Iterable[int]] = None, workspace: Optional[str] = None,
               session_id: Optional[str] = None, path: Optional[str] = None, dry_run: bool = False) -> dict:
        """Put back the change `change_id`, or every change of the run `run_id`, or of the session `session_id`, not yet
        put back, those of the file `path` alone where it is given, the last first (see the module). `dry_run`: nothing
        is put back, and `reverted` names those that would be, `changedSince` those whose files changed since. `own` are
        Tureen's own folders, the Flatpak's `workspace` not among them. KeyError for a change there is none of. The answer:
        `reverted`, the ids put back; `changedSince`, the changes whose files changed since ({id, path}), none put
        back unless `force`; `refused`, the changes not put back ({id, path, reason}, `REASONS`). `submit(job)` runs
        the store's write of each change put back on the storage writer (in place when None): this runs on a thread
        that may wait for a file's lock, which the writer never does, since a file tool waits for the writer while
        it holds one. `forced`, the ids of the changes a person was shown as changed since and chose to put back
        anyway: only those are put back over what changed since (`force` puts back every one); any other change found
        changed since is answered as such again, and nothing is put back."""
        if change_id is not None:
            found = self.get(change_id)
            if found is None:
                raise KeyError(change_id)
            rows = [found] if found['reverted_at'] is not None else [
                row for row in reversed(self.changes(run_id=found['run_id']))
                if row['path'] == found['path'] and row['id'] >= found['id'] and row['reverted_at'] is None]
        else:
            rows = [row for row in reversed(self.changes(run_id=run_id, session_id=session_id))
                    if row['reverted_at'] is None and path in (None, row['path'])]
        own = tuple(own)
        answer: dict = {'reverted': [], 'changedSince': [], 'refused': []}
        expected: dict = {}  # a path: what it holds now, then what it will once the later changes are put back
        planned = []
        for row in rows:
            name = row['path']
            reason = (REVERTED if row['reverted_at'] is not None
                      else LOST if row['before_mode'] is not None and row['before_sha256'] is None
                      else PROTECTED if protected(name, own, workspace) else None)
            if reason is None:
                now = expected[name] if name in expected else state(name)
                if now == _MOVED:
                    reason = MOVED
            if reason is not None:
                answer['refused'].append(_named(row, reason))
                continue
            planned.append((row, now))
            expected[name] = row['before_sha256'] if row['before_mode'] is not None else None
        allowed = set(forced or ())

        def overwrites(row) -> bool:
            return force or row['id'] in allowed
        changed = [row for row, now in planned if now != row['after_sha256'] and not overwrites(row)]
        if changed or dry_run:
            answer['changedSince'] = [_named(row) for row in changed]
            if dry_run:
                since = {row['id'] for row in changed}
                answer['reverted'] = [str(row['id']) for row, _now in planned if row['id'] not in since]
            return answer
        for row, now in planned:
            with files.held(row['path']):
                reason = self._put_back(row, now, overwrites(row), own, submit or (lambda job: job()), workspace)
            if reason is None:
                answer['reverted'].append(str(row['id']))
            elif reason == 'changed':
                answer['changedSince'].append(_named(row))
            else:
                answer['refused'].append(_named(row, reason))
        return answer

    def _put_back(self, row: dict, expected: Optional[str], force: bool, own: tuple,
                  submit: Callable, workspace: Optional[str] = None) -> Optional[str]:
        """Under the path's lock: put one change back, checked again; None when done, else why not ('changed': its
        file changed since the answer was worked out, and nobody said `force`)."""
        path = row['path']
        if protected(path, own, workspace):
            return PROTECTED
        now = state(path)
        if now == _MOVED:
            return MOVED
        if now == _UNREADABLE:
            return FAILED
        if now != expected and not force:
            return 'changed'
        made = row['before_mode'] is None
        data = None if made else self.before(row)
        if not made and data is None:
            return LOST
        if made and now is not None and now != row['after_sha256']:
            return KEPT
        try:
            if not made or now is not None:
                parent, name = paths.open_parent(path)
                try:
                    if data is None:
                        files.remove(parent, name)
                    else:
                        files.replace(parent, name, data, row['before_mode'])
                finally:
                    os.close(parent)
        except (OSError, paths.PathError):
            return FAILED
        submit(lambda: self.mark_reverted(row['id']))
        return None

    def mark_reverted(self, change_id: int, at: Optional[float] = None) -> None:
        with self._get_conn() as conn:
            conn.execute('BEGIN IMMEDIATE')
            conn.execute('UPDATE file_changes SET reverted_at=? WHERE id=?',
                         (time.time() if at is None else at, change_id))
            conn.commit()


def _named(row: dict, reason: Optional[str] = None) -> dict:
    found = {'id': str(row['id']), 'path': row['path']}
    if reason is not None:
        found['reason'] = reason
    return found


__all__ = ['BEFORE_MEDIA', 'FAILED', 'FileChangeDatabase', 'KEPT', 'LOST', 'MIGRATION', 'MOVED', 'OUTSIDE_MOST',
           'PROTECTED', 'REASONS', 'REVERTED', 'SCHEMA', 'protected', 'state']
