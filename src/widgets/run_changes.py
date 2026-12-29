"""The line under each run that changed files (step 17, WP-377): how many files and lines, and how many files commands or git
changed, from the engine's `changes/diff` for that run, given to the timeline (`Timeline.set_changes`) in the Agents tab and on
the Activity window's page alike (`agent_view.AgentRows`).

A run is read once it has ended and changed something, or may have: it has a change not put back, or a call of a tool that may
change files unseen (`shell`, `command`, `git`). It is read again when some of its changes were put back, by whomever, and
every one once the view is attached again. One read is made at a time, on a worker, the newest run's first. A run that changed
nothing, or nothing any more, has no line.

How many files the newest run changed, for the button of the Changes panel (WP-414), is counted from what is held already,
with no call for it (`RunChanges.count`): its line's totals once those are read, until then the files its own
steps name, each once."""
import json
import logging
import os
from typing import Any, Callable, Dict, List, Optional

from ..agent import presets
from ..change_words import others, totals_words
from ..engine import events as ev
from ..engine import reader as rd
from ..run_words import walk
from .reverting import FILE_TOOLS, ended

log = logging.getLogger(__name__)

UNSEEN = (presets.SHELL, presets.COMMAND, presets.GIT)


def _file_calls(reader: Any) -> list:
    """The calls of the file tools of a run that ended well."""
    return [item for item in walk(reader.root) if item.kind == rd.TOOL_CALL and item.fields.get('name') in FILE_TOOLS
            and item.fields.get('state') == rd.CALL_ANSWERED and item.fields.get('ending') == ev.ENDED_OK]


def changed_calls(reader: Any) -> int:
    """How many calls of the file tools of a run ended well."""
    return len(_file_calls(reader))


def _file_of(item: Any, folder: Optional[str]) -> Optional[str]:
    """The file a call of a file tool names, however its path is written; a link is not followed. None where its arguments do
    not read as an object with a path."""
    try:
        return os.path.normpath(os.path.join(folder or '/', json.loads(item.fields.get('arguments') or '{}')['path']))
    except (KeyError, TypeError, ValueError):
        return None


class RunChanges:
    """See the module. `call(work, then)` makes an engine call on a worker, `then(result, error)` on the main loop."""

    def __init__(self, engine: Any, call: Callable, timeline: Callable) -> None:
        self.engine, self.call, self.timeline = engine, call, timeline
        self.answers: Dict[str, dict] = {}  # each run's `changes/diff`, without its files' diffs
        self.reads = 0  # how many were made, for tests
        self.told: Optional[Callable[[], None]] = None  # called once a run was read
        self.closed = False
        self._asked: set = set()  # the runs read, or to be read
        self._due: List[str] = []
        self._reading: Optional[str] = None
        self._files: Dict[tuple, Optional[str]] = {}  # the file of each call that ended (`_file_of`), read once: it may be long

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

    def count(self, reader: Any) -> int:
        """How many files a run changed, as far as is known here, those that commands or git changed among them once it ended."""
        answer = self.answers.get(reader.task_id) if ended(reader) else None
        if answer is not None:
            return answer['totals']['files'] + others(answer)
        folder, calls = (reader.root.fields.get('request') or {}).get('folder'), _file_calls(reader)
        for item in calls:
            if (reader.task_id, item.id) not in self._files:
                self._files[reader.task_id, item.id] = _file_of(item, folder)
        return len({self._files[reader.task_id, item.id] for item in calls} - {None})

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
                if self.told is not None:
                    self.told()
            self._read()
        self.call(lambda: self.engine.diff_changes({'runId': run_id}), read)

    def close(self) -> None:
        self.closed = True
        self._due = []


__all__ = ['RunChanges', 'changed_calls']
