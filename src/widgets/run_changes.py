"""The line under each run that changed files (step 17, WP-377): how many files and lines, and how many files commands or git
changed, from the engine's `changes/diff` for that run, given to the timeline (`Timeline.set_changes`) in the Agents tab and on
the Activity window's page alike (`agent_view.AgentRows`).

A run is read once it has ended and changed something, or may have: it has a change not put back, or a call of a tool that may
change files unseen (`shell`, `command`, `git`). It is read again when some of its changes were put back, by whomever, and
every one once the view is attached again. One read is made at a time, on a worker, the newest run's first. A run that changed
nothing, or nothing any more, has no line."""
import logging
from typing import Any, Callable, Dict, List, Optional

from ..agent import presets
from ..change_words import totals_words
from ..engine import events as ev
from ..engine import reader as rd
from ..run_words import walk
from .reverting import FILE_TOOLS, ended

log = logging.getLogger(__name__)

UNSEEN = (presets.SHELL, presets.COMMAND, presets.GIT)


def changed_calls(reader: Any) -> int:
    """How many calls of the file tools of a run ended well."""
    return sum(1 for item in walk(reader.root) if item.kind == rd.TOOL_CALL and item.fields.get('name') in FILE_TOOLS
               and item.fields.get('state') == rd.CALL_ANSWERED and item.fields.get('ending') == ev.ENDED_OK)


class RunChanges:
    """See the module. `call(work, then)` makes an engine call on a worker, `then(result, error)` on the main loop."""

    def __init__(self, engine: Any, call: Callable, timeline: Callable) -> None:
        self.engine, self.call, self.timeline = engine, call, timeline
        self.answers: Dict[str, dict] = {}  # each run's `changes/diff`, without its files' diffs
        self.reads = 0  # how many were made, for tests
        self.closed = False
        self._asked: set = set()  # the runs read, or to be read
        self._due: List[str] = []
        self._reading: Optional[str] = None

    def follow(self, readers: list, changes: list) -> None:
        """The session's runs, oldest first, or the list of its changes, are not as they were."""
        changed = {change['runId'] for change in changes if not change.get('reverted')}
        for reader in readers:  # the newest is put first last
            run_id = reader.task_id
            if run_id is not None and run_id not in self._asked and ended(reader) and (run_id in changed or any(
                    item.kind == rd.TOOL_CALL and item.fields.get('name') in UNSEEN for item in walk(reader.root))):
                self._asked.add(run_id)
                self._due.insert(0, run_id)
        self._read()

    def put_back(self, run_id: Optional[str]) -> None:
        """Some changes of a run were put back."""
        if run_id is not None and run_id in self._asked and run_id not in self._due:
            self._due.insert(0, run_id)
            self._read()

    def again(self) -> None:
        self._due = [*self._due, *(run_id for run_id in self._asked if run_id not in self._due)]
        self._read()

    def _read(self) -> None:
        if self.closed or self._reading is not None or not self._due:
            return
        run_id = self._reading = self._due.pop(0)
        self.reads += 1

        def read(answer, error) -> None:
            self._reading = None
            if self.closed:
                return
            if error is not None:
                log.warning('What run %s changed could not be read: %s', run_id, error)
            else:
                self.answers[run_id] = {'totals': answer['totals'], 'outside': answer.get('outside')}
                timeline = self.timeline()
                if timeline is not None:
                    timeline.set_changes(run_id, totals_words(answer))
            self._read()
        self.call(lambda: self.engine.diff_changes({'runId': run_id}), read)

    def close(self) -> None:
        self.closed = True
        self._due = []


__all__ = ['RunChanges', 'changed_calls']
