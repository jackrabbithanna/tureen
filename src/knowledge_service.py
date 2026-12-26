"""Extraction, embedding jobs, and retrieval, in the engine; the window reaches them through the engine's calls
(`engine.library`, `engine.imports`).

The library's long work runs as the engine's jobs (`engine.jobs`), at most as many of each kind at once as the
pools it had before allowed (`knowledge.LIMITS`): one embedding, one collection being prepared, two imports. Its
listeners are told of every change (`changed`) on the thread that made it; the engine tells its clients
`notifications/collections/list_changed`."""
import base64
import copy
import re
import threading
import time
import uuid
from contextlib import contextmanager
from gettext import gettext as _
from typing import Any

from gi.repository import Gio
from .context import estimate_tokens
from .engine.errors import EngineError
from .knowledge import (COLLECTION, EMBEDDING, IMPORT, LIMITS, NothingFound, TookTooLong, allowed_estimate, canonical_model,
                        check_cancel, chunk_text, embedding_host_key, input_limit, model_identity, too_long,
                        validate_rag)
from .lanes import host_key
from .providers import ProviderError, RequestCancelled, public_url
from .vectors import validate_dimensions, vector_blob

# How many ended jobs the service keeps (`engine.jobs.KEPT` for the engine's).
KEPT_JOBS = 100
# How often a wait for a document looks whether it is ready (`add_ready`), and how long its stopped jobs are waited for.
READY_SECONDS, ENDING_SECONDS = 0.05, 10.0


class KnowledgeService:
    def __init__(self, library, services, providers):
        self.library, self.services, self.providers = library, services, providers
        # The engine whose jobs the work runs as (`attach`).
        self.engine: Any = None
        self._document_updates = set()
        self._document_committed = set()
        self.jobs = {}
        self._active = {}
        self._lock = threading.RLock()
        self.listeners = []
        self.closed = False
        # Waiting jobs count as using their model; running calls hold a claim in `using`.
        services.models.add_source(self.busy)

    def attach(self, engine):
        """Run the library's work as `engine`'s jobs."""
        self.engine = engine

    def detach(self, engine):
        """`engine` has stopped: its jobs have been cancelled, and no more begin."""
        if self.engine is engine:
            self.engine = None
        if engine._library_changed in self.listeners:
            self.listeners.remove(engine._library_changed)

    def changed(self):
        """Tell every listener, on this thread."""
        for listener in list(self.listeners):
            listener()

    @property
    def idle(self):
        with self._lock:
            return not self._active and all(j['done'] for j in self.jobs.values())

    def busy(self, host, model):
        """Whether an embedding call or a waiting job uses `model` on a host record or connection. A job keeps
        its host's address without a user and password, so it is compared with the host's address so given."""
        key, name = host_key(host), canonical_model(model)
        kind, url = (host.get('provider'), host['hostname']) if isinstance(host, dict) else (host.kind, host.url)
        address = embedding_host_key(public_url(url), kind)
        with self._lock:
            return (key, name) in self._active or any(
                not j['done'] and j.get('host') and embedding_host_key(j['host'], j.get('host_kind')) == address
                and canonical_model(j.get('model', '')) == name for j in self.jobs.values())

    def indexing_digest(self, digest):
        with self._lock:
            return any(not j['done'] and j.get('digest') == digest for j in self.jobs.values())

    def working(self, document_id=None, index_id=None):
        """Whether a job not done works on the document, or on the index."""
        with self._lock:
            return any(not j['done'] and (j.get('document_id') == document_id if document_id is not None
                                          else j.get('index_id') == index_id) for j in self.jobs.values())

    @contextmanager
    def using(self, connection, model, cancel):
        key = (host_key(connection), canonical_model(model))
        with self.services.models.using(connection, model):
            with self._lock:
                if self.closed:
                    raise ValueError(_('The Knowledge Library is closing.'))
                check_cancel(cancel)
                self._active[key] = self._active.get(key, 0) + 1
            self.changed()
            try:
                yield
            finally:
                with self._lock:
                    self._active[key] -= 1
                    if not self._active[key]:
                        del self._active[key]
                self.changed()

    def _write(self, fn, *args, cancel=None):
        """`fn(*args)` on the writer, waited for until it is written: a write that fails pauses the writer and is
        run again by its retry, which this waits through. Told by the write itself, so no main loop is needed."""
        done = threading.Event()
        result: list = []
        def write():
            try:
                result.append((fn(*args), None))
            except ValueError as exc:
                # Stale UI selections are recoverable job errors, not failed disk
                # writes that should pause every subsequent storage operation.
                result.append((None, exc))
            done.set()
        self.library.submit(write)
        while not done.wait(.05):
            check_cancel(cancel)
        value, error = result[0]
        if error:
            raise error
        return value

    def _finish_index(self, index_id, status, message):
        """Record an index's end on the writer, and tell the listeners once it is written (again after a retry): on
        the writer's thread, so the engine's notice needs no main loop."""
        def finish():
            self.library.finish_knowledge_index(index_id, status, message)
            self.changed()
        self.library.submit(finish)

    def require_host(self, host, kind=None):
        """Return the connection of the configured host of type `kind` at the address `host`.

        A host of another type at that address neither answers for it nor hides it. An address is compared without
        a user and password, which only the host's own record holds.
        """
        record = self.host_record(host, kind)
        if record is not None:
            return self.providers.connection(record)
        raise ValueError(_('The embedding host was removed. Choose a configured host before continuing.'))

    def host_record(self, host, kind=None):
        """The configured host `require_host` connects to, as it is stored; None for none."""
        key = embedding_host_key(public_url(host), kind) if isinstance(host, str) else None
        return next((record for record in self.library.hosts()
                     if key and embedding_host_key(public_url(record['hostname']), record.get('provider')) == key
                     and self.providers.capabilities(record).embeddings), None)

    def submit(self, title, function, host='', model='', index_id=None, document_id=None,
               preparation=False, metadata=None, importing=False, allow_update=False, kind=None, outcome=None):
        """Begin `function(cancel, progress)` as one of the engine's jobs, of the kind its pool was (`LIMITS`);
        the job, as this service keeps it (its `id` is the engine's job's). The engine's job ends with
        `outcome(result)`, plain JSON for its clients, or with nothing."""
        job = dict(id=None, title=title, host=host.rstrip('/'), host_kind=kind or 'ollama', model=model,
                   index_id=index_id, document_id=document_id, progress=_('Queued'), cancel=Gio.Cancellable(),
                   done=False, error=None, result=None)
        job.update(metadata or {})
        pool = IMPORT if importing else COLLECTION if preparation else EMBEDDING
        started = []

        def work(task):
            started.append(task)

            def progress(text):
                job['progress'] = text
                task.progress(status=text)
                self.changed()
            try:
                check_cancel(job['cancel'])
                job['result'] = function(job['cancel'], progress)
                return outcome(job['result']) if outcome is not None else None
            except Exception as exc:
                self._failed(job, exc)
                raise
            finally:
                self._finish(job)

        def ended():
            if not started:  # cancelled while it waited its turn
                self._failed(job, RequestCancelled(_('Operation stopped')))
                self._finish(job)
        with self._lock:
            if self.closed or self.engine is None:
                raise ValueError(_('The Knowledge Library is closing.'))
            documents = {document_id, *job.get('document_ids', ())}
            if preparation and self._document_updates and job.get('collection_id'):
                documents.update(d['id'] for d in self.library.collection_documents(job['collection_id']))
            if (documents & (self._document_updates - self._document_committed)
                    and not allow_update and not job.get('reserved_document')):
                raise ValueError(_('This document is being replaced. Retry the build when replacement finishes.'))
            about = {name: value for name, value in (('documentId', document_id), ('indexId', index_id),
                                                     ('collectionId', job.get('collection_id'))) if value}
            try:
                job['id'] = self.engine.start_job(pool, title, work, limit=LIMITS[pool], ended=ended,
                                                  cancel=job['cancel'], about=about or None)
            except EngineError:  # the engine has stopped
                raise ValueError(_('The Knowledge Library is closing.')) from None
            self.jobs[job['id']] = job
        self.changed()
        return job

    def _failed(self, job, exc):
        job['error'] = str(exc)
        if job.get('index_id'):
            self._finish_index(job['index_id'], 'interrupted' if job['cancel'].is_cancelled() else 'failed', str(exc))

    def _finish(self, job):
        if job.get('reserved_document'):
            with self._lock:
                self._document_updates.discard(job['reserved_document'])
                self._document_committed.discard(job['reserved_document'])
        job['done'] = True
        job['progress'] = (_('Stopped') if job['cancel'].is_cancelled() else
                           _('Failed') if job['error'] is not None else _('Complete'))
        for after in job.get('after', ()):
            after()
        with self._lock:  # the last `KEPT_JOBS` ended are kept, as the engine keeps its own
            ended = [key for key, kept in self.jobs.items() if kept['done']]
            for key in ended[:max(0, len(ended) - KEPT_JOBS)]:
                del self.jobs[key]
        self.changed()

    def save_web_document(self, document, source, collection_id, expected=None):
        document, source, expected = copy.deepcopy(document), copy.deepcopy(source), copy.deepcopy(expected)
        id = expected['id'] if expected else document['id']
        groups = {c['id'] for c in self.library.source_collections(document_id=id)}
        with self._lock:
            if id in self._document_updates or any(not j['done'] and (
                    j.get('document_id') == id and j.get('index_id') or
                    id in j.get('document_ids', ()) or j.get('collection_id') in groups)
                    for j in self.jobs.values()):
                raise ValueError(_('Wait for this document’s embedding builds to finish before replacing it.'))
            self._document_updates.add(id)
        def run(cancel, progress):
            progress(_('Saving the web document…'))
            check_cancel(cancel)
            # Once committed, rebuilding may stop, but invalidated vectors must stay invalid.
            result = self._write(self.library.save_web_document, document, source, collection_id,
                                 expected['id'] if expected else None, expected['content_hash'] if expected else None)
            result['warnings'] = []
            for index in result['indexes']:
                if self.closed or cancel.is_cancelled():
                    break  # Persisted interrupted indexes remain available for Retry.
                config = self.library.embedding_config(index['config_id'])
                try:
                    self.create_index(id, index['host'], index['model'], config, index['chunk_size'], index['overlap'],
                                      index_id=index['id'], prepared=True, replacing=True, kind=index['host_kind'])
                except ValueError as exc:
                    result['warnings'].append(str(exc))
            # Allow builds of the committed text while still excluding another replacement.
            with self._lock:
                self._document_committed.add(id)
            for group in result['collections']:
                if self.closed or cancel.is_cancelled():
                    break
                try:
                    self.build_collection(group)
                except ValueError as exc:
                    result['warnings'].append(str(exc))
            self.changed()
            return result
        try:
            return self.submit(_('Save web document'), run, document_id=id,
                               metadata=dict(reserved_document=id),
                               outcome=lambda result: {'id': id, 'warnings': result['warnings']})
        except Exception:
            with self._lock:
                self._document_updates.discard(id)
            raise

    def create_collection(self, name, host, model, config, size=1600, overlap=200, document_ids=(), kind=None):
        if not name.strip():
            raise ValueError(_('Enter a collection name.'))
        # Validate settings even for an empty collection.
        list(chunk_text('', size, overlap))
        self.require_host(host, kind)
        stamp = time.time()
        collection = dict(id=str(uuid.uuid4()), name=name.strip(), config_id=config['id'], host=host,
                          host_kind=kind or 'ollama', model=model,
                          chunk_size=size, overlap=overlap, created_at=stamp, updated_at=stamp)
        def run(cancel, progress):
            self._write(self.library.add_embedding_config, config, cancel=cancel)
            self._write(self.library.create_knowledge_collection, collection, tuple(document_ids), cancel=cancel)
            self._prepare_collection(collection['id'], document_ids, cancel, progress)
            return collection['id']
        return self.submit(_('Create collection'), run, host, model, preparation=True, kind=kind,
                           outcome=lambda result: {'id': result},
                           metadata=dict(digest=config['digest'], collection_id=collection['id'], document_ids=list(document_ids)))

    def import_document(self, document, collection_id, origin=None):
        """Add a document to a collection and prepare it, by a job that ends with its `id` and a `warning`. `origin`:
        where it came from (`origin_store.FIELDS`), for one that is no file of the person's."""
        document, origin = copy.deepcopy(document), copy.deepcopy(origin)
        def run(cancel, progress):
            check_cancel(cancel)
            id = self._write(self.library.import_collection_document, document, collection_id, origin)
            warning = None
            try:
                self.build_collection(collection_id, [id])
            except ValueError as exc:
                warning = str(exc)
            self.changed()
            return dict(id=id, warning=warning)
        return self.submit(_('Add document: {0}').format(document['title']), run, outcome=dict,
                           preparation=True, metadata=dict(collection_id=collection_id))

    def add_ready(self, document, collection_id, origin, cancel, seconds):
        """Add a document to a collection as `import_document` does, and wait until it can be searched (WP-370): (its row in
        the collection, `collection_documents`' shape; whether the collection held its content already, and nothing was
        added). Where preparing it fails, is stopped (`cancel`) or has not ended after `seconds`, the document is taken out of the
        collection again, and out of the library where this made it, and the error is raised: ValueError in a person's
        words, `RequestCancelled` or `TookTooLong`. Waits on the caller's thread, never the main loop's."""
        held = self.library.collection_holds(collection_id, document['content_hash'])
        if held is not None:
            return self._member(collection_id, held), True
        with self._lock:
            before = set(self.jobs)
        since, deadline = time.time(), time.monotonic() + seconds
        job = self.import_document(document, collection_id, origin)
        seen: dict = {}

        def working():
            """Whether a job is at work for this document; each that began since is kept in `seen`."""
            id = job['result']['id'] if job['result'] else document['id']
            with self._lock:
                found = [j for j in self.jobs.values() if j is job or j.get('document_id') == id
                         or id in j.get('document_ids', ())]
                seen.update((j['id'], j) for j in found if j['id'] not in before)
                return not all(j['done'] for j in found)
        try:
            while working():
                check_cancel(cancel)
                if time.monotonic() > deadline:
                    raise TookTooLong()
                time.sleep(READY_SECONDS)
            failed = next((j['error'] for j in seen.values() if j['error']), None) or (job['result'] or {}).get('warning')
            row = self._member(collection_id, job['result']['id']) if job['result'] else None
            if row is not None and row['status'] == 'complete' and row['chunks']:
                return row, False
            check_cancel(cancel)
            raise ValueError(failed or (row or {}).get('error') or _('The collection was deleted.'))
        except BaseException:
            for each in list(seen.values()):
                if not each['done']:
                    self.cancel(each)
            ending = time.monotonic() + ENDING_SECONDS
            while working() and time.monotonic() < ending:
                for each in list(seen.values()):  # a job begun as the one before it was stopped
                    if not each['done'] and not each['cancel'].is_cancelled():
                        self.cancel(each)
                time.sleep(READY_SECONDS)
            id = job['result']['id'] if job['result'] else document['id']
            self._write(self.library.take_back_collection_document, collection_id, id, id == document['id'], since)
            self.changed()
            raise

    def _member(self, collection_id, document_id):
        return next((row for row in self.library.collection_documents(collection_id) if row['id'] == document_id), None)

    def build_collection(self, id, document_ids=()):
        collection = self.library.knowledge_collection(id)
        if collection is None:
            raise ValueError(_('The collection was deleted.'))
        config = self.library.embedding_config(collection['config_id'])
        return self.submit(_('Prepare collection: {0}').format(collection['name']),
                          lambda cancel, progress: self._prepare_collection(id, document_ids, cancel, progress),
                          collection['host'], collection['model'], preparation=True,
                          kind=collection['host_kind'], metadata=dict(digest=config['digest'], collection_id=id, document_ids=list(document_ids)))

    def _prepare_collection(self, id, document_ids, cancel, progress):
        check_cancel(cancel)
        progress(_('Reusing embeddings and preparing missing documents…'))
        # Wait for the reservation to commit even if cancelled, so every reserved
        # index is either scheduled or marked interrupted. Never wait on child jobs
        # in this single-worker executor.
        with self._lock:
            queued = [dict(id=j['index_id'], document_id=j['document_id'], config_id=j['config_id'],
                           host=j['host'], host_kind=j['host_kind'], model=j['model'],
                           chunk_size=j['chunk_size'], overlap=j['overlap'],
                           created_at=j['created_at']) for j in self.jobs.values()
                      if not j['done'] and not j['cancel'].is_cancelled() and j.get('index_id') and j.get('config_id')]
        indexes = self._write(self.library.prepare_collection_indexes, id, tuple(document_ids), queued)
        pending = list(indexes)
        try:
            for index in indexes:
                check_cancel(cancel)
                config = self.library.embedding_config(index['config_id'])
                self.create_index(index['document_id'], index['host'], index['model'], config,
                                  index['chunk_size'], index['overlap'], index_id=index['id'], prepared=True,
                                  title=_('Create embeddings: {0}').format(index['title']), kind=index['host_kind'])
                pending.pop(0)
        finally:
            for index in pending:
                self._finish_index(index['id'], 'interrupted', _('Build was stopped before it started.'))
            self.changed()
        return id

    def create_index(self, document_id, host, model, config, size=1600, overlap=200, index_id=None,
                     prepared=False, title=None, replacing=False, kind=None):
        with self._lock:
            if index_id:
                active = next((j for j in self.jobs.values() if j.get('index_id') == index_id and not j['done']
                               and not j['cancel'].is_cancelled()), None)
                if active:
                    return active
        index_id = index_id or str(uuid.uuid4())
        def run(cancel, progress):
            try:
                document = self.library.knowledge_document(document_id)
                if document is None:
                    raise ValueError(_('The source document was deleted.'))
                if document.get('media_type'):
                    return self._index_image(document, index_id, host, model, config, size, overlap, kind,
                                             prepared, cancel, progress)
                chunks: list = []
                for chunk in chunk_text(document['text'], size, overlap):
                    check_cancel(cancel)
                    if len(chunks) >= 100000:
                        raise ValueError(_('This index would exceed 100,000 chunks. Increase the chunk size or reduce overlap.'))
                    # Keep offsets in the queue, avoiding copies of highly overlapping text.
                    chunks.append(dict(start=chunk['start'], end=chunk['end']))
                self._write(self.library.add_embedding_config, config, cancel=cancel)
                existing = self.library.embedding_config(config['id'])
                dimension = existing['dimensions']
                index = dict(id=index_id, document_id=document_id, config_id=config['id'], host=host,
                             host_kind=kind or 'ollama', model=model,
                             chunk_size=size, overlap=overlap, created_at=time.time())
                self._write(self.library.begin_knowledge_index, index, prepared, cancel=cancel)
                connection = self.require_host(host, kind)
                with self.using(connection, model, cancel):
                    identity = model_identity(connection, model, cancel, config['digest'])
                    limit = input_limit(connection, model, cancel)
                    for chunk in chunks if limit else ():
                        text = config['document_prefix'] + document['text'][chunk['start']:chunk['end']]
                        if too_long(text, limit):
                            raise ValueError(_('A chunk is estimated at {0} tokens. The embedding model accepts {1}, and this server shortens longer text without notice. The estimate is rough, so nothing above {2} is sent. Use a smaller chunk size.').format(
                                estimate_tokens(text), limit, allowed_estimate(limit)))
                    queue, ordinal = list(chunks), 0
                    while queue:
                        check_cancel(cancel)
                        batch = queue[:16]
                        progress(_('Embedding chunks: {0} complete, {1} remaining').format(ordinal, len(queue)))
                        try:
                            response = connection.embed(model, [config['document_prefix'] + document['text'][c['start']:c['end']] for c in batch],
                                                    dimensions=config['requested_dimensions'], cancellable=cancel)
                        except ProviderError as exc:
                            if isinstance(exc, RequestCancelled):
                                raise
                            if not re.search(r'(context length|context window|input.*too long|exceed.*context)', str(exc), re.I):
                                raise
                            # Retry individually to identify the offending input without shrinking others.
                            if len(batch) > 1:
                                batch = batch[:1]
                                try:
                                    response = connection.embed(model, config['document_prefix'] + document['text'][batch[0]['start']:batch[0]['end']],
                                                            dimensions=config['requested_dimensions'], cancellable=cancel)
                                except ProviderError as single:
                                    if isinstance(single, RequestCancelled) or not re.search(r'(context length|context window|input.*too long|exceed.*context)', str(single), re.I):
                                        raise
                                    response = None
                            else:
                                response = None
                            if response is None:
                                chunk = queue.pop(0)
                                if chunk['end'] - chunk['start'] <= 64:
                                    raise ValueError(_('The embedding input cannot fit. Shorten the document prefix or choose another model.'))
                                split = (chunk['start'] + chunk['end']) // 2
                                queue[:0] = [dict(start=a, end=b) for a, b in
                                             ((chunk['start'], split), (split, chunk['end']))
                                             if document['text'][a:b].strip()]
                                continue
                        vectors = response['embeddings']
                        current_dimension = len(vectors[0])
                        validate_dimensions(current_dimension)
                        if dimension is not None and dimension != current_dimension:
                            raise ValueError(_('The model returned a different vector dimension. Create a new configuration.'))
                        dimension = current_dimension
                        records = [dict(id=str(uuid.uuid5(uuid.NAMESPACE_URL, index_id + ':' + str(ordinal + n))),
                                        ordinal=ordinal + n, start=c['start'], end=c['end'], vector=vector_blob(v))
                                   for n, (c, v) in enumerate(zip(batch, vectors))]
                        self._write(self.library.save_embedding_batch, index_id, config['id'], dimension, records, cancel=cancel)
                        del queue[:len(batch)]
                        ordinal += len(batch)
                    model_identity(connection, model, cancel, identity['digest'])
                    self._write(self.library.finish_knowledge_index, index_id, 'complete', cancel=cancel)
                    return index_id
            except Exception as exc:
                self._finish_index(index_id, 'interrupted' if cancel.is_cancelled() else 'failed', str(exc))
                raise
        return self.submit(title or _('Create embeddings'), run, host, model, index_id, document_id,
                           allow_update=replacing, kind=kind,
                           metadata=dict(digest=config['digest'], config_id=config['id'], chunk_size=size,
                                         overlap=overlap, created_at=time.time()))

    def _index_image(self, document, index_id, host, model, config, size, overlap, kind, prepared, cancel, progress):
        """Embed an image document as one chunk: the image alone, without the text prefix."""
        media = self.library.knowledge_media(document['id'])
        if media is None:
            raise ValueError(_('The stored image is missing. Import the image again.'))
        self._write(self.library.add_embedding_config, config, cancel=cancel)
        dimension = self.library.embedding_config(config['id'])['dimensions']
        index = dict(id=index_id, document_id=document['id'], config_id=config['id'], host=host,
                     host_kind=kind or 'ollama', model=model, chunk_size=size, overlap=overlap, created_at=time.time())
        self._write(self.library.begin_knowledge_index, index, prepared, cancel=cancel)
        connection = self.require_host(host, kind)
        with self.using(connection, model, cancel):
            identity = model_identity(connection, model, cancel, config['digest'])
            if connection.embeds_images(model, cancellable=cancel) is False:
                raise ValueError(_('This embedding model does not accept images. Choose a multimodal model such as embeddinggemma2.'))
            progress(_('Embedding the image…'))
            image = base64.b64encode(media['data']).decode('ascii')
            response = connection.embed(model, [{'image': image}], dimensions=config['requested_dimensions'],
                                        cancellable=cancel)
            vector = response['embeddings'][0]
            validate_dimensions(len(vector))
            if dimension is not None and dimension != len(vector):
                raise ValueError(_('The model returned a different vector dimension. Create a new configuration.'))
            record = dict(id=str(uuid.uuid5(uuid.NAMESPACE_URL, index_id + ':0')), ordinal=0, start=0,
                          end=len(document['text']), vector=vector_blob(vector))
            self._write(self.library.save_embedding_batch, index_id, config['id'], len(vector), [record], cancel=cancel)
            model_identity(connection, model, cancel, identity['digest'])
            self._write(self.library.finish_knowledge_index, index_id, 'complete', cancel=cancel)
            return index_id

    def hit_images(self, snapshot):
        """The images of a retrieval's image hits, as base64 PNG in hit order; a deleted one is left out."""
        images = []
        for hit in (snapshot or {}).get('hits', ()):
            media = hit.get('media')
            if media and media.get('type', '').startswith('image/'):
                stored = self.library.knowledge_media(media['document_id'])
                if stored:
                    images.append(base64.b64encode(stored['data']).decode('ascii'))
        return images

    def check_sources(self, options, query):
        """What `retrieve` checks before it asks any host: the options, the sources chosen, the index and the
        query. Returns the embedding configuration; ValueError says what to change. Reads the library only."""
        validate_rag(options)
        self.library.check_collection_sources(options['config_id'], options.get('selection', {}), options.get('collection_ids', []))
        config = self.library.embedding_config(options['config_id'])
        if config is None or config['dimensions'] is None:
            raise ValueError(_('This embedding configuration has no completed vectors.'))
        if not query.strip():
            raise ValueError(_('Enter a search query.'))
        return config

    def retrieve(self, options, query, cancel):
        config = self.check_sources(options, query)
        host, model = options['host'], options['model']
        connection = self.require_host(host, options.get('host_kind'))
        with self.using(connection, model, cancel):
            model_identity(connection, model, cancel, config['digest'])
            limit = input_limit(connection, model, cancel)
            if too_long(config['query_prefix'] + query, limit):
                raise ValueError(_('The search query is estimated at {0} tokens. The embedding model accepts {1}, and this server shortens longer text without notice. The estimate is rough, so nothing above {2} is sent. Shorten the query.').format(
                    estimate_tokens(config['query_prefix'] + query), limit, allowed_estimate(limit)))
            response = connection.embed(model, config['query_prefix'] + query,
                                    dimensions=config['requested_dimensions'], cancellable=cancel)
            model_identity(connection, model, cancel, config['digest'])
            vector = response['embeddings'][0]
            if len(vector) != config['dimensions']:
                raise ValueError(_('Query dimensions differ from the stored vectors. Rebuild the index.'))
            sources: dict = {}
            hits = self.library.search_knowledge(config['id'], options.get('selection', {}), vector, options['count'],
                                            options['budget'], options['minimum'], lambda: check_cancel(cancel),
                                            collection_ids=options.get('collection_ids', []), source_snapshot=sources,
                                            metric=options.get('metric', 'cosine'), maximum=options.get('maximum'))
        if not hits:
            raise NothingFound(_('No passages met the search criteria. Adjust the query, sources, or minimum similarity.'))
        return dict(query=query, config=copy.deepcopy(config), host=host, model=model,
                    created_at=time.time(), hits=hits, **sources,
                    metrics={k: response[k] for k in ('total_duration', 'load_duration', 'prompt_eval_count') if k in response})

    def cancel(self, job):
        """Stop a job: one waiting its turn ends at once, one working when its work sees the cancel."""
        engine = self.engine
        if engine is not None and job['id'] is not None:
            try:
                engine.cancel_job({'id': job['id']})
                return
            except Exception:
                pass  # forgotten by an engine that has stopped
        job['cancel'].cancel()

    def cancel_all(self):
        with self._lock:
            self.closed = True
            jobs = list(self.jobs.values())
        for job in jobs:
            if not job['done']:
                self.cancel(job)

    def shutdown(self):
        """Take no more work, and let go of the engine."""
        self.cancel_all()
        self.engine = None
