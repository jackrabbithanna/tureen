"""Tureen's own calls on the knowledge library, as the engine makes them in process: collections and the documents
they hold, documents read in pieces with their images, indexes with their chunks and vectors, whether an index's
model is still on its host, a test search of collections and the check a send makes of its sources.

The work is the engine's knowledge service's (`context.knowledge`). A build or an index is one of its jobs
(`engine.jobs`), whose id a call answers at once; a job of the library working on a document or an index refuses
its deletion (`KnowledgeBusyError`), as the window did. Every change is told to every connection as
`notifications/collections/list_changed`, as the service's listeners were told before.

A call that asks an embedding host runs in the library's lane for that server (`hosts.on_host`), not the one the
model lists use, so a list is not queued behind a slow search: a search within `SEARCH_SECONDS` of starting, since
embedding a query on a cold local model may take that long; a check of an index's model within
`hosts.HOST_SECONDS` for each model and `CHECK_SECONDS` in all. A client may name either (`searchId`) and cancel it
(`collections/cancelSearch`), and it is cancelled when its connection closes; a cancel that arrives before its
search is kept for it, at most `EARLY_CANCELS` of them. A collection's or an index's address is given without a
user or password (`public_url`), and the library finds its host by that address."""
import base64
import time
from gettext import gettext as _
from typing import Any, Optional

from ..knowledge import canonical_model, check_caption, model_changed, model_missing, new_config
from gi.repository import Gio

from ..providers import ProviderError, RequestCancelled, public_url
from ..lanes import host_key
from ..vectors import vector_values
from . import hosts, own
from . import records as rec
from .errors import (CredentialRefusedError, HostError, HostTimedOutError, KnowledgeBusyError,
                     KnowledgeNotFoundError, KnowledgeRefusedError, UnsupportedOperationError)

# How long a test search may take from when it starts in its host's lane: the query is embedded, which a cold local
# model may take long to do. A client waits longer (`client.TIMEOUTS`).
SEARCH_SECONDS = 120.0
# How long a check of the models of some indexes may take in all; each model's within `hosts.HOST_SECONDS`.
CHECK_SECONDS = 120.0
# Cancels of searches not yet begun, kept for them.
EARLY_CANCELS = 64
# What a library's refusal may be: its own checks, and a host address it cannot use.
REFUSALS = (ValueError, TypeError, ProviderError)


def _refused(exc) -> KnowledgeRefusedError:
    return KnowledgeRefusedError(str(exc) or _('Error occurred.'))


def _when(value) -> Optional[str]:
    return None if value is None else rec.timestamp(value)


def collection_record(row: dict) -> dict:
    return {'id': row['id'], 'name': row['name'], 'configId': row['config_id'], 'host': public_url(row['host']),
            'hostKind': row.get('host_kind') or 'ollama', 'model': row['model'], 'chunkSize': row['chunk_size'],
            'overlap': row['overlap'], 'digest': row['digest'], 'dimensions': row['dimensions'],
            'preset': row['preset'], 'documents': row['documents'], 'ready': row['ready'],
            'createdAt': rec.timestamp(row['created_at']), 'updatedAt': rec.timestamp(row['updated_at'])}


def config_record(row: dict) -> dict:
    return {'id': row['id'], 'model': row['model'], 'digest': row['digest'], 'dimensions': row['dimensions'],
            'requestedDimensions': row['requested_dimensions'], 'preset': row['preset'],
            'documentPrefix': row['document_prefix'], 'queryPrefix': row['query_prefix'],
            'createdAt': rec.timestamp(row['created_at'])}


def member_record(row: dict) -> dict:
    return {'id': row['id'], 'title': row['title'], 'filename': row['filename'], 'characters': row['characters'],
            'indexId': row['index_id'], 'status': row['status'], 'error': row['error'], 'chunks': row['chunks']}


def document_row(row: dict) -> dict:
    return {'id': row['id'], 'title': row['title'], 'filename': row['filename'], 'contentHash': row['content_hash'],
            'createdAt': rec.timestamp(row['created_at']), 'characters': row['characters'],
            'mediaType': row.get('media_type')}


def web_source_record(source: Optional[dict]) -> Optional[dict]:
    if not source:
        return None
    return {'sourceUrl': source['source_url'], 'finalUrl': source['final_url'],
            'fetchedAt': rec.timestamp(source['fetched_at']), 'contentType': source['content_type'],
            'selector': source['selector'], 'extractor': source['extractor'], 'edited': bool(source['edited'])}


def origin_record(origin: Optional[dict]) -> Optional[dict]:
    if not origin:
        return None
    made = {'kind': origin['kind'], 'server': origin['server'], 'address': origin['address'],
            'contextId': origin['session_id'], 'taskId': origin['run_id'], 'agent': origin['agent'],
            'path': origin['path'], 'savedAt': rec.timestamp(origin['saved_at'])}
    if origin['kind'] == 'agent':
        made.update(title=origin['title'], sessionThere=origin['is_open'])
    return made


def index_record(row: dict) -> dict:
    return {'id': row['id'], 'documentId': row['document_id'], 'configId': row['config_id'],
            'host': public_url(row['host']), 'hostKind': row.get('host_kind') or 'ollama', 'model': row['model'],
            'chunkSize': row['chunk_size'], 'overlap': row['overlap'], 'status': row['status'], 'error': row['error'],
            'createdAt': rec.timestamp(row['created_at']), 'completedAt': _when(row['completed_at']),
            'title': row['title'], 'digest': row['digest'], 'dimensions': row['dimensions'], 'preset': row['preset'],
            'chunks': row['chunks']}


def chunk_record(row: dict) -> dict:
    return {'id': row['id'], 'ordinal': row['ordinal'], 'start': row['start'], 'end': row['end'],
            'text': row['text'] or '', 'mediaType': row['media_type'], 'documentId': row['document_id']}


def media_record(media: Optional[dict]) -> Optional[dict]:
    if media is None:
        return None
    return {'mediaType': media['mime'], 'width': media['width'], 'height': media['height'],
            'data': base64.b64encode(media['data']).decode('ascii')}


class LibraryCalls(own.Part):
    """The engine's calls on collections, documents and indexes (`Engine` is made of this)."""

    on_host: Any
    _preview_media: Any
    _searches: dict
    _searches_guard: Any

    def _knowledge(self):
        return self._needs_context().knowledge

    @property
    def _library(self):
        return self.storage.library

    def _library_changed(self):
        """The knowledge service's listener: every client is told."""
        self._changed(own.COLLECTIONS_CHANGED, {})

    def _stored(self, write):
        """A write of the library on the storage writer, its refusal the library's; then every client is told."""
        try:
            value = self.write(write)
        except REFUSALS as exc:
            raise _refused(exc) from None
        self._knowledge().changed()
        return value

    def _config(self, params) -> dict:
        try:
            return new_config(params['model'], params['digest'], params.get('preset', 'plain'),
                              params.get('dimensions'), params.get('documentPrefix', ''),
                              params.get('queryPrefix', ''))
        except REFUSALS as exc:
            raise _refused(exc) from None

    def _collection_row(self, collection_id) -> Optional[dict]:
        return next((row for row in self._library.knowledge_collections() if row['id'] == collection_id), None)

    def _index_row(self, index_id) -> Optional[dict]:
        return next((row for row in self._library.knowledge_indexes() if row['id'] == index_id), None)

    def _missing(self, what: str, key: str, value: str) -> KnowledgeNotFoundError:
        return KnowledgeNotFoundError(what, {key: value})

    # Collections.

    def list_collections(self, params: Any = None) -> dict:
        """`collections/list`: every collection by name, or those that hold a document (`documentId`) or use an
        index (`indexId`), each with its embedding settings, how many documents it holds and how many are ready;
        and the embedding configurations they use."""
        params = own.params('collections/list', self._in(params or {}))
        rows = self._library.knowledge_collections()
        if params:
            held = {row['id'] for row in self._library.source_collections(
                document_id=params.get('documentId'), index_id=params.get('indexId'))}
            rows = [row for row in rows if row['id'] in held]
        used = {row['config_id'] for row in rows}
        configs = [config_record(row) for row in self._library.embedding_configs() if row['id'] in used]
        return self._out({'collections': [collection_record(row) for row in rows], 'configs': configs})

    def get_collection(self, params: Any) -> Optional[dict]:
        """`collections/get`: the collection and each document it holds, with the state of its index; or None."""
        params = own.params('collections/get', self._in(params))
        row = self._collection_row(params['id'])
        if row is None:
            return self._out(None)
        members = self._library.collection_documents(row['id'])
        return self._out({'collection': collection_record(row), 'documents': [member_record(m) for m in members]})

    def create_collection(self, params: Any) -> dict:
        """`collections/create`: a collection, written and its documents prepared by a job; its id and the job's."""
        params = own.params('collections/create', self._in(params))
        config = self._config(params)
        try:
            job = self._knowledge().create_collection(
                params['name'], params['host'], params['model'], config, params.get('chunkSize', 1600),
                params.get('overlap', 200), params.get('documentIds', ()), kind=params.get('hostKind'))
        except REFUSALS as exc:
            raise _refused(exc) from None
        return self._out({'id': job['collection_id'], 'jobId': job['id']})

    def update_collection(self, params: Any) -> dict:
        """`collections/update`: rename it (`name`), or embed its queries on another host or model of the same
        digest (`host`, `hostKind`, `model`, `digest`); the collection."""
        params = own.params('collections/update', self._in(params))
        collection_id, library = params['id'], self._library
        if library.knowledge_collection(collection_id) is None:
            raise self._missing(_('The collection was deleted.'), 'id', collection_id)
        if 'name' in params:
            self._stored(lambda: library.rename_knowledge_collection(collection_id, params['name']))
        else:
            try:  # a configured host of that type at that address, as a new collection's must be
                self._knowledge().require_host(params['host'], params.get('hostKind'))
            except REFUSALS as exc:
                raise _refused(exc) from None
            self._stored(lambda: library.update_collection_endpoint(
                collection_id, params['host'], params['model'], params['digest'], params.get('hostKind', 'ollama')))
        row = self._collection_row(collection_id)
        if row is None:
            raise self._missing(_('The collection was deleted.'), 'id', collection_id)
        return self._out(collection_record(row))

    def build_collection(self, params: Any) -> dict:
        """`collections/build`: add the documents named (none: only prepare it) and prepare each document not yet
        ready, by a job; the job's id."""
        params = own.params('collections/build', self._in(params))
        try:
            job = self._knowledge().build_collection(params['id'], params.get('documentIds', ()))
        except REFUSALS as exc:
            raise _refused(exc) from None
        return self._out({'jobId': job['id']})

    def remove_from_collection(self, params: Any) -> dict:
        """`collections/remove`: take a document out of the collection; it stays in the library."""
        params = own.params('collections/remove', self._in(params))
        self._stored(lambda: self._library.remove_collection_document(params['id'], params['documentId']))
        return self._out({})

    def delete_collection(self, params: Any) -> dict:
        """`collections/delete`: remove the collection; its documents and their indexes stay in the library."""
        params = own.params('collections/delete', self._in(params))
        if self._library.knowledge_collection(params['id']) is None:
            return self._out({'deleted': False})
        self._stored(lambda: self._library.delete_knowledge_collection(params['id']))
        return self._out({'deleted': True})

    def check_sources(self, params: Any) -> dict:
        """`collections/check`: what a search of `options` for `query` would refuse without asking a host."""
        params = own.params('collections/check', self._in(params))
        try:
            self._knowledge().check_sources(params['options'], params['query'])
        except REFUSALS as exc:
            raise _refused(exc) from None
        return self._out({})

    def search_collections(self, params: Any) -> dict:
        """`collections/search`: the passages `options` find for `query`, as the snapshot a chat keeps of its
        sources; the query is embedded in its host's lane, within `SEARCH_SECONDS`."""
        return self._search(params, None)

    def _search(self, params: Any, owner) -> dict:
        params = own.params('collections/search', self._in(params))
        options, query = params['options'], params['query']
        knowledge = self._knowledge()
        cancel = self._begin_search(owner, params.get('searchId'))
        try:
            knowledge.check_sources(options, query)
            connection = knowledge.require_host(options['host'], options.get('host_kind'))
            snapshot = self.on_host(connection, lambda cancel: knowledge.retrieve(options, query, cancel),
                                    SEARCH_SECONDS, lane=self._library_lane(connection), cancel=cancel)
        except RequestCancelled:
            raise KnowledgeRefusedError(_('Operation stopped')) from None
        except REFUSALS as exc:
            if cancel.is_cancelled():
                raise KnowledgeRefusedError(_('Operation stopped')) from None
            raise _refused(exc) from None
        finally:
            self._end_search(owner, params.get('searchId'), cancel)
        return self._out({'snapshot': snapshot})

    @staticmethod
    def _library_lane(connection):
        """The library's lane to `connection`'s server: beside the one models are listed in."""
        return ('library',) + tuple(host_key(connection))

    def cancel_search(self, params: Any) -> dict:
        """`collections/cancelSearch`: cancel the search, the check of indexes, or the list or read of what a server
        offers (`servers/resources`, `servers/readResource`, and those of its prompts), this connection named; whether
        one was at work. One not yet begun is cancelled as it begins."""
        return self._cancel_search(params, None)

    def _begin_search(self, owner, search_id):
        """The cancel of a search `owner` begins, named `search_id` (or none)."""
        cancel = Gio.Cancellable()
        if search_id is None:
            return cancel
        key = (id(owner), search_id)
        with self._searches_guard:
            held = self._searches.get(key)
            if held is not None and held[0] is owner and held[2]:  # cancelled before it began
                cancel = held[1]
            self._searches[key] = [owner, cancel, False]
        return cancel

    def _end_search(self, owner, search_id, cancel):
        if search_id is None:
            return
        key = (id(owner), search_id)
        with self._searches_guard:
            held = self._searches.get(key)
            if held is not None and held[1] is cancel:
                del self._searches[key]

    def _cancel_search(self, params: Any, owner) -> dict:
        params = own.params('collections/cancelSearch', self._in(params))
        key = (id(owner), params['searchId'])
        with self._searches_guard:
            held = self._searches.get(key)
            if held is not None and held[0] is owner and not held[2]:
                held[1].cancel()
                return self._out({'canceled': True})
            cancel = Gio.Cancellable()
            cancel.cancel()
            self._searches[key] = [owner, cancel, True]
            early = [k for k, value in self._searches.items() if value[2]]
            for k in early[:max(0, len(early) - EARLY_CANCELS)]:
                del self._searches[k]
        return self._out({'canceled': False})

    def _cancel_searches(self, owner=None, every=False):
        """Cancel the searches `owner` began (every one with `every`): its connection has closed."""
        with self._searches_guard:
            keys = [key for key, held in self._searches.items() if every or held[0] is owner]
            dropped = [self._searches.pop(key) for key in keys]
        for held in dropped:
            held[1].cancel()

    # Documents.

    def list_documents(self, params: Any = None) -> dict:
        """`documents/list`: the library's documents, newest first, in pages: those of a collection
        (`collectionId`), those in none (`ungrouped`), those not in one (`notIn`), whose title or file name holds
        `query`."""
        params = own.params('documents/list', self._in(params or {}))
        limit = params.get('limit', own.PAGE)
        scope = params.get('collectionId') or ('ungrouped' if params.get('ungrouped') else 'all')
        rows = self._library.document_page(params.get('query', ''), scope, limit + 1,
                                           own.read_cursor(params.get('cursor'), (float, str)), params.get('notIn'))
        rows, following = own.page(rows, limit, lambda row: (float(row['created_at']), row['id']))
        made: dict = {'documents': [document_row(row) for row in rows]}
        if following:
            made['nextCursor'] = following
        return self._out(made)

    def get_document(self, params: Any) -> Optional[dict]:
        """`documents/get`: the document, its pages, its web source or `origin`, the collections that hold it, and `length`
        characters of its text from `offset` (`own.TEXT_PIECE` at most); or None."""
        params = own.params('documents/get', self._in(params))
        document = self._library.knowledge_document(params['id'])
        if document is None:
            return self._out(None)
        offset = params.get('offset', 0)
        text = document['text']
        made = document_row(dict(document, characters=len(text)))
        made.update({'pages': [{'page': page['page'], 'start': page['start'], 'end': page['end']}
                               for page in document['pages']],
                     'webSource': web_source_record(document.get('web_source')),
                     'origin': origin_record(document.get('origin')),
                     'collections': [{'id': row['id'], 'name': row['name']}
                                     for row in self._library.source_collections(document_id=document['id'])],
                     'text': text[offset:offset + params.get('length', own.TEXT_PIECE)], 'offset': offset})
        return self._out(made)

    def update_document(self, params: Any) -> dict:
        """`documents/update`: rename it (`title`), or change an image document's description (`caption`),
        which is not embedded."""
        params = own.params('documents/update', self._in(params))
        document_id, library = params['id'], self._library
        if library.knowledge_document(document_id) is None:
            raise self._missing(_('The source document was deleted.'), 'id', document_id)
        if 'title' in params:
            self._stored(lambda: library.rename_knowledge_document(document_id, params['title'].strip()))
        else:
            try:
                check_caption(params['caption'])
            except REFUSALS as exc:
                raise _refused(exc) from None
            self._stored(lambda: library.set_document_caption(document_id, params['caption'].strip()))
        return self._out({})

    def delete_document(self, params: Any) -> dict:
        """`documents/delete`: remove the document and every index of it; refused while a job works on it."""
        params = own.params('documents/delete', self._in(params))
        document_id = params['id']
        if self._knowledge().working(document_id=document_id):
            raise KnowledgeBusyError(_('Cancel this document’s indexing job before deleting it.'),
                                     {'id': document_id})
        if self._library.knowledge_document(document_id) is None:
            return self._out({'deleted': False})
        self._stored(lambda: self._library.delete_knowledge_document(document_id))
        return self._out({'deleted': True})

    def document_media(self, params: Any) -> Optional[dict]:
        """`documents/media`: an image document's image (`documentId`), or a preview's (`previewId`), as base64
        PNG with its size; or None."""
        return self._document_media(params, None)

    def _document_media(self, params: Any, owner) -> Optional[dict]:
        params = own.params('documents/media', self._in(params))
        if 'previewId' in params:
            return self._out(media_record(self._preview_media(params['previewId'], owner)))
        return self._out(media_record(self._library.knowledge_media(params['documentId'])))

    # Indexes.

    def list_indexes(self, params: Any) -> dict:
        """`indexes/list`: the document's indexes, newest first, each with its configuration, state and chunks."""
        params = own.params('indexes/list', self._in(params))
        rows = self._library.knowledge_indexes(document_id=params['documentId'])
        return self._out({'indexes': [index_record(row) for row in rows]})

    def create_index(self, params: Any) -> dict:
        """`indexes/create`: embed the document on a host, by a job; the job's id."""
        params = own.params('indexes/create', self._in(params))
        config = self._config(params)
        try:
            job = self._knowledge().create_index(params['documentId'], params['host'], params['model'], config,
                                                 params.get('chunkSize', 1600), params.get('overlap', 200),
                                                 kind=params.get('hostKind'))
        except REFUSALS as exc:
            raise _refused(exc) from None
        return self._out({'jobId': job['id']})

    def build_index(self, params: Any) -> dict:
        """`indexes/build`: build an index again with its own settings, as Retry does; the job building it, which
        is the one already at work on it if there is one."""
        params = own.params('indexes/build', self._in(params))
        index_id = params['id']
        knowledge = self._knowledge()
        with knowledge._lock:
            working = next((job['id'] for job in knowledge.jobs.values()
                            if not job['done'] and job.get('index_id') == index_id), None)
        if working is not None:
            return self._out({'jobId': working})
        index = self._index_row(index_id)
        if index is None:
            raise self._missing(_('The reserved embedding index was deleted.'), 'id', index_id)
        config = self._library.embedding_config(index['config_id'])
        try:
            job = knowledge.create_index(index['document_id'], index['host'], index['model'], config,
                                         index['chunk_size'], index['overlap'], index_id=index_id,
                                         kind=index['host_kind'])
        except REFUSALS as exc:
            raise _refused(exc) from None
        return self._out({'jobId': job['id']})

    def delete_index(self, params: Any) -> dict:
        """`indexes/delete`: remove the index and its vectors, keeping the document; refused while a job builds
        it."""
        params = own.params('indexes/delete', self._in(params))
        index_id = params['id']
        if self._knowledge().working(index_id=index_id):
            raise KnowledgeBusyError(_('Cancel this document’s indexing job before deleting it.'), {'id': index_id})
        if self._index_row(index_id) is None:
            return self._out({'deleted': False})
        self._stored(lambda: self._library.delete_knowledge_index(index_id))
        return self._out({'deleted': True})

    def list_chunks(self, params: Any) -> dict:
        """`indexes/chunks`: the index's chunks in order, in pages, each with its text (an image's description)."""
        params = own.params('indexes/chunks', self._in(params))
        limit = params.get('limit', own.PAGE_MOST)
        after = own.read_cursor(params.get('cursor'), (int,))
        rows = self._library.knowledge_chunk_page(params['indexId'], -1 if after is None else after[0], limit + 1)
        rows, following = own.page(rows, limit, lambda row: (row['ordinal'],))
        made: dict = {'chunks': [chunk_record(row) for row in rows]}
        if following:
            made['nextCursor'] = following
        return self._out(made)

    def chunk_ids(self, params: Any) -> dict:
        """`indexes/chunkIds`: the id of every chunk of the index, for a choice of some of them."""
        params = own.params('indexes/chunkIds', self._in(params))
        return self._out({'ids': sorted(self._library.knowledge_chunk_ids(params['indexId']))})

    def read_vector(self, params: Any) -> Optional[dict]:
        """`indexes/vector`: a chunk's stored vector; or None."""
        params = own.params('indexes/vector', self._in(params))
        raw = self._library.knowledge_vector(params['chunkId'])
        if raw is None:
            return self._out(None)
        try:
            values = list(vector_values(raw))
        except REFUSALS as exc:
            raise _refused(exc) from None
        return self._out({'values': values})

    def check_indexes(self, params: Any) -> dict:
        """`indexes/check`: for each index named, whether its host still has its model with the digest it was
        built with (`available`), one of another digest (`changed`), none (`missing`), or could not say (`error`,
        with why). Each model is asked once, in its host's lane; `message` says why one is not available."""
        return self._check(params, None)

    def _check(self, params: Any, owner) -> dict:
        params = own.params('indexes/check', self._in(params))
        cancel = self._begin_search(owner, params.get('searchId'))
        try:
            return self._out({'indexes': self._checked(params, cancel)})
        finally:
            self._end_search(owner, params.get('searchId'), cancel)

    def _checked(self, params, cancel) -> list:
        wanted = set(params['ids'])
        indexes = [row for row in self._library.knowledge_indexes() if row['id'] in wanted]
        deadline = time.monotonic() + CHECK_SECONDS
        knowledge = self._knowledge()
        found: list = []
        for host in dict.fromkeys((row['host'], row['host_kind']) for row in indexes):
            group = [row for row in indexes if (row['host'], row['host_kind']) == host]
            try:
                connection = knowledge.require_host(*host)
            except REFUSALS as exc:
                found += [{'id': row['id'], 'state': 'error', 'message': str(exc)} for row in group]
                continue
            tags: dict = {}
            for row in group:
                name = canonical_model(row['model'])
                if name not in tags:
                    tags[name] = self._tag(connection, row['model'], deadline, cancel)
                tag = tags[name]
                if isinstance(tag, str):
                    found.append({'id': row['id'], 'state': 'error', 'message': tag})
                elif not tag or not tag.get('digest'):
                    found.append({'id': row['id'], 'state': 'missing', 'message': model_missing()})
                elif tag['digest'] != row['digest']:
                    found.append({'id': row['id'], 'state': 'changed', 'message': model_changed()})
                else:
                    found.append({'id': row['id'], 'state': 'available'})
        return found

    def _tag(self, connection, model, deadline, cancel):
        """The model's tag on the host, or why it could not be had, as text. A check cancelled ends here."""
        left = deadline - time.monotonic()
        try:
            if left <= 0:
                raise HostTimedOutError(_('The host did not answer within {0} seconds.').format(round(CHECK_SECONDS)),
                                        {'seconds': CHECK_SECONDS})
            return self.on_host(connection, lambda cancel: connection.model_tag(model, cancellable=cancel),
                                min(hosts.HOST_SECONDS, left), lane=self._library_lane(connection), cancel=cancel)
        except RequestCancelled:
            raise KnowledgeRefusedError(_('Operation stopped')) from None
        except (HostError, HostTimedOutError, CredentialRefusedError, UnsupportedOperationError) as exc:
            return exc.message
        except REFUSALS as exc:
            return str(exc)
