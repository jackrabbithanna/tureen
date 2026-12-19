"""Tureen's own calls on artifacts, as the engine makes them in process: an artifact's bytes read in pieces, and
bytes stored as an artifact no run has taken yet, whole or in pieces, for a request or a draft to name by its
`tureen:artifact/<id>` URL. No path is given or taken; a missing file and a damaged one are errors of their own.

`read_whole` and `write_whole` are how a client reads and writes an artifact of any size through either form of
the engine, in pieces of `own.PIECE`."""
import base64
import binascii
import hashlib
import threading
import time
import uuid
from typing import Any, Optional

from ..artifact_ids import ArtifactDamaged, ArtifactMissing, artifact_url, check_id
from ..sent_files import PDF, is_pdf_type
from . import own
from .errors import (ArtifactDamagedError, ArtifactMissingError, ArtifactNotFoundError, UnsupportedOperationError,
                     UploadNotFoundError, invalid)


def _bytes(text: str) -> bytes:
    try:
        return base64.b64decode(text, validate=True)
    except (binascii.Error, ValueError):
        raise invalid('data: not base64', ('data',)) from None


def _artifact(params) -> str:
    try:
        return check_id(params['artifactId'])
    except ValueError:
        raise invalid('artifactId: not an artifact id', ('artifactId',)) from None


class _Upload:
    def __init__(self, owner, context_id, draft_id):
        self.owner, self.context_id, self.draft_id = owner, context_id, draft_id
        self.writer = None  # its file, once its first piece is written
        self.size = 0
        self.at = time.monotonic()
        self.busy = True  # a piece of it is being written: not to be swept


class ArtifactCalls(own.Part):
    """The engine's calls on artifacts (`Engine` is made of this). Its state: the uploads in pieces still open."""

    def _init_artifacts(self):
        self._uploads: dict = {}  # id -> _Upload
        self._uploads_lock = threading.Lock()

    def read_artifact(self, params: Any) -> dict:
        """`artifacts/read`: `length` bytes (at most `own.PIECE_MOST`, that many without) from `offset`, as base64,
        with the artifact's `mediaType`, `size` and `sha256`; a read past the end gives none. A read that reaches
        the end of an export's text lets it go (`sessions/export`)."""
        params = own.params('artifacts/read', self._in(params))
        artifact_id = _artifact(params)
        offset = params.get('offset', 0)
        try:
            row, data = self.artifact_store.read_piece(artifact_id, offset, params.get('length', own.PIECE_MOST))
        except KeyError:
            raise ArtifactNotFoundError('There is no such artifact', {'artifactId': artifact_id}) from None
        except ArtifactMissing:
            raise ArtifactMissingError("The artifact's file is gone", {'artifactId': artifact_id}) from None
        except ArtifactDamaged:
            raise ArtifactDamagedError("The artifact's file is damaged", {'artifactId': artifact_id}) from None
        if offset + len(data) >= row['size'] and artifact_id in self._exports:
            self._drop_export(artifact_id)
        return self._out({'artifactId': artifact_id, 'mediaType': row['media_type'], 'size': row['size'],
                          'sha256': row['sha256'], 'offset': offset, 'data': base64.b64encode(data).decode('ascii')})

    def artifact_held(self, artifact_id: str) -> Optional[dict]:
        """In process, for the daemon's MCP server, not a call of the protocol: the artifact's `sessionId` (None when
        no session holds it) and that session's `origin` (None likewise), its handle (`name`, None without one),
        `mediaType`, `size` and `sha256`; None when `artifact_id` is not an artifact id or names none."""
        try:
            row = self.artifact_store.get(artifact_id)
        except ValueError:
            return None
        if row is None:
            return None
        session = self.run_store.get_session(row['session_id']) if row['session_id'] else None
        return {'artifactId': row['id'], 'sessionId': row['session_id'],
                'origin': session['origin'] if session is not None else None, 'name': row['name'],
                'mediaType': row['media_type'], 'size': row['size'], 'sha256': row['sha256']}

    def write_artifact(self, params: Any) -> dict:
        """`artifacts/write`: store bytes as an artifact no run has taken, for a request or a draft to name.

        Whole: `{mediaType, data, contextId?, draftId?, pages?}` gives `{artifactId, url, mediaType, size, sha256}`.
        A PDF's pages are counted as it is stored, whether `pages` (taken for a PDF alone) is given or not, and the
        count kept is the daemon's (none for one it cannot read, broken or with a password). With
        `contextId` or `draftId`, one that session's runs or that draft hold already with the same bytes and type
        is given instead, and nothing is stored twice. In pieces: the first with `more: true` gives `{uploadId,
        size}`; each next is `{uploadId, data, more}`, and the one without `more` stores it. At most
        `own.MOST_UPLOAD_BYTES` in all, and `own.MOST_UPLOADS` open at once. An upload whose next piece does not
        come within `own.UPLOAD_SECONDS` is dropped (`UploadNotFoundError` then), as are those of a connection
        that closes."""
        return self._write_artifact(params, None)

    def _write_artifact(self, params: Any, owner) -> dict:
        params = own.params('artifacts/write', self._in(params))
        if 'pages' in params and not is_pdf_type(params['mediaType']):
            raise invalid(f'pages: only a PDF ({PDF}) has pages', ('pages',))
        data = _bytes(params['data'])
        self._sweep_uploads()
        if 'uploadId' in params:
            upload_id = params['uploadId']
            with self._uploads_lock:
                upload = self._uploads.get(upload_id)
                if upload is None or upload.busy:
                    raise UploadNotFoundError('There is no such upload open', {'uploadId': upload_id})
                upload.busy = True
        else:
            self._check_open()  # no upload is begun once the engine stops
            upload_id = str(uuid.uuid4())
            upload = _Upload(owner, params.get('contextId'), params.get('draftId'))
            if params.get('more'):
                with self._uploads_lock:  # counted and registered at once
                    if len(self._uploads) >= own.MOST_UPLOADS:
                        raise UnsupportedOperationError('Too many uploads are open')
                    self._uploads[upload_id] = upload
                self.later(own.UPLOAD_SECONDS + 1, self._sweep_uploads)
        try:
            if upload.size + len(data) > own.MOST_UPLOAD_BYTES:
                raise invalid(f'data: an upload holds at most {own.MOST_UPLOAD_BYTES} bytes', ('data',))
            if upload.writer is None:
                upload.writer = self.artifact_store.writer(params['mediaType'])
            upload.writer.write(data)
            upload.size += len(data)
            if params.get('more'):
                with self._uploads_lock:
                    upload.at, upload.busy = time.monotonic(), False
                return self._out({'uploadId': upload_id, 'size': upload.size})
            file = upload.writer.finish()
        except BaseException:
            self._drop_upload(upload_id, upload)
            raise
        with self._uploads_lock:
            self._uploads.pop(upload_id, None)
        try:
            artifact_id, media_type = self.write(lambda: self.run_store.adopt(file, upload.context_id, upload.draft_id))
        except BaseException:
            self.artifact_store.remove_files([file.id])  # adopt removes it too when it ran; this when it did not
            raise
        return self._out({'artifactId': artifact_id, 'url': artifact_url(artifact_id), 'mediaType': media_type,
                          'size': file.size, 'sha256': file.sha256})

    def _drop_upload(self, upload_id, upload):
        with self._uploads_lock:
            self._uploads.pop(upload_id, None)
        if upload.writer is not None:
            upload.writer.abort()

    def _sweep_uploads(self, every=False, owner=None):
        """Drop the uploads whose next piece is late, or those `owner` began (every one with `every`), their files
        removed. One whose piece is being written is left to that write."""
        now = time.monotonic()
        with self._uploads_lock:
            dropped = [self._uploads.pop(key) for key, upload in list(self._uploads.items())
                       if not upload.busy and (every or (owner is not None and upload.owner is owner)
                                               or now - upload.at > own.UPLOAD_SECONDS)]
        for upload in dropped:
            if upload.writer is not None:
                upload.writer.abort()


def read_whole(engine, artifact_id: str) -> tuple:
    """An artifact's bytes and media type, read in pieces through `engine` (in process or a client). The pieces
    are checked against the artifact's sha256: one that changed or was damaged meanwhile raises
    `ArtifactDamagedError`; the engine's own errors are raised as they come."""
    pieces, offset, digest = [], 0, hashlib.sha256()
    first: Optional[dict] = None
    while True:
        read = engine.read_artifact({'artifactId': artifact_id, 'offset': offset, 'length': own.PIECE})
        first = first or read
        data = base64.b64decode(read['data'])
        pieces.append(data)
        digest.update(data)
        offset += len(data)
        if not data or offset >= read['size']:
            break
    if offset != first['size'] or digest.hexdigest() != first['sha256']:
        raise ArtifactDamagedError("The artifact's file is damaged", {'artifactId': artifact_id})
    return b''.join(pieces), first['mediaType']


def write_whole(engine, data: bytes, media_type: str, context_id: Optional[str] = None,
                draft_id: Optional[str] = None, pages: Optional[int] = None) -> dict:
    """Store `data` through `engine` as an artifact no run has taken, in pieces of `own.PIECE`: the result of
    `artifacts/write`'s last piece. `pages`, a PDF's as the client counted them."""
    first: dict = {'mediaType': media_type}
    if pages is not None:
        first['pages'] = pages
    if context_id:
        first['contextId'] = context_id
    if draft_id:
        first['draftId'] = draft_id
    if len(data) <= own.PIECE:
        return engine.write_artifact({**first, 'data': base64.b64encode(data).decode('ascii')})
    upload, made = None, {}
    for start in range(0, len(data), own.PIECE):
        piece = base64.b64encode(data[start:start + own.PIECE]).decode('ascii')
        more = start + own.PIECE < len(data)
        params = {'uploadId': upload, 'data': piece} if upload else {**first, 'data': piece}
        made = engine.write_artifact({**params, 'more': True} if more else params)
        upload = made.get('uploadId', upload)
    return made
