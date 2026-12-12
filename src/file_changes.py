"""What the file tools changed, kept so that it can be put back (step 7, WP-174): the store over `file_changes`.

A change is one call's (`tools.os_write`): its run and its call, the path it wrote (resolved), what the file held
before (an artifact the run has taken, with no handle, of the type `BEFORE_MEDIA`; none: the file did not exist), the
file's permission bits then, the sha256 of what was written, when, and when it was put back. The row and its artifact
are made in one transaction before the new content is renamed into place, and dropped if that fails; what a file held
is kept whole, up to the tools' own bound (`os_write.FILE_BYTES`).

**How long.** As long as the run's session: deleting the session removes the run's artifacts with their files, and the
rows go with the run by cascade.

**Putting back** (`revert`): one change, or every change of a run not yet put back, the last first. Putting back one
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
extended attributes, and anything a command changed."""
import hashlib
import os
import stat
import time
from typing import Callable, Iterable, Optional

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
# Why a change was not put back: put back already; what the file held is gone; its path is protected; its path now
# goes through a link, or is no longer a file; a file it made has changed since, and is kept; the file system refused.
REVERTED, LOST, PROTECTED, MOVED, KEPT, FAILED = 'reverted', 'lost', 'protected', 'moved', 'kept', 'failed'
REASONS = (REVERTED, LOST, PROTECTED, MOVED, KEPT, FAILED)
# A file's state that no hash equals: its path goes through a link now; it cannot be read, or is not a file; it is
# larger than the file tools write.
_MOVED, _UNREADABLE, _LARGE = 'moved', 'unreadable', 'large'
_COLUMNS = '''f.id, f.run_id, r.session_id, f.tool_call_id, f.path, f.before_artifact, f.before_mode, a.sha256 AS
              before_sha256, f.after_sha256, f.changed_at, f.reverted_at'''
_JOINED = 'file_changes f JOIN runs r ON r.id=f.run_id LEFT JOIN artifacts a ON a.id=f.before_artifact'


def migrate_file_changes(conn, progress=None):
    """Version 26: the changes the file tools made, kept with their runs."""
    for statement in SCHEMA:
        conn.execute(statement)


def state(path: str) -> Optional[str]:
    """What the resolved `path` holds now: the sha256 of its content, None for no file, or a mark no hash equals
    (its path now goes through a link; not a file, or not readable; larger than `files.FILE_BYTES`, not read)."""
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
            after: str, at: Optional[float] = None) -> int:
        """Keep a change of the run's call: what the file held (`file`, None: there was none) taken by the run, and
        the row; its id."""
        at = time.time() if at is None else at
        with self._get_conn() as conn:
            conn.execute('BEGIN IMMEDIATE')
            if file is not None:
                self.artifacts.add(file, run_id=run_id, conn=conn)
            change_id = conn.execute('''INSERT INTO file_changes(run_id, tool_call_id, path, before_artifact,
                                        before_mode, after_sha256, changed_at) VALUES (?, ?, ?, ?, ?, ?, ?)''',
                                     (run_id, call_id, path, file.id if file is not None else None, mode, after,
                                      at)).lastrowid
            conn.commit()
        return change_id

    def drop(self, change_id: int) -> None:
        """Forget a change that was not made, with what it kept: the row and the artifact, then the file."""
        with self._get_conn() as conn:
            conn.execute('BEGIN IMMEDIATE')
            found = conn.execute('SELECT before_artifact FROM file_changes WHERE id=?', (change_id,)).fetchone()
            conn.execute('DELETE FROM file_changes WHERE id=?', (change_id,))
            ids = self.artifacts.delete_rows(conn, [found[0]]) if found is not None and found[0] else []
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

    def before(self, row: dict) -> Optional[bytes]:
        """What the file held before the change, read whole and checked; None when it is lost."""
        if row['before_artifact'] is None:
            return None
        try:
            return self.artifacts.read_piece(row['before_artifact'])[1]
        except (KeyError, OSError, ArtifactFileError):
            return None

    # Putting back.

    def revert(self, change_id: Optional[int] = None, run_id: Optional[str] = None, force: bool = False,
               own: Iterable[str] = (), submit: Optional[Callable] = None,
               forced: Optional[Iterable[int]] = None, workspace: Optional[str] = None) -> dict:
        """Put back the change `change_id`, or every change of the run `run_id` not yet put back, the last first (see
        the module). `own` are Tureen's own folders, the Flatpak's `workspace` not among them. KeyError for a change there is none of. The answer:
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
            rows = [row for row in reversed(self.changes(run_id=run_id)) if row['reverted_at'] is None]
        own = tuple(own)
        answer: dict = {'reverted': [], 'changedSince': [], 'refused': []}
        expected: dict = {}  # a path: what it holds now, then what it will once the later changes are put back
        planned = []
        for row in rows:
            path = row['path']
            reason = (REVERTED if row['reverted_at'] is not None
                      else LOST if row['before_mode'] is not None and row['before_sha256'] is None
                      else PROTECTED if protected(path, own, workspace) else None)
            if reason is None:
                now = expected[path] if path in expected else state(path)
                if now == _MOVED:
                    reason = MOVED
            if reason is not None:
                answer['refused'].append(_named(row, reason))
                continue
            planned.append((row, now))
            expected[path] = row['before_sha256'] if row['before_mode'] is not None else None
        allowed = set(forced or ())

        def overwrites(row) -> bool:
            return force or row['id'] in allowed
        changed = [row for row, now in planned if now != row['after_sha256'] and not overwrites(row)]
        if changed:
            answer['changedSince'] = [_named(row) for row in changed]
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


__all__ = ['BEFORE_MEDIA', 'FAILED', 'FileChangeDatabase', 'KEPT', 'LOST', 'MOVED', 'PROTECTED', 'REASONS',
           'REVERTED', 'SCHEMA', 'migrate_file_changes', 'protected', 'state']
