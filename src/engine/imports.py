"""Tureen's own calls that bring documents into the knowledge library, as the engine makes them in process: a file
read and its text extracted, a web page fetched and extracted, each held as a preview for the user to review; then
added to a collection, or let go.

A file crosses as bytes: the window writes it as an artifact (`artifacts/write`, in pieces, at most
`knowledge.MAX_FILE` here) and `documents/extract` names it, as a chat's attachments cross. The engine never opens
a path a client names, so a client may give only what it could read itself, and a daemon in another sandbox reads
the same bytes. The artifact is removed once read, unless a session, run or draft holds it.

A web page is fetched by the engine, with every protection of `web_import.fetch_url`: only http and https, no
user or password in the address, at most five redirects each checked again, at most `web_import.MAX_DOWNLOAD`
whether the server says its length or not, within `web_import.REQUEST_TIMEOUT`. Its download is kept with the
preview, so the user may extract it again with a CSS selector without fetching it again. Only the window may ask
for a fetch (`calls.OWN_ACCESS`): it reaches whatever the daemon's machine reaches.

Extraction and fetching are the library's import jobs (`knowledge.IMPORT`, two at once); adding is a collection
job. A preview is its connection's: only that connection may read, extract again, add or discard it (another is
told there is none), and it is let go when the connection closes or the engine stops, when it has waited
`PREVIEW_SECONDS` (swept every `SWEEP_SECONDS`), when its job is cancelled or fails, and once it is added. At most
`MOST_PREVIEWS` are held, at most `OWNER_MOST` by a connection that is not the window, which keeps `WINDOW_ROOM` of
them; their downloads, files and text at most `HELD_BYTES` in all.

Downloads are kept in the engine's own folder beside its database (`DOWNLOADS`), which only the engine holding the
data folder's lock uses: what a crash left there is removed when the engine starts, and the folder when it stops,
once its jobs have ended."""
import os
import shutil
import tempfile
import threading
import time
import uuid
from gettext import gettext as _
from typing import Any, Optional

from ..artifact_ids import ArtifactDamaged, ArtifactMissing
from ..knowledge import MAX_FILE, check_cancel, check_caption, extract_document, make_document
from ..mcp import addresses
from ..notifications import plain
from ..origin_store import SERVER
from ..web_import import MAX_CACHE, MAX_DOWNLOAD, extract_download, fetch_url, normalize_url
from . import own
from .errors import ArtifactNotFoundError, ClientNotPermittedError, KnowledgeNotFoundError, KnowledgeRefusedError
from .library import REFUSALS, _refused

MOST_PREVIEWS = 64
# What a connection that is not the window may hold, and what of `MOST_PREVIEWS` such connections leave the window.
OWNER_MOST = 16
WINDOW_ROOM = 16
# Twice the window's own cache of downloads (`web_import.MAX_CACHE`): two import dialogs at once.
HELD_BYTES = 2 * MAX_CACHE
PREVIEW_SECONDS = 6 * 60 * 60
SWEEP_SECONDS = 10 * 60
# The folder of the downloads held, beside the database: the engine's own.
DOWNLOADS = 'page-downloads'
# The most characters kept of the server's name and of the address a document came from.
SERVER_MOST = 300
ADDRESS_MOST = 2000


def _window(owner) -> bool:
    """Whether a preview's owner is the window: in process (no caller), or a connection of the window's kind."""
    return owner is None or getattr(owner, 'kind', None) == 'window'


def _held_bytes(document) -> int:
    """What a preview's document holds in memory: its text, as UTF-8, and its image."""
    if not document:
        return 0
    media = document.get('media') or {}
    return len(document.get('text', '').encode('utf-8', 'surrogatepass')) + len(media.get('data') or b'')


def _from_server(given: dict) -> dict:
    """The record of a document an outside MCP server gave (`origin_store`), of `documents/import`'s `origin`: the server's
    name and the address on one line each, within their bounds, and no sign-in in the address."""
    server, address = (' '.join(plain(given[key]).split()) for key in ('server', 'address'))
    return {'kind': SERVER, 'server': server[:SERVER_MOST], 'address': addresses.split(address).shown[:ADDRESS_MOST]}


class Preview:
    """A document extracted and held for review."""

    def __init__(self, owner, url=''):
        self.id = str(uuid.uuid4())
        self.owner, self.url = owner, url
        self.document: Optional[dict] = None
        self.warnings: list = []
        self.source: Optional[dict] = None
        self.download: Any = None
        self.expected: Optional[dict] = None
        self.selector = ''
        self.error = ''
        self.reserved = 0  # bytes a job at work may hold
        self.held = 0  # bytes its document holds, once extracted
        self.busy = False
        self.at = time.monotonic()

    def discard(self):
        if self.download is not None:
            self.download.discard()
            self.download = None

    def record(self) -> dict:
        document = self.document or {}
        made: dict = {'previewId': self.id, 'title': document.get('title', ''),
                      'filename': document.get('filename', ''), 'characters': len(document.get('text', '')),
                      'warnings': list(self.warnings), 'size': self.download.size if self.download else 0,
                      'pages': [{'page': page['page'], 'start': page['start'], 'end': page['end']}
                                for page in document.get('pages', ())]}
        if document:
            made['contentHash'] = document['content_hash']
        media = document.get('media')
        if media:
            made.update(mediaType=media['mime'], width=media['width'], height=media['height'])
        if self.url:
            made['sourceUrl'] = self.url
            made['selector'] = self.selector
        if self.download is not None:
            made.update(finalUrl=self.download.final_url, contentType=self.download.content_type)
        if self.error:
            made['error'] = self.error
        if self.expected:
            made['expected'] = {'id': self.expected['id'], 'title': self.expected['title'],
                                'contentHash': self.expected['content_hash']}
        return made


class ImportCalls(own.Part):
    """The engine's calls that import documents (`Engine` is made of this). Its state: the previews held."""

    _knowledge: Any

    def _init_imports(self):
        self._previews: dict = {}  # id -> Preview
        self._previews_lock = threading.Lock()
        self._downloads: Optional[str] = None  # the folder of the downloads held, made when first needed
        self._sweeping = False  # a sweep is due on the timer
        # The library's searches clients named (`library.LibraryCalls._begin_search`): (id of its owner, searchId)
        # -> [owner, Gio.Cancellable, whether it was cancelled before it began].
        self._searches: dict = {}
        self._searches_guard = threading.Lock()
        self._downloads_root = self._downloads_folder()
        if self._downloads_root is not None:
            shutil.rmtree(self._downloads_root, ignore_errors=True)  # what a crash left of this engine's

    def _downloads_folder(self) -> Optional[str]:
        """The engine's own folder of downloads, beside its database; None for a database in memory, whose
        downloads go to a folder of the system's made for this engine alone."""
        path = getattr(getattr(self.storage, 'db', None), 'db_path', None)
        if not isinstance(path, str) or not os.path.isabs(path):
            return None
        return os.path.join(os.path.dirname(path), DOWNLOADS)

    # Previews.

    def _hold(self, owner, url='') -> Preview:
        self._sweep_previews()
        with self._previews_lock:
            others = [p for p in self._previews.values() if not _window(p.owner)]
            if (len(self._previews) >= MOST_PREVIEWS or not _window(owner) and (
                    len(others) >= MOST_PREVIEWS - WINDOW_ROOM
                    or sum(1 for p in others if p.owner is owner) >= OWNER_MOST)):
                raise KnowledgeRefusedError(_('Too many documents are waiting for review. Add or skip some, '
                                              'then try again.'))
            preview = Preview(owner, url)
            self._previews[preview.id] = preview
            due, self._sweeping = not self._sweeping, True
        if due:
            self.later(SWEEP_SECONDS, self._sweep_due)
        return preview

    def _sweep_due(self):
        """The timer's sweep: previews waiting too long are let go, and another sweep is due while any is held."""
        self._sweep_previews()
        with self._previews_lock:
            self._sweeping = bool(self._previews)
            due = self._sweeping
        if due:
            self.later(SWEEP_SECONDS, self._sweep_due)

    def _preview(self, preview_id, owner, idle=True) -> Preview:
        """The preview of that id `owner` holds; another's is not found, as one let go is."""
        with self._previews_lock:
            preview = self._previews.get(preview_id)
            if preview is None or preview.owner is not owner:
                raise KnowledgeNotFoundError(_('This preview was discarded. Fetch or choose the document again.'),
                                             {'previewId': preview_id})
            if idle and preview.busy:
                raise KnowledgeRefusedError(_('This document is still being extracted.'))
            preview.at = time.monotonic()
            return preview

    def _let_go(self, preview: Preview):
        with self._previews_lock:
            self._previews.pop(preview.id, None)
        preview.discard()

    def _sweep_previews(self, every=False, owner=None):
        """Let go of the previews `owner` holds (every one with `every`), and those waiting `PREVIEW_SECONDS`.
        One a job works on is let go when the job sees it is gone."""
        now = time.monotonic()
        with self._previews_lock:
            dropped = [self._previews.pop(key) for key, preview in list(self._previews.items())
                       if every or (owner is not None and preview.owner is owner)
                       or (not preview.busy and now - preview.at > PREVIEW_SECONDS)]
        for preview in dropped:
            if not preview.busy:
                preview.discard()

    def _remove_downloads(self):
        """Remove the folder of downloads, once no job writes there (the engine has stopped)."""
        with self._previews_lock:
            folder, self._downloads = self._downloads, None
        if folder is not None:
            shutil.rmtree(folder, ignore_errors=True)

    def _held(self, preview_id) -> bool:
        with self._previews_lock:
            return preview_id in self._previews

    def _used(self, but=None) -> int:
        """The bytes the previews hold, or may hold once their jobs end; with the lock held."""
        return sum(max(p.download.size if p.download else 0, p.reserved) + p.held
                   for p in self._previews.values() if p is not but)

    def _hold_room(self, preview: Preview, size: int):
        """Count what a job may bring the preview against `HELD_BYTES`, or refuse it."""
        with self._previews_lock:
            if self._used(preview) + size > HELD_BYTES:
                raise KnowledgeRefusedError(_('Save or skip reviewed pages to make room for queued downloads.'))
            preview.reserved = size

    def _reserve_download(self, preview: Preview):
        """Count a fetch's most against `HELD_BYTES`, or refuse it; the folder it downloads to."""
        self._hold_room(preview, MAX_DOWNLOAD)
        with self._previews_lock:
            if self._downloads is None:
                if self._downloads_root is not None:
                    os.makedirs(self._downloads_root, mode=0o700, exist_ok=True)
                    self._downloads = self._downloads_root
                else:
                    self._downloads = tempfile.mkdtemp(prefix='tureen-urls-')
            return self._downloads

    def _preview_media(self, preview_id, owner) -> Optional[dict]:
        return (self._preview(preview_id, owner).document or {}).get('media')

    def _job(self, preview: Preview, title: str, work, never_ran=None) -> dict:
        """Begin the import job doing `work(cancel, progress)` for the preview; its id. The preview is let go if
        the job cannot begin, fails or is cancelled, its download with it, as the window's own import did: also
        when it is cancelled before its work begins, which `never_ran()` is then told."""
        preview.busy = True
        ran = threading.Event()

        def run(cancel, progress):
            ran.set()
            try:
                try:
                    work(cancel, progress)
                except OSError as exc:  # its message would name the engine's files
                    raise ValueError(_('This document could not be read: {0}').format(
                        exc.strerror or _('Error occurred.'))) from None
                check_cancel(cancel)
                with self._previews_lock:
                    preview.reserved, preview.held = 0, _held_bytes(preview.document)
                    over = self._used() > HELD_BYTES
                if over:
                    raise ValueError(_('Save or skip reviewed pages to make room for queued downloads.'))
            except BaseException:
                preview.busy = False
                self._let_go(preview)
                raise
            preview.busy = False
            if not self._held(preview.id):  # let go while it worked
                preview.discard()
                check_cancel(cancel)
            return preview.record()

        def ended():
            if not ran.is_set():  # cancelled while it waited its turn: its work never ran
                preview.busy, preview.reserved = False, 0
                self._let_go(preview)
                if never_ran is not None:
                    never_ran()
        try:
            job = self._knowledge().submit(title, run, importing=True, outcome=lambda record: record,
                                           metadata={'preview': preview.id, 'after': [ended]})
        except REFUSALS as exc:
            preview.busy = False
            self._let_go(preview)
            if never_ran is not None:
                never_ran()
            raise _refused(exc) from None
        return self._out({'jobId': job['id']})

    # The calls.

    def extract_document(self, params: Any) -> dict:
        """`documents/extract`: extract the text, or the image, of a file the client wrote as an artifact; the
        job doing it, which ends with the preview (`Preview`)."""
        return self._extract(params, None)

    def _forget_artifact(self, artifact_id):
        """Remove an artifact written only to be read here, unless something took it."""
        self.write(lambda: self.artifact_store.remove_untaken(artifact_id))

    def _extract(self, params: Any, owner) -> dict:
        params = own.params('documents/extract', self._in(params))
        artifact_id, filename = params['artifactId'], params['filename']
        row = self.artifact_store.get(artifact_id)
        if row is None:
            raise ArtifactNotFoundError('There is no such artifact', {'artifactId': artifact_id})
        try:
            if row['size'] > MAX_FILE:
                raise KnowledgeRefusedError(_('Files must be no larger than 50 MiB.'))
            preview = self._hold(owner)
            try:
                self._hold_room(preview, row['size'])
            except KnowledgeRefusedError:
                self._let_go(preview)
                raise
        except KnowledgeRefusedError:
            self._forget_artifact(artifact_id)
            raise

        def work(cancel, progress):
            try:
                _row, raw = self.artifact_store.read_piece(artifact_id)
            except (KeyError, ArtifactMissing, ArtifactDamaged):
                raise ValueError(_('This file cannot be read. Choose it again.')) from None
            finally:
                self._forget_artifact(artifact_id)
            if len(raw) > MAX_FILE:
                raise ValueError(_('Files must be no larger than 50 MiB.'))
            preview.document, preview.warnings = extract_document(filename, raw, cancel)
        return self._job(preview, _('Import file: {0}').format(filename), work,
                         never_ran=lambda: self._forget_artifact(artifact_id))

    def fetch_document(self, params: Any) -> dict:
        """`documents/fetch`: fetch a page (`url`) and extract it, or extract a preview's page again with another
        CSS selector (`previewId`); the job doing it, which ends with the preview. A page the library has from
        that address already is `expected`, and saving replaces it."""
        return self._fetch(params, None)

    def _fetch(self, params: Any, owner) -> dict:
        params = own.params('documents/fetch', self._in(params))
        if 'previewId' in params:
            preview = self._preview(params['previewId'], owner)
            if preview.download is None:
                raise KnowledgeRefusedError(_('This preview was discarded. Fetch or choose the document again.'))
            preview.selector = params.get('selector', preview.selector)
            download = preview.download
            folder = None
        else:
            try:
                url = normalize_url(params['url'])
            except REFUSALS as exc:
                raise _refused(exc) from None
            preview = self._hold(owner, url)
            try:
                folder = self._reserve_download(preview)
            except KnowledgeRefusedError:
                self._let_go(preview)
                raise
            preview.expected = self.storage.library.web_document(url)
            # A page fetched before is extracted as it was (the window's own import did the same).
            source = (preview.expected or {}).get('web_source')
            preview.selector = source['selector'] if source else params.get('selector', '')
            download = None
        selector = preview.selector

        def work(cancel, progress):
            fetched = download
            try:
                if fetched is None:
                    fetched = preview.download = fetch_url(preview.url, folder, cancel, progress)
            finally:
                preview.reserved = 0
            progress(_('Extracting content…'))
            try:
                document, source, warnings = extract_download(fetched, selector, cancel)
            except ValueError as exc:
                preview.document, preview.source, preview.warnings, preview.error = None, None, [], str(exc)
                return
            check_cancel(cancel)
            if download is None:
                document = dict(document, title=(preview.expected or document)['title'])
            preview.document, preview.source, preview.warnings, preview.error = document, source, warnings, ''
        return self._job(preview, _('Import URL: {0}').format(preview.url), work)

    def read_preview(self, params: Any) -> dict:
        """`documents/preview`: `length` characters of a preview's text from `offset` (`own.TEXT_PIECE` at most),
        and how many it has."""
        return self._read_preview(params, None)

    def _read_preview(self, params: Any, owner) -> dict:
        params = own.params('documents/preview', self._in(params))
        text = (self._preview(params['previewId'], owner).document or {}).get('text', '')
        offset = params.get('offset', 0)
        return self._out({'text': text[offset:offset + params.get('length', own.TEXT_PIECE)], 'offset': offset,
                          'characters': len(text)})

    def discard_preview(self, params: Any) -> dict:
        """`documents/discard`: let go of a preview and its download; a job at work on it is cancelled."""
        return self._discard_preview(params, None)

    def _discard_preview(self, params: Any, owner) -> dict:
        params = own.params('documents/discard', self._in(params))
        with self._previews_lock:
            preview = self._previews.get(params['previewId'])
            if preview is None or preview.owner is not owner:
                return self._out({'discarded': False})
            del self._previews[preview.id]
        if preview.busy:
            knowledge = self._knowledge()
            with knowledge._lock:
                jobs = [job for job in knowledge.jobs.values() if not job['done'] and job.get('preview') == preview.id]
            for job in jobs:
                knowledge.cancel(job)
        else:
            preview.discard()
        return self._out({'discarded': True})

    def _text(self, params: Any) -> str:
        """The text a call gives (`text`), or that it wrote as an artifact (`textArtifactId`), read once and
        removed."""
        if 'textArtifactId' not in params:
            return params['text']
        artifact_id = params['textArtifactId']
        row = self.artifact_store.get(artifact_id)
        if row is None:
            raise ArtifactNotFoundError('There is no such artifact', {'artifactId': artifact_id})
        try:
            if row['size'] > own.MOST_TEXT_BYTES:
                raise KnowledgeRefusedError(_('This document exceeds the limit of 5 million extracted characters. '
                                              'Split it into smaller files.'))
            try:
                _row, raw = self.artifact_store.read_piece(artifact_id)
                text = raw.decode('utf-8')
            except (KeyError, ArtifactMissing, ArtifactDamaged, UnicodeDecodeError):
                raise KnowledgeRefusedError(_('This file cannot be read. Choose it again.')) from None
        finally:
            self._forget_artifact(artifact_id)
        if len(text) > own.MOST_TEXT:
            raise KnowledgeRefusedError(_('This document exceeds the limit of 5 million extracted characters. '
                                          'Split it into smaller files.'))
        return text

    def _added(self, preview: Preview, job: dict):
        """Let go of the preview once its document is kept: when the job ends without error, and not before, so
        one that fails or is cancelled may be added again."""
        def kept():
            if job['done'] and job['error'] is None and not job['cancel'].is_cancelled():
                self._let_go(preview)
        job.setdefault('after', []).append(kept)
        kept()  # it may have ended already

    def import_document(self, params: Any) -> dict:
        """`documents/import`: add a preview's document (`previewId`, with a new `title`, and an image's
        `caption`), or a text (`text`, or `textArtifactId`, with `title`), to a collection, and prepare it, by a job
        ending with the document's `id` and a `warning` if it could not be prepared; the preview is let go once the
        document is kept. `origin` names the outside MCP server a preview's file was a resource of, and its address as
        shown, kept with a document the library did not have: only the window, where the person saved it, may give one."""
        return self._import(params, None)

    def _import(self, params: Any, owner) -> dict:
        params = own.params('documents/import', self._in(params))
        collection_id, origin = params['collectionId'], None
        if 'origin' in params:
            if not _window(owner):
                raise ClientNotPermittedError('Only the window saves what an MCP server offers to read.')
            origin = _from_server(params['origin'])
        preview = None
        try:
            if 'previewId' in params:
                preview = self._preview(params['previewId'], owner)
                if preview.document is None or preview.error:
                    raise ValueError(preview.error or _('This document is still being extracted.'))
                document = dict(preview.document)
                if params.get('title', '').strip():
                    document['title'] = params['title'].strip()
                if document.get('media') and 'caption' in params:
                    check_caption(params['caption'])
                    document['text'] = params['caption'].strip()
            else:
                document = make_document(params['title'], self._text(params))
            if self.storage.library.knowledge_collection(collection_id) is None:
                raise KnowledgeNotFoundError(_('The collection was deleted.'), {'collectionId': collection_id})
            job = self._knowledge().import_document(document, collection_id, origin)
        except REFUSALS as exc:
            raise _refused(exc) from None
        if preview is not None:
            self._added(preview, job)
        return self._out({'jobId': job['id']})

    def save_web_document(self, params: Any) -> dict:
        """`documents/saveWeb`: keep a fetched page as a document of the collection, its text as edited (`text`,
        or `textArtifactId`), replacing the document from the same address it was `expected` to; the job doing
        it, ending with the document's `id` and `warnings`. Refused while a build of that document is at work."""
        return self._save_web(params, None)

    def _save_web(self, params: Any, owner) -> dict:
        params = own.params('documents/saveWeb', self._in(params))
        preview = self._preview(params['previewId'], owner)
        original = preview.document
        if original is None or preview.error or preview.source is None:
            raise KnowledgeRefusedError(preview.error or _('This document is still being extracted.'))
        text = self._text(params) if 'text' in params or 'textArtifactId' in params else original['text']
        edited = text != original['text']
        try:
            document = make_document(params['title'], text, original['filename'],
                                     [] if edited else original['pages'], original['file_hash'])
            job = self._knowledge().save_web_document(document, dict(preview.source, edited=edited),
                                                      params['collectionId'], preview.expected)
        except REFUSALS as exc:
            raise _refused(exc) from None
        self._added(preview, job)
        return self._out({'jobId': job['id']})
