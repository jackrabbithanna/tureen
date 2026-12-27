"""Commands kept running past their call (step 10, WP-266): the daemon's one holder of them. Headless, and no GLib.

**Kept.** A `shell` call in a run whose tools have `command` on is handed the run's commands as its agent reaches them
(`Commands`, `ToolContext.commands`, filled by the executor). A command still running at the call's time limit is
offered here (`Commands.keep`, from `runner.handed`) and kept under a handle of the run's own, `c1`, `c2`, … in the
order kept: the next number is read from the run's log the first time this daemon keeps one for the run (`last`, the
highest the log's results name), so that a new daemon over the same store never gives one twice in a run. At most
the run's `limits.running_commands` (`most_running`) run at once: a further one is refused (`runner.Unkept`, naming
those that run) and ended at its limit as today. A command kept belongs to the agent that started it (`Kept.owner`, the
call's, None for the run's first agent): another agent of the run that names it is refused in words (`OTHERS`).

**Ended unasked**, each by its own watching thread (`runner._Keeping.ask_stop`), never here: when its agent ends
(`end_agent`: a sub-agent that ended, failed, was stopped or closed; one that rests waiting for an answer, or goes on
after more was sent, keeps them), when its run ends however it ends (`release`, from the run's kind's `released`, which
must not block: it only asks, and no command is kept for a run once it has ended), at the daemon's orderly close
(`end_all`, at most `END_SECONDS` for them all), and at its longest life by its own thread. One asked to end by its
run's or its agent's end is no longer held by its handle but is held apart (`Holder.ending`) until it has ended, so
that the daemon's close waits for it too; once the close has begun nothing more is kept (`CLOSING`). Each such ending
writes a line in the daemon's log (the runner's). A command whose ending was reported (`Commands.forget`) is gone, and
a run's are gone at its end; of those that ended with nobody asking, a run holds the endings of as many as may
run at once, `LEAST_ENDED` at least (`_Run.endings`), the oldest forgotten for a further one (a line in the log), so
that a run that never waits does not grow: a handle no longer held is said in words (`GONE`) that fit all three, and a
restart of the daemon. The runs released are remembered, the last `MOST_RELEASED`. Nothing is kept of an ending nobody asked about.

What the model reads is English and not translated.
"""
import logging
import re
import threading
import time
from collections import OrderedDict
from typing import Any, Callable, Optional

from ..settings_policy import DEFAULT_RUNNING_COMMANDS, RUNNING_COMMANDS
from ..settings_registry import figure

log = logging.getLogger(__name__)


class Unkept(Exception):
    """Raised by `runner.run`'s `keep` for a command it does not keep running (`runner.Unkept` is this): the words
    say why (the most a run keeps at once), and it is ended at its time limit as without one. It is here, and this
    module imports nothing of the runner, because the executor and the sub-agents' hub import this module and the
    window's process loads them: the runner, with the reaper it starts commands through, is the daemon's alone."""

# How many of a run's that ended unasked have their endings held for a later call (the oldest forgotten for a further
# one), at least: as many as the run may keep running where that is more; the most runs remembered as released.
LEAST_ENDED = 4
MOST_RELEASED = 4096
# How long the daemon's close waits for the kept commands to end, all together; how long a report of an ending waits
# for the look at the repositories after it (`Kept.checked`).
END_SECONDS = 10.0
CHECK_SECONDS = 30.0
# A handle, and the fact a result keeps it under.
HANDLE = re.compile(r'c([1-9][0-9]{0,8})')
FACT = 'handle'
GONE = ('There is no running command {handle} in this run. A command is gone once its ending was reported, when more '
        'of the run\'s commands ended unasked than Tureen keeps the endings of, or when Tureen\'s daemon was '
        'restarted.')
CLOSING = 'It was not kept running: Tureen\'s daemon is closing.'
OTHERS = '{handle} is another agent\'s command.'


def number(handle: Any) -> Optional[int]:
    """The number of a handle (`c7`: 7), None for anything else."""
    found = HANDLE.fullmatch(handle) if isinstance(handle, str) else None
    return int(found.group(1)) if found else None


class Kept:
    """One command kept running: its `handle`, the agent that started it (`owner`), the runner's command (`running`,
    a `runner._Keeping`), its command line, its working folder (real) and where it runs in words, the `risk` its
    `shell` call was checked on (the folder, whether contained, its network), and `report`, which makes the call's
    result of its ending from the runner's `Ran` (`os_shell`'s). `seen` is how many bytes of its output were shown;
    `checked` is set once the look after its end is done."""

    def __init__(self, handle: str, owner: Optional[str], running: Any, command: str, folder: str, where: str,
                 risk: Any, report: Callable[[Any], Any]):
        self.handle, self.owner, self.running = handle, owner, running
        self.command, self.folder, self.where, self.risk, self.report = command, folder, where, risk, report
        self.seen = running.output.size
        self.checked = threading.Event()
        self.lock = threading.Lock()  # one report of its ending
        self.reported = False
        self.ended_at: Optional[float] = None  # when it ended, as the holder heard (`Holder.finished`)

    @property
    def ended(self) -> bool:
        return self.running.done.is_set()


class _Run:
    def __init__(self):
        self.next: Optional[int] = None
        self.kept: dict = {}  # handle -> Kept
        self.endings = LEAST_ENDED  # how many endings nobody asked for are held: as many as may run at once, or more


class Holder:
    """The daemon's kept commands, by run (see the module)."""

    def __init__(self):
        self.lock = threading.Lock()
        self.runs: dict = {}  # run id -> _Run
        self.ended: OrderedDict = OrderedDict()  # the runs released, the last `MOST_RELEASED`: none is kept for them
        self.ending: list = []  # those asked to end and no longer held by handle, until each has ended (`end_all`)
        self.closing = False  # `end_all` has begun: nothing more is kept

    def commands(self, run_id: str, owner: Optional[str], last: Callable[[], int],
                 most: int = DEFAULT_RUNNING_COMMANDS) -> 'Commands':
        return Commands(self, run_id, owner, last, most)

    def keep(self, run_id: str, owner: Optional[str], last: Callable[[], int], running: Any,
             made: Callable[[str], Kept], most: int = DEFAULT_RUNNING_COMMANDS) -> str:
        """Keep `running` for the run and agent under the run's next handle, `made(handle)` its entry; `runner.Unkept`
        where the run has ended or keeps `most` running."""
        with self.lock:
            unnumbered = run_id not in self.runs or self.runs[run_id].next is None
        start = None
        if unnumbered:
            try:
                start = max(0, int(last())) + 1
            except Exception:
                log.exception('The handles of run %s could not be read from its log', run_id)
                start = None
        with self.lock:
            if self.closing:
                raise Unkept(CLOSING)
            if run_id in self.ended:
                raise Unkept('It was not kept running: its run has ended.')
            held = self.runs.setdefault(run_id, _Run())
            held.endings = max(held.endings, most)
            if held.next is None:
                if start is None:
                    raise Unkept('It was not kept running: Tureen could not read which handles this run '
                                        'gave before.')
                held.next = start
            running_now = [kept.handle for kept in held.kept.values() if not kept.ended]
            if len(running_now) >= most:
                raise Unkept(f'It was not kept running: this run already keeps {len(running_now)} '
                             f'{"command" if len(running_now) == 1 else "commands"} running '
                             f'({", ".join(running_now)}), the most at once.')
            handle = f'c{held.next}'
            held.next += 1
            kept = made(handle)
            held.kept[handle] = kept
        return handle

    def find(self, run_id: str, owner: Optional[str], handle: Any) -> Kept:
        """The command `handle` of the run, the agent `owner`'s; LookupError, in words, for one not held or
        another agent's."""
        with self.lock:
            held = self.runs.get(run_id)
            kept = held.kept.get(handle) if held is not None and isinstance(handle, str) else None
        if kept is None or kept.reported:
            raise LookupError(GONE.format(handle=handle))
        if kept.owner != owner:
            raise LookupError(OTHERS.format(handle=handle))
        return kept

    def finished(self, run_id: str, kept: Kept):
        """`kept` has ended (on its own thread): where more than the run holds (`_Run.endings`) have ended unreported,
        the oldest ended is forgotten, with a line in the log."""
        with self.lock:
            kept.ended_at = time.monotonic()
            held = self.runs.get(run_id)
            if held is None:
                return
            over = sorted((one for one in held.kept.values() if one.ended_at is not None and not one.reported),
                          key=lambda one: one.ended_at)
            dropped = over[:max(0, len(over) - held.endings)]
            for one in dropped:
                held.kept.pop(one.handle, None)
        for one in dropped:
            log.info('The ending of kept command %s of run %s was forgotten, unreported: more than %d ended unasked',
                     one.handle, run_id, held.endings)

    def _asked(self, found: list) -> None:
        """Hold `found`, asked to end and no longer held by handle, until each has ended (under the lock)."""
        self.ending = [kept for kept in self.ending if not kept.ended] + [kept for kept in found if not kept.ended]

    def forget(self, run_id: str, handle: str):
        with self.lock:
            held = self.runs.get(run_id)
            if held is not None:
                held.kept.pop(handle, None)

    def release(self, run_id: str) -> int:
        """The run has ended: each of its commands asked to end, none kept for it from now; without waiting. How
        many there were."""
        with self.lock:
            self.ended[run_id] = True
            self.ended.move_to_end(run_id)
            while len(self.ended) > MOST_RELEASED:
                self.ended.popitem(last=False)
            held = self.runs.pop(run_id, None)
            found = list(held.kept.values()) if held is not None else []
            self._asked(found)
        for kept in found:
            kept.running.ask_stop('its run ended')
        return len(found)

    def end_agent(self, run_id: str, owner: Optional[str]) -> int:
        """The agent `owner` of the run has ended: each of its commands asked to end and let go; without waiting."""
        with self.lock:
            held = self.runs.get(run_id)
            found = [kept for kept in held.kept.values() if kept.owner == owner] if held is not None else []
            for kept in found:
                held.kept.pop(kept.handle, None)  # type: ignore[union-attr]
            self._asked(found)
        for kept in found:
            kept.running.ask_stop('its agent ended')
        return len(found)

    def end_all(self, seconds: float = END_SECONDS) -> int:
        """The daemon closes: every kept command asked to end, by its own thread, and waited for together for at most
        `seconds`, with those asked to end before (`release`, `end_agent`) that have not yet ended; nothing is kept once
        it has begun. How many there were."""
        with self.lock:
            self.closing = True
            found = [kept for held in self.runs.values() for kept in held.kept.values()]
            found += [kept for kept in self.ending if not kept.ended and kept not in found]
            self.ending = []
            self.runs.clear()
        for kept in found:
            kept.running.ask_stop('Tureen\'s daemon is closing')
        until = time.monotonic() + seconds
        for kept in found:
            if not kept.running.done.wait(max(0.0, until - time.monotonic())):
                log.warning('A kept command (%s) did not end within the close\'s %g seconds', kept.handle, seconds)
        return len(found)


    def opened(self) -> None:
        """A runtime starts: commands may be kept again after an earlier one's close (`end_all`)."""
        with self.lock:
            self.closing = False


class Commands:
    """The kept commands of one run as one of its agents reaches them (`ToolContext.commands`): `last()` gives the
    highest handle's number the run's log names, read once a daemon first keeps one for the run; `most` is how many of
    the run's may run at once (`most_running`)."""

    def __init__(self, holder: Holder, run_id: str, owner: Optional[str], last: Callable[[], int],
                 most: int = DEFAULT_RUNNING_COMMANDS):
        self.holder, self.run_id, self.owner, self.last, self.most = holder, run_id, owner, last, most

    def keep(self, running: Any, *, command: str, folder: str, where: str, risk: Any,
             report: Callable[[Any], Any], after: Optional[Callable[[], None]] = None) -> str:
        """Keep `running` (`runner.handed`'s `keep`): its handle, or `runner.Unkept`. `after` is called once it has
        ended, on its watching thread, before its ending can be reported."""
        made: dict = {}

        def entry(handle: str) -> Kept:
            made['kept'] = Kept(handle, self.owner, running, command, folder, where, risk, report)
            return made['kept']
        handle = self.holder.keep(self.run_id, self.owner, self.last, running, entry, self.most)
        kept = made['kept']

        def finished():
            try:
                if after is not None:
                    after()
            finally:
                kept.checked.set()
                self.holder.finished(self.run_id, kept)
        running.then(finished)
        return handle

    def find(self, handle: Any) -> Kept:
        return self.holder.find(self.run_id, self.owner, handle)

    def forget(self, kept: Kept):
        self.holder.forget(self.run_id, kept.handle)


_holder = Holder()


def most_running(values: Any) -> int:
    """The most commands of one run kept running at once, from its settings (`values`): `limits.running_commands`."""
    return figure(values, RUNNING_COMMANDS)


def commands(run_id: str, owner: Optional[str], last: Callable[[], int],
             most: int = DEFAULT_RUNNING_COMMANDS) -> Commands:
    """The run's kept commands as the agent `owner` reaches them (see `Commands`)."""
    return _holder.commands(run_id, owner, last, most)


def release(run_id: str) -> int:
    """The run has ended (`RunKind.released`): see `Holder.release`."""
    return _holder.release(run_id)


def end_agent(run_id: str, owner: Optional[str]) -> int:
    """A sub-agent of the run has ended: see `Holder.end_agent`."""
    return _holder.end_agent(run_id, owner)


def opened() -> None:
    """A runtime starts: see `Holder.opened`."""
    _holder.opened()


def end_all(seconds: float = END_SECONDS) -> int:
    """The daemon closes: see `Holder.end_all`."""
    return _holder.end_all(seconds)


__all__ = ['CHECK_SECONDS', 'CLOSING', 'Commands', 'END_SECONDS', 'FACT', 'GONE', 'HANDLE', 'Holder', 'Kept',
           'LEAST_ENDED', 'MOST_RELEASED', 'OTHERS', 'Unkept', 'commands', 'end_agent', 'end_all',
           'most_running', 'number', 'opened', 'release']
