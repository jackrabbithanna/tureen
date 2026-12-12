"""Work off the main thread, shared by the engine and the window: a pool of workers, a lane for each server, and the
keys that name a server and a model on it."""
import threading
from concurrent.futures import ThreadPoolExecutor

from .providers import validate_url


def host_key(host):
    """Identify a server by provider type and address, from a host record or a connection.

    Records of one type at one address are one server. Another type there is
    not: it lists other models and describes them differently.
    """
    kind, url = (host.get('provider'), host['hostname']) if isinstance(host, dict) else (host.kind, host.url)
    return (kind or 'ollama', validate_url(url))


def model_key(host, model):
    return (host_key(host), model.removesuffix(':latest'))


class WorkerPool:
    def __init__(self, count=2, name='Control'):
        self.executor = ThreadPoolExecutor(max_workers=count, thread_name_prefix='Tureen' + name)
        self._lock = threading.Lock()
        self._futures = set()
        self.closed = False

    def submit(self, fn, *args, **kwargs):
        with self._lock:
            future = self.executor.submit(fn, *args, **kwargs)
            self._futures.add(future)
        future.add_done_callback(self._finished)
        return future

    def _finished(self, future):
        with self._lock:
            self._futures.discard(future)

    @property
    def idle(self):
        with self._lock:
            return not self._futures

    def shutdown(self, wait=True):
        self.closed = True
        self.executor.shutdown(wait=wait)


class HostLanes:
    """A small pool for each server (`host_key`), made when first asked and dropped once its work has drained: work
    for a server that does not answer holds up only that server's lane, never another's, and lanes for servers no
    longer asked leave no threads. Work under one key runs `count` at a time."""
    def __init__(self, count=2, name='Host'):
        self.count, self.name = count, name
        self._lock = threading.Lock()
        self._lanes: dict = {}  # key -> [executor, work not yet ended]
        self._futures: set = set()
        self._made = 0
        self.closed = False

    def submit(self, key, fn, *args, **kwargs):
        with self._lock:
            if self.closed:
                raise RuntimeError('cannot schedule new futures after shutdown')
            lane = self._lanes.get(key)
            if lane is None:
                self._made += 1
                lane = self._lanes[key] = [ThreadPoolExecutor(
                    max_workers=self.count, thread_name_prefix=f'Tureen{self.name}{self._made}-'), 0]
            future = lane[0].submit(fn, *args, **kwargs)
            lane[1] += 1
            self._futures.add(future)
        future.add_done_callback(lambda done: self._finished(key, lane, done))
        return future

    def _finished(self, key, lane, future):
        with self._lock:
            self._futures.discard(future)
            lane[1] -= 1
            drained = lane[1] == 0 and self._lanes.get(key) is lane
            if drained:
                del self._lanes[key]
        if drained:
            lane[0].shutdown(wait=False)  # its threads end as they come free

    @property
    def lanes(self):
        """How many lanes there are now."""
        with self._lock:
            return len(self._lanes)

    @property
    def idle(self):
        with self._lock:
            return not self._futures

    def shutdown(self, wait=True):
        with self._lock:
            self.closed = True
            lanes = [lane[0] for lane in self._lanes.values()]
        for lane in lanes:
            lane.shutdown(wait=wait)
