"""The artifact store: bytes kept as files in the data folder, each named by a row in `artifacts`.

A file is written and synced first, then its row is inserted, alone or in the transaction of the event
that names it; a crash between them leaves a file with no row, which the sweep removes. Removing goes
the other way: the rows first, then the files. No client is given a path; bytes are read through here.
"""
import hashlib
import logging
import os
import re
import tempfile
import time
import uuid
from contextlib import contextmanager
from dataclasses import dataclass, field
from typing import List, Optional

from .artifact_ids import ArtifactDamaged, ArtifactMissing, ArtifactTaken, check_id
from .sent_files import is_pdf_type, pdf_pages
from .store_common import Repository

log = logging.getLogger(__name__)

# How long an artifact no run and no draft has taken is kept, in seconds.
UNTAKEN_LIFETIME = 24 * 60 * 60
# A handle's kind: `image` in `image#1`.
KIND = re.compile(r'[a-z]+')
PREFIX_FOLDER = re.compile(r'[0-9a-f]{2}')
CHUNK = 1 << 20
# The columns a row is written with. A PDF's `pages` is written apart, only where there are some.
COLUMNS = 'id, session_id, run_id, name, media_type, size, sha256, created_at'


@dataclass(frozen=True)
class ArtifactFile:
    """A file written and synced under its id, waiting for its row. `kind` asks for a handle; None for none.
    `pages`, a PDF's, as the store counted them when the file was written: None for any other file, and for a PDF
    that cannot be read."""
    id: str
    media_type: str
    size: int
    sha256: str
    kind: Optional[str] = None
    pages: Optional[int] = None


@dataclass
class Swept:
    """What a sweep did: files with no row removed (paths inside the folder), untaken rows removed with
    their files, and rows whose file is missing, which are left as they are."""
    strays: List[str] = field(default_factory=list)
    expired: List[str] = field(default_factory=list)
    missing: List[str] = field(default_factory=list)


def _sync_folder(path):
    fd = os.open(path, os.O_RDONLY | os.O_DIRECTORY)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)


class ArtifactWriter:
    """Writes one artifact's file in pieces. `finish` makes it an `ArtifactFile`; leaving unfinished removes it."""

    def __init__(self, folder, artifact_id, media_type, kind):
        self.id, self.media_type, self.kind = artifact_id, media_type, kind
        self._folder = folder
        fd, self._temp = tempfile.mkstemp(dir=folder, prefix=f'.{artifact_id}.', suffix='.tmp')
        os.fchmod(fd, 0o600)
        self._file = os.fdopen(fd, 'wb')
        self._digest = hashlib.sha256()
        self._size = 0
        self._done = False

    def write(self, data):
        if self._done:
            raise ValueError('The artifact is already finished')
        self._file.write(data)
        self._digest.update(data)
        self._size += len(data)

    def finish(self):
        """Sync the file and give it its id's name; the row is the caller's next step. A PDF's pages are counted
        here, once, whoever wrote it."""
        if self._done:
            raise ValueError('The artifact is already finished')
        self._file.flush()
        os.fsync(self._file.fileno())
        self._file.close()
        pages = None
        if is_pdf_type(self.media_type):
            try:
                with open(self._temp, 'rb') as source:
                    pages = pdf_pages(source)
            except ValueError:
                pages = None
        os.replace(self._temp, os.path.join(self._folder, self.id))
        _sync_folder(self._folder)
        self._done = True
        return ArtifactFile(self.id, self.media_type, self._size, self._digest.hexdigest(), self.kind, pages)

    def abort(self):
        if self._done:
            return
        self._done = True
        self._file.close()
        try:
            os.unlink(self._temp)
        except FileNotFoundError:
            pass

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self.abort()


class ArtifactDatabase(Repository):
    """Artifacts: their rows, and their files under `folder` at `<first two characters of the id>/<id>`.

    Folders are 0700 and files 0600. A method given `conn` works inside that transaction and leaves
    committing to the caller; without one it opens and commits its own.
    """

    def __init__(self, connections, folder):
        super().__init__(connections)
        self.folder = folder

    def make_folder(self):
        """Create the folder the files are kept in, if it is missing."""
        self._make_folder(self.folder)

    # Writing.

    def write(self, data, media_type, kind=None):
        """Write a whole artifact's file; returns the `ArtifactFile` whose row `add` inserts."""
        with self.writer(media_type, kind) as writer:
            writer.write(data)
            return writer.finish()

    def writer(self, media_type, kind=None):
        """Start an artifact's file, to be written in pieces."""
        if kind is not None and not KIND.fullmatch(kind):
            raise ValueError(f'Not a handle kind: {kind!r}')
        artifact_id = str(uuid.uuid4())
        folder = os.path.join(self.folder, artifact_id[:2])
        self._make_folder(self.folder)
        self._make_folder(folder)
        return ArtifactWriter(folder, artifact_id, media_type, kind)

    def add(self, file, session_id=None, run_id=None, at=None, conn=None):
        """Insert the row of a written file; returns the row. A run's artifact takes the run's session.

        A handle (`image#1`) is the next number for its kind in the session, given in this transaction;
        a handle needs a session.
        """
        at = time.time() if at is None else at
        with self._transaction(conn) as conn:
            if run_id is not None:
                session_id = self._run_session(conn, run_id, session_id)
            name = None
            if file.kind is not None:
                if session_id is None:
                    raise ValueError('A handle needs a session')
                name = self._next_handle(conn, session_id, file.kind)
            conn.execute(f'INSERT INTO artifacts({COLUMNS}) VALUES (?,?,?,?,?,?,?,?)',
                         (file.id, session_id, run_id, name, file.media_type, file.size, file.sha256, at))
            if file.pages is not None:
                conn.execute('UPDATE artifacts SET pages=? WHERE id=?', (file.pages, file.id))
            return self._row(conn, file.id)

    def set_pages(self, artifact_id, pages, conn=None):
        """Keep the pages of a PDF stored with none (one the daemon could not read as it was stored), counted when it was first read to be sent; a row that has some keeps them."""
        check_id(artifact_id)
        with self._transaction(conn) as conn:
            conn.execute('UPDATE artifacts SET pages=? WHERE id=? AND pages IS NULL', (pages, artifact_id))

    def store(self, data, media_type, kind=None, session_id=None, at=None):
        """Write the file, then its row on its own, taken by no run: a draft's image, or an upload ahead of a request."""
        return self.add(self.write(data, media_type, kind), session_id=session_id, at=at)

    def take(self, artifact_id, run_id, conn=None):
        """Give an untaken artifact to a run, and to the run's session. Taking one another run has is refused."""
        check_id(artifact_id)
        with self._transaction(conn) as conn:
            row = self._row(conn, artifact_id)
            if row is None:
                raise KeyError(artifact_id)
            if row['run_id'] == run_id:
                return row
            if row['run_id'] is not None:
                raise ArtifactTaken(artifact_id, row['run_id'])
            session_id = self._run_session(conn, run_id, row['session_id'])
            conn.execute('UPDATE artifacts SET run_id=?, session_id=? WHERE id=? AND run_id IS NULL',
                         (run_id, session_id, artifact_id))
            return self._row(conn, artifact_id)

    # Reading.

    def get(self, artifact_id):
        """The artifact's row, or None."""
        check_id(artifact_id)
        with self._get_conn() as conn:
            return self._row(conn, artifact_id)

    def find(self, session_id, name):
        """The session's artifact with a handle, or None."""
        with self._get_conn() as conn:
            row = conn.execute('SELECT * FROM artifacts WHERE session_id=? AND name=?',
                               (session_id, name)).fetchone()
        return None if row is None else dict(row)

    def read(self, artifact_id, offset=0, length=None):
        """The artifact's bytes, whole or `length` of them from `offset`. A missing file raises `ArtifactMissing`."""
        if offset < 0 or (length is not None and length < 0):
            raise ValueError('offset and length must not be negative')
        if self.get(artifact_id) is None:
            raise KeyError(artifact_id)
        try:
            with open(self._path(artifact_id), 'rb') as source:
                source.seek(offset)
                return source.read() if length is None else source.read(length)
        except FileNotFoundError:
            raise ArtifactMissing(artifact_id) from None

    def read_piece(self, artifact_id, offset=0, length=None):
        """The artifact's row and `length` of its bytes from `offset` (to its end without). KeyError for no row;
        `ArtifactMissing` for a file gone; `ArtifactDamaged` for one whose size is not the row's, or, read whole,
        whose sha256 is not."""
        row = self.get(artifact_id)
        if row is None:
            raise KeyError(artifact_id)
        try:
            with open(self._path(artifact_id), 'rb') as source:
                if os.fstat(source.fileno()).st_size != row['size']:
                    raise ArtifactDamaged(artifact_id)
                source.seek(offset)
                data = source.read() if length is None else source.read(length)
        except FileNotFoundError:
            raise ArtifactMissing(artifact_id) from None
        if offset == 0 and len(data) == row['size'] and hashlib.sha256(data).hexdigest() != row['sha256']:
            raise ArtifactDamaged(artifact_id)
        return row, data

    def verify(self, artifact_id):
        """Check the file against its row's size and sha256; returns the row, or raises `ArtifactMissing` or `ArtifactDamaged`."""
        row = self.get(artifact_id)
        if row is None:
            raise KeyError(artifact_id)
        digest, size = hashlib.sha256(), 0
        try:
            with open(self._path(artifact_id), 'rb') as source:
                while piece := source.read(CHUNK):
                    digest.update(piece)
                    size += len(piece)
        except FileNotFoundError:
            raise ArtifactMissing(artifact_id) from None
        if size != row['size'] or digest.hexdigest() != row['sha256']:
            raise ArtifactDamaged(artifact_id)
        return row

    def opened(self, artifact_id):
        """The artifact's file, checked against its row (`verify`) and open to read, for one read in pieces and never held
        whole; the caller closes it."""
        self.verify(artifact_id)
        try:
            return open(self._path(artifact_id), 'rb')
        except FileNotFoundError:
            raise ArtifactMissing(artifact_id) from None

    # Removing: the rows, then the files.

    def remove(self, artifact_id):
        """Remove one artifact, row then file. Returns whether there was one."""
        check_id(artifact_id)
        with self._transaction(None) as conn:
            removed = self.delete_rows(conn, [artifact_id])
        self.remove_files(removed)
        return bool(removed)

    @staticmethod
    def held_by_session(conn, session_id):
        """The ids of a session's artifacts, and of the untaken ones its drafts hold."""
        return [row[0] for row in conn.execute(
            """SELECT id FROM artifacts WHERE session_id=?
               UNION SELECT d.artifact_id FROM drafts r JOIN draft_artifacts d ON d.draft_id=r.id
                   JOIN artifacts a ON a.id=d.artifact_id WHERE r.session_id=? AND a.run_id IS NULL""",
            (session_id, session_id))]

    @staticmethod
    def held_by_draft(conn, draft_id):
        """The ids of the untaken artifacts a draft holds; those a run has taken stay with the run."""
        return [row[0] for row in conn.execute(
            """SELECT d.artifact_id FROM draft_artifacts d JOIN artifacts a ON a.id=d.artifact_id
               WHERE d.draft_id=? AND a.run_id IS NULL""", (draft_id,))]

    def remove_untaken(self, artifact_id):
        """Remove the artifact if no session, run or draft holds it: one written only to be read once. Returns
        whether it was removed."""
        check_id(artifact_id)
        with self._transaction(None) as conn:
            held = conn.execute(
                """SELECT 1 FROM artifacts WHERE id=? AND (session_id IS NOT NULL OR run_id IS NOT NULL)
                   UNION SELECT 1 FROM draft_artifacts WHERE artifact_id=?""", (artifact_id, artifact_id)).fetchone()
            removed = [] if held else self.delete_rows(conn, [artifact_id])
        self.remove_files(removed)
        return bool(removed)

    @staticmethod
    def delete_rows(conn, ids):
        """Delete the rows, in the caller's transaction; returns the ids that had one."""
        deleted = []
        for artifact_id in ids:
            if conn.execute('DELETE FROM artifacts WHERE id=?', (artifact_id,)).rowcount:
                deleted.append(artifact_id)
        return deleted

    def remove_files(self, ids):
        """Remove the files of rows already deleted and committed. One already gone is no fault, and one that cannot be removed is a
        stray, which is logged and goes as Tureen starts again (`sweep`): what was committed stands, and its caller must not take it for undone."""
        for artifact_id in ids:
            self._unlink(self._path(artifact_id))

    @staticmethod
    def _unlink(path):
        """Remove a file that no row names. Whether it is gone: one that cannot be removed is logged, and stops nothing."""
        try:
            os.unlink(path)
        except FileNotFoundError:
            pass
        except OSError:
            log.exception('The file %s could not be removed', path)
            return False
        return True

    def sweep(self, now=None, lifetime=UNTAKEN_LIFETIME):
        """Tidy the folder as the owning process starts. Returns a `Swept`.

        Removes rows, with their files, that no run and no draft took within `lifetime`; then every file
        with no row, leftover temporary files included; one that cannot be removed stays. A row whose file is missing is reported, not repaired.
        It assumes nothing else is writing: a file written but not yet given its row would be taken for a stray.
        """
        now = time.time() if now is None else now
        swept = Swept()
        with self._transaction(None) as conn:
            old = [row[0] for row in conn.execute(
                """SELECT id FROM artifacts a WHERE run_id IS NULL AND created_at<?
                   AND NOT EXISTS (SELECT 1 FROM draft_artifacts d WHERE d.artifact_id=a.id)""",
                (now - lifetime,))]
            swept.expired = self.delete_rows(conn, old)
        self.remove_files(swept.expired)
        with self._get_conn() as conn:
            rows = {row[0] for row in conn.execute('SELECT id FROM artifacts')}
        found = set()
        if os.path.isdir(self.folder):
            for entry in os.scandir(self.folder):
                if entry.is_dir(follow_symlinks=False) and PREFIX_FOLDER.fullmatch(entry.name):
                    for item in os.scandir(entry.path):
                        if item.is_dir(follow_symlinks=False):
                            continue
                        if item.is_file(follow_symlinks=False) and item.name in rows and item.name[:2] == entry.name:
                            found.add(item.name)
                        elif self._unlink(item.path):
                            swept.strays.append(os.path.join(entry.name, item.name))
                elif not entry.is_dir(follow_symlinks=False) and self._unlink(entry.path):
                    swept.strays.append(entry.name)
        swept.missing = sorted(rows - found)
        return swept

    # Inside a transaction.

    @contextmanager
    def _transaction(self, conn):
        if conn is not None:
            yield conn
            return
        with self._get_conn() as own:
            own.execute('BEGIN IMMEDIATE')
            yield own
            own.commit()

    @staticmethod
    def _row(conn, artifact_id):
        row = conn.execute('SELECT * FROM artifacts WHERE id=?', (artifact_id,)).fetchone()
        return None if row is None else dict(row)

    @staticmethod
    def _run_session(conn, run_id, session_id):
        row = conn.execute('SELECT session_id FROM runs WHERE id=?', (run_id,)).fetchone()
        if row is None:
            raise KeyError(run_id)
        if session_id is not None and session_id != row[0]:
            raise ArtifactTaken(run_id, session_id)
        return row[0]

    @staticmethod
    def _next_handle(conn, session_id, kind):
        start = len(kind) + 2
        number = conn.execute(
            'SELECT coalesce(max(CAST(substr(name, ?) AS INTEGER)), 0) + 1 FROM artifacts '
            'WHERE session_id=? AND name GLOB ?', (start, session_id, f'{kind}#[0-9]*')).fetchone()[0]
        return f'{kind}#{number}'

    def _path(self, artifact_id):
        check_id(artifact_id)
        return os.path.join(self.folder, artifact_id[:2], artifact_id)

    @staticmethod
    def _make_folder(path):
        try:
            os.mkdir(path, 0o700)
        except FileExistsError:
            return
        os.chmod(path, 0o700)
        _sync_folder(os.path.dirname(path) or '.')
