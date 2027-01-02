"""Running a command (step 7, WP-175): what every form of running one shares. Headless, and no GLib.

**A form** (`Form`) is how a command is started: the words put in front of its command line, and where it runs, in
words (CF6). The plain form, `PLAIN`, is the command itself through `sh -c`, on this computer, not contained; the
sandbox (WP-176) puts bubblewrap's words in front of the same `sh -c`, and the Flatpak's forms theirs. The git tool
(WP-178) gives no command line: it starts git as a list of arguments, with no shell (`run`'s `argv`), and its form
says only where it runs.

**Starting** (`run`): through `reaper.spawn`, on the command's own watching thread, which lives as long as the command
(bubblewrap's `--die-with-parent` is tied to the thread that started it, WP-266), the form's words and the command line
as one list of arguments; where it starts (`cwd`, the working folder unless the call says) set for that call alone;
standard input `/dev/null`, or a pipe where the call keeps it open (`stdin`), and no terminal. Standard error goes where standard output goes, one pipe, so the output is read in the order it was written
and the two are not told apart. Every command starts in a session and a process group of its own
(`start_new_session`), as an outside server does: one that signals its own group (`kill 0`) reaches its own processes
and never the daemon's; the session has no controlling terminal. Bubblewrap's `--new-session` (WP-176) makes another
inside the sandbox. The group is never signalled: only the command's one PID is. The runner's own thread reads the
pipe, never `communicate()`.

**One command at a time in a working folder,** by a lock for each working folder once resolved: a second waits for
the first, for at most as long as its own time limit, which counts from when it starts, not from the wait; one that
waits that out (`BUSY`), or is stopped before it starts (`STOPPED`), is not run (`NotRun`). A call is so bounded by
twice its time limit, then its ending.

**The time limit** (`limit`): `agent.command_seconds` unless the call asks for longer, up to
`agent.command_seconds_max`. At the limit, or when the call is cancelled, the command is ended by `reaper.end` on its
one PID, the stages short (`ENDING_SECONDS`, `KILL_SECONDS`): its input is `/dev/null`, so the first stage, closing
it, means nothing to a command and is not waited for (where its input is a pipe, `stdin`, it is closed and
`INPUT_SECONDS` given); then SIGTERM and two seconds, then SIGKILL and two seconds.
Only the runner's watching thread waits for the command, so the ending goes on whatever became of the call that
started it (the executor gives a call up three seconds after a stop and leaves its thread to end by itself). `run`
returns once the command has ended, or the ending's stages have run out, and its output has been read: at most the
wait for its folder, the time limit, then `ENDING_SECONDS` and `KILL_SECONDS`, then `DRAIN_SECONDS`.

**Kept running** (step 10, WP-266): given `keep` (a run whose tools have `command` on, `tools.running`), the time
limit is how long the call waits. A command still running then is offered to `keep`, which gives its handle (`Ran`
with `running` and `handle`, the end of its output so far, nothing stored) and its folder's turn is given back; or
refuses it (`Unkept`, in words), and it is ended at its limit as without one. A kept command goes on under its own
watching thread to at most `life` seconds from its start (`most`, `agent.command_seconds_max`), then is ended there;
it is ended sooner where it is asked to (`_Keeping.ask_stop`: the `command` tool's stop, its agent's or its run's end,
the daemon's close), the stages as above, its input closed first (given `INPUT_SECONDS` where it is a pipe). What it
writes is read on into the bounded head and tail; `_Keeping.since` gives what it wrote after a point, and `send`
writes to its input. A hook given to `_Keeping.then` runs once it has ended, on its watching thread. A fault in the
watching thread ends the command there (it is the only one that waits for it), and the result says it could not be
watched. The command's own children are never
signalled (decision 3): those seen while it ran that are still there as it ends are named in the result (`left`),
which says they may stay; the daemon, which adopts orphans, reaps each as it ends. Output still held open by one of
them is not waited for past `DRAIN_SECONDS`.

**The output.** The model is given the exit status and the tail: as much of it as the call's figure (`tail_bounds`,
`types.reading_bytes`, WP-279), its lines going with its bytes as `TAIL_LINES` with `TAIL_BYTES`, which are the tail
where the model's context is not known and for a call with no calling model (`Ran.tail`, which a model of 32,768 tokens
reads too); `Ran.end` holds the end of the output it is cut from (`END_BYTES`). The whole is kept as
a `text` artifact of at most `KEPT_BYTES` as stored (UTF-8), its middle left out beyond that, with a line that says
how much. While it runs, no more than the head and the tail are held, whatever the command prints. Bytes that are not
UTF-8 are decoded with replacement, and the text cleaned as outside text (`cli.output.clean`); every bound on text is
on the text so made, encoded.

**The activity.** While the command runs, the latest of its output (`ACTIVITY_LINES`, at most `ACTIVITY_BYTES`) goes to
the run, each in place of the one before (`ToolContext.progress`, its `output`), and only when there is more of it: at
most each `ACTIVITY_SECONDS` for the first `ACTIVITY_FAST_SECONDS`, then at most each `ACTIVITY_SLOW_SECONDS`. Each is
kept in the run's log, so a command that prints all the time for an hour adds at most 20 + 718 = 738 of them, about
740 KiB of output with the notices' own few bytes each.

**The environment** (`environment`, C35): `PATH`, `HOME`, `USER` and `LOGNAME` from the daemon's own, then `FIXED`,
then the folder's own values, a secret one read from the keyring (`credentials`); nothing else of the daemon's, and
nothing from the request. Each is checked again as it is read: a name on step 6's deny-list (`mcp_servers.DENIED`), a
name that is not a variable's, or a value that is not text runs no command (`NotRun`, `UNFIT`). A secret value of the
folder is replaced by `HIDDEN` in all the output, before it is held, kept or shown, a value split across two reads
included (`_Hidden`). `folders/add` and `folders/update` take no secret value shorter than `HIDDEN_LEAST` bytes; the
runner's own floor is a guard behind that, a shorter value given to the command and not looked for.

What the model reads is English: these words are never translated.
"""
import contextlib
import logging
import math
import os
import re
import select
import threading
import time
from dataclasses import dataclass, field
from typing import Any, Callable, Iterable, Optional

from ..cli.output import clean
from ..engine import reaper
from ..engine.peer import ForRun
from ..keys import CredentialError
from ..mcp_servers import DENIED
from ..settings_registry import COMMAND_SECONDS as SECONDS_SETTING
from ..settings_registry import COMMAND_SECONDS_MAX as MOST_SETTING
from .handles import HANDLE
from .running import Unkept
from .types import ToolContext, how_to_read, reading_bytes, scaled

log = logging.getLogger(__name__)

# The time limit when the settings give none, and the most a call may ask for.
COMMAND_SECONDS = 120.0
COMMAND_SECONDS_MAX = 3600.0
# `reaper.end`'s stages for a command: its input closed (none, or the runner's pipe closed before: `INPUT_SECONDS`),
# then SIGTERM, then SIGKILL.
ENDING_SECONDS = (0.0, 2.0)
KILL_SECONDS = 2.0
# How long the output is still read once the command has ended, for what a child of its own holds open.
DRAIN_SECONDS = 1.0
# How often the watching thread looks at the command, its children, the stop and the time.
LOOK_SECONDS = 0.05
# How long the processes a command started are given to be gone once it has ended, before they are said to be left.
SETTLE_SECONDS = 1.0
READ_BYTES = 64 * 1024
# What the model is given of the output where its context is not known: its last lines, and no more than these bytes
# of them (see the module).
TAIL_LINES = 200
TAIL_BYTES = 16 * 1024
# The most of the output kept whole; beyond it the first and last halves, the middle left out.
KEPT_BYTES = 8 * 1024 * 1024
# The end of the output a result holds to cut its tail from (`Ran.end`): all that is held of it.
END_BYTES = KEPT_BYTES // 2
# The latest output the run is given while the command runs: how often at most for its first seconds and after them,
# and how much of its end (lines, and bytes of the text as UTF-8).
ACTIVITY_SECONDS = 0.5
ACTIVITY_FAST_SECONDS = 10.0
ACTIVITY_SLOW_SECONDS = 5.0
ACTIVITY_LINES = 20
ACTIVITY_BYTES = 1024
# What stands for a folder's secret value in the output, and the shortest value looked for.
HIDDEN = '[hidden]'
HIDDEN_LEAST = 4
# What a command is given of the daemon's own environment, and what it is given whatever the daemon has.
PASSED = ('PATH', 'HOME', 'USER', 'LOGNAME')
FIXED = (('LANG', 'C.UTF-8'), ('TERM', 'dumb'), ('PAGER', 'cat'), ('NO_COLOR', '1'), ('GIT_EDITOR', 'true'),
         ('PYTHONDONTWRITEBYTECODE', '1'))
# A value a folder's row keeps in the keyring (as `agent_folders.SECRET`), and a variable's name.
SECRET = {'secret': True}
NAME = re.compile(r'[A-Za-z_][A-Za-z0-9_]*')
# The stage of the ending where the Flatpak's sandbox was killed whole, in one step (`tools.portal`, WP-185).
KILLED = 'killed'
# Why a command was not run (`NotRun.reason`).
BUSY, STOPPED, UNREAD, UNFIT, UNSTARTED = 'busy', 'stopped', 'unread', 'unfit', 'unstarted'
# A command kept running (WP-266): how long one whose input is a pipe is given to end once it is closed, before
# SIGTERM; how long a write to its input may wait for it to read; the most one write may send.
INPUT_SECONDS = 1.0
SEND_SECONDS = 5.0
INPUT_BYTES = 64 * 1024
# Why a write to a kept command's input sent less than it was given (`_Keeping.send`): its input already closed, or
# not open; it read no more within `SEND_SECONDS`; it no longer reads it.
CLOSED, BLOCKED, GONE = 'closed', 'blocked', 'gone'


@dataclass(frozen=True)
class Form:
    """How a command is started: `front`, the arguments put in front of its command line, which is the last; and
    `where` it runs, in words for the model and the record."""
    front: tuple
    where: str


PLAIN = Form(('/bin/sh', '-c'), 'on this computer, not contained')


class NotRun(Exception):
    """A command that was not started: the words say why, `reason` is one of `BUSY` (another command held its folder
    for as long as its time limit), `STOPPED` (stopped before it started), `UNREAD` (a secret value could not be
    read), `UNFIT` (a variable of its folder may not be given), `UNSTARTED` (it could not be started)."""

    def __init__(self, words: str, reason: str):
        super().__init__(words)
        self.reason = reason


@dataclass(frozen=True)
class Ran:
    """How a command went. `code` is its exit status, None when a signal ended it (`signal`) or it outlasted even
    SIGKILL; `timed_out` and `cancelled` say whether it was ended at its limit or by a stop, and `stage` the stage of
    the ending that ended it (`reaper.INPUT`: it ended as the ending began; `TERMINATE`, `KILL`, `STUCK`), None when
    it ended by itself. `tail` is what the model reads of the output, `cut` whether that is less than the whole;
    `artifact` the handle of the whole, kept (None for no output, or none kept); `size` the bytes it printed,
    `left_out` those left out of the middle of what was kept. `seconds` is how long it ran, `waited` how long it
    waited for its folder, `limit` its time limit. `left` are the processes it started that were still there as it
    ended, which may stay; `held_open` says that something still held its output open. `failed` says the runner
    could not watch it to its end, and ended it if it had not ended. `left_ended` says those `left` were ended with
    the sandbox once the command had ended (the Flatpak's, `tools.portal`), where natively they may stay. `unended`,
    where not empty, says in words why Tureen could not see the command end nor end it (the Flatpak's: its connection
    to the session bus lost, or the portal not taking the signal), so that it may still be running. `end` is the end
    of its output as it ended, at most `END_BYTES`, from which the tail a call's model reads is cut (`shown`)."""
    command: str
    where: str
    folder: str
    code: Optional[int]
    signal: Optional[int]
    timed_out: bool
    cancelled: bool
    stage: Optional[str]
    tail: str
    cut: bool
    artifact: Optional[str]
    size: int
    left_out: int
    seconds: float
    waited: float
    limit: float
    left: tuple
    held_open: bool
    failed: bool = False
    left_ended: bool = False
    unended: str = ''
    running: bool = False
    handle: Optional[str] = None
    life: float = 0.0
    stdin: bool = False
    unkept: str = ''
    end: bytes = field(default=b'', repr=False, compare=False)

    def shown(self, ctx: Optional[ToolContext] = None) -> tuple:
        """(The tail the model of the call `ctx` reads, whether it is less than the whole): `tail` and `cut` where the
        call has today's bounds (`tail_bounds`), or where `end` was not kept."""
        lines, most = tail_bounds(ctx)
        if (lines, most) == (TAIL_LINES, TAIL_BYTES) or not self.end:
            return self.tail, self.cut
        tail, cut = _lines(self.end[-most:], lines, most)
        return tail, cut or self.size > most

    def status(self) -> str:
        """How it ended, in a sentence."""
        if self.unended:
            return self.unended
        if self.failed:
            if self.stage is None and self.code is not None:
                return f'The runner could not watch the command to its end; it had ended with exit code {self.code}.'
            return 'The runner could not watch the command, so it was ended.'
        if self.timed_out or self.cancelled:
            if self.timed_out and self.handle is not None:
                ended = f'It was stopped at the longest a command may run, {self.limit:g} seconds after its start'
            else:
                ended = (f'It was stopped at its time limit of {self.limit:g} seconds' if self.timed_out
                         else 'It was stopped before it finished')
            how = {reaper.INPUT: ' (it ended once its input was closed)', reaper.TERMINATE: ' (it ended on SIGTERM)',
                   reaper.KILL: ' (it did not end on SIGTERM and was killed)',
                   reaper.STUCK: ' (it did not end even on SIGKILL)',
                   KILLED: ' (it was killed with everything it started)'}.get(self.stage or '', '')
            return ended + how + '.'
        if self.signal is not None:
            return f'It was ended by signal {self.signal}.'
        return f'Exit code {self.code}.'

    def words(self, ctx: Optional[ToolContext] = None) -> str:
        """The result as the model reads it: how it ended, where and for how long, what it left, and its output's
        tail, with where the whole is kept and how the call's run (`ctx`) reads it (`types.how_to_read`, from its
        start: the tail is its end). A command kept running: that it runs on, its handle and what may be done with
        it, and its output so far."""
        tail, cut = self.shown(ctx)
        if self.running:
            return self._running_words(tail, cut)
        lines = [f'{self.status()} It ran {self.where}, in {self.folder}, for {self.seconds:.1f} seconds.']
        if self.unkept:
            lines.append(self.unkept)
        if self.waited > 1.0:
            lines.append(f'It first waited {self.waited:.1f} seconds for another command in the same folder to end.')
        if self.left:
            lines.append('Processes it started were still running as it ended ('
                         + ', '.join(str(pid) for pid in self.left) + ')' + ('; they were ended with its sandbox.'
                         if self.left_ended else '; they may stay until they end by themselves.'))
        if self.held_open:
            lines.append('Something it started held its output open after it ended; output after that is not shown.')
        if not self.size:
            lines.append('It printed nothing.')
            return '\n'.join(lines)
        if cut:
            # Said for a handle of the session alone: a run for a tool's own sake (git's quiet runs) keeps the
            # output under a name of its own, which no call can read.
            kept = (f' The whole is kept as {self.artifact}. {how_to_read(self.artifact, ctx)}'
                    if self.artifact and HANDLE.fullmatch(self.artifact) else '')
            lines.append(f'The end of its output ({self.size} bytes in all).{kept}')
        else:
            lines.append('Its output:')
        lines.append(tail.rstrip('\n'))
        return '\n'.join(lines)

    def _running_words(self, tail: str, cut: bool) -> str:
        can = 'waits for it, reads what it writes, sends it input or stops it' if self.stdin else \
            'waits for it, reads what it writes or stops it'
        lines = [f'It is still running after {self.seconds:.1f} seconds, {self.where}, in {self.folder}, and is kept '
                 f'as {self.handle}: the command tool {can}. It is ended when the run ends, and at the latest '
                 f'{self.life:g} seconds after its start.']
        if self.waited > 1.0:
            lines.append(f'It first waited {self.waited:.1f} seconds for another command in the same folder to end.')
        if not self.size:
            lines.append('It has printed nothing yet.')
            return '\n'.join(lines)
        lines.append(f'The end of its output so far ({self.size} bytes in all):' if cut else
                     'Its output so far:')
        lines.append(tail.rstrip('\n'))
        return '\n'.join(lines)


def tail_bounds(ctx: Optional[ToolContext]) -> tuple:
    """(lines, bytes) of a command's output the model of the call `ctx` is given (see the module): the call's figure,
    its lines going with it as `TAIL_LINES` with `TAIL_BYTES`; those two where the context is not known."""
    most = reading_bytes(ctx, TAIL_BYTES)
    return scaled(TAIL_LINES, most, TAIL_BYTES), most


def _fits(seconds) -> bool:
    """Whether `seconds` is a time: a finite number above 0."""
    return (isinstance(seconds, (int, float)) and not isinstance(seconds, bool) and math.isfinite(seconds)
            and seconds > 0)


def limit(settings: Optional[dict], asked: Optional[float] = None) -> float:
    """A command's time limit: `agent.command_seconds` from the run's `settings`, or the longer time the call
    `asked` for, never past `agent.command_seconds_max`. An `asked` that is not a time is left out."""
    given: Any = (settings or {}).get(SECONDS_SETTING)
    seconds = float(given) if _fits(given) else COMMAND_SECONDS
    if _fits(asked):
        seconds = max(seconds, float(asked))  # type: ignore[arg-type]
    return min(seconds, most(settings))


def most(settings: Optional[dict]) -> float:
    """The longest a command may run, `agent.command_seconds_max` from the run's `settings`: a call's time limit at
    most, and a command kept running past its call ended there (WP-266)."""
    given: Any = (settings or {}).get(MOST_SETTING)
    return float(given) if _fits(given) else COMMAND_SECONDS_MAX


def environment(folder: Optional[dict], secrets, environ=None) -> tuple:
    """(the variables a command is given, the secret values among them): `PASSED` from `environ` (the daemon's own
    when None), `FIXED`, then the values of `folder` (its row, or None), a secret one read from `secrets` (a
    credential store, or None for no keyring). NotRun for a secret that cannot be read (`UNREAD`), and for a name or
    a value that may not be given (`UNFIT`), checked again here whatever the row's store let in."""
    environ = os.environ if environ is None else environ
    made = {name: environ[name] for name in PASSED if name in environ}
    made.setdefault('PATH', os.defpath)
    made.update(FIXED)
    hidden = []
    for name, value in (folder or {}).get('environment', {}).items():
        if not isinstance(name, str) or not NAME.fullmatch(name):
            raise NotRun(f'The folder gives a variable whose name, {name!r}, is not a variable\'s; the command was '
                         'not run.', UNFIT)
        if name in DENIED:
            raise NotRun(f'The folder gives the variable {name}, which changes which program a command runs; the '
                         'command was not run.', UNFIT)
        if value == SECRET:
            try:
                if secrets is None:
                    raise CredentialError('No keyring')
                value = secrets.folder_secret(folder['id'], name)  # type: ignore[index]
            except CredentialError:
                raise NotRun(f'The keyring is locked or could not be reached, so the secret value {name} of the '
                             'folder could not be read; the command was not run.', UNREAD) from None
            if value is None:
                raise NotRun(f'The secret value {name} of the folder is not in the keyring; the command was not run.',
                             UNREAD)
            hidden.append(value)
        if not isinstance(value, str) or '\0' in value:
            raise NotRun(f'The value of the variable {name} of the folder is not text; the command was not run.',
                         UNFIT)
        made[name] = value
    return made, tuple(hidden)


class _Hidden:
    """Replaces the secret values in a stream of bytes: `feed` gives what may be passed on, holding back the end that
    could be the start of a value split across two reads, `flush` the rest at the end."""

    def __init__(self, values: Iterable[str]):
        found = sorted({value.encode('utf-8') for value in values if len(value.encode('utf-8')) >= HIDDEN_LEAST},
                       key=len, reverse=True)
        self.pattern = re.compile(b'|'.join(re.escape(value) for value in found)) if found else None
        self.longest = len(found[0]) if found else 0
        self.held = b''

    def feed(self, data: bytes) -> bytes:
        if self.pattern is None:
            return data
        text = self.held + data
        free = max(0, len(text) - (self.longest - 1))  # a value that starts here is whole
        made, at = [], 0
        for found in self.pattern.finditer(text):
            if found.start() >= free:
                break
            made += [text[at:found.start()], HIDDEN.encode()]
            at = found.end()
        at_most = max(at, free)
        made.append(text[at:at_most])
        self.held = text[at_most:]
        return b''.join(made)

    def flush(self) -> bytes:
        text, self.held = self.held, b''
        return text if self.pattern is None else self.pattern.sub(HIDDEN.encode(), text)


class _Output:
    """What a command printed, bounded: its first half of `KEPT_BYTES` and its last half, the middle counted."""

    def __init__(self, kept: int = KEPT_BYTES):
        self.half = kept // 2
        self.head = bytearray()
        self.tail = bytearray()
        self.size = 0
        self.lock = threading.Lock()

    def feed(self, data: bytes):
        if not data:
            return
        with self.lock:
            self.size += len(data)
            room = self.half - len(self.head)
            if room > 0:
                self.head += data[:room]
                data = data[room:]
            self.tail += data
            if len(self.tail) > 2 * self.half:  # cut now and then, not at every read
                del self.tail[:-self.half]

    def last(self, most: int) -> bytes:
        """The last `most` bytes (from the tail alone once anything was left out)."""
        with self.lock:
            if len(self.tail) >= most or self.size > len(self.head) + len(self.tail):
                return bytes(self.tail[-most:])
            return bytes((self.head + self.tail)[-most:])

    def since(self, size: int, most: int) -> tuple:
        """(the last bytes of those written after the first `size`, at most `most` of them and of those still held;
        how many were written in all), read together."""
        with self.lock:
            whole = self.size <= len(self.head) + len(self.tail)
            take = min(max(0, self.size - size), most, len(self.head) + len(self.tail) if whole else len(self.tail))
            if not take:
                return b'', self.size
            if take <= len(self.tail):
                return bytes(self.tail[len(self.tail) - take:]), self.size
            return bytes(self.head[len(self.head) - (take - len(self.tail)):]) + bytes(self.tail), self.size

    def whole(self) -> tuple:
        """(the head, the tail, the bytes left out between them)."""
        with self.lock:
            tail = bytes(self.tail[-self.half:])
            return bytes(self.head), tail, self.size - len(self.head) - len(tail)


def _text(data: bytes) -> str:
    """Bytes as text a model or a window may be shown: a character cut at the start dropped, the rest decoded with
    replacement and cleaned."""
    start = 0
    while start < min(3, len(data)) and 0x80 <= data[start] < 0xC0:
        start += 1
    return clean(data[start:].decode('utf-8', 'replace'))


def _end_of(text: str, most: int) -> str:
    """The end of `text`, at most `most` bytes of it as UTF-8, whole characters."""
    return text.encode('utf-8', 'replace')[-most:].decode('utf-8', 'ignore')


def _lines(data: bytes, lines: int, most: int) -> tuple:
    """The end of `data` as text, at most `lines` lines and `most` bytes of UTF-8; and whether that is less than
    `data`."""
    text = _text(data)
    found = text.splitlines(keepends=True)
    shown = _end_of(''.join(found[-lines:]), most)
    return shown, len(found) > lines or len(shown) < len(text)


def _kept(head: bytes, tail: bytes, left_out: int, most: int = KEPT_BYTES) -> tuple:
    """(The whole as it is kept, at most `most` bytes of UTF-8; the bytes left out of its middle.) Head and tail
    are decoded together when nothing was left out between them."""
    if left_out:
        first, last = _text(head).encode('utf-8', 'replace'), _text(tail).encode('utf-8', 'replace')
    else:
        first, last = _text(head + tail).encode('utf-8', 'replace'), b''
        if len(first) <= most:
            return first.decode('utf-8'), 0
        first, last = first, first
    half = (most - 64) // 2  # room for the line that says how much
    if not left_out:
        cut = len(first) - 2 * half
    else:
        cut = left_out + max(0, len(first) - half) + max(0, len(last) - half)
    made = (first[:half].decode('utf-8', 'ignore') + f'\n[{cut} bytes left out here]\n'
            + last[-half:].decode('utf-8', 'ignore'))
    return made, cut


def _started(pid: int) -> Optional[str]:
    """When process `pid` started (`/proc/<pid>/stat`'s field 22), or None once it has gone or is a zombie."""
    try:
        with open(f'/proc/{pid}/stat', encoding='utf-8', errors='replace') as file:
            fields = file.read().rsplit(')', 1)[1].split()
    except (OSError, IndexError):
        return None
    return None if fields[0] in ('Z', 'X') else fields[19]


class _Turns:
    """A lock for each working folder, held while a command runs there; dropped once nobody holds or waits for it.
    A thread that holds a folder's turn takes it again at once (`turns`, around a git operation, then `run` inside)."""

    def __init__(self):
        self.lock = threading.Lock()
        self.locks: dict = {}  # folder -> [its lock, the commands holding or waiting for it]

    def take(self, folder: str, deadline: float, cancel) -> Optional[str]:
        """Wait for `folder`'s turn until `deadline`: None once taken, else why not (`BUSY`, `STOPPED`)."""
        with self.lock:
            held = self.locks.setdefault(folder, [threading.RLock(), 0])
            held[1] += 1
        why: Optional[str] = None
        while not held[0].acquire(timeout=max(0.0, min(LOOK_SECONDS, deadline - time.monotonic()))):
            if _cancelled(cancel):
                why = STOPPED
            elif time.monotonic() >= deadline:
                why = BUSY
            if why is not None:
                self._let_go(folder)
                return why
        return None

    def give(self, folder: str):
        self.locks[folder][0].release()
        self._let_go(folder)

    def _let_go(self, folder: str):
        with self.lock:
            held = self.locks[folder]
            held[1] -= 1
            if not held[1]:
                del self.locks[folder]


_turns = _Turns()


@contextlib.contextmanager
def turns(folders, deadline: float, cancel=None):
    """Hold the turns of `folders` (resolved working folders) for a whole operation of several starts (the git tool's
    fetch, pull and push, WP-179: no command or other git of those folders runs between its checks and its last
    start), taken one by one in sorted order, which every holder of several keeps, so that two never wait on each
    other; `run` inside takes a held one again at once. NotRun, as `run` says it, where one is not taken by
    `deadline`; those taken are given back."""
    taken: list = []
    try:
        for folder in sorted(dict.fromkeys(os.path.realpath(folder) for folder in folders)):
            why = _turns.take(folder, deadline, cancel)
            if why == BUSY:
                raise NotRun(f'Another command was running in {folder} for as long as this one\'s time limit, so it '
                             'was not run.', BUSY)
            if why is not None:
                raise NotRun('The command was stopped while it waited for another in the same folder; it was not '
                             'run.', STOPPED)
            taken.append(folder)
        yield
    finally:
        for folder in reversed(taken):
            _turns.give(folder)


def _cancelled(cancel) -> bool:
    return cancel is not None and cancel.is_cancelled()


class _Keeping:
    """What a command that may be kept running past its call has, whatever form started it (WP-266, see the module):
    `done` once it has ended and its output is read; `handle` once kept, with `life`; its input where it is a pipe
    (`input`, written by `send` under `input_lock`); a stop asked of it (`stop_asked`, with why for the log), and its
    call's time limit reached unkept (`expired`); `progress`, which the call that waits for it sets; and the hook
    run once it has ended (`then`)."""

    def _keeping(self, stdin: bool = False):
        self.stdin = stdin
        self.handle: Optional[str] = None
        self.unkept = ''
        self.life = 0.0
        self.why = ''
        self.stop_asked = threading.Event()
        self.expired = threading.Event()
        self.done = threading.Event()
        self.input: Optional[int] = None
        self.input_lock = threading.Lock()
        self._then_lock = threading.Lock()
        self._then: Optional[Callable[[], None]] = None
        self._over = False

    def ask_stop(self, why: str = ''):
        """End it at once, on its own watching thread (`why`, for the log, where nobody asked for it)."""
        self.why = self.why or why
        self.stop_asked.set()

    def _stopping(self) -> bool:
        return _cancelled(self.cancel) or self.stop_asked.is_set()  # type: ignore[attr-defined]

    def _over_time(self) -> bool:
        return self.expired.is_set() or time.monotonic() >= self.deadline  # type: ignore[attr-defined]

    def _reason(self) -> str:
        """Why it was ended, for the log."""
        if self.why:
            return self.why
        if self.cancelled:  # type: ignore[attr-defined]
            return 'cancelled'
        return 'at the longest a command may run' if self.handle is not None else 'at its time limit'

    def _input_pipe(self) -> int:
        """A pipe for its input: the end it reads, to be given to it and closed here once given; the other kept."""
        read, self.input = os.pipe()
        os.set_blocking(self.input, False)
        return read

    def close_input(self):
        with self.input_lock:
            self._close_input()

    def _close_input(self):
        if self.input is not None:
            try:
                os.close(self.input)
            finally:
                self.input = None

    def send(self, data: bytes, close: bool = False) -> tuple:
        """Write `data` to its input, then close it where `close`: (the bytes written, why not all of them, '' when
        all: `CLOSED`, `BLOCKED` after `SEND_SECONDS`, `GONE`). Its input is closed once it no longer reads it."""
        with self.input_lock:
            if self.input is None:
                return 0, CLOSED
            written, why = 0, ''
            until = time.monotonic() + SEND_SECONDS
            looked = select.poll()
            looked.register(self.input, select.POLLOUT | select.POLLERR)
            while written < len(data):
                left = until - time.monotonic()
                if left <= 0:
                    why = BLOCKED
                    break
                if not looked.poll(min(left, LOOK_SECONDS) * 1000):
                    continue
                try:
                    written += os.write(self.input, data[written:written + READ_BYTES])
                except BlockingIOError:
                    continue
                except OSError:
                    why = GONE
                    break
            if close or why == GONE:
                self._close_input()
            return written, why

    def since(self, size: int, bounds: tuple = (TAIL_LINES, TAIL_BYTES)) -> tuple:
        """(what it wrote after the first `size` bytes, as text, at most `bounds` (lines, bytes, `tail_bounds`) of its
        end; the bytes of it left out; how many it wrote in all)."""
        lines, most = bounds
        data, now = self.output.since(size, most)  # type: ignore[attr-defined]
        shown, _cut = _lines(data, lines, most)
        return shown, max(0, now - size - len(shown.encode('utf-8', 'replace'))), now

    def then(self, hook: Callable[[], None]):
        """Call `hook()` once it has ended: now, on this thread, where it has; else on its watching thread as it
        ends."""
        with self._then_lock:
            if not self._over:
                self._then = hook
                return
        hook()

    def _ended(self):
        """Its last step, on its watching thread: its input closed, `done`, then the hook (see `then`)."""
        try:
            self.close_input()
        except OSError:
            pass
        self.done.set()
        with self._then_lock:
            self._over = True
            hook, self._then = self._then, None
        if hook is not None:
            try:
                hook()
            except Exception:
                log.exception('What follows the end of a kept command failed')


class _Command(_Keeping):
    """One command running: its watching thread, which starts it and is the only one that waits for it, and its
    reading thread."""

    def __init__(self, args: list, variables: dict, cwd: str, deadline: float, cancel, hidden: _Hidden, ending: tuple,
                 kill_seconds: float, progress: Optional[Callable[[dict], None]], stdin: bool = False,
                 for_run: Optional[ForRun] = None):
        self._keeping(stdin)
        self.for_run = for_run
        self.args, self.variables, self.cwd = args, variables, cwd
        self.child: Any = None
        self.deadline, self.cancel, self.hidden = deadline, cancel, hidden
        self.ending = (max(ending[0], INPUT_SECONDS), *ending[1:]) if stdin else ending
        self.kill_seconds, self.progress = kill_seconds, progress
        self.output = _Output()
        self.code: Optional[int] = None
        self.stage: Optional[str] = None
        self.timed_out = self.cancelled = False
        self.seen: dict = {}  # its children, as seen while it ran: pid -> when each started
        self.left: tuple = ()
        self.held_open = False
        self.failed = False  # the watching thread failed
        self.read_failed = False  # the reading thread failed
        self.unstarted: Optional[str] = None  # why it could not be started or watched, in words
        self.spawned = threading.Event()  # started, or not: `unstarted`
        self.started_at = time.monotonic()
        self.ended_at = 0.0
        self._stop = threading.Event()  # the reader is to stop reading
        self._read = threading.Event()  # the reader has stopped: the output's end, a fault, or `_stop`
        self._read_all = threading.Event()  # the reader came to the end of the output
        self.reader: Optional[threading.Thread] = None
        self.watcher = threading.Thread(target=self._run, name='TureenCommand', daemon=True)

    def start(self):
        self.watcher.start()

    def _spawn(self):
        """Start it, on this thread (the watching one): its input `/dev/null`, or a pipe where kept open."""
        given = self._input_pipe() if self.stdin else os.open(os.devnull, os.O_RDONLY | os.O_CLOEXEC)
        try:
            self.child = reaper.spawn(self.args, stdin=given, stdout=reaper.PIPE, stderr=reaper.STDOUT, bufsize=0,
                                      env=self.variables, cwd=self.cwd, start_new_session=True, for_run=self.for_run)
        except BaseException:
            self.close_input()
            raise
        finally:
            os.close(given)

    def _run(self):
        watched = False
        try:
            try:
                self._spawn()
            except (OSError, ValueError, TypeError) as error:
                self.unstarted = f'The command could not be started: {error}'
                return
            except Exception as error:
                log.exception('A command could not be started')
                self.unstarted = f'The command could not be started: {error or type(error).__name__}'
                return
            threading.current_thread().name = f'TureenCommand-{self.child.pid}'
            self.reader = threading.Thread(target=self._reading, name=f'TureenCommand-{self.child.pid}-output',
                                           daemon=True)
            try:
                self.reader.start()
            except Exception as error:  # no thread to be had: the command is ended here, and nothing reports on it
                self.close_input()
                reaper.end(self.child, self.ending, self.kill_seconds)
                self.unstarted = f'The command could not be watched: {error}'
                return
            watched = True
            self.spawned.set()
            self._watch()
        finally:
            if not watched:  # whatever stopped it short of the watching, it is not started: never left waited for
                if self.unstarted is None:
                    self.unstarted = 'The command could not be started.'
                try:
                    self.close_input()
                finally:
                    self.spawned.set()
                    self.done.set()
            self.spawned.set()

    def _reading(self):
        assert self.child.stdout is not None
        stream = self.child.stdout
        fd = stream.fileno()
        looked = select.poll()
        looked.register(fd, select.POLLIN | select.POLLHUP | select.POLLERR)
        try:
            while not self._stop.is_set():
                if not looked.poll(LOOK_SECONDS * 1000):
                    continue
                try:
                    data = os.read(fd, READ_BYTES)
                except OSError:
                    data = b''
                if not data:
                    self._read_all.set()
                    break
                self.output.feed(self.hidden.feed(data))
        except Exception:
            self.read_failed = True
            log.exception('The output of process %s could not be read', self.child.pid)
        finally:
            try:
                self.output.feed(self.hidden.flush())
            finally:
                stream.close()
                self._read.set()

    def _still_there(self) -> tuple:
        """The processes seen while it ran that are there still, each by the time it started."""
        return tuple(pid for pid, started in sorted(self.seen.items()) if _started(pid) == started)

    def _look_at_children(self):
        for pid in reaper.children_of(self.child.pid):
            if pid not in self.seen:
                started = _started(pid)
                if started is not None:
                    self.seen[pid] = started

    def _watch(self):
        try:
            shown, last = 0, 0.0
            while True:
                self._look_at_children()
                code = reaper.poll(self.child)
                if code is not None:
                    self.code = code
                    break
                self.cancelled = self._stopping()
                self.timed_out = not self.cancelled and self._over_time()
                if self.cancelled or self.timed_out:
                    self._look_at_children()  # while it is still held, so that its number is still its own
                    self.close_input()
                    ended = reaper.end(self.child, self.ending, self.kill_seconds)
                    self.code, self.stage = ended.code, ended.stage
                    log.info('Process %s was ended (%s) at %s', self.child.pid, self._reason(), ended.stage)
                    break
                now = time.monotonic()
                every = (ACTIVITY_SECONDS if now - self.started_at < ACTIVITY_FAST_SECONDS
                         else ACTIVITY_SLOW_SECONDS)
                if self.progress is not None and self.output.size != shown and now - last >= every:
                    shown, last = self.output.size, now
                    self._tell(shown)
                time.sleep(LOOK_SECONDS)
            self.ended_at = time.monotonic()
            if not self._read.wait(DRAIN_SECONDS):
                self.held_open = True
                self._stop.set()
            assert self.reader is not None
            self.reader.join()
            self.held_open = self.held_open and not self.read_failed
            self.left = self._still_there()
            settle = time.monotonic() + SETTLE_SECONDS
            while self.left and time.monotonic() < settle:
                # Those in a sandbox end with it, but a moment after it: the kernel ends them once its first is gone.
                time.sleep(LOOK_SECONDS)
                self.left = self._still_there()
            if self.left or self.held_open:
                log.info('Process %s ended; processes it started were left running (%s), and are reaped as they '
                         'end', self.child.pid, ', '.join(str(pid) for pid in self.left) or 'unseen')
        except Exception:
            log.exception('Process %s could not be watched', self.child.pid)
            self.failed = True
            self.ended_at = self.ended_at or time.monotonic()
            if self.child.returncode is None:  # not yet waited for: this thread is the only one that may
                try:
                    self.close_input()
                    ended = reaper.end(self.child, self.ending, self.kill_seconds)
                    self.code, self.stage = ended.code, ended.stage
                except Exception:
                    log.exception('Process %s could not be ended', self.child.pid)
        finally:
            self._stop.set()
            self._ended()

    def _tell(self, size: int):
        progress = self.progress
        if progress is None:
            return
        shown, _cut = _lines(self.output.last(ACTIVITY_BYTES), ACTIVITY_LINES, ACTIVITY_BYTES)
        try:
            progress({'progress': size, 'output': shown})
        except Exception:
            log.debug('The output of process %s could not be told', self.child.pid, exc_info=True)


def run(command: str, folder: str, *, cwd: Optional[str] = None, form: Form = PLAIN,
        seconds: float = COMMAND_SECONDS, variables: Optional[dict] = None, hidden: Iterable[str] = (), cancel: Any = None,
        progress: Optional[Callable[[dict], None]] = None, store: Optional[Callable[..., str]] = None,
        ending: tuple = ENDING_SECONDS, kill_seconds: float = KILL_SECONDS, argv: Optional[Iterable[str]] = None,
        started: Optional[Callable[[], None]] = None, keep: Optional[Callable[[Any], str]] = None,
        life: Optional[float] = None, stdin: bool = False, for_run: Optional[ForRun] = None) -> Ran:
    """Run `command` (a command line) in the working folder `folder` in `form`, for at most `seconds` from its start,
    and say how it went (see the module). With `argv`, those arguments are started as they are, a program and its
    arguments with no shell (the git tool's, WP-178): `form` then gives only where it runs, and `command` only how the
    result names it. It starts in `cwd`, the working folder when None: nothing here checks that
    `cwd` lies inside it. `variables` is its environment (`environment`'s, with the fixed list alone when None), `hidden` the
    secret values to replace in its output; `cancel` is the call's stop (anything with `is_cancelled()`);
    `progress` is told the latest of its output (`ToolContext.progress`); `store` keeps the whole as a `text`
    artifact and gives its handle (`ToolContext.store_artifact`). `started` is called once the command holds its
    folder, just before it starts (`shell`'s look at the repositories, WP-178): what it raises is the caller's, and the
    command is not run. `keep`, `life` and `stdin`: a command kept running past `seconds` (WP-266, see the module), and
    its input a pipe. `for_run` is the run whose agent asked for it, which the daemon finds again for a program of the
    command's that asks it something, as long as the command runs (`reaper.run_of`): the shell tool's alone to give. NotRun when it was not started;
    ValueError for `seconds` that is not a finite number above 0."""
    if not _fits(seconds):
        raise ValueError(f'A time limit is a finite number of seconds above 0, not {seconds!r}')
    began = time.monotonic()
    folder = os.path.realpath(folder)
    why = _turns.take(folder, began + seconds, cancel)
    if why == BUSY:
        raise NotRun(f'Another command was running in {folder} for as long as this one\'s time limit of '
                     f'{seconds:g} seconds; it was not run.', BUSY)
    if why == STOPPED:
        raise NotRun('The command was stopped while it waited for another in the same folder; it was not run.',
                     STOPPED)
    try:
        if _cancelled(cancel):
            raise NotRun('The command was stopped before it started; it was not run.', STOPPED)
        if variables is None:
            variables = environment(None, None)[0]
        if started is not None:
            started()
        began_at = time.monotonic()
        started_with = list(argv) if argv is not None else [*form.front, command]
        lasts = max(seconds, life) if keep is not None and life is not None and _fits(life) else seconds
        running = _Command(started_with, variables, cwd or folder, began_at + lasts, cancel, _Hidden(hidden), ending,
                           kill_seconds, progress, stdin, for_run)
        running.started_at, running.life = began_at, lasts
        try:
            running.start()
        except Exception as error:  # no thread to be had: nothing was started
            raise NotRun(f'The command could not be watched: {error}', UNSTARTED) from None
        running.spawned.wait()
        if running.unstarted is not None:
            raise NotRun(running.unstarted, UNSTARTED)
        handed(running, began_at + seconds, keep)
    finally:
        _turns.give(folder)
    return _result(running, command, folder, form, seconds, (running.ended_at or time.monotonic()) - began_at,
                   began_at - began, store, running.handle is not None)


def handed(running: Any, until: float, keep: Optional[Callable[[Any], str]]) -> None:
    """Wait for `running` (a `_Keeping`) until `until`, its call's time limit; then, still running, offer it to
    `keep`: kept, its handle set, its call's stop and progress no longer its own; else (no `keep`, or `Unkept`, whose
    words it keeps) ended as at its limit, and waited for (see the module)."""
    if running.done.wait(max(0.0, until - time.monotonic())):
        return
    if keep is not None:
        try:
            handle = keep(running)
        except Unkept as exc:
            running.unkept = str(exc)
        else:
            cancel = running.cancel
            running.cancel = None
            running.progress = None
            running.handle = handle
            if _cancelled(cancel):  # its call was stopped as it was kept: it ends, and its ending is held as any
                running.ask_stop('its call was stopped')
            return
    running.expired.set()
    running.done.wait()


def ended(running: Any, command: str, folder: str, where: str, waited: float,
          store: Optional[Callable[..., str]]) -> Ran:
    """How a command kept running went, once it has ended (`running.done`), whatever form started it: its result as
    `run`'s, its limit its `life`, the whole kept by `store` (WP-266)."""
    return _result(running, command, folder, Form((), where), running.life,
                   (running.ended_at or time.monotonic()) - running.started_at, waited, store)


def _result(running: Any, command: str, folder: str, form: Form, seconds: float, ran_for: float,
            waited: float, store: Optional[Callable[..., str]], still: bool = False) -> Ran:
    """How the command went, or, `still` (kept as its call returns, WP-266), how it stands: nothing kept, and nothing
    said of an ending it may have come to meanwhile, which a later report gives."""
    output = running.output
    tail, cut = _lines(output.last(TAIL_BYTES), TAIL_LINES, TAIL_BYTES)
    head, end, left_out = output.whole()
    cut = cut or output.size > TAIL_BYTES
    kept, left_out = _kept(head, end, left_out)
    handle = None
    if output.size and store is not None and not still:
        try:
            handle = store('text', text=kept)
        except Exception:
            log.warning('The output of process %s could not be kept', running.child.pid, exc_info=True)
    code = None if still else running.code
    return Ran(command=command, where=form.where, folder=folder,
               code=code if code is not None and code >= 0 else None,
               signal=-code if code is not None and code < 0 else None,
               timed_out=running.timed_out and not still, cancelled=running.cancelled and not still,
               stage=None if still else running.stage, tail=tail, cut=cut,
               artifact=handle, size=output.size, left_out=left_out, seconds=ran_for, waited=waited,
               limit=running.life if running.handle is not None else seconds,
               left=() if still else running.left, held_open=running.held_open and not still,
               failed=running.failed and not still, unended=getattr(running, 'unended', ''),
               left_ended=getattr(running, 'left_ended', False), running=still, handle=running.handle,
               life=running.life, stdin=running.stdin, unkept=running.unkept, end=output.last(END_BYTES))
