"""A run from a command: started, followed, printed, stopped, and ended with an exit status. Written once for every
command that starts a run (`tools call` now; `chat`, `decide`, `image`, `search`, `models` later): they differ only in
the request they build.

    status = runner.run(service, record, parts, options, approver=None, answer=None, context_id=None, result=None)

`record` is the request record (`records.request_record`, the light builders: never a kind's own module), `parts` the
message's parts, `options` the run options a command added with `options.add` and read with `options.read`. `answer`
gives the answer's text from the run's result (`RUN_FINISHED.result`), for a run whose answer is not a message of its
own (a `tool` run's result's `text`); without it, the answer is the agent's messages, as they arrive. `result` is
given the run's result when it completed, with `--json` too, before the answer is printed (the files a command
writes from it, `cli.files`). A caller that wants more than the status makes a `Runner` and reads it after `run`:
`refusal`, the last call the run refused; `validation`, the last reply's check against the schema it was asked to fit
(`approver.run`'s `after` is given the runner). A run another call than `SendMessage` starts is followed the same by
`Runner.follow`: `tureen history compact`'s, whose summary's record is `summary`.

**Following.** The run is followed from its first event with `reader.Follower`: the stored log, then the subscription
after its last number, joining again by number when the subscription is dropped (`slow`, a gap). The reader hands over
each event it takes, once and in order (`RunReader.taken`); after joining again, what an open message had already given
is not given twice. The command's main thread waits in one loop (`Runner._wait`), woken at once by a signal (the
signal module's wake-up descriptor), by the run ending and by a question; every call that may take time (attaching,
`SendMessage`, the follower's start, `GetTask`) is made on a thread of its own while the main thread waits there.

**What is printed.** On standard output, the answer and nothing else: its text as it arrives, or whole at the end with
`--no-stream`, ending with a line break. A run that did not complete leaves what had streamed, its line ended; with
`--no-stream` it prints nothing. With `--json`, the run's events instead, one JSON object a line (`output.json_line`):
bare, the AG-UI event alone with no envelope and no `sequence`, in the stored order, the passing pieces among them;
they end with the last stretch's `RUN_FINISHED` or `RUN_ERROR` (a run refused before it started has none). Every line
is written whole, in one write, and flushed. **A run that ended with its plan not approved** (WP-335) has its plan
document before the answer, under the line `tureen history plan` prints over it (`Printer.plan_document`); an answer
that was kept as the document is not printed twice. With `--json` its last `RUN_FINISHED`, held back until the document
is read (`Printer.release`), has it as its `result`'s `planDocument`, `{version, text}`. On standard error, after the program's name: with `--json` or `--trace`,
the run's id first (`tureen: run ID`, never translated); with `--trace`, the reasoning as it arrives, each line
indented, and each tool call and its result; then why the run did not complete, the run's notes, the words of a
run that ended with its plan's steps left (`run_words.plan_ended_words`, WP-286; not with `--json`), and, when standard
error is a terminal or with `--trace`, the tokens and the cost. What came from outside is cleaned as `output` says: the
answer for a terminal only, standard error always.

**An agent's run** (`tureen run`) is a runner given `named`, the handle of the result whose text is the answer
(`text#1`): its replies before the last are not the answer, so nothing is streamed, and once the run completed its
answer is read from the task (`GetTask`) and printed whole; and `titles`, the tools' titles by name, with which its
steps and tool calls are said on standard error as they come (`Steps`), but with `--json`.

**The exit status** is `status_of(state, code)`: the task's state and its `RUN_ERROR.code`, as the command line's
table has it. The state is the closing event's (the last `RUN_FINISHED`'s outcome, or `RUN_ERROR`), and the task's as
`GetTask` gave it only when there is none (a run refused before it started) or when the task has ended since the
closing event left it waiting. A run that completed ends with 0 even when a signal came as it ended: it was not
interrupted. A run cancelled by someone else (a window's Stop) ends with 130 and the word for it, as one cancelled
here does: deliberately, as the run was stopped either way. Otherwise a signal gives 128 and its number. A daemon lost
while the run is followed is the status for no service, with words of its own: the command does not attach again, and
starts nothing. A run whose session was deleted (`Follower.CLOSED`) is a failure, with its own words.

**Stopping.** The first SIGINT (Ctrl+C), SIGTERM or SIGHUP cancels the run (`CancelTask`) and waits for it to end, at
most `STOP_SECONDS`; what came is printed, and the status is 130, 143 or 129. A signal that comes while attaching is
acted on once attaching returns, within attaching's own bounds (a daemon being started or taken over is not left
half done). One that comes while the request is on its way is acted on once the run's id is known (`SEND_SECONDS` at
most); a send given up then is not cancelled, as there is no run known to cancel: the command says the run may have
started, naming the request's message id (made here, before sending), so that a person or a script can find it, and
ends. A second signal ends the process at once with 128 and its number, after giving the cancel `EXIT_SECONDS` to be
sent and ending a line of the answer that was cut, when the output takes a write at once. Once the run has ended or
is given up, any signal ends the process that way: what is left (printing, closing) may block on an output nobody
reads, and the main thread waits on the output's lock and on the follower's close only `LOCK_SECONDS` and
`CLOSE_SECONDS`; the follower's start, which hands over the stored log, is given up `CLOSE_SECONDS` after a signal,
the stop's outcome then waited for (`CANCEL_SECONDS` at most) and said, and the status 0 when the run had completed
as the signal came (`_given_up`). A signal its starter ignored (`nohup`, a background job) stays ignored. The handlers are this
module's while a run is followed, and the launcher's again after. A standard output that closes (`| head`) cancels
the run too, and the
command ends saying nothing more, with the status for a failure. A failure of the command's own after the run started
(the reader failing, an error nothing caught, a write to standard output that failed) cancels the run as well,
bounded by `CANCEL_SECONDS`, and says what came of it: stopped only when the cancel was taken or the run's end was
seen; already ended; the service lost, so its state is not known; or not stopped in time. A cancel that is refused is
said at once, with the run's id.

**Asking.** A stretch that ends with an interrupt (an approval, the limit) leaves the run waiting. The runner hands it
to `approver` (`Approver`: WP-84's terminal) with the task's generation, and sends what it answers (`Asked`); when
another change came first (the generation moved on) and the same question still stands, it is asked again, at most
`ANSWERS` times, and after that the run is stopped as one that cannot be asked. With no approver, the request
carried no `canAnswer` and the daemon refuses rather than asks; a run that asks all the same is cancelled, and that
is confirmed (the end is waited for, bounded) and said in words; it ends with the status for a refusal. With
`--ask-window` and no terminal the approver is `approver.Window`, which asks nothing and waits for a window's answer;
a question the daemon closed at once, nobody being there to tell, is said as the run moves on (`unattended_words`).
The answer stops being wanted (`Asked.over`) when the run moves on (another client answers, the question expires, a window
stops it: each opens a stretch), when the run is no longer followed (the service gone), or on a signal; `Asked.why`
then says which (`OVER_*`). Before the approver is called, a line of the answer that was cut is ended on a terminal,
and so is one of the reasoning on standard error, so that the question starts a line of its own. A process ended at
once (a second signal) first lets the approver put its terminal back as it found it (`Approver.restore`, when it has
one).
"""
import errno
import functools
import json
import os
import select
import signal
import threading
import time
import uuid
from gettext import gettext as _, ngettext
from typing import Any, Callable, NamedTuple, Optional, Protocol

from .. import called, project_models
from ..engine import events as ev
from ..engine import names
from ..engine import records as rec
from ..engine.client import HOLD_SECONDS, CallTimedOut
from ..engine.connection import ConnectionClosed
from ..engine.errors import (EngineError, ProjectModelsError, ProjectTaskChangedError, TaskGenerationMismatchError, TaskNotCancelableError,
                             TaskNotFoundError)
from ..engine.feed import STOPPED, UNCLOSED
from ..engine.reader import Follower, RunReader
from . import chatgpt, statuses
from .options import Options
from .output import INDENT, PROGRAM, Output, cell_text, clean, cut, json_line, visible, visible_line, width_of
from .service import Failed, not_yours, not_yours_words

# How long a stopped run is waited for: the engine's own bound on a kind keeping what it has, and a little more.
STOP_SECONDS = HOLD_SECONDS + 5.0
# How long a run that asked is waited for to be stored waiting.
ASKED_SECONDS = 10.0
# The longest the main loop sleeps unwoken.
POLL_SECONDS = 0.1
# After a signal, how long a request already on its way is waited for, so that the run it starts can be stopped.
SEND_SECONDS = 5.0
# After a second signal, how long the cancel is given to be sent before the process ends.
EXIT_SECONDS = 1.0
# After a failure of the command's own, how long the run's stop is waited for.
CANCEL_SECONDS = 10.0
# How many times one question is asked again when another change came before its answer.
ANSWERS = 3
# How long the main thread waits for the output's lock, for the follower to close, and for a task to be read once the
# run is being given up: a thread stuck writing to an output nobody reads holds them.
LOCK_SECONDS = 2.0
CLOSE_SECONDS = 2.0
READ_SECONDS = 5.0
# The signals that stop a run: Ctrl+C, a polite end, the terminal closing.
STOPPING = tuple(getattr(signal, name) for name in ('SIGINT', 'SIGTERM', 'SIGHUP') if hasattr(signal, name))

# Why an answer stopped being wanted (`Asked.why`): a signal came; standard output closed; the run is no longer
# followed (the service gone); another client answered; the question expired; the run was stopped or ended otherwise.
OVER_SIGNAL, OVER_CLOSED, OVER_LOST = 'signal', 'closed', 'lost'
OVER_ANSWERED, OVER_EXPIRED, OVER_ENDED = 'answered', 'expired', 'ended'
# The daemon closed the question at once, unanswered: nobody who may answer it was attached, and no notification
# could be sent (`--ask-window` with no window open). The printer says so as the run moves on (`unattended_words`).
OVER_UNATTENDED = 'unattended'

_REFUSALS = frozenset({names.REFUSED, names.NOBODY, names.REJECTED, names.UNANSWERED})
# A tool's progress, an activity's type (`tools.executor.PROGRESS`), whose `output` is a command's latest tail.
PROGRESS = 'progress'
# An agent's plan, an activity's type (`agent.plan.TYPE`, `run_words.PLAN`, WP-265).
PLAN = 'plan'
# The same of a written version of the session's plan document (`run_words.PLAN_DOCUMENT`, WP-330).
PLAN_DOCUMENT = 'planDocument'
# And of a version of a named diagram (`run_words.NAMED_DIAGRAM`, WP-401).
NAMED_DIAGRAM = 'namedDiagram'
# And of the three of an agent's change of a project's plan and its diagrams (`run_words.PROJECT_PLAN`, `PROJECT_TASKS`, WP-466; `PROJECT_DIAGRAM`, WP-468).
PROJECT_PLAN_CHANGES = ('projectPlanDocument', 'projectPlanTasks', 'projectDiagram')
# Each piece's type, and the field that names what it belongs to.
_PIECES = {piece: key for piece, key in ev.CONTENT.values()}
# What each end closes: its pieces' type.
_ENDS = {ev.TEXT_MESSAGE_END: ev.TEXT_MESSAGE_CONTENT, ev.REASONING_MESSAGE_END: ev.REASONING_MESSAGE_CONTENT,
         ev.TOOL_CALL_END: ev.TOOL_CALL_ARGS}
_CLOSED_OUTPUT = (errno.EPIPE, errno.EIO, errno.EBADF)
# An agent's steps by name (`agent.loop.TURN` with its number, `agent.summary.STEP`, a recipe's `agent.player.STEP`
# with its number and title), named here so that a command loads nothing of the agent; the most cells a tool's title or a step's name takes on a line; the narrowest a line in
# place is cut to.
TURN_STEP, SUMMARY_STEP, RECIPE_STEP = 'turn', 'summary', 'step'
# The step a recipe's check is run in, with the number of its run (`agent.player.CHECK_STEP`, WP-231).
CHECK_STEP = 'check'
TITLE_CELLS = 60
NARROWEST = 20


def no_session_words(session_id: str) -> str:
    return _('There is no session {0}.').format(session_id)


def busy_words(session_id: str) -> str:
    return _('The session {0} has a run that has not ended. Wait for it to end, or stop it, then try again.').format(
        session_id)


def session_refused(say, error, session_id: str) -> None:
    """When the daemon refused a new turn in the session `session_id` for the session's sake (`error`'s
    `data.reason`, `names.SESSION_BUSY` or `SESSION_DELETED`), say so as a command's check before sending does, and
    raise `Failed` with the same status: a failure for a run not ended, bad arguments for a session not there."""
    reason = error.data.get('reason') if isinstance(getattr(error, 'data', None), dict) else None
    if reason == names.SESSION_BUSY:
        say(busy_words(session_id))
        raise Failed(statuses.FAILED) from error
    if reason == names.SESSION_DELETED:
        say(no_session_words(session_id))
        raise Failed(statuses.USAGE) from error


def unattended_words() -> str:
    """Why a run's question was closed before its time (`OVER_UNATTENDED`)."""
    return _('Nobody could be asked: no Tureen window is open, and no notification could be sent. The question was '
             'closed unanswered.')


def _unattended(event: dict) -> bool:
    """Whether `event` opens a stretch whose questions the daemon closed at once, with nobody to tell of them."""
    if event.get('type') != ev.RUN_STARTED:
        return False
    resume = (event.get('input') or {}).get('resume') or []
    return any(((entry.get('metadata') or {}).get(ev.TUREEN) or {}).get('unattended') for entry in resume
               if isinstance(entry, dict))


def status_of(state: Optional[str], code: Optional[str] = None) -> int:
    """The exit status of a run that ended in the A2A `state`, failed with `code` (`names.CODES`) where it failed:
    completed 0; refused, nobody, rejected, unanswered 3; a limit 4; invalid 2, as a run refused before it started
    is, unless the refusal's code (its status message's) is a refusal's: a model not allowed, 3; any other failure 1;
    cancelled 130; still waiting for an answer, with nobody to give it, 3; no ending at all (the service went) 5."""
    if state == rec.COMPLETED:
        return statuses.OK
    if state == rec.CANCELED:
        return statuses.INTERRUPTED
    if state == rec.REJECTED:
        return statuses.REFUSED if code in _REFUSALS else statuses.USAGE
    if state == rec.FAILED:
        if code in _REFUSALS:
            return statuses.REFUSED
        if code == names.LIMIT:
            return statuses.LIMIT
        if code == names.INVALID:
            return statuses.USAGE
        return statuses.FAILED
    if state in rec.WAITING:
        return statuses.REFUSED
    return statuses.NO_SERVICE


def _expired(interrupts: list) -> bool:
    """Whether the time to answer one of `interrupts` (`expiresAt`) has passed."""
    from datetime import datetime, timezone
    now = datetime.now(timezone.utc)
    for interrupt in interrupts:
        try:
            if datetime.fromisoformat(str(interrupt['expiresAt']).replace('Z', '+00:00')) <= now:
                return True
        except (KeyError, ValueError, TypeError):
            continue  # none, unreadable, or with no zone (which cannot be compared with now)
    return False


def amount(value) -> str:
    """A cost's amount as people write it: decimals, never an exponent, the trailing zeros dropped."""
    return f'{float(value):.8f}'.rstrip('0').rstrip('.') or '0'


class Asked(NamedTuple):
    """A run waiting for an answer, as an approver is given it.

    `interrupts`: the AG-UI interrupts of the stretch that asked (`RUN_FINISHED.outcome.interrupts`), every one to be
    answered at once; each carries Tureen's metadata (`metadata[events.TUREEN]`): `options`, `risk`, and the facts of
    the call asked about (`tool`, `site` for an address, `alwaysAsk`, the host and model) or the limit reached.
    `calls`: the calls asked about, by `toolCallId`, as the run gave them: `{name, arguments}` (the arguments as JSON
    text). `generation`: the task's, as read once it waited, which the answer is sent with (`ifGenerationMatch`), so
    that the first answer wins. `over`: set when the answer is no longer wanted: the run moved on (another client
    answered, the question expired, it ended), a signal asked the command to stop, or standard output closed.
    `wake`: a file descriptor that is readable when something happened that the runner must look at, for an
    approver's `select` beside the terminal's. `poll(seconds)`: one turn of the runner's loop (see `Approver`); True
    once `over` is set. `why()`: once `over` is set, why (`OVER_*`); None when it is not known. `documents`: the text of
    each version of the session's plan document a plan's question names, by its number (WP-331)."""
    task_id: str
    interrupts: list
    generation: int
    over: threading.Event
    calls: dict
    wake: int
    poll: Callable[[float], bool]
    why: Callable[[], Optional[str]] = lambda: None
    documents: dict = {}


class Approver(Protocol):
    """Who answers a run's questions on the command's side (WP-84: the terminal). A command given one sends
    `canAnswer` in its request.

    `answer` is called on the command's main thread, and while it runs the runner's loop does not: the approver's
    wait is the loop then. It must not block for long where it cannot be woken: it waits on the terminal and on
    `asked.wake` together (`select`, a short timeout), and calls `asked.poll(0)` after each wait, which looks at the
    signals (a first stops the run and sets `over`; a second ends the process at once) and at standard output
    (closed, it sets `over`). Once `poll` gives True, or `over` is set, the approver returns None at once. The stop
    bound does not apply while it waits: nothing is being stopped then.

    It returns the AG-UI resume entries (`events.resume_entry`), one for each interrupt, or None to walk away, which
    answers each `cancelled` (the run then ends `unanswered`; after the one question whether the model's host may search
    the web it goes on without). Once `asked.over` is set, what it returns is dropped.
    When another change came first and the question still stands, it is called again with the new generation.

    An approver that changes its terminal's modes may also have `restore()`, which puts them back: the runner calls it
    before the process ends at once (a second signal while it waits), where its own `finally` would not run."""

    def answer(self, asked: Asked) -> Optional[list]: ...


class Refusal(NamedTuple):
    """The last call a run refused, as its result said (WP-84 prints which `--yes` class or which rule would have
    allowed it): `tool`, its name; `arguments`, as JSON text; `facts`, Tureen's metadata of the result (`ending`,
    `risk`, `site` where there is one, `answer`, `limit`); `code`, the run's `RUN_ERROR.code` once it failed for it."""
    tool: str
    arguments: str
    facts: dict
    code: Optional[str] = None


class Question(NamedTuple):
    """A stretch that ended asking, published by the printer in one assignment: its interrupts, the event set once
    the run moves on from it, its closing event's number, and the event that moved the run on (`moved`, empty until
    one came)."""
    interrupts: list
    over: threading.Event
    sequence: Optional[int]
    moved: list


def run(service, record: dict, parts: list, options: Options, approver: Optional[Approver] = None,
        answer: Optional[Callable[[Any], Optional[str]]] = None, context_id: Optional[str] = None,
        result: Optional[Callable[[Any], Any]] = None) -> int:
    """Start a run of `record` with a message of `parts`, follow it to its end, print it, and give the exit status:
    see the module."""
    return Runner(service, options, approver, answer, result).run(record, parts, context_id)


def step_words(name) -> str:
    """An agent's step in words: its turn, a recipe's step by its number and its tool's title (`step 2: Look`, as
    the window says it), a recipe's check by its run, or the summary of earlier work; another step by its name,
    cleaned."""
    text = str(name or '')
    head, _space, number = text.partition(' ')
    if head == TURN_STEP and number.isdigit():
        return _('Turn {0}').format(int(number))
    if head == CHECK_STEP and number.isdigit():
        return check_step_words(int(number))
    count, _colon, title = number.partition(': ')
    if head == RECIPE_STEP and count.isdigit() and title:
        return _('Step {0}: {1}').format(int(count), cut(cell_text(title), TITLE_CELLS))
    if text == SUMMARY_STEP:
        return _('Compacting earlier work')
    return cut(cell_text(text), TITLE_CELLS)


def check_step_words(number: int) -> str:
    """The step a recipe's check runs in (WP-231), by its run, as the window says it too."""
    return _('The recipe’s check, run {0}').format(number)


def step_lead(name) -> str:
    """What a call's line in a step begins with: a recipe's step by its number alone (`Step 2`), as its one call's
    title follows; any other step in its words (`step_words`)."""
    head, _space, number = str(name or '').partition(' ')
    count, _colon, title = number.partition(': ')
    if head == RECIPE_STEP and count.isdigit() and title:
        return _('Step {0}').format(int(count))
    return step_words(name)


# The OS tools whose steps say what they changed or ran (`ran_words`), named here so that a command loads none of them.
FILE_TOOLS, DIAGRAM_TOOL = ('write', 'edit'), 'export_diagram'
SHELL_TOOL, GIT_TOOL, COMMAND_TOOL = 'shell', 'git', 'command'
# The tools of skills (`agent.presets.SKILL_TOOLS`, WP-299), whose steps say the skill, the file or the search.
SKILL_TOOLS = ('load_skill', 'read_skill_resource', 'search_skills')
# The most characters of a command a step's line shows (its head and tail, `approver.middle_cut`).
COMMAND_CHARS = 200
# The notes a run gives a person and never its model (`events.UNCOMMITTED`, `events.EDIT_FORMAT`), said as notes; and
# that it read its project's instructions file (`events.INSTRUCTIONS`, WP-264) and how many skills it was offered
# (`events.SKILLS`, WP-298) and which Tureen loaded for it (`events.SKILLS_GIVEN`, WP-300), their words alone, never the
# text the model is given.
NOTES = (ev.UNCOMMITTED, ev.EDIT_FORMAT, ev.INSTRUCTIONS, ev.SKILLS, ev.SKILLS_GIVEN, ev.COMPACT)


def _arguments(text) -> dict:
    try:
        found = json.loads(text) if isinstance(text, str) and text else text
    except (ValueError, RecursionError):
        return {}
    return found if isinstance(found, dict) else {}


def skill_words(facts: dict) -> Optional[str]:
    """A call of a tool of skills on one line, from its result's facts: the skill loaded and where it is kept, the skill
    and the file read of it, or the words searched for and how many skills they found; never a skill's text."""
    skill, path, where, query, matched = (facts.get(key) for key in ('skill', 'path', 'where', 'query', 'matched'))
    if isinstance(skill, str):
        if isinstance(path, str):
            return _('{0}: {1}').format(visible_line(skill), visible_line(path))
        said = [visible_line(skill), *([visible_line(where)] if isinstance(where, str) else []),
                *([_('Already loaded.')] if facts.get('already') is True else [])]
        return ' · '.join(said)
    if isinstance(query, str) and isinstance(matched, int):
        return ' · '.join((_('Search query: {0}').format(visible_line(query)),
                           ngettext('Found {0} skill.', 'Found {0} skills.', matched).format(matched)))
    return None


def ran_words(name, arguments, facts, titled: Optional[Callable[[str], Optional[str]]] = None) -> Optional[str]:
    """An OS tool's step on one line, as a run's steps and `tureen history` say it (step 7, WP-184): a file's
    change, its path and its counts (a picture's path alone); a command, the skill whose file it names and
    how it ended; a git operation, and how it ended; a call of a tool of skills (`skill_words`); and why a file was not
    written that is not what its agent last saw (`run_words.stale_words`, WP-440), the session known to have changed it by
    its title now, `titled(session_id)`. `arguments` are the call's (JSON text, or a dict), `facts` its result's
    (`ToolResult.facts`). None for any other call, or one whose result says nothing of it (it failed before it ran). What came from the run is shown on one line, every mark and
    control as its code point (`output.visible_line`)."""
    from ..rule_words import skill_file_words
    from .approver import counts_words, middle_cut
    facts = facts if isinstance(facts, dict) else {}
    if name == DIAGRAM_TOOL or name in FILE_TOOLS:
        from ..run_words import stale_session, stale_words
        changer = stale_session(facts)
        stale = stale_words(facts, titled(changer) if titled is not None and changer is not None else None)
        if stale is not None:
            return stale
    if name in SKILL_TOOLS:
        return skill_words(facts)
    if name == COMMAND_TOOL:  # only what the command it works with names of a skill (WP-301)
        return ' · '.join(skill_file_words(facts, visible_line)) or None
    if name == DIAGRAM_TOOL:  # a picture: its lines tell nothing
        return visible_line(facts['path']) if isinstance(facts.get('path'), str) else None
    if name in FILE_TOOLS:
        path, added, removed = facts.get('path'), facts.get('added'), facts.get('removed')
        if not isinstance(path, str) or not isinstance(added, int) or not isinstance(removed, int):
            return None
        return _('{0}: {1}').format(visible_line(path), counts_words(added, removed))
    if name == SHELL_TOOL:
        command = _arguments(arguments).get('command')
        if not isinstance(command, str) or not facts:
            return None
        said = [middle_cut(visible_line(command), COMMAND_CHARS)]
        said += skill_file_words(facts, visible_line)
    elif name == GIT_TOOL and isinstance(facts.get('operation'), str):
        said = [_('Operation: git {0}').format(visible_line(facts['operation']))]
    else:
        return None
    if facts.get('timedOut'):
        said.append(_('Stopped at its time limit.'))
    if facts.get('running') is True:  # kept running past its call (WP-266)
        said.append(_('Still running when the call returned.'))
    code, number = facts.get('exitCode'), facts.get('signal')
    if isinstance(code, int) and not isinstance(code, bool):
        said.append(_('Exit code {0}').format(code))
    elif isinstance(number, int) and not isinstance(number, bool):
        said.append(_('Ended by signal {0}').format(number))
    return ' · '.join(said)


def note_text(event: dict) -> Optional[str]:
    """The words of a note a run gives a person (`NOTES`: uncommitted changes where it started, the other edit
    format, the project's instructions file read, the skills offered and those Tureen loaded, what came of a compact
    asked for that wrote no summary, the old tool results trimmed (WP-341), that an agent was not given all of the session's plan (WP-477); and where the
    orchestrator's model takes over at a plan's approval, `run_words.took_over_words`, WP-289), or None for any other
    event."""
    if event.get('type') == ev.CUSTOM and event.get('name') == ev.STRETCH_MODEL:
        from ..run_words import took_over_words
        return took_over_words(event)
    if event.get('type') == ev.CUSTOM and event.get('name') == ev.TRIMMED:
        from ..run_words import trimmed_words
        return trimmed_words(event)
    if event.get('type') == ev.CUSTOM and event.get('name') == ev.PLAN_GIVEN:
        from ..run_words import plan_short_words
        return plan_short_words(event)
    if event.get('type') != ev.CUSTOM or event.get('name') not in NOTES:
        return None
    value = event.get('value')
    text = value.get('text') if isinstance(value, dict) else None
    return text if isinstance(text, str) and text else None


def new_output(before: str, after: str) -> str:
    """What a command's output so far (`after`, the latest tail a progress activity carries) holds beyond the tail
    shown before (`before`): after the longest end of `before` that `after` begins with."""
    for start in range(len(before) + 1):
        if after.startswith(before[start:]):
            return after[len(before) - start:]
    return after


def unapproved(event: Optional[dict]) -> bool:
    """Whether a closing says its run ended with its plan not approved (`agent.plan_first.NOT_APPROVED`), and that plan is the session's document: not where it is in the answer
    alone, and the document is an older plan it would have taken the place of (`agent.plan_first.REPLACES`)."""
    ours = ((event or {}).get('metadata') or {}).get(ev.TUREEN) or {}
    return bool(ours.get('planNotApproved')) and ours.get('planReplaces') is None


class Steps:
    """An agent's steps and tool calls, on standard error as they come (`Printer` with `titles`): each step as it
    starts (`step_words`), and each tool call by its title (`titles`, by the tool's name; the name for a tool not
    listed) as it ends, with how it ended, after its step's lead (`step_lead`), and for an OS tool's file, command or git
step what it changed or ran (`ran_words`); and a note a run gives a person (`note_text`). On a terminal (`in_place`)
the step under way, and the call under way in
    it, is one line rewritten in place, cut to the terminal's width, and a call that ended is a line of its own; it is
    rubbed out (`rub`) before anything else is written to the terminal, and drawn again by the next event. Otherwise
    a line a step (each name once in a row: a turn taken up again after a question is not said twice) and a line a
    call that ended. Only the program's words and the tools' titles, cleaned. A sub-agent the model started (WP-262)
    has its steps, its calls and its end each a line of its own, never in place, marked with its name (`_agent`); an
    outside server's subagent's are not shown. An agent's plan (WP-265) is said as it changes (`_plan`): the whole, a
    line a step under `Plan:`, the first time or where its steps' texts changed, else the steps whose status changed;
    a sub-agent's marked with its name. A version written of the session's plan document is a line, in the timeline's
    words (`run_words.plan_written_words`), and a second where it took the place of one the agent had not read whole (`plan_unread_words`)."""

    def __init__(self, output: Output, titles: dict, in_place: bool,
                 titled: Optional[Callable[[str], Optional[str]]] = None):
        self.output, self.titles, self.in_place = output, titles, in_place
        self.titled = titled  # another session's title as it is now (`ran_words`), None for one that is gone
        self.step: Optional[str] = None  # the words of the step under way
        self.lead: Optional[str] = None  # what its calls' lines begin with (`step_lead`)
        self.shown = 0                   # the cells of the line shown in place; 0 for none
        # The sub-agents the model started, by id: [its name, its step's words, its calls' lead].
        self.agents: dict = {}
        # Each agent's plan as last said, by owner (None, the run's first agent): its steps, (text, status).
        self.plans: dict = {}

    def take(self, kind: str, event: dict, calls: dict):
        if event.get('subagentRunId') or kind in ev.SUBAGENT_EVENTS:
            self._agent(kind, event, calls)
            return
        if kind == ev.STEP_STARTED:
            words = step_words(event.get('stepName'))
            self.lead = step_lead(event.get('stepName'))
            if self.in_place:
                self.step = words
                self._place(words)
            elif words != self.step:
                self.step = words
                self._say(words)
        elif kind == ev.TOOL_CALL_END and self.in_place:
            self._place(self._lead(_('calling {0}').format(self._title(calls, event))))
        elif kind == ev.TOOL_CALL_RESULT:
            from ..run_words import ending_words
            ours = (event.get('metadata') or {}).get(ev.TUREEN) or {}
            said = _('{0}: {1}').format(self._title(calls, event), ending_words({'ending': ours.get('ending')}))
            name, arguments = calls.get(event.get('toolCallId'), ['', ''])
            ran = ran_words(name, arguments, ours.get('facts'), self.titled)
            self._say(self._lead(f'{said} · {ran}' if ran else said))
            if self.in_place and self.step is not None:
                self._place(self.step)
        elif kind == ev.ACTIVITY_SNAPSHOT and event.get('activityType') == PLAN:
            for line in self._plan(None, event.get('content')):
                self._say(line)
            if self.in_place and self.step is not None:
                self._place(self.step)
        elif kind == ev.ACTIVITY_SNAPSHOT and event.get('activityType') == PLAN_DOCUMENT:
            from ..run_words import plan_unread_words, plan_written_words
            self._say(cell_text(plan_written_words(event) or ''))
            unread = plan_unread_words(event)
            if unread:
                self._say(unread)
            if self.in_place and self.step is not None:
                self._place(self.step)
        elif kind == ev.ACTIVITY_SNAPSHOT and event.get('activityType') == NAMED_DIAGRAM:
            from ..run_words import diagram_written_words
            self._say(cell_text(diagram_written_words(event) or ''))
            if self.in_place and self.step is not None:
                self._place(self.step)
        elif kind == ev.ACTIVITY_SNAPSHOT and event.get('activityType') in PROJECT_PLAN_CHANGES:
            from ..run_words import project_plan_words
            self._say(cell_text(project_plan_words(event) or ''))
            if self.in_place and self.step is not None:
                self._place(self.step)
        elif note_text(event) is not None:
            self._say(note_text(event) or '')
            if self.in_place and self.step is not None:
                self._place(self.step)

    def _agent(self, kind: str, event: dict, calls: dict):
        """A sub-agent's work, a line each, after its name."""
        from ..run_words import AGENT_KEY, WAITING, agent_state, agent_state_words, ending_words, ours
        agent_id = event.get('subagentRunId')
        if kind == ev.SUBAGENT_STARTED:
            record = ours(event).get(AGENT_KEY)
            if isinstance(record, dict):
                self.agents.setdefault(agent_id, [cell_text(str(record.get('name') or agent_id)), None, None])
            return
        found = self.agents.get(agent_id)
        if found is None:
            return  # an outside server's, or a question put to nobody: not shown
        name = found[0]
        if kind == ev.STEP_STARTED:
            words = step_words(event.get('stepName'))
            if words != found[1]:
                found[1], found[2] = words, step_lead(event.get('stepName'))
                self._agent_say(name, words)
        elif kind == ev.TOOL_CALL_RESULT:
            ending = ending_words({'ending': ours(event).get('ending')})
            said = _('{0}: {1}').format(self._title(calls, event), ending)
            call, arguments = calls.get(event.get('toolCallId'), ['', ''])
            ran = ran_words(call, arguments, ours(event).get('facts'), self.titled)
            said = f'{said} · {ran}' if ran else said
            self._agent_say(name, _('{0}: {1}').format(found[2], said) if found[2] else said)
        elif kind == ev.ACTIVITY_SNAPSHOT and event.get('activityType') == PLAN:
            for line in self._plan(agent_id, event.get('content')):
                self._agent_say(name, line)
        elif kind == ev.ACTIVITY_SNAPSHOT and event.get('activityType') == NAMED_DIAGRAM:
            from ..run_words import diagram_written_words
            self._agent_say(name, cell_text(diagram_written_words(event) or ''))
        elif kind == ev.CUSTOM and event.get('name') == ev.PLAN_GIVEN and note_text(event) is not None:
            self._agent_say(name, note_text(event) or '')
        elif kind in (ev.SUBAGENT_FINISHED, ev.SUBAGENT_ERROR):
            state = agent_state({'state': 'failed' if kind == ev.SUBAGENT_ERROR else
                                 'suspended' if (event.get('outcome') or {}).get('type') == 'suspended' else 'finished',
                                 'outcome': event.get('outcome'), 'code': event.get('code')})
            found[1] = None  # announced again, it says its step again
            if state != WAITING:  # at rest while the run waits: its question, or the pause, is said for the run
                self._agent_say(name, agent_state_words(state))

    def _plan(self, owner: Optional[str], content) -> list:
        """The lines an agent's plan (`owner`'s) is said in as it changes (WP-265): the whole, under `Plan:`, the first
        time or where its steps' texts changed; else the steps whose status changed alone. A plan cleared (WP-282)
        says nothing, its call's line said already, and the next is said whole."""
        from ..run_words import plan_line, plan_steps
        steps = plan_steps(content)
        before = self.plans.get(owner)
        self.plans[owner] = steps
        if not steps:
            return []
        if before is None or [text for text, _status in before] != [text for text, _status in steps]:
            return [_('Plan:'), *(cell_text(plan_line(text, status)) for text, status in steps)]
        return [cell_text(plan_line(text, status)) for (text, status), (_text, was) in zip(steps, before)
                if status != was]

    def _agent_say(self, name: str, text: str):
        self._say(_('{0}: {1}').format(name, text))
        if self.in_place and self.step is not None:
            self._place(self.step)

    def _title(self, calls: dict, event: dict) -> str:
        name = calls.get(event.get('toolCallId'), [''])[0]
        return cut(cell_text(self.titles.get(name) or name), TITLE_CELLS)

    def _lead(self, text: str) -> str:
        return _('{0}: {1}').format(self.lead, text) if self.lead else text

    def _width(self) -> int:
        try:
            return os.get_terminal_size(self.output.err.fileno()).columns or self.output.width()
        except (AttributeError, ValueError, OSError):
            return self.output.width()

    def _place(self, text: str):
        """`text` as the line in place, cut to the terminal's width less one cell, so that it never wraps."""
        line = cut(f'{PROGRAM}: {text}', max(NARROWEST, self._width() - 1))
        size = width_of(line)
        try:
            with self.output.held():
                self.output.tell('\r' + line + ' ' * max(0, self.shown - size))
                self.shown = size
        except OSError:
            pass  # standard error went, or is held by a thread stuck writing: the line is left

    def _say(self, text: str):
        try:
            with self.output.held():
                self.rub()
                self.output.say(text)
        except OSError:
            pass

    def rub(self):
        """The line in place rubbed out, so that what is written next starts a line of its own."""
        if not self.shown:
            return
        try:
            with self.output.held():
                shown, self.shown = self.shown, 0
                self.output.tell('\r' + ' ' * shown + '\r')
        except OSError:
            pass


def _text_of(content) -> str:
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        return ''.join(part.get('text', '') for part in content if isinstance(part, dict))
    return ''


class Printer:
    """What the reader takes, printed as it comes (`take`, called on the follower's thread), and what the end needs:
    the closing event, the answer's text, the tokens and cost, the notes, the last refused call, and a stretch that
    ended asking (`question`). `wake` is called when the runner should look: a question, an ending, a fault."""

    def __init__(self, output: Output, options: Options, streams_answer: bool,
                 wake: Optional[Callable[[], Any]] = None, titles: Optional[dict] = None,
                 titled: Optional[Callable[[str], Optional[str]]] = None):
        self.output, self.options, self.streams_answer = output, options, streams_answer
        self.private = False
        self.wake = wake or (lambda: None)
        # An agent's steps and calls as they come (`Steps`), with `titles`; never with --json, whose events hold them.
        self.steps = (Steps(output, titles, output.person, titled) if titles is not None and not options.json
                      else None)
        self.terminal = output.terminal  # standard output is a terminal: the answer is cleaned
        self.text: list = []          # the answer's text: the agent's messages
        self.closing: Optional[dict] = None  # the last RUN_FINISHED or RUN_ERROR
        self.held: Optional[dict] = None     # with --json, a closing not written yet (`_take`, `release`)
        self.usage: list = []
        self.costs: list = []
        self.notes: list = []
        self.broken = False           # standard output closed
        self.fault: Optional[BaseException] = None  # what `take` raised: the run is no longer printed
        self.question: Optional[Question] = None
        # The words an approver says as the run moves on from its question, asked on this thread as the event that
        # moved it is taken, before anything that event or a later one prints (`Runner._ask`); None for none.
        self.moved_words: Optional[Callable[[], Optional[str]]] = None
        self.refusal: Optional[Refusal] = None
        self.validation: Optional[dict] = None  # the agent's last reply's check against the schema it was to fit
        self.documents_left_out = False  # whether a reply's end said the history's PDFs were left out (WP-253)
        self.summary: Optional[dict] = None  # the run's last summary of earlier work, its record (WP-344)
        self._replies: set = set()    # the ids of the agent's messages, in every mode (`_track`)
        self._open: dict = {}         # (piece type, id) -> the text given since its start
        self._replaying: set = set()  # open ones whose next piece is their whole text so far
        self._answers: set = set()    # the ids of the agent's messages
        self.calls: dict = {}         # toolCallId -> [name, arguments], of the tool called (`called`)
        self._through: set = set()    # those made through `call_tool`, their arguments not yet read
        self._written = ''            # the last character on standard output
        self._last = ''               # the last character of the answer's text
        self._reasoning = ''          # the last character of the reasoning on standard error
        # The sub-agents the model started, by id: their names, which mark their lines with --trace; and each one's
        # reasoning as it comes, said whole as it ends, apart from the run's own (WP-262).
        self._agent_names: dict = {}
        self._agent_reasoning: dict = {}
        self._outputs: dict = {}      # a command's progress (its message id) -> its output as last shown, with --trace
        self._latest: dict = {}       # the same -> its latest output, a last line not yet ended included
        self._progress: dict = {}     # toolCallId -> its progress's message id

    def rejoining(self):
        """The subscription is made again: each piece next of something open is its whole text so far."""
        self._replaying = set(self._open)

    def take(self, sequence, event: dict):
        if self.fault is not None:
            return
        try:
            self._take(sequence, event)
        except Exception as error:  # the run is no longer printed: the runner stops it and says why
            self.fault = error
            self.wake()

    def _take(self, sequence, event: dict):
        kind = event['type']
        if kind in ev.PASSING:
            piece = self._piece(kind, event)
            if piece is None:
                return
            event = piece
        elif kind in ev.CONTENT:
            self._open[(ev.CONTENT[kind][0], event.get(ev.CONTENT[kind][1]))] = ''
        elif kind in _ENDS:
            pieces = _ENDS[kind]
            self._open.pop((pieces, event.get(_PIECES[pieces])), None)
        if kind in (ev.RUN_STARTED, ev.RUN_FINISHED, ev.RUN_ERROR):
            question = self.question
            if question is not None and not question.over.is_set():
                question.moved.append(event)
                told = self.moved_words
                words = told() if told is not None else None
                if words:
                    self.say(words)  # answered or expired: said before the lines of what it moved on to
                question.over.set()  # the run moved on from its question
        self._track(kind, event)
        if kind in (ev.RUN_FINISHED, ev.RUN_ERROR):
            self._closed(kind, event, sequence)  # known before it is written, which may fail
        if _unattended(event):
            self.say(unattended_words())
        if self.options.json and self.private:
            shown = chatgpt.public(event, self._replies)
            if shown:
                self._write(json_line(shown), terminal=False)
        elif self.options.json and unapproved(event):
            self.held = event  # written at the run's end, with the plan document (`release`)
        elif self.options.json:
            self._write(json_line(event), terminal=False)
        else:
            self._show(kind, event)
            if self.steps is not None:
                self.steps.take(kind, event, self.calls)

    def rub(self):
        """The line an agent's steps show in place rubbed out (`Steps.rub`), when there is one."""
        steps = getattr(self, 'steps', None)  # a test's printer made bare has none
        if steps is not None:
            steps.rub()

    def _piece(self, kind, event) -> Optional[dict]:
        key = (kind, event.get(_PIECES[kind]))
        given, delta = self._open.get(key, ''), event.get('delta', '')
        if key in self._replaying:
            self._replaying.discard(key)
            if delta.startswith(given):
                delta = delta[len(given):]
            if not delta:
                return None
            event = {**event, 'delta': delta}
        self._open[key] = given + delta
        return event

    def _track(self, kind, event):
        """What the end and an approver need, in every mode: the calls, the last refused one, and the agent's last
        reply's check against a schema (`validation`, in its end's metadata). Each new message of the agent's clears
        the check, so that a reply asked again, or one that called tools, leaves none of an earlier reply's; a
        subagent's message is not the agent's."""
        if kind == ev.TEXT_MESSAGE_START:
            if event.get('role', 'assistant') == 'assistant' and 'subagentRunId' not in event:
                self._replies.add(event.get('messageId'))
                self.validation = None
        elif kind == ev.TEXT_MESSAGE_END:
            if 'subagentRunId' in event or event.get('messageId') not in self._replies:
                return
            ours = (event.get('metadata') or {}).get(ev.TUREEN) or {}
            found = ours.get('validation')
            if isinstance(found, dict):
                self.validation = found
            if ours.get('historyDocumentsOmitted'):
                self.documents_left_out = True
        elif kind == ev.TOOL_CALL_START:
            self.calls[event['toolCallId']] = [called.of_start(event) or '', '']
            if event.get('toolCallName') == called.CALL:
                self._through.add(event['toolCallId'])
        elif kind == ev.TOOL_CALL_ARGS and event.get('toolCallId') in self.calls:
            self.calls[event['toolCallId']][1] += event['delta']
        elif kind == ev.TOOL_CALL_END and event.get('toolCallId') in self._through:
            self._through.discard(event['toolCallId'])
            name, arguments = called.called(called.CALL, self.calls[event['toolCallId']][1])
            if name != called.CALL:
                self.calls[event['toolCallId']][:] = [name, arguments]
        elif kind == ev.CUSTOM and event.get('name') == ev.SUMMARY and 'subagentRunId' not in event:
            self.summary = event.get('value')
        elif kind == ev.SUBAGENT_STARTED:
            from ..run_words import AGENT_KEY, ours as tureen_of
            record = tureen_of(event).get(AGENT_KEY)
            if isinstance(record, dict):
                self._agent_names[event.get('subagentRunId')] = clean(str(record.get('name') or ''))
        elif kind == ev.TOOL_CALL_RESULT and 'subagentRunId' not in event:
            # The run's refusal is its first agent's: a sub-agent's refused call is that agent's result.
            ours = (event.get('metadata') or {}).get(ev.TUREEN) or {}
            if ours.get('ending') == ev.ENDED_REFUSED:
                name, arguments = self.calls.get(event.get('toolCallId'), ['', ''])
                self.refusal = Refusal(name, arguments, dict(ours))

    def _show(self, kind, event):
        trace = self.options.trace and not self.private
        if kind == ev.TEXT_MESSAGE_START:
            if event.get('role', 'assistant') == 'assistant' and 'subagentRunId' not in event:
                self._answers.add(event['messageId'])
                if self._last not in ('', '\n'):
                    self._answer('\n')  # one message of the agent's after another
        elif kind == ev.TEXT_MESSAGE_CONTENT and event.get('messageId') in self._answers:
            self._answer(event['delta'])
        elif kind == ev.REASONING_MESSAGE_CONTENT and trace and event.get('subagentRunId'):
            key = event.get('messageId')
            self._agent_reasoning[key] = self._agent_reasoning.get(key, '') + event['delta']
        elif kind == ev.REASONING_MESSAGE_END and trace and event.get('subagentRunId'):
            self._agent_reasoned(event)
        elif kind == ev.REASONING_MESSAGE_CONTENT and trace:
            self._reason(event['delta'])
        elif kind == ev.REASONING_MESSAGE_END and trace and self._reasoning not in ('', '\n'):
            self._reason('\n')
        elif kind == ev.TOOL_CALL_END and trace:
            name, arguments = self.calls.get(event['toolCallId'], ['', ''])
            self.say(self._marked(event, _('Calls {0} with {1}').format(name, arguments or '{}')))
        elif kind == ev.TOOL_CALL_RESULT and trace:
            self._command_ended(event.get('toolCallId'))
            name = self.calls.get(event.get('toolCallId'), [''])[0]
            self.say(self._marked(event, _('{0} answered: {1}').format(name, _text_of(event.get('content')))))
        elif kind == ev.ACTIVITY_SNAPSHOT and trace and event.get('activityType') == PROGRESS:
            content = event.get('content') or {}
            given = content.get('output')
            if isinstance(given, str) and 'thinking' not in content:  # a command's, never a model's reply (WP-371)
                if isinstance(content.get('toolCallId'), str):
                    self._progress[content['toolCallId']] = str(event.get('messageId'))
                self._command_output(str(event.get('messageId')), given)

    def _marked(self, event: dict, text: str) -> str:
        """A trace line of a sub-agent's after its name, as `Steps` marks its lines; the run's own as it is."""
        name = self._agent_names.get(event.get('subagentRunId')) if event.get('subagentRunId') else None
        return _('{0}: {1}').format(name, text) if name else text

    def _agent_reasoned(self, event: dict):
        """A sub-agent's reasoning, whole as it ended, after a line with its name: apart from the run's own, which
        may be streaming meanwhile."""
        text = self._agent_reasoning.pop(event.get('messageId'), '')
        if not text.strip():
            return
        if self._reasoning not in ('', '\n'):
            self._reason('\n')
        self.say(self._marked(event, _('Thinking')))
        self._reason(text if text.endswith('\n') else text + '\n')

    def _command_output(self, key: str, text: str):
        """A command's output as it comes (with `--trace`): what its latest tail holds beyond the one before, each
        whole line indented on standard error, every mark and control as its code point (`output.visible`); a line not
        yet ended waits for the next, or for the call's result (`_command_ended`)."""
        before = self._outputs.get(key, '')
        self._outputs[key] = self._latest[key] = text
        new = new_output(before, text)
        ended = new.rfind('\n')
        if ended < 0:
            self._outputs[key] = text[:len(text) - len(new)]  # shown up to here; the rest comes again
            return
        self._outputs[key] = text[:len(text) - len(new) + ended + 1]
        self._command_lines(new[:ended])

    def _command_ended(self, call_id: Any):
        """A command's call has its result: the last line of its output it gave with no line break, shown."""
        key = self._progress.pop(call_id, None)
        if key is not None:
            rest = new_output(self._outputs.pop(key, ''), self._latest.pop(key, ''))
            if rest:
                self._command_lines(rest)

    def _command_lines(self, text: str):
        self.rub()
        self._error(''.join(INDENT + visible(line) + '\n' for line in text.split('\n')))

    def _answer(self, text):
        if not text:
            return
        self.text.append(text)
        self._last = text[-1]
        if self.streams_answer and self.options.stream:
            self._write(text)

    def _reason(self, text):
        """Reasoning on standard error: cleaned, each of its lines indented, so that none starts as the program's."""
        if not text:
            return
        self.rub()
        body = clean(text).replace('\n', '\n' + INDENT)
        if body.endswith('\n' + INDENT):
            body = body[:-len(INDENT)]
        if self._reasoning in ('', '\n'):
            body = INDENT + body
        self._reasoning = text[-1]
        self._error(body)

    def _closed(self, kind, event, sequence):
        self.closing = event
        ours = (event.get('metadata') or {}).get(ev.TUREEN) or {}
        if event.get('usage'):
            self.usage.append(event['usage'])
        if ours.get('cost'):
            self.costs.append(ours['cost'])
        if isinstance(ours.get('note'), str) and ours['note']:
            self.notes.append(ours['note'])
        if kind == ev.RUN_ERROR and self.refusal is not None and event.get('code'):
            self.refusal = self.refusal._replace(code=event['code'])
        outcome = event.get('outcome') or {}
        if kind == ev.RUN_FINISHED and outcome.get('type') == 'interrupt':
            self.question = Question(list(outcome.get('interrupts') or []), threading.Event(), sequence, [])
        self.wake()

    # Writing.

    def _write(self, text: str, terminal: Optional[bool] = None):
        """`text` on standard output, whole and flushed, cleaned for a terminal; once it has closed, nothing more.
        Only a closed output is taken as one: anything else that goes wrong is raised."""
        if self.broken or not text:
            return
        try:
            with self.output.held():
                self.rub()
                self.output.put(text, terminal=self.terminal if terminal is None else terminal)
                self._written = text[-1]
        except TimeoutError:
            return  # another thread holds the output, stuck: the main thread, stopping, does not wait on it
        except BrokenPipeError:
            self.broken = True
        except OSError as error:
            if error.errno not in _CLOSED_OUTPUT:
                raise
            self.broken = True
        except ValueError:
            if not getattr(self.output.out, 'closed', False):
                raise
            self.broken = True
        if self.broken:
            self.wake()

    def release(self, document: Optional[dict] = None):
        """With `--json`, write the closing held back (`held`), if there is one, its `result` with `document` as
        `planDocument` where that is given: the plan document of a run whose plan was not approved."""
        event, self.held = self.held, None
        if event is None:
            return
        if document is not None:
            result = event.get('result')
            event = {**event, 'result': {**(result if isinstance(result, dict) else {}), 'planDocument': document}}
        self._write(json_line(event), terminal=False)

    def plan_document(self, document: dict):
        """The plan document of a run whose plan was not approved, on standard output before the answer: the line
        `tureen history plan` prints over it, an empty line, and its text as it was written."""
        from ..run_words import plan_version_words
        self._write(plan_version_words(document) + '\n\n' + document['text'])
        self.end_line()

    def finish_answer(self, text: Optional[str]):
        """End the answer: `text` (the result's) when given, or the agent's messages when they were not streamed;
        then a line break if the answer does not end with one."""
        if text is None and not (self.streams_answer and self.options.stream):
            text = ''.join(self.text)
        if text:
            self._write(text)
        self.end_line()

    def end_line(self):
        """A line break on standard output if what was written there does not end with one."""
        if self._written not in ('', '\n'):
            self._write('\n')

    def _error(self, text: str):
        try:
            self.output.tell(text)
        except (OSError, ValueError):
            pass  # standard error closed: there is no one to tell

    def say(self, text: str):
        if self._reasoning not in ('', '\n'):
            self._reason('\n')
        self.rub()
        try:
            self.output.say(text)
        except (OSError, ValueError):
            pass


class _Reader(RunReader):
    """The run's reader, handing each event it takes to the printer, which it tells when the follower joins again."""

    def __init__(self, task_id: str, printer: Printer):
        super().__init__(task_id)
        self.printer = printer
        self.taken = printer.take

    def rejoin(self) -> int:
        self.printer.rejoining()
        return super().rejoin()


class Following(Follower):
    """`reader.Follower`, keeping why its subscription ended (`reason`), for the words of a run cut off."""
    reason: Optional[str] = None

    def _closed(self, record):
        if record.get('requestId') == self.subscription:
            self.reason = record.get('reason')
        super()._closed(record)


def _writable(stream) -> bool:
    """Whether a write to `stream` goes through now; a stream that is not a file's always does."""
    try:
        fd = stream.fileno()
    except (AttributeError, ValueError, OSError):
        return True
    try:
        return bool(select.select([], [fd], [], 0)[1])
    except (OSError, ValueError):
        return False


class _Abandoned(Exception):
    """A call on its way was given up after a signal."""


class _Unreadable(Exception):
    """The waiting task could not be read."""


class Runner:
    """One run of a command: see the module. After `run`, `refusal` is the last call the run refused, if any, and
    `validation` the last reply's check against a schema."""

    def __init__(self, service, options: Options, approver: Optional[Approver] = None,
                 answer: Optional[Callable[[Any], Optional[str]]] = None,
                 result: Optional[Callable[[Any], Any]] = None, named: Optional[str] = None,
                 titles: Optional[dict] = None):
        self.service, self.output, self.options = service, service.output, options
        self.approver, self.answer, self.result = approver, answer, result
        self.named = named
        self.plans: Optional[chatgpt.Questions] = None
        self.unread = False  # the answer `named` names could not be read
        self.in_project = False  # the session it makes is in a project (`run`)
        self.continued = False  # the session was there already (`run`)
        self.printer = Printer(self.output, options, answer is None and named is None, self._poke, titles,
                               self._titled)
        self.engine: Any = None
        self.task_id: Optional[str] = None
        self.signals: list = []  # the signals that came, in order: the handler's only work is to add to it
        self.refused = False     # stopped: it asked, with nobody to answer
        self.failed = False      # stopped: an answer or a stop could not be sent
        self._stopping: Optional[int] = None  # the first signal, once acted on
        self._ended: Optional[str] = None     # the follower's end
        self._cancel_at: Optional[float] = None
        self._cancelled = threading.Event()   # the cancel was answered, or failed
        self._cancel_error: Optional[BaseException] = None
        self._cancel_outcome: Optional[str] = None  # accepted, ended, lost or refused
        self._cancel_said = False
        self._sending = False
        self._used = False
        self._stuck = False
        self._waited: Optional[float] = None
        self._handled: Optional[Question] = None
        self._wake: Optional[tuple] = None    # the wake-up pipe: (read, write)
        self._wake_lock = threading.Lock()
        self._saved: dict = {}
        self._saved_fd: Optional[int] = None

    def _titled(self, session_id: str) -> Optional[str]:
        """Another session's title as it is now, on the follower's thread; None where it is gone, or not read in time."""
        from .history import title_now
        return title_now(self.engine, session_id)

    @property
    def refusal(self) -> Optional[Refusal]:
        return self.printer.refusal

    @property
    def documents_left_out(self) -> bool:
        """Whether a reply's end said the history's PDFs were left out, the model reading none."""
        return self.printer.documents_left_out

    @property
    def summary(self) -> Optional[dict]:
        """The record of the last summary of earlier work the run made (`events.SUMMARY`), a sub-agent's not counted; None
        where it made none."""
        return self.printer.summary

    @property
    def validation(self) -> Optional[dict]:
        """The last reply's check against the schema it was asked to fit (`status`: `valid`, `invalid_json`,
        `schema_mismatch`, `validation_error`, `incomplete`; `message` and `path` where it failed), as the daemon
        made it; None when no reply was checked."""
        return self.printer.validation

    # Waking, and signals.

    def _install(self):
        read, write = os.pipe()
        os.set_blocking(read, False)
        os.set_blocking(write, False)
        self._wake = (read, write)
        if threading.current_thread() is not threading.main_thread():
            return  # signals reach the main thread alone: a runner on another has none of its own
        self._waited, self.output.wait = self.output.wait, LOCK_SECONDS
        self._saved_fd = signal.set_wakeup_fd(write, warn_on_full_buffer=False)
        for number in STOPPING:
            if signal.getsignal(number) is signal.SIG_IGN:
                continue  # ignored by whoever started the command (nohup, a background job): left so
            self._saved[number] = signal.signal(number, self._signal)

    def _finishing(self):
        """The run has ended or is given up: what came is acted on, and from here a signal ends the process at once
        (`_leave`), for what is left to do (printing, closing) may block on an output nobody reads."""
        self._react()
        for number in self._saved:
            signal.signal(number, self._exit_at_once)

    def _exit_at_once(self, number, _frame):
        self._leave(number)

    def _restore(self):
        if self._waited is not None or self._saved_fd is not None:
            self.output.wait = self._waited
        for number, handler in self._saved.items():
            signal.signal(number, handler if handler is not None else signal.SIG_DFL)
        self._saved.clear()
        if self._saved_fd is not None:
            signal.set_wakeup_fd(self._saved_fd)
            self._saved_fd = None
        with self._wake_lock:
            wake, self._wake = self._wake, None
        for fd in wake or ():
            os.close(fd)

    def _signal(self, number, _frame):
        # Nothing here takes a lock or sets an event: the main loop does, woken by the wake-up descriptor.
        self.signals.append(number)

    def _poke(self):
        """Wake the main loop, from any thread."""
        with self._wake_lock:
            if self._wake is not None:
                try:
                    os.write(self._wake[1], b'.')
                except OSError:
                    pass  # full: it is awake already

    def _wait(self, seconds: float):
        """The main loop's wait: until woken or `seconds` pass; then what came is acted on (`_react`)."""
        wake = self._wake
        if wake is not None:
            try:
                if select.select([wake[0]], [], [], max(0.0, seconds))[0]:
                    while os.read(wake[0], 512):
                        pass
            except (BlockingIOError, InterruptedError):
                pass
        else:
            time.sleep(seconds)
        self._react()

    def _react(self):
        """Act on the signals that came and on a closed standard output: a second signal ends the process; the
        first stops the run, once its id is known."""
        if len(self.signals) > 1:
            self._exit_now(self.signals[1])
        if self.signals and self._stopping is None:
            self._stopping = self.signals[0]
        stopping = self._stopping is not None or self.printer.broken
        question = self.printer.question
        if question is not None and (stopping or self._ended is not None):
            question.over.set()  # nobody wants the answer, or the run will not take it: it is no longer followed
        if stopping and self.task_id is not None and self._cancel_at is None and self._ended is None:
            self._cancel()

    def _poll(self, over: threading.Event, seconds: float = 0.0) -> bool:
        """An approver's turn of the loop: `Asked.poll`. The run's end (the service gone, the follower ended) sets
        `over` as the loop does (`_react`)."""
        self._wait(seconds)
        if self.printer.broken or self._ended is not None:
            over.set()
        return over.is_set()

    def _exit_now(self, number: int):
        """A second signal: the cancel is given `EXIT_SECONDS` to be on its way (the run's id waited for, when the
        request that starts it is), a cut line of the answer is ended, and the process ends."""
        end = time.monotonic() + EXIT_SECONDS
        while self.task_id is None and self._sending and time.monotonic() < end:
            time.sleep(0.02)
        if self.task_id is not None and self._cancel_at is None and self._ended is None:
            self._cancel()
        if self._cancel_at is not None:
            self._cancelled.wait(max(0.0, end - time.monotonic()))
        self._leave(number)

    def _leave(self, number: int):
        self._end_process(128 + number)

    def _end_process(self, status: int):
        """End the process with `status`: a cut line of the answer ended and the streams flushed, only when the
        output's lock comes within a moment (no line is half written) and a stream takes a write now."""
        if self.output.lock.acquire(timeout=0.5):
            try:
                if _writable(self.output.err):
                    self.printer.rub()
                if _writable(self.output.out):
                    self.printer.end_line()
                    self.output.out.flush()
                if _writable(self.output.err):
                    self.output.err.flush()
            except Exception:
                pass
        restore = getattr(self.approver, 'restore', None)
        if restore is not None:
            try:
                restore()
            except Exception:
                pass
        os._exit(status)

    def _io(self, call: Callable[[], Any], patience: Optional[float] = None) -> Any:
        """`call()` made on a thread of its own while the main loop waits, so that a signal is acted on at once:
        its value, or what it raised. After a first signal, it is waited for `patience` seconds more at most (None:
        to its end), and then given up (`_Abandoned`)."""
        box: dict = {}
        done = threading.Event()

        def work():
            try:
                box['value'] = call()
            except BaseException as error:
                box['error'] = error
            finally:
                done.set()
                self._poke()
        threading.Thread(target=work, name='TureenCommandCall', daemon=True).start()
        since = None
        while not done.is_set():
            self._wait(POLL_SECONDS)
            if self._stopping is not None and patience is not None and not done.is_set():
                since = since if since is not None else time.monotonic()
                if time.monotonic() - since >= patience:
                    raise _Abandoned()
        if 'error' in box:
            raise box['error']
        return box.get('value')

    # The run.

    def run(self, record: dict, parts: list, context_id: Optional[str] = None,
            session_settings: Optional[dict] = None, project=None, model_named: bool = False) -> int:
        """Send the run and follow it; the exit status. `session_settings`, the settings the message gives the new
        session it makes (`records.start_metadata`); `project`, the project it is made in and what that one's defaults kept of
        its models (`in_project.Taken`), whose refusal is said in the command's words (`in_project.models_refused`). `model_named`, that
        the person named the run's model in the command, of a session gone on with: it is used as its host is now."""
        if self._used:
            raise RuntimeError('A Runner runs one run')  # said before the message is made, which a second has none of
        message_id = str(uuid.uuid4())  # known before it is sent: the words of a send given up name it
        message = rec.message(message_id, rec.ROLE_USER, parts, context_id=context_id,
                              metadata=rec.start_metadata(session_settings=session_settings,
                                                          project_id=project.id if project is not None else None))
        if record.get('kind') in ('agent', 'chat', 'recipe'):
            self.plans = chatgpt.Questions(self, record)
        params = rec.send_params(message, record)
        params = project_models.with_metadata(params, rec.EXT, project.led if project is not None else None, named=model_named)
        self.in_project, self.continued = project is not None, context_id is not None
        return self.follow(lambda engine: engine.send(params)['id'],
                           _('Stopped before Tureen’s background service answered: the run may have '
                             'started all the same, from the message {0}.').format(message_id),
                           _('Tureen’s background service did not answer in time, and the run may have '
                             'started all the same, from the message {0}.').format(message_id), context_id)

    def follow(self, start: Callable[[Any], Optional[str]], given_up: str, unanswered: str,
               context_id: Optional[str] = None) -> int:
        """Follow the run that `start(engine)` starts, whose id it gives, to its end; the exit status. None from it is no
        run started, and 0: what its call answered instead is the caller's to say. `given_up` is what is said when a signal
        came and the call had not answered, `unanswered` when it did not in its time; `context_id`, the session a turn was sent
        in, whose refusal is said as a command's check before sending does (`session_refused`)."""
        if self._used:
            raise RuntimeError('A Runner runs one run')
        self._used = True
        status = self._run(start, given_up, unanswered, context_id)
        if self._stuck:
            # The follower's thread is stuck writing to an output nobody reads, holding what the interpreter's own
            # end would wait for: the process ends here, with the status.
            self._end_process(status)
        return status

    def _run(self, start: Callable[[Any], Optional[str]], given_up: str, unanswered: str,
             context_id: Optional[str]) -> int:
        follower = None
        try:
            self._install()
            # A signal while attaching (maybe starting the daemon, or taking an earlier one over) is acted on once
            # attaching returns, within its own bounds: nothing is left half done, and nothing is said after the
            # command returned.
            self.engine = self._io(self.service.engine)
            if self._stopping is not None:
                return self._interrupted()
            self._sending = True
            try:
                self._io(functools.partial(self._send, start), patience=SEND_SECONDS)
            except _Abandoned:
                if self.task_id is None:
                    self.printer.say(given_up)
                    return self._interrupted()
                # Its answer came as it was given up: the run is known, and is stopped below.
            except CallTimedOut:
                self.printer.say(unanswered)
                return self._interrupted() if self._stopping is not None else statuses.FAILED
            except (EngineError, ValueError) as error:
                if context_id is not None:
                    session_refused(self.printer.say, error, context_id)
                if self.in_project or self.continued:
                    from .in_project import models_refused
                    models_refused(self.printer.say, error, self.continued)
                raise self.service.failure(error) from error
            self._react()  # a signal that came while the request was on its way stops the run now
            if self.task_id is None:
                return self._interrupted() if self._stopping is not None else statuses.OK
            if self.options.json or self.options.trace or self.options.ask_window and self.printer.private:
                self.printer.say(f'run {self.task_id}')
            task_id = self.task_id or ''
            try:
                follower = Following(self.engine, task_id, _Reader(task_id, self.printer), ended=self._follower_ended)
                try:
                    # The start hands over the stored log, and may be stuck writing it to an output nobody reads: after
                    # a signal (the run stopped by then) it is given up, and the process ends (`run`).
                    self._io(follower.start, patience=CLOSE_SECONDS)
                except _Abandoned:
                    self._stuck = True
                    return self._given_up()
                except ConnectionClosed:
                    return self._lost()
                except EngineError as error:
                    self.printer.say(str(error))
                    return self._stop_after_failure()
                return self._follow(follower)
            except Failed:
                raise
            except Exception as error:  # the command's own failure: the run is not left going
                self.output.unexpected(error)
                return self._stop_after_failure()
        finally:
            try:
                self._finishing()
                if follower is not None:
                    self._stuck = not self._close(follower) or self._stuck
                if self.plans and self.plans.subscription is not None:
                    self.engine.unsubscribe(self.plans.subscription)
                self.printer.release()  # one still held back, where the end was not come to
            finally:
                self._restore()

    @staticmethod
    def _close(follower) -> bool:
        """Close the follower on a thread of its own, waited for `CLOSE_SECONDS` at most: its lock may be held by
        its thread, stuck writing to an output nobody reads; the process ends without it then (`run`). Whether it
        closed."""
        def close():
            try:
                follower.close()
            except Exception:
                pass  # the service went: nothing is followed any more
        closing = threading.Thread(target=close, name='TureenCommandClose', daemon=True)
        closing.start()
        closing.join(CLOSE_SECONDS)
        return not closing.is_alive()

    def _send(self, start: Callable[[Any], Optional[str]]):
        try:
            if self.plans:
                self.plans.listen(self.engine)
            self.task_id = start(self.engine)
        finally:
            self._sending = False

    def _follower_ended(self, state: str):
        self._ended = state
        self._poke()

    def _interrupted(self) -> int:
        return 128 + (self._stopping or self.signals[0])

    def _follow(self, follower) -> int:
        self._react()
        while follower.state == Follower.FOLLOWING:
            if self.printer.fault is not None:
                return self._faulted()
            if self._said_cancel_error():
                self.failed = True
                break
            if self.plans and self._cancel_at is None:
                self.plans.ask()
            question = self.printer.question
            if (question is not None and question is not self._handled and self._cancel_at is None
                    and not question.over.is_set()):
                self._handled = question
                self._ask(question)
                continue
            if self._cancel_outcome == 'ended' and self._stopping is not None:
                break  # it had ended already: what is still to come is not waited for
            if self._cancel_at is not None and time.monotonic() - self._cancel_at > STOP_SECONDS:
                if not self.printer.broken:
                    self._say_not_stopped(STOP_SECONDS)
                break
            self._wait(POLL_SECONDS)
        if self.printer.fault is not None:  # what went wrong as the follower ended is not lost
            return self._faulted()
        if follower.state == Follower.FAILED:
            self.printer.say(_('The run’s events could not be read: {0}').format(follower.reader.fault or ''))
            return self._stop_after_failure()
        return self._end(follower)

    def _faulted(self) -> int:
        """Printing failed (`Printer.fault`): said, the run stopped, the status for a failure. A write to standard
        output that failed (a full disk) is said in words of its own; a closed one is `broken`, said by nothing."""
        fault = self.printer.fault
        if isinstance(fault, OSError):
            self.printer.say(_('Standard output could not be written: {0}').format(fault.strerror or fault))
        else:
            self.output.unexpected(fault or RuntimeError())
        return self._stop_after_failure()

    def _cancel(self):
        """Ask the daemon to stop the run, once, on a thread of its own: the wait for it to end stays the main
        loop's, which a second signal can end. A refusal is said at once (`_said_cancel_error`)."""
        if self._cancel_at is not None:
            return
        self._cancel_at = time.monotonic()
        engine, task_id = self.engine, self.task_id

        def cancel():
            try:
                engine.cancel_task({'id': task_id})
                self._cancel_outcome = 'accepted'
            except (TaskNotCancelableError, TaskNotFoundError):
                self._cancel_outcome = 'ended'  # it ended already, which the follower says
            except ConnectionClosed:
                self._cancel_outcome = 'lost'  # the service went, which the follower says
            except Exception as error:
                self._cancel_outcome = 'refused'
                self._cancel_error = error
            finally:
                self._cancelled.set()
                self._poke()
        threading.Thread(target=cancel, name='TureenCommandCancel', daemon=True).start()

    def _said_cancel_error(self) -> bool:
        if self._cancel_error is None or self._cancel_said:
            return False
        self._cancel_said = True
        self.printer.say(_('The run {0} could not be stopped, and may still be under way: {1}').format(
            self.task_id, self._cancel_error))
        return True

    def _say_not_stopped(self, seconds: float):
        self.printer.say(_('The run {0} had not stopped {1} seconds after it was asked to, and may still be under '
                           'way.').format(self.task_id, int(seconds)))

    def _given_up(self) -> int:
        """The follower's start was given up after a signal (it may be stuck writing to an output nobody reads, or
        slow): the stop's outcome is waited for, `CANCEL_SECONDS` at most, and said, as when the run is stopped after
        a failure; 0 when the run had completed as the signal came, else 128 and the signal's number."""
        if self.task_id is not None and self._cancel_at is None:
            self._cancel()
        end = time.monotonic() + CANCEL_SECONDS
        while self._cancel_at is not None and not self._cancelled.is_set() and time.monotonic() < end:
            self._wait(POLL_SECONDS)
        self._finishing()
        state = self._state_now() if self._cancel_outcome == 'ended' else None
        self._say_stop(state)
        if self.printer.broken:
            self._quiet()
        return statuses.OK if state == rec.COMPLETED else self._interrupted()

    def _say_stop(self, state: Optional[str] = None):
        """Say how the stop asked for went (`_cancel`), once its outcome came or the wait for it ended; `state` is
        the task's, read after an outcome of `ended`."""
        if self._said_cancel_error() or self.printer.broken:
            return
        outcome = self._cancel_outcome
        if outcome == 'accepted' or self._ended == Follower.FINISHED:
            self.printer.say(_('The run {0} was stopped.').format(self.task_id))
        elif outcome == 'lost':
            self.printer.say(_('The connection to Tureen’s background service was lost, so whether the run {0} '
                               'stopped is not known.').format(self.task_id))
        elif outcome == 'ended' and (state or self._state_now()) in rec.TERMINAL:
            self.printer.say(_('The run {0} had already ended.').format(self.task_id))
        else:
            self._say_not_stopped(CANCEL_SECONDS)

    def _stop_after_failure(self) -> int:
        """The command failed after the run started: the run is stopped, bounded by `CANCEL_SECONDS`, and that is
        said; 128 and the signal's number when one came, else the status for a failure."""
        ended = self._ended not in (None, Follower.FAILED, Follower.CLOSED) or \
            self._state_of(self.printer.closing) in rec.TERMINAL  # its closing event was taken: nothing to stop
        if self.task_id is not None and not ended:
            self._cancel()
            end = time.monotonic() + CANCEL_SECONDS
            while not self._cancelled.is_set() and time.monotonic() < end:
                self._wait(POLL_SECONDS)
            self._finishing()
            self._say_stop()
        else:
            self._finishing()
        if self.printer.broken:
            self._quiet()
        return self._interrupted() if self._stopping is not None else statuses.FAILED

    def _state_now(self) -> Optional[str]:
        """The task's state, read once, within `READ_SECONDS`; None when it cannot be read."""
        try:
            return self._io(lambda: self.engine.get_task({'id': self.task_id}, timeout=READ_SECONDS))['status']['state']
        except Exception:
            return None

    # Asking.

    def _ask(self, question: Question):
        if self.approver is None:
            self.printer.say(_('The run stopped to ask a question, and nobody here can answer it, so it was stopped.'))
            self.refused = True
            self._cancel()
            return
        for _turn in range(ANSWERS):
            try:
                generation = self._generation(question)
            except _Unreadable as error:
                self.printer.say(_('The run’s question could not be read: {0}').format(error))
                self.failed = True
                self._cancel()
                return
            if generation is None:
                return  # it moved on, or ended, before it was seen waiting
            calls = {}
            for interrupt in question.interrupts:
                call = self.printer.calls.get(interrupt.get('toolCallId'))
                if call is not None:
                    calls[interrupt['toolCallId']] = {'name': call[0], 'arguments': call[1]}
            asked = Asked(self.task_id or '', list(question.interrupts), generation, question.over, calls,
                          self._wake[0] if self._wake else -1, functools.partial(self._poll, question.over),
                          functools.partial(self._why, question), self._documents(question))
            if self.output.terminal:
                self.printer.end_line()  # a line of the answer cut by the question is ended: it starts its own
            if self.printer._reasoning not in ('', '\n'):
                self.printer._reason('\n')  # and so is a line of reasoning on standard error
            self.printer.rub()  # and the line an agent's steps show in place
            told = getattr(self.approver, 'moved', None)
            self.printer.moved_words = functools.partial(told, asked) if told is not None else None
            try:
                entries = self.approver.answer(asked)
            finally:
                self.printer.moved_words = None
            self._react()
            if question.over.is_set():
                return  # answered elsewhere, expired, or stopped meanwhile
            if entries is None:
                entries = [ev.resume_entry(interrupt['id'], ev.CANCELLED) for interrupt in question.interrupts]
            params = rec.send_params(rec.resume_message(str(uuid.uuid4()), self.task_id or '', entries),
                                     if_generation_match=generation)
            try:
                self._io(lambda: self.engine.send(params))
                return
            except TaskGenerationMismatchError:
                if not self._still_asks(question):
                    return  # another answer came first
            except ConnectionClosed:
                return  # the service went, which the follower says
            except (ProjectModelsError, ProjectTaskChangedError) as error:
                self.printer.say(str(error))  # what changed, and that the window asks: a command says no yes
                self._wait_for_window(asked)
                return
            except (EngineError, ValueError) as error:
                self.printer.say(not_yours_words() if not_yours(error) else str(error))
                self.failed = True
                self._cancel()
                return
        # Each answer found the question changed under it: it cannot be answered, as nobody here can answer.
        self.printer.say(_('The run’s question changed under each of {0} answers, so the run was stopped.').format(
            ANSWERS))
        self.failed = True
        self._cancel()

    def _wait_for_window(self, asked: Asked):
        """The run waits on for an answer in Tureen's window: wait with it, as `--ask-window` does, until it moves on or is stopped."""
        from .approver import Window  # late: it imports this module
        window = Window(self.output)
        self.printer.moved_words = functools.partial(window.moved, asked)
        try:
            window.wait(asked)
        finally:
            self.printer.moved_words = None
        self._react()

    def _documents(self, question: Question) -> dict:
        """The text of each version of the plan document the interrupts of `question` ask about, by its number, which the
        question does not carry (WP-331); none for one that could not be read: the question then shows what it carries."""
        found: dict = {}
        for interrupt in question.interrupts:
            facts = ((interrupt.get('metadata') or {}).get(ev.TUREEN) or {}).get('planApproval')
            version = facts.get('version') if isinstance(facts, dict) else None
            if type(version) is not int:
                continue
            try:
                session = self._io(lambda: self.engine.get_task({'id': self.task_id}))['contextId']
                read = self._io(lambda: self.engine.session_plan_document({'contextId': session, 'version': version}))
            except (EngineError, ValueError):
                continue
            if read['document'] is not None:
                found[version] = read['document']['text']
        return found

    def _why(self, question: Question) -> Optional[str]:
        """Why the answer to `question` is no longer wanted (`Asked.why`)."""
        if self._stopping is not None or self.signals:
            return OVER_SIGNAL
        if self.printer.broken:
            return OVER_CLOSED
        if question.moved:
            event = question.moved[0]
            resume = (event.get('input') or {}).get('resume') if event.get('type') == ev.RUN_STARTED else None
            if not resume:
                return OVER_ENDED
            if _unattended(event):
                return OVER_UNATTENDED
            if all(entry.get('status') == ev.CANCELLED for entry in resume) and _expired(question.interrupts):
                return OVER_EXPIRED
            return OVER_ANSWERED
        if self._ended is not None:
            return OVER_LOST
        return None

    def _generation(self, question: Question) -> Optional[int]:
        """The task's generation once it is stored waiting; None when it moved on or ended. A task that cannot be
        read is read again until `ASKED_SECONDS` pass, and is then `_Unreadable`."""
        end = time.monotonic() + ASKED_SECONDS
        failure: Any = None
        while not question.over.is_set() and self._stopping is None:
            try:
                task = self._io(lambda: self.engine.get_task({'id': self.task_id}))
            except ConnectionClosed:
                return None
            except (EngineError, ValueError) as error:
                failure = error
            else:
                state = task['status']['state']
                if state in rec.WAITING:
                    return rec.read_int64(task['generation'])
                if state in rec.TERMINAL:
                    return None
            if time.monotonic() > end:
                raise _Unreadable(failure or _('it was not stored waiting in time'))
            self._wait(POLL_SECONDS / 2)
        return None

    def _still_asks(self, question: Question) -> bool:
        """After another change came first: whether the run still waits on `question`, nothing stored after it."""
        if question.over.is_set() or question.sequence is None:
            return False
        try:
            task = self._io(lambda: self.engine.get_task({'id': self.task_id}))
            if task['status']['state'] not in rec.WAITING:
                return False
            later = self._io(lambda: self.engine.read_events({'taskId': self.task_id, 'after': question.sequence}))
        except (EngineError, ValueError):
            return False
        return not later and not question.over.is_set()

    # The end.

    def _end(self, follower) -> int:
        self._finishing()
        printer = self.printer
        printer.rub()
        state = follower.state
        if printer.broken:
            self._quiet()
            return statuses.FAILED
        if state == Follower.TRUNCATED:
            return self._lost(getattr(follower, 'reason', None))
        if state == Follower.CLOSED:
            printer.end_line()
            printer.say(_('The run’s session was deleted before the run ended.'))
            return self._interrupted() if self._stopping is not None else statuses.FAILED
        fields = self._fields(follower)
        closing = printer.closing or {}
        task_state = self._state_of(printer.closing)
        stored = fields.get('taskState')
        if task_state is None or (task_state in rec.WAITING and stored in rec.TERMINAL):
            task_state = stored
        code = closing.get('code') if closing.get('type') == ev.RUN_ERROR else None
        if task_state == rec.REJECTED:
            code = fields.get('statusCode')  # why it was refused before it started: a model not allowed
            if self.options.json and printer.private:
                self.output.json(ev.run_error(fields.get('statusMessage') or chatgpt.remedy(), code or names.REFUSED))
        if task_state == rec.COMPLETED:
            if self.result is not None:
                self.result(closing.get('result'))
            document = self._plan_document() if unapproved(closing) else None
            if self.options.json:
                printer.release({'version': document['version'], 'text': document['text']} if document else None)
            else:
                answer = self.answer(closing.get('result')) if self.answer is not None else \
                    self._named_answer() if self.named is not None else None
                if document is not None:
                    printer.plan_document(document)
                    if answer and answer.strip() == document['text'].strip():
                        answer = ''  # kept as the document, and printed as it
                    elif answer:
                        printer._write('\n')  # an empty line between the two
                printer.finish_answer(answer)
        elif not self.options.json:
            printer.end_line()  # what had streamed; with --no-stream, nothing
        # Stopped here for a reason said already: "Stopped" would say it again.
        said = self.refused or (self.failed and task_state == rec.CANCELED)
        words = None if said else self._words(task_state, closing, fields)
        if words:
            printer.say(words)
        for note in printer.notes:
            printer.say(note)
        planned = self._plan_words(follower) if not self.options.json else ''
        if planned:
            printer.say(planned)  # the run's plan with steps left at its end (WP-286), after how it ended
        if not self.options.json and self._ended_too_long(task_state, closing):
            for line in self._too_long_words(follower):
                printer.say(line)
        if self.output.person or self.options.trace:
            self._figures()
        if printer.broken:
            self._quiet()
            return statuses.FAILED
        if task_state == rec.COMPLETED:
            # A signal that came as it ended interrupted nothing.
            return statuses.FAILED if self.unread else statuses.OK
        if self._stopping is not None:
            return self._interrupted()
        if self.refused:
            return statuses.REFUSED
        if self.failed:
            return statuses.FAILED
        return status_of(task_state, code)

    def _named_answer(self) -> Optional[str]:
        """The text of the run's result named `named` (an agent's answer, `text#1`), as the task holds it (`GetTask`,
        within `READ_SECONDS`); '' when it holds none. One that cannot be read is said, and the run is a failure."""
        try:
            task = self._io(lambda: self.engine.get_task({'id': self.task_id}, timeout=READ_SECONDS))
        except Exception as error:
            self.unread = True
            self.printer.say(_('The run’s answer could not be read: {0}').format(error))
            return None
        for artifact in task.get('artifacts') or []:
            if isinstance(artifact, dict) and artifact.get('name') == self.named:
                return _text_of(artifact.get('parts'))
        return ''

    def _plan_document(self) -> Optional[dict]:
        """The plan document of a run whose plan was not approved: the session's newest version, which its question asked
        about, or would have (`agent.loop.AgentKind._plan_version`); None for none, and for one that could not be read,
        which is said."""
        try:
            session = self._io(lambda: self.engine.get_task({'id': self.task_id}, timeout=READ_SECONDS))['contextId']
            return self._io(lambda: self.engine.session_plan_document({'contextId': session},
                                                                      timeout=READ_SECONDS))['document']
        except Exception as error:
            self.printer.say(_('The plan could not be read: {0}').format(error))
            return None

    @staticmethod
    def _fields(follower) -> dict:
        """What the reader knows of the task, copied under the follower's lock (which a follower still feeding
        holds), waited for `LOCK_SECONDS` at most; nothing when it does not come."""
        lock = getattr(follower, '_lock', None)
        if lock is None:
            return dict(follower.reader.root.fields)
        if not lock.acquire(timeout=LOCK_SECONDS):
            return {}
        try:
            return dict(follower.reader.root.fields)
        finally:
            lock.release()

    @staticmethod
    def _plan_words(follower) -> str:
        """The words of a run that ended with its first agent's plan's steps left (`run_words.plan_ended_words`), read
        from what the reader folded under the follower's lock, waited for `LOCK_SECONDS` at most; '' for none."""
        from ..run_words import plan_ended_words
        lock = getattr(follower, '_lock', None)
        if lock is not None and not lock.acquire(timeout=LOCK_SECONDS):
            return ''
        try:
            return plan_ended_words(follower.reader.root)
        finally:
            if lock is not None:
                lock.release()

    def _ended_too_long(self, task_state, closing) -> bool:
        """Whether the run may have ended because its host refused a request as too long (WP-324): it failed (a chat's
        turn, where its last reply's end says so, `_too_long_words`), or completed on a context that was full (an
        agent's, `agent.loop.CONTEXT_FULL`: refused again or with nothing to summarise, or the summary failed). A request
        Tureen kept back itself has no refused reply at its end, and nothing is said of it."""
        ours = (closing.get('metadata') or {}).get(ev.TUREEN) or {}
        return task_state == rec.FAILED or (task_state == rec.COMPLETED and isinstance(ours.get('contextFull'), dict))

    def _too_long_words(self, follower) -> list:
        """The lines said of the run's last request, refused as too long (`too_long`): the size of context Tureen went
        by, and the command that gives the model its size; none where the first agent's last reply did not end so. Read
        from what the reader folded under the follower's lock, waited for `LOCK_SECONDS` at most."""
        from .. import too_long
        from ..run_words import last_refusal
        lock = getattr(follower, '_lock', None)
        if lock is not None and not lock.acquire(timeout=LOCK_SECONDS):
            return []
        try:
            refused = last_refusal(follower.reader.root)
        finally:
            if lock is not None:
                lock.release()
        if refused is None:
            return []
        lines = [too_long.size_words(refused)]
        if refused.host_id is not None and refused.model is not None:
            lines.append(visible_line(too_long.command_words(refused, self._host_name(refused.host_id))))
        return lines

    def _host_name(self, host_id: str) -> str:
        """The name a command finds the host by; its id where two hosts have the name, or the hosts cannot be read."""
        try:
            hosts = self._io(lambda: self.engine.list_hosts(timeout=READ_SECONDS)).get('hosts') or []
        except Exception:
            return host_id
        names = [str(host.get('name') or '') for host in hosts]
        name = next((str(host.get('name') or '') for host in hosts if host.get('id') == host_id), '')
        return name if name and [each.casefold() for each in names].count(name.casefold()) == 1 else host_id

    @staticmethod
    def _state_of(closing: Optional[dict]) -> Optional[str]:
        """The task's state as its last closing event says."""
        if closing is None:
            return None
        if closing['type'] == ev.RUN_ERROR:
            return rec.FAILED
        outcome = closing.get('outcome') or {}
        kind = outcome.get('type', 'success')
        if kind == 'success' and outcome.get('pendingToolCallIds'):
            return rec.INPUT_REQUIRED  # it waits for the client's tools: not done
        return {'success': rec.COMPLETED, 'cancelled': rec.CANCELED, 'interrupt': rec.AUTH_REQUIRED}.get(kind)

    @staticmethod
    def _words(task_state, closing, fields) -> Optional[str]:
        """Why the run did not complete, in the daemon's words where it gave some."""
        if task_state == rec.FAILED:
            return closing.get('message') if closing.get('type') == ev.RUN_ERROR else fields.get('statusMessage')
        if task_state == rec.REJECTED:
            return fields.get('statusMessage') or fields.get('error')
        if task_state == rec.CANCELED:
            return _('Stopped')
        return None

    def _figures(self):
        usage = ev.add_usage(*self.printer.usage) or []
        given = sum(entry.get('inputTokens', 0) for entry in usage)
        made = sum(entry.get('outputTokens', 0) for entry in usage)
        if given or made:
            self.printer.say(_('Tokens: {0} in, {1} out').format(given, made))
        cost = ev.add_costs(*self.printer.costs)
        if cost is not None:
            self.printer.say(_('Cost: {0} {1}').format(amount(cost['amount']), cost['currency']))

    def _lost(self, reason: Optional[str] = None) -> int:
        """The run was cut off while it was followed (`Follower.TRUNCATED`), for `reason`, its subscription's
        ending: said, in words that fit it. The service went or stopped: the status for no service. The run could
        not be closed (`unclosed`: the daemon closes it when it next starts): a failure."""
        self._finishing()
        exiting = getattr(self.engine, 'exiting', None)
        self.printer.end_line()
        if reason == UNCLOSED:
            self.printer.say(_('The run {0} could not be closed as it ended. Tureen’s background service closes it '
                               'when it next starts.').format(self.task_id))
            return self._interrupted() if self._stopping is not None else statuses.FAILED
        if reason == STOPPED and not (isinstance(exiting, dict) and exiting.get('version')):
            self.printer.say(_('Tureen’s background service stopped before the run ended. The run may have stopped '
                               'with it.'))
        elif isinstance(exiting, dict) and exiting.get('version'):
            self.printer.say(_('Tureen {0} took over Tureen’s background service before the run ended. The run may '
                               'have stopped with it.').format(exiting['version']))
        else:
            self.printer.say(_('The connection to Tureen’s background service was lost before the run ended. The run '
                               'may have stopped with it.'))
        return statuses.NO_SERVICE

    def _quiet(self):
        """Standard output closed: whatever is still in its buffer goes nowhere, and the process says nothing of it
        as it exits."""
        try:
            devnull = os.open(os.devnull, os.O_WRONLY)
            try:
                os.dup2(devnull, self.output.out.fileno())
            finally:
                os.close(devnull)
        except (AttributeError, ValueError, OSError):
            pass  # not a file: a test's
