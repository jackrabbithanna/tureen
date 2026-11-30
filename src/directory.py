"""The window's one copy of the engine's hosts, and its one listener of the notices of hosts, models, settings and
jobs (`engine.own.CHANGES`), shared by every view.

A view reads the hosts (`hosts`, `host`, `default`), the type each is (`type_of`, `capabilities`) and the
keyring's state from here, on the main loop, without a call. The copy is loaded once before the window is made,
on the thread that opens the engine (`load`), and again on a worker whenever `notifications/hosts/list_changed`
comes, from this window's change or another client's; the views are told (`connect('hosts', ...)`) once the new
list is in place, for every such notice, since a change may leave the record as it was (a key replaced). A view
keeps the copy of a model's `models/get` it was given (`remember_model`, `model`) for `MODEL_SECONDS`, dropped
sooner when its host's models or the host change. Calls are made on workers: those that may wait on a host in that
server's lane of `services.lookups`, the others on `services.control`; the same call asked again while one is
made (`shared`) waits for that one and is given its answer or its error, and one whose askers all gave up before
it began is not made.

A host here is the record the views have always read: `id`, `name`, `hostname`, `provider`, `default`, and
`has_key`, `session_key`, `short_name`, `paid`, `url_has_credentials`. Its `hostname` holds no user or password;
the host editor asks for the whole address (`hosts/address`) of a host whose had them."""
import threading
import time
from concurrent.futures import Future
from typing import Any, Callable, Optional

from gi.repository import GLib

from .engine import own
from .providers import Capabilities, RequestCancelled, keeps_key
from .services import host_key, model_key

# Notices a view may follow by name, and what its callback is given.
SIGNALS = ('hosts', 'models', 'settings', 'jobs')
# How long a copy of what `models/get` said of a model is used before it is asked again.
MODEL_SECONDS = 60


class HostType:
    """A type a host may be, as `hosts/list` gives it, with the names the views read of a provider class."""

    def __init__(self, record, suffixes):
        self.kind = record['provider']
        self.label, self.default_url = record['label'], record['defaultUrl']
        self.default_name, self.key_url = record['defaultName'], record['keyUrl']
        self.name_example, self.url_example = record['nameExample'], record['urlExample']
        self.optional_suffix, self.empty_notice = record['optionalSuffix'], record['emptyNotice']
        self.open_notice, self.fixed_url = record['openNotice'], record['fixedUrl']
        self.requires_key, self.key_optional = record['requiresKey'], record['keyOptional']
        self.is_paid = record['paid']
        self.capabilities = own.read_capabilities(record['capabilities'])
        self._suffixes = suffixes

    def keeps_key(self, host, url):
        """As `Provider.keeps_key`, for a view's host record."""
        return keeps_key(self, host, url, self._suffixes)


# The type of a host whose type this version does not know: it can be sent nothing.
UNKNOWN = HostType({'provider': '', 'label': '', 'defaultUrl': '', 'defaultName': '', 'keyUrl': '',
                    'nameExample': '', 'urlExample': '', 'optionalSuffix': '', 'emptyNotice': '', 'openNotice': '',
                    'fixedUrl': None, 'requiresKey': False, 'keyOptional': False, 'paid': True,
                    'capabilities': own.capabilities(Capabilities())}, {})


def view_host(record: dict) -> dict:
    """A host of `hosts/list` as the views read one."""
    return {'id': record['id'], 'name': record['name'], 'hostname': record['url'], 'provider': record['provider'],
            'default': record['isDefault'], 'has_key': record['hasKey'], 'session_key': record['keyForSessionOnly'],
            'short_name': record['shortName'], 'paid': record['paid'],
            'url_has_credentials': record.get('urlHasCredentials', False)}


class Directory:
    """See the module. `engine` is the window's engine, in process or a client of the daemon's."""

    def __init__(self, engine, services) -> None:
        self.engine, self.services = engine, services
        self.hosts: list = []
        self.types: dict = {}
        self.keyring = 'available'
        self.loaded = False
        self._models: dict = {}  # (host id, model) -> (when, what models/get gave)
        self._shared: dict = {}  # key -> the askers of the call being made
        # The models this window is unloading, by server and model (`unloading_key`): not to be sent to meanwhile,
        # through whichever host record names that server.
        self.unloading: set = set()
        self._listeners: dict = {name: [] for name in SIGNALS}
        self._subscription: Optional[int] = None
        self._lock = threading.Lock()
        self._reloading = self._again = self._noticed = False

    # Loading.

    def fetch(self) -> dict:
        """`hosts/list`, on the calling thread: never the main loop's."""
        return self.engine.list_hosts()

    def apply(self, listing: dict, noticed=False):
        """Put a listing in place, on the main loop (or before the window is made); the views are told when the
        hosts or their types changed, or when the listing follows a notice of a change (`noticed`)."""
        suffixes = {record['provider']: record['optionalSuffix'] for record in listing['types']}
        types = {record['provider']: HostType(record, suffixes) for record in listing['types']}
        hosts = [view_host(record) for record in listing['hosts']]
        changed = self.loaded and (noticed or hosts != self.hosts or set(types) != set(self.types))
        self.hosts, self.types, self.keyring, self.loaded = hosts, types, listing['keyring'], True
        if changed:
            self._models.clear()
            self._emit('hosts')

    def load(self):
        """Fetch and put in place at once: before the window is made, on the thread that opened the engine."""
        self.apply(self.fetch())

    def ensure_loaded(self):
        if not self.loaded:
            self.load()

    def reload(self, noticed=False):
        """Fetch on a worker, then put in place on the main loop. One at a time; a notice during one reloads
        again after it."""
        with self._lock:
            self._noticed = self._noticed or noticed
            if self._reloading:
                self._again = True
                return
            self._reloading, self._again = True, False
            noticed, self._noticed = self._noticed, False

        def fetched(listing, error):
            with self._lock:
                self._reloading = False
                again = self._again
            if listing is not None:
                self.apply(listing, noticed)
            if again:
                self.reload()
            return False

        def work():
            try:
                GLib.idle_add(fetched, self.fetch(), None)
            except Exception as exc:
                GLib.idle_add(fetched, None, exc)
        self.services.control.submit(work)

    # Notices.

    def start(self):
        """Follow the engine's notices."""
        if self._subscription is None:
            self._subscription = self.engine.listen_changes(lambda item: GLib.idle_add(self._notice, item))
        return self

    def stop(self):
        if self._subscription is not None:
            subscription, self._subscription = self._subscription, None
            try:
                self.engine.unsubscribe(subscription)
            except Exception:
                pass  # the connection has gone, and the listener with it

    def connect(self, signal: str, callback: Callable) -> Callable[[], None]:
        """Call `callback` on the main loop for each notice of `signal` (`SIGNALS`): `hosts` with nothing,
        `models` with the host's id, `settings` with the keys, `jobs` with the job's progress or `{id}`. Returns
        the disconnecter."""
        self._listeners[signal].append(callback)

        def disconnect():
            if callback in self._listeners[signal]:
                self._listeners[signal].remove(callback)
        return disconnect

    def _emit(self, signal, *args):
        for callback in list(self._listeners[signal]):
            callback(*args)

    def _notice(self, item):
        method, params = item['method'], item['params']
        if method == own.HOSTS_CHANGED:
            # What the host's models say may change with it (a key replaced): asked again.
            for host_id in params['hostIds'] or [host['id'] for host in self.hosts]:
                self.forget_models(host_id)
            self.reload(noticed=True)
        elif method == own.MODELS_CHANGED:
            self.forget_models(params['hostId'])
            self._emit('models', params['hostId'])
        elif method == own.SETTINGS_CHANGED:
            self._emit('settings', params['keys'])
        else:
            self._emit('jobs', params)
        return False

    # Reading.

    def host(self, host_id) -> Optional[dict]:
        return next((host for host in self.hosts if host['id'] == host_id), None)

    def default(self) -> Optional[dict]:
        """The default host, or the first with none marked."""
        return next((host for host in self.hosts if host['default']), self.hosts[0] if self.hosts else None)

    def type_of(self, host) -> HostType:
        """The type of a host record; with no host, a local server's (Ollama)."""
        provider = (host.get('provider') if host else None) or 'ollama'
        return self.types.get(provider, UNKNOWN)

    def capabilities(self, host) -> Capabilities:
        return self.type_of(host).capabilities

    def model(self, host_id, name) -> Optional[dict]:
        """The copy of what `models/get` gave for the model, or None once it is `MODEL_SECONDS` old."""
        kept = self._models.get((host_id, name))
        return kept[1] if kept and time.monotonic() - kept[0] < MODEL_SECONDS else None

    def remember_model(self, host_id, name, found: dict):
        self._models[(host_id, name)] = (time.monotonic(), found)

    def forget_models(self, host_id=None):
        """Drop the copies of the host's models (every host's, with none): they changed, or the user asked the host
        again."""
        self._models = {key: value for key, value in self._models.items() if host_id is not None and key[0] != host_id}

    # Calls, off the main loop.

    def lane(self, host) -> Any:
        """Where a call that may wait on `host` runs: its server's lane."""
        return host_key(host)

    @staticmethod
    def unloading_key(host, model):
        """The model on the server (its type at its address) `host` names, as `unloading` holds it; any record of
        that server gives the same key. None for an address that cannot be used."""
        try:
            return model_key(host, model)
        except ValueError:
            return None

    def submit_for(self, host, work: Callable, *args):
        """Run `work(*args)` in the lane of `host`'s server."""
        return self.services.lookups.submit(self.lane(host), work, *args)

    def shared(self, host, key, call: Callable, cancel=None) -> Future:
        """A future of `call()`, made in the lane of `host`'s server, or of the same call (`key`) being made: every
        asker gets its answer or its error. An asker whose `cancel` is cancelled is given `RequestCancelled` at
        once; a call whose askers have all done so before it begins is not made."""
        future: Future = Future()
        with self._lock:
            leader = key not in self._shared
            askers: list = self._shared.setdefault(key, [])
            askers.append(future)

        def given_up(*args):
            if not future.done():
                try:
                    future.set_exception(RequestCancelled())
                except Exception:
                    pass  # answered meanwhile
        if cancel is not None:
            if cancel.is_cancelled():
                given_up()
            else:
                cancel.connect(given_up)

        def make():
            with self._lock:
                if all(asker.done() for asker in askers):
                    self._shared.pop(key, None)
                    return  # nobody waits for it
            result = error = None
            try:
                result = call()
            except Exception as exc:
                error = exc
            with self._lock:
                self._shared.pop(key, None)
            for asker in askers:
                if asker.done():
                    continue
                try:
                    if error is not None:
                        asker.set_exception(error)
                    else:
                        asker.set_result(result)
                except Exception:
                    pass  # given up meanwhile
        if leader:
            self.submit_for(host, make)
        return future
