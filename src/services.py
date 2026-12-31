"""Application-owned scheduling, model reservations, and discovery caches."""
import copy
import threading
import time
from concurrent.futures import Future
from contextlib import contextmanager
from dataclasses import dataclass
from typing import Any
from gettext import gettext as _

from gi.repository import Gio
from .lanes import HostLanes, WorkerPool, host_key, model_key
from .providers import RequestCancelled


class ModelClaim:
    """One use of a model, counted from `ModelUseRegistry.claim` until `release`.

    Release may come from any thread and more than once; only the first counts.
    """
    def __init__(self, registry, key):
        self.registry, self.key = registry, key
        self.released = False

    def release(self):
        self.registry._drop(self)


class ModelUseRegistry:
    """The one answer to whether a model is in use: claims held by runs, and the sources added.

    A source is a callable `(host, model)` for work counted elsewhere, such as
    waiting embedding jobs; it is asked under the registry's lock, so a
    reservation and a claim or source cannot pass each other.
    """
    def __init__(self):
        self.lock = threading.RLock()
        self.reserved = set()
        self.loading = set()  # of those reserved, the ones being loaded
        self.active = {}
        self.sources = []

    def add_source(self, source):
        with self.lock:
            self.sources.append(source)

    def busy(self, host, model):
        with self.lock:
            return bool(self.active.get(model_key(host, model))) or any(s(host, model) for s in self.sources)

    def reserve(self, host, model, loading=False):
        """Hold a model nothing uses, so that nothing begins to: whether it was free. `loading` says it is to be loaded."""
        key = model_key(host, model)
        with self.lock:
            if key in self.reserved or self.busy(host, model):
                return False
            self.reserved.add(key)
            if loading:
                self.loading.add(key)
            return True

    def release(self, host, model):
        with self.lock:
            self.reserved.discard(model_key(host, model))
            self.loading.discard(model_key(host, model))

    def claim(self, host, model):
        """Count `model` as in use until the claim returned is released.

        A reservation does not refuse a claim: a run claims when it starts and
        fails in `using` if the model is still reserved when it is sent.
        """
        key = model_key(host, model)
        with self.lock:
            self.active[key] = self.active.get(key, 0) + 1
        return ModelClaim(self, key)

    def _drop(self, claim):
        with self.lock:
            if claim.released:
                return
            claim.released = True
            self.active[claim.key] -= 1
            if not self.active[claim.key]:
                del self.active[claim.key]

    @contextmanager
    def using(self, host, model):
        with self.lock:
            if model_key(host, model) in self.reserved:
                raise ValueError(_('Wait for the model operation to finish.'))
            claim = self.claim(host, model)
        try:
            yield
        finally:
            claim.release()


class ClaimedRequest:
    """A controller's request attribute: while it holds a request, that request's model is claimed.

    The owner has `context`; a request has `connection` and `settings.target.model`.
    Every assignment releases the previous claim, so each path that ends a run
    by setting the attribute to None releases exactly what was claimed.
    """
    def __set_name__(self, owner, name):
        self.name, self.claim = '_' + name, '_' + name + '_claim'

    def __get__(self, obj, owner=None):
        return self if obj is None else obj.__dict__.get(self.name)

    def __set__(self, obj, request):
        claim = None if request is None else obj.context.services.models.claim(
            request.connection, request.settings.target.model)
        held = obj.__dict__.get(self.claim)
        if held is not None:
            held.release()
        obj.__dict__[self.claim], obj.__dict__[self.name] = claim, request


@dataclass(frozen=True)
class ModelIdentity:
    host: str
    name: str
    digest: str = ''


# The kinds of model list a catalog shares, and the provider operation that reads each.
LISTS = {'models': 'list_models', 'decision_models': 'list_decision_models', 'image_models': 'list_image_models'}


# The host's list a role's kind is checked against, as the catalog keeps it; an embedding's is not kept so.
KIND_LISTS = {'chat': 'models', 'decision': 'decision_models', 'image': 'image_models'}


class ModelCatalog:
    """Share discovery requests without occupying workers for each subscriber. Each host's requests run in its own
    lane of `lanes`, so one that does not answer holds up no other."""
    def __init__(self, lanes):
        self.lanes = lanes
        self._condition = threading.RLock()
        self._cache = {}
        self._pending = {}
        self._epoch = 0
        self._versions = {}
        self._digests = {}

    @staticmethod
    def connection_key(connection):
        # Hosts of one type at one address still differ in the key they send.
        key = (*host_key(connection), connection.host_id, connection.credential_id)
        return (*key, connection.generation) if connection.kind == 'chatgpt' else key

    def _generation(self, key):
        return self._epoch, self._versions.get(key, 0)

    def invalidate(self, connection=None):
        with self._condition:
            if connection is None:
                self._epoch += 1
                self._cache.clear()
                self._digests.clear()
            else:
                key = self.connection_key(connection)
                self._versions[key] = self._versions.get(key, 0) + 1
                self._cache = {k: v for k, v in self._cache.items() if k[0] != key}
                self._digests = {k: v for k, v in self._digests.items() if k[0] != key}

    def _request(self, connection, kind, cancel, name=None, refresh=False):
        key = self.connection_key(connection)
        future: Future = Future()
        plan = connection.kind == 'chatgpt'
        # A plan job's live guard belongs to one operation. Only its completed
        # cache entry can safely serve a different permission.
        owner = id(connection.allows) if plan else None
        if plan:
            try:
                connection.guard(cancel=cancel)
            except Exception as exc:
                future.set_exception(exc)
                return future
        with self._condition:
            if cancel is not None and cancel.is_cancelled():
                future.set_exception(RequestCancelled())
                return future
            if refresh:
                current = self._pending.get(((key, kind, name, ''), self._generation(key), owner))
                if current is None or current['cancel'].is_cancelled():
                    self.invalidate(connection)
            digest = self._digests.get((key, name), '')
            cache_key = (key, kind, name, digest)
            cached = self._cache.get(cache_key)
            if cached and time.monotonic() - cached[0] < 60:
                future.set_result(copy.deepcopy(cached[1]))
                return future
            generation = self._generation(key)
            pending_key = (cache_key, generation, owner)
            job: Any = self._pending.get(pending_key)
            leader = job is None or job['cancel'].is_cancelled()
            if leader:
                job = dict(cancel=Gio.Cancellable(), members=[], done=False)
                self._pending[pending_key] = job
            member = dict(future=future, cancel=cancel, handler=None, connection=connection)
            job['members'].append(member)

        def cancelled(*args):
            with self._condition:
                if not future.done():
                    future.set_exception(RequestCancelled())
                if all(m['future'].done() for m in job['members']):
                    job['cancel'].cancel()
        if cancel is not None:
            with self._condition:
                if not job['done']:
                    member['handler'] = cancel.connect(cancelled)

        def fetch():
            result, error = None, None
            try:
                if job['cancel'].is_cancelled():
                    raise RequestCancelled()
                if kind in LISTS:
                    tags = getattr(connection, LISTS[kind])(cancellable=job['cancel'])
                    result = []
                    for tag in tags:
                        tag = dict(tag) if isinstance(tag, dict) else dict(name=tag)
                        if isinstance(tag.get('name'), str) and tag['name']:
                            result.append(tag)
                else:
                    result = connection.show_model(name, cancellable=job['cancel'])
                if plan:
                    connection.guard(cancel=job['cancel'])
            except Exception as exc:
                error = exc
            with self._condition:
                job['done'] = True
                if self._pending.get(pending_key) is job:
                    self._pending.pop(pending_key)
                if error is None and not job['cancel'].is_cancelled() and generation == self._generation(key):
                    # An empty list must be retryable immediately after a model is pulled.
                    if result or kind not in LISTS:
                        self._cache[cache_key] = (time.monotonic(), copy.deepcopy(result))
                    if kind in LISTS:
                        for tag in result:
                            self._digests[(key, tag['name'])] = tag.get('digest', '')
                members = list(job['members'])
            for subscriber in members:
                signal = subscriber['handler']
                if signal:
                    subscriber['cancel'].disconnect(signal)
                refused = None
                if plan and error is None:
                    try:
                        subscriber['connection'].guard(cancel=subscriber['cancel'])
                    except Exception as exc:
                        refused = exc
                with self._condition:
                    target = subscriber['future']
                    if not target.done():
                        if subscriber['cancel'] is not None and subscriber['cancel'].is_cancelled():
                            target.set_exception(RequestCancelled())
                        elif error is not None:
                            target.set_exception(error)
                        elif refused is not None:
                            target.set_exception(refused)
                        elif plan and generation != self._generation(key):
                            target.set_exception(RequestCancelled())
                        else:
                            target.set_result(copy.deepcopy(result))

        if leader:
            self.lanes.submit(host_key(connection), fetch)
        return future

    def request_models(self, connection, cancel=None, refresh=False):
        return self._request(connection, 'models', cancel, refresh=refresh)

    def request_decision_models(self, connection, cancel=None, refresh=False):
        """The decision models of a host, each entry saying whether it takes images; shared and cached as the chat list is."""
        return self._request(connection, 'decision_models', cancel, refresh=refresh)

    def request_image_models(self, connection, cancel=None, refresh=False):
        """The image models of a host, each entry with the settings it takes; shared and cached as the chat list is."""
        return self._request(connection, 'image_models', cancel, refresh=refresh)

    def cached_list(self, connection, kind, aged=False):
        """The names in a host's list of `kind` (`LISTS`: 'models', 'decision_models', 'image_models') as the cache
        holds it now, or None when it holds none: nothing is asked. `aged`, however long it is held."""
        if connection.kind == 'chatgpt':
            connection.guard()
        key = self.connection_key(connection)
        with self._condition:
            cached = self._cache.get((key, kind, None, self._digests.get((key, None), '')))
            if not cached or not aged and time.monotonic() - cached[0] >= 60:
                return None
            return [tag['name'] for tag in cached[1] if isinstance(tag, dict) and tag.get('name')]

    def cached_kind(self, connection, kind):
        """The names a host's list of a role's `kind` holds as the cache has it now (`KIND_LISTS`), what a choice of
        a model for the role is checked against; None when the kind has no such list, none is held, or the one held
        is empty (a host that lists nothing of the kind is not known to have none): nothing is asked."""
        if kind not in KIND_LISTS:
            return None
        return self.cached_list(connection, KIND_LISTS[kind]) or None

    def cached_details(self, connection, name, aged=False):
        """A model's details as the cache holds them, None when it holds none: nothing is asked. `aged` as `cached_list`'s."""
        if connection.kind == 'chatgpt':
            connection.guard()
        key = self.connection_key(connection)
        with self._condition:
            cache_key = (key, 'details', name, self._digests.get((key, name), ''))
            cached = self._cache.get(cache_key)
            return copy.deepcopy(cached[1]) if cached and (aged or time.monotonic() - cached[0] < 60) else None

    def models(self, connection, cancel=None, refresh=False):
        tags = self.request_models(connection, cancel, refresh).result()
        return [(tag['name'], self.cached_details(connection, tag['name'])) for tag in tags]

    def request_details(self, connection, name, cancel=None):
        return self._request(connection, 'details', cancel, name)

    def details(self, connection, name, cancel=None):
        return self.request_details(connection, name, cancel).result()

    def cancel_all(self):
        with self._condition:
            jobs = list(self._pending.values())
        for job in jobs:
            job['cancel'].cancel()


class Services:

    def __init__(self):
        self.inference = WorkerPool(4, 'Inference')
        self.control = WorkerPool(2, 'Control')
        self.transfer = WorkerPool(2, 'Transfer')
        # The engine's requests to hosts: the catalog's, and its calls' (`engine.models`, `engine.hosts`).
        self.discovery = HostLanes(2, 'Discovery')
        # The window's calls that wait on a host (`directory.Directory`), a lane for each host.
        self.lookups = HostLanes(2, 'Lookup')
        self.models = ModelUseRegistry()
        self.catalog = ModelCatalog(self.discovery)

    @property
    def pools(self):
        return (self.inference, self.control, self.transfer, self.discovery, self.lookups)

    @property
    def idle(self):
        return all(pool.idle for pool in self.pools)

    def shutdown(self, wait=True):
        self.catalog.cancel_all()
        for pool in self.pools:
            pool.shutdown(wait)

