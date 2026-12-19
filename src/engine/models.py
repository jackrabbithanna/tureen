"""Tureen's own calls on a host's models, as the engine makes them in process: its list of each kind, one model with
what it can be sent and whether it is in use, the models loaded in its memory, and unloading, pulling and
deleting one.

The engine's catalog (`services.ModelCatalog`) caches the lists and details, sixty seconds at most, dropped when
a host or its models change; the window keeps only a copy of what it was last given. A call that asks a host
runs in that server's lane of `services.discovery`, and `models/list`, `models/get` and `models/running` answer
within `hosts.HOST_SECONDS`, but for the embedding models, whose list asks each model's details in turn (the details
cached, each request within `hosts.HOST_SECONDS`): within `EMBEDDING_SECONDS` in all. A model is reserved for an unload or a delete inside the call, so nothing begins
to use it meanwhile; one in use is refused with what uses it (`ModelBusyError`). A pull is a job (`jobs`)."""
import time
from gettext import gettext as _
from typing import Any

from gi.repository import Gio

from ..providers import provider_class
from ..providers.base import Provider
from ..lanes import model_key
from ..tools import target as targets
from . import own
from .errors import HostError, HostTimedOutError, ModelBusyError, UnsupportedOperationError, invalid
from . import hosts
from .hosts import wait_for

# A model's embedding data in the knowledge library, where nothing uses it.
UNUSED = {'documents': 0, 'indexes': 0, 'vectors': 0, 'collections': 0}
LISTED = {'chat': 'request_models', 'decision': 'request_decision_models', 'image': 'request_image_models'}
# How long an unload or a delete waits for the server: longer than its own request may take.
WRITE_SECONDS = 60.0
# How long the embedding models of a host may take in all: one request for the list, one for each model's details.
EMBEDDING_SECONDS = 120.0
# How many pulls download at once; more wait, queued.
PULLS = 2


def _missing(missing, kind: str) -> str:
    """Why `models/resolve` names no model, in words a person reads."""
    named = missing.named
    if missing.reason == targets.TWO_HOSTS:
        return _('More than one host is named {0}. Name one by its id: {1}.').format(
            named, ', '.join(host['id'] for host in missing.found))
    if missing.reason == targets.UNKNOWN_HOST:
        return _('There is no host named {0}.').format(named)
    if missing.reason == targets.NO_ROLE:
        return _('There is no role named {0}.').format(named)
    if missing.reason == targets.OTHER_KIND:
        if kind == 'decision':
            return _('The role {0} is not a role for deciding.').format(named)
        if kind == 'image':
            return _('The role {0} is not a role for making images.').format(named)
        return _('The role {0} is not a role for chatting.').format(named)
    return _('The role {0} is not bound to a model.').format(named)


def _entries(found) -> list:
    """The entries that name a model; a bare name becomes an entry."""
    made = []
    for entry in found or []:
        entry = dict(entry) if isinstance(entry, dict) else {'name': entry}
        entry['name'] = entry.get('name') or entry.get('model')
        if isinstance(entry['name'], str) and entry['name']:
            made.append(entry)
    return made


class ModelCalls(own.Part):
    """The engine's calls on models (`Engine` is made of this)."""

    _host_row: Any
    on_host: Any
    start_job: Any
    find_job: Any

    def _connection(self, host_id, needs=None):
        row = self._host_row(host_id)
        if needs is not None and not getattr(provider_class(row['provider']).capabilities, needs):
            raise UnsupportedOperationError(_('This server does not offer this operation.'))
        return row, self._needs_context().connection(row)

    def _catalog(self, request, *args, seconds=None):
        """A catalog request, answered within `seconds` (`HOST_SECONDS`)."""
        cancel = Gio.Cancellable()
        return wait_for(request(*args, cancel), hosts.HOST_SECONDS if seconds is None else seconds, cancel)

    def _embedding_models(self, connection, refresh) -> list:
        """The host's models that can embed, each with its `context_length` and `capabilities` where the server
        says, as `Provider.list_embedding_models` gives them: the list asked afresh, the details from the catalog."""
        catalog = self._needs_context().services.catalog
        deadline = time.monotonic() + EMBEDDING_SECONDS

        def left():
            seconds = deadline - time.monotonic()
            if seconds <= 0:
                raise HostTimedOutError(_('The host did not answer within {0} seconds.').format(
                    round(EMBEDDING_SECONDS)), {'seconds': EMBEDDING_SECONDS})
            return min(hosts.HOST_SECONDS, seconds)

        def within(request, *args):
            return self._catalog(request, *args, seconds=left())
        if refresh:
            catalog.invalidate(connection)
        # The list is asked afresh each time, as the knowledge views always did; each model's details are cached.
        if type(connection).list_embedding_models is not Provider.list_embedding_models:
            return _entries(self.on_host(connection, lambda cancel: connection.list_embedding_models(
                cancellable=cancel), left()))
        models = []
        for entry in _entries(self.on_host(connection, lambda cancel: connection.list_models(cancellable=cancel),
                                           left())):
            try:
                details = within(catalog.request_details, connection, entry['name'])
            except HostTimedOutError:
                raise
            except HostError:
                details = None  # one whose details cannot be read stays, since it may embed
            found = details.get('capabilities') if isinstance(details, dict) else None
            if found is None or 'embedding' in found:
                length = details.get('context_length') if isinstance(details, dict) else None
                if type(length) is int:
                    entry['context_length'] = length
                if isinstance(found, list):
                    entry['capabilities'] = list(found)
                models.append(entry)
        return models

    def list_models(self, params: Any) -> dict:
        """`models/list`: the host's models of `kind`, and of those, the `details` the catalog holds and the
        `capabilities` each can be sent: a chat model's from its details, a decision model's from its entry."""
        params = own.params('models/list', self._in(params))
        kind = params['kind']
        _row, connection = self._connection(params['hostId'])
        catalog = self._needs_context().services.catalog
        refresh = params.get('refresh', False)
        if kind == 'embedding':
            models = self._embedding_models(connection, refresh)
        else:
            if refresh:
                catalog.invalidate(connection)
            models = _entries(self._catalog(getattr(catalog, LISTED[kind]), connection))
        details, capabilities = {}, {}
        for entry in models:
            name = entry['name']
            if kind == 'chat':
                found = catalog.cached_details(connection, name)
                if found is not None:
                    details[name] = found
                capabilities[name] = own.capabilities(connection.model_capabilities(found))
            elif kind == 'decision':
                capabilities[name] = own.capabilities(connection.decision_capabilities(entry))
        return self._out({'models': models, 'details': details, 'capabilities': capabilities})

    def get_model(self, params: Any) -> dict:
        """`models/get`: the model's details (unless `details` is false) and what it can be sent, whether it is in
        use or held for an unload or delete, and what of the knowledge library its `digest` is used by."""
        params = own.params('models/get', self._in(params))
        row, connection = self._connection(params['hostId'])
        name = params['model']
        context = self._needs_context()
        made: dict = {'model': name}
        if params.get('details', True):
            found = self._catalog(context.services.catalog.request_details, connection, name)
            made['details'] = found if isinstance(found, dict) else None
            made['capabilities'] = own.capabilities(connection.model_capabilities(made['details']))
        made.update(self._use(row, name))
        digest = params.get('digest')
        made['usedBy'] = dict(self.storage.library.model_embedding_usage(digest)) if digest else dict(UNUSED)
        return self._out(made)

    def resolve_model(self, params: Any) -> dict:
        """`models/resolve`: the host's id and the model `params` name, found as the tools
        that ask a model find them (`tools.target`): a host by its id, its name or its short name, or a role of
        `kind` and its binding (`settings_store.role_binding`). Whether the model may be used is not checked here:
        the run that names it is refused by the policy, with its code. Refused in words for an unknown host, a name
        two hosts have, an unknown role, one of another kind, or one bound to no model. The same for every
        caller: no profile binds a role of its own."""
        params = own.params('models/resolve', self._in(params))
        kind = params.get('kind', 'chat')

        def bound(name):
            found = self.settings_store.role_binding(name).value
            return (found['hostId'], found['model']) if found else None
        try:
            host_id, model = targets.target(params, kind, '', self.storage.get_all_hosts, self.settings_store, bound)
        except targets.NoTarget as missing:
            raise invalid(_missing(missing, kind), ('model', 'host') if 'model' in params else ('role',)) from None
        return self._out({'hostId': host_id, 'model': model})

    def _use(self, row, name) -> dict:
        models = self._needs_context().services.models
        return {'busy': bool(models.busy(row, name)), 'unloading': model_key(row, name) in models.reserved}

    def running_models(self, params: Any) -> dict:
        """`models/running`: the models loaded in the host's memory, each saying whether it is in use or being
        unloaded."""
        params = own.params('models/running', self._in(params))
        row, connection = self._connection(params['hostId'], 'running_models')
        found = _entries(self.on_host(connection, lambda cancel: connection.running(cancellable=cancel)))
        return self._out({'models': [dict(entry, **self._use(row, entry['name'])) for entry in found]})

    def _reserve(self, row, name, message=None):
        if not self._needs_context().services.models.reserve(row, name):
            raise ModelBusyError(message or _('Wait for active chats and embedding jobs before deleting this model.'),
                                 {'model': name})

    def unload_model(self, params: Any) -> dict:
        """`models/unload`: release the model from the server's memory, keeping its files."""
        params = own.params('models/unload', self._in(params))
        row, _connection = self._connection(params['hostId'], 'running_models')
        name = params['model']
        context = self._needs_context()
        self._reserve(row, name, _('A chat or embedding job is using this model in Tureen.'))
        server = context.providers.ollama_at(row['hostname'])
        try:
            self.on_host(server, lambda cancel: server.unload(name, cancellable=cancel), WRITE_SECONDS)
        finally:
            context.services.models.release(row, name)
            self._changed(own.MODELS_CHANGED, {'hostId': row['id']})
        return self._out({})

    def pull_model(self, params: Any) -> dict:
        """`models/pull`: begin downloading the model to the server, as a job; its id at once."""
        params = own.params('models/pull', self._in(params))
        row, _connection = self._connection(params['hostId'], 'model_management')
        name, insecure = params['model'], params.get('insecure', False)
        context = self._needs_context()
        running = self.find_job('pull', row['id'], name)
        if running is not None:
            return self._out({'jobId': running})  # the same download, already asked

        def pull(job):
            for response in context.providers.ollama_at(row['hostname']).pull(name, insecure, cancellable=job.cancel):
                # A line without sizes has none: the last layer's are not carried onto it.
                job.progress(response.get('completed', 0), response.get('total', 0), response.get('status', ''))

        def ended():
            context.services.catalog.invalidate()
            self._changed(own.MODELS_CHANGED, {'hostId': row['id']})
        return self._out({'jobId': self.start_job('pull', name, pull, row['id'], name, limit=PULLS, ended=ended)})

    def delete_model(self, params: Any) -> dict:
        """`models/delete`: remove the model from the server; with `withEmbeddings`, its vectors in the knowledge
        library too, keeping their source text. Refused while anything uses the model or indexes with it."""
        params = own.params('models/delete', self._in(params))
        row, connection = self._connection(params['hostId'], 'model_management')
        name, digest = params['model'], params.get('digest', '')
        context = self._needs_context()
        vectors = params.get('withEmbeddings', False) and bool(digest)
        if vectors and context.knowledge.indexing_digest(digest):
            raise ModelBusyError(_('Wait for all indexing jobs using this model before deleting its vectors.'),
                                 {'model': name})
        self._reserve(row, name)
        try:
            context.services.catalog.invalidate()
            self.on_host(connection, lambda cancel: connection.delete(name, cancellable=cancel), WRITE_SECONDS)
            if vectors:
                self.write(lambda: self.storage.library.delete_model_embeddings(digest))
            context.knowledge.changed()
        finally:
            context.services.models.release(row, name)
            self._changed(own.MODELS_CHANGED, {'hostId': row['id']})
        return self._out({})
