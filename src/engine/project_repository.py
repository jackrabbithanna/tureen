"""How a project's repository stands (`projects/repository`, step 23, WP-441), looked at by the git tool, `tools.git.Git.standing`,
with every check it makes for a run in that folder, and by nothing else: where the tool would refuse, so does the look, in the tool's
words.

**One look at a time for a folder**, however many ask: who asks while one is under way waits for that one. It is made on a thread of
its own and stopped, its program ended, once the last who waits has gone (`collections/cancelSearch` with the `searchId` it was asked
with, or its connection closed, as a search of the library is), once the time a run's command may take is over
(`agent.command_seconds`), which is for the whole look, or as the engine stops."""
import logging
import threading
import time
from gettext import gettext as _
from typing import Any, Callable, Dict, Optional

from ..tools.types import ToolError
from .errors import KnowledgeRefusedError

log = logging.getLogger(__name__)
# How often who waits sees whether they are to go on.
SLICE = 0.05


class _Look:
    """One look. What the tool asks of its `cancel`: `is_cancelled`."""

    def __init__(self) -> None:
        self.stopped, self.over = threading.Event(), threading.Event()
        self.waiting = 0
        self.found: Any = None
        self.error: Optional[Exception] = None

    def is_cancelled(self) -> bool:
        return self.stopped.is_set()


class Looks:
    """The looks under way, by folder."""

    def __init__(self) -> None:
        self._guard = threading.Lock()
        self._under_way: Dict[str, _Look] = {}

    def ask(self, folder: str, look: Callable[[Any], dict], seconds: float, cancel: Any) -> dict:
        """What `look(cancel)` finds in `folder`, or what one under way there finds; ToolError as it raises it, and past
        `seconds` in words of its own. KnowledgeRefusedError where `cancel` was cancelled, as a search says it."""
        stopped = KnowledgeRefusedError(_('Operation stopped'))
        if cancel.is_cancelled():
            raise stopped
        with self._guard:
            under_way = self._under_way.get(folder)
            if under_way is None:
                under_way = self._under_way[folder] = _Look()
                threading.Thread(target=self._make, args=(folder, under_way, look, seconds), name='TureenRepository',
                                 daemon=True).start()
            under_way.waiting += 1
        try:
            while not under_way.over.wait(SLICE):
                if cancel.is_cancelled():
                    raise stopped
        finally:
            with self._guard:
                under_way.waiting -= 1
                if not under_way.waiting and not under_way.over.is_set():
                    under_way.stopped.set()
                    self._forget(folder, under_way)
        if under_way.error is not None:
            raise under_way.error
        return under_way.found

    def _forget(self, folder: str, look: _Look) -> None:
        if self._under_way.get(folder) is look:
            del self._under_way[folder]

    def _make(self, folder: str, under_way: _Look, look: Callable[[Any], dict], seconds: float) -> None:
        late = threading.Event()

        def end() -> None:
            late.set()
            under_way.stopped.set()
        timer = threading.Timer(seconds, end)
        timer.daemon = True
        timer.start()
        began = time.monotonic()
        try:
            under_way.found = look(under_way)
        except Exception as exc:
            if not isinstance(exc, ToolError):
                log.exception('The repository of %s could not be looked at', folder)
            under_way.error = ToolError(f'git status had not answered after {seconds:g} seconds, so it was ended.') \
                if late.is_set() else exc
        finally:
            timer.cancel()
            with self._guard:
                self._forget(folder, under_way)
                under_way.over.set()
            log.debug('The repository of %s was looked at in %.1f seconds', folder, time.monotonic() - began)


__all__ = ['Looks']
