"""The notices of Tureen's own calls beside the sessions': hosts, models, settings and jobs (`own.CHANGES`), told
to every listener in the order they were made, each as `{method, params}`. A listener has a thread of its own
(`feed.Outbox`), so the engine never waits for one; one that falls behind is closed `slow`."""
from typing import Any, Callable, Optional

from . import own
from .feed import STOPPED, UNSUBSCRIBED, Outbox


class NoticeCalls(own.Part):
    """The listeners of `own.CHANGES` (`Engine` is made of this). Its state: `_change_listeners`."""

    def _init_notices(self):
        self._change_listeners: dict = {}  # id -> Outbox

    def listen_changes(self, deliver: Callable[[dict], Any], closed: Optional[Callable] = None) -> int:
        """`deliver` gets `{method, params}` for each notice of `own.CHANGES`; `closed` as for `listen`. Returns
        the subscription, for `unsubscribe`."""
        self._check_open()
        subscription = next(self._ids)
        outbox = Outbox(self._wrap(deliver), self._wrap(closed), self.queue_limit, {'requestId': subscription},
                        f'TureenEngineChanges{subscription}')
        with self._lock:
            stopped = self._stopped
            if not stopped:
                self._change_listeners[subscription] = outbox
        if stopped:
            outbox.end(STOPPED)
        outbox.start()
        return subscription

    def _changed(self, method: str, params: dict):
        """Tell every listener; checked against the notice's schema, as a result is."""
        found = own.violation(method, params)
        assert found is None, f'{method} gave {found[0]}'
        with self._lock:
            listeners = list(self._change_listeners.items())
        for listener, outbox in listeners:
            if not outbox.put({'method': method, 'params': params}):
                with self._lock:
                    self._change_listeners.pop(listener, None)

    def _end_change_listeners(self) -> list:
        """With the lock held: forget every listener; returns their outboxes, for the caller to end."""
        outboxes = list(self._change_listeners.values())
        self._change_listeners.clear()
        return outboxes

    def _unsubscribe_changes(self, subscription) -> bool:
        with self._lock:
            outbox = self._change_listeners.pop(subscription, None)
        if outbox is not None:
            outbox.end(UNSUBSCRIBED, drain=False)
        return outbox is not None
