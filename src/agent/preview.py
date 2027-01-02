"""The context of a run that is not there (step 23, WP-444): what the agent's loop reads and writes as it works out what the next
run of a session would begin with (`agent.loop.AgentKind.preview`). It is a `RunContext` as far as that goes and no further: its
log is a list of its own, its run has an id no row has, and it has nothing by which a store is written, a question asked or an
artifact kept, so that whatever would do so fails here. A preview nobody pressed for asks no host either: what it goes by of a
model is what the catalogue holds (`Held`). No widgets."""
from contextlib import nullcontext
import threading
from typing import Any, ContextManager, List, Optional
import uuid

from gi.repository import Gio

from ..context import ASSUMED
from ..engine.run import Fail
from ..providers import ProviderError, RequestCancelled
from ..records import WireOptions


class Held:
    """The application as `chat_run.with_sizes` reads it, with the model catalogue (`services.ModelCatalog`) as it stands, however
    old, in place of the one that asks: `missing` once the details of a model were wanted that it does not hold."""

    def __init__(self, app: Any) -> None:
        self.storage, self._catalog, self.missing = app.storage, app.services.catalog, False
        self.services = self.catalog = self

    def cached_list(self, connection: Any, kind: str) -> Optional[list]:
        return self._catalog.cached_list(connection, kind, aged=True)

    def cached_details(self, connection: Any, name: str) -> Any:
        found = self._catalog.cached_details(connection, name, aged=True)
        self.missing = self.missing or found is None
        return found

    @staticmethod
    def details(_connection: Any, name: str, _cancel: Any = None) -> Any:
        raise ProviderError(f'The details of {name} are not held')


def known_context(app: Any, target: dict) -> Optional[int]:
    """The context of a model (`target`, `{hostId, model}`) as far as it is known with no host asked: the size a person gave it, never more than the most it takes, or what its host said of it, as the
    catalogue holds it (`Held`). None where it is not known, where the size a run assumes is a guess; and for a host that is not there."""
    from ..chat_run import window_of, with_sizes
    host, held, details = app.storage.get_host(target['hostId']), Held(app), None
    if not host:
        return None
    try:
        connection = app.connection(host)
        if host['provider'] == 'chatgpt':
            from ..providers.chatgpt import describe
            details = describe(target['model'])
        else:
            details = held.cached_details(connection, target['model'])
        wire, sizes = with_sizes(held, connection, target['model'], details, WireOptions())
        found = window_of(connection, details, wire, sizes)
    except (ValueError, ProviderError):
        return None
    return found.limit if found.source != ASSUMED else None


class Preview:
    """`request` is the record the run would start with, its settings among it (`records.with_settings`), `message` its message;
    `context_id` its session's, None for one it would make, whose settings and project's id `begins` has (`types.beginning`).
    `ask`, the model's host may be asked about it, as a run does before its first request. `works`, the project's plan it would work on, as `PlanWorkDatabase.of_run` gives it of a run,
    with the number of the task of its session's that is `done`, None for none; None for no plan. `cancel` ends it."""
    first, resume, stopping = True, (), False

    def __init__(self, engine: Any, kind: str, request: dict, message: dict, context_id: Optional[str], begins: dict,
                 cancel: Gio.Cancellable, ask: bool = False, works: Optional[dict] = None) -> None:
        self.ask, self.works = ask, works
        self._engine, self._cancel, self._lock = engine, cancel, threading.Lock()
        self.kind, self.request, self.message, self.begins = kind, request, message, begins
        self.task_id, self.context_id = str(uuid.uuid4()), context_id or str(uuid.uuid4())
        self.settings: dict = {key: item['value'] for key, item in request.get('settings', {}).items()}
        self.profile: str = request['profile']
        self._events: List[dict] = []

    def history(self) -> list:
        with self._lock:
            return [(number, dict(event)) for number, event in enumerate(self._events, 1)]

    def log_rows(self) -> list:
        return [{'sequence': number, 'type': event['type'], 'event': event} for number, event in self.history()]

    def emit(self, event: dict, artifacts: Any = ()) -> int:
        assert not artifacts
        with self._lock:
            self._events.append(event)
            return len(self._events)

    @staticmethod
    def holding() -> ContextManager:
        return nullcontext()

    def check(self) -> None:
        if self._cancel.is_cancelled():
            raise RequestCancelled('')

    def on_cancel(self, hook: Any, subagent: Optional[str] = None) -> None:
        """The hook is called as the preview's time is up."""
        self._cancel.connect(lambda *_args: (hook.cancel if isinstance(hook, Gio.Cancellable) else hook)())

    @staticmethod
    def asked() -> list:
        return []

    def run_request(self) -> dict:
        return self.request

    def project_id(self) -> Optional[str]:
        return self.begins.get('projectId')

    def context_details(self) -> dict:
        """What the session holds so far (`RunStore.context_details`), nothing for one that is not made yet."""
        return self._engine.run_store.context_details(self.context_id)

    def plan_approval(self) -> Optional[dict]:
        return (self._engine.run_store.get_session(self.context_id) or {}).get('plan_approval')

    def plan_document_cleared(self) -> bool:
        return self._engine.run_store.plan_document_cleared(self.context_id)

    @staticmethod
    def starter_here() -> bool:
        return True

    def window_reachable(self) -> bool:
        return self._engine.window_reachable()

    @staticmethod
    def fail(message: str, code: Optional[str] = None, usage: Any = None, metadata: Any = None) -> Fail:
        return Fail(message, code, usage, metadata)


__all__ = ['Held', 'Preview']
