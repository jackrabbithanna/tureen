"""Sub-agents in an agent's run (step 10, WP-257 to WP-259): `spawn_agent` starts another agent of the run on a task
of its own, `wait_agent` waits for one to end, `send_input` sends one more to do, `close_agent` ends one for good, and
`list_agents` lists them. No widgets.

**The tools are the loop's own.** A tool cannot reach its run (`tools.types.ToolContext` has no `RunContext`), so the
five are registered as placeholders under the source `agents` (`tools.registry.AGENTS`, listed only for an agent's
run, `agent.presets.listed(agents=True)`, never a recipe's, never offered to an outside MCP client), and each stretch
of a run that has one on, the loop puts the live ones, made around this module's `Agents`, in their place
(`ToolSet.putting`). So a call of any is written, checked, asked about, counted and answered by the executor as any
tool's. A call that reaches a placeholder (`tureen tools call`) ends in words. `spawn_agent` and `send_input` are of
the class `read`, or `paid` where the child's host is paid, its host and model checked by the policy as
`generate_text`'s are; the other three are of the class `read`. Each counts toward Maximum tool calls as any call the
policy let run, as `find_tools` does, but for a wait that came back with nothing it waited for.

**A wait** waits for those of the children it names (every one, by default) that were working as it began: until one
of them ends, its seconds pass, the run is stopped or a pause is asked; with none of them working, it answers at once.
Its result gives each one's state (`working`, `ended`, `failed`, `stopped`, `closed`), its turns, and for one that
ended its answer (cut to fit) and handle, with a `note` in the model's words where it ended at a limit nobody raised,
stuck or with its context full; a failure's own words as `error`; a stopped or closed one nothing more. A wait that
came back with none of those it waited for ended is marked `waiting` in its result's facts (`tools.types.WAITING`): it
is no move of the model's for the stuck check (`agent.stuck`), and is not counted toward Maximum tool calls
(`Executor._fold`), so that a model that waits in short slices is neither stopped as stuck nor spends its calls. A wait
that gave an ending, or had nothing to wait for, is a move and a call as any.

**Sending more** (`send_input`). To a working child the message is kept here and taken at its next safe point, as the
person's steering is by the run: written there as the child's own `user` text message (`Child.steering`), never in the
middle of its turn. A child that answers while a message waits takes it and has another turn. With `interrupt`, its
request or its round of calls is stopped first (`Child.cut`: its own stop, which ends that stretch of its loop and
not the sub-agent), what it left open is closed as a stop closes it (`RunContext.close_owned`: a `Stopped` result for
each call with none), the reply that was cut is closed marked `chat_run.INTERRUPTED` on its end (never sent back to
its model, and no failed request), and the same loop goes on at once under the same id with the message; the log never
ends the sub-agent there. A request cut as its model reasoned, before it said anything, is given an empty reply so
marked (`Agents._unsaid`), so that its reasoning goes with that reply and is left out with it. To a child that has ended (ended, failed or stopped) it starts the child again on its own
history, announced again under its id with the call that spawned it, the message its next `user` message, if fewer
than `limits.agents_at_once` work; else the call's error in words. Where the parent was not told of that ending, the
call's result names its answer's handle. To a closed one, the call's error in words; to one whose end is being written
past `STOP_WAIT_SECONDS`, the call's error in words, the message not kept. Messages
still kept when a child ends, or is suspended, are written into the log as its own first, so nothing is lost across a
pause or a restart.

**Closing one** (`close_agent`) stops a working child, its end written `SUBAGENT_ERROR` with the code `closed`, and
closes one that had ended, which the call's result says (`state: closed`), read back from the log in a later stretch.
Nothing more is sent to a closed child. Closing a closed one is no error.

**The parent is told when a child ends** (decision 30), before its next request: a `user` text message of the
parent's own, written at its safe point (`Parent.steering`), marked under Tureen's key with `TOLD`, the child's id: the
run's words, not the person's (the words, `ENDED_WORDS`, `FAILED_WORDS`, `STOPPED_WORDS`, are proposed by the lead).
Once for each ending: one a `wait_agent` result gave, one a message told already, and one `close_agent` ended are not
told; what was told is read from the log (the marks, the parent's `wait_agent` and `close_agent` results), so it holds
across stretches. The message is appended and changes nothing sent before.

**The run waits for its agents.** A parent's reply with no call while a child works does not end the run: the loop
waits (`Agents.wait_for_any`: no request, no turn) until a child ends, a message comes for the run, a pause is asked or
the run is stopped, then goes round; a stretch that begins after such a reply waits first the same way. The run ends
on a reply with no call when no child works and every ending was told.

**`Agents`** is made as the parent's stretch starts (`AgentKind.run`) and holds the run's sub-agents for that stretch.
It reads the log for them: each is announced with `SUBAGENT_STARTED`, its record under Tureen's key (`KEY`: name,
number, target, tools) and `parentToolCallId` the spawn's call; its state is its last end. Each that was working when
the stretch before ended (finished `suspended`) is announced again under its id, first in the stretch, and goes on.
Nothing is kept between stretches that the log does not hold, so a new engine on the same store goes on the same way.

**A child** is the same loop (`AgentKind._stretch`) on a thread of its own, handed a `Child`: the run's context as the
child writes through it (`agent.owner.Owned`, its owner the child's `subagentRunId`), its record the parent's with its
own target and tools, never the tools of this part, whatever its record names (no children of children). Its first
message is its task, a `user` text message of its own; its turns are its own steps. It takes no message the person
sent the run (they are the parent's) and never takes a pause. Its calls are decided as the parent's are, and asked
about whenever the run has somebody to ask (`tools.executor`); so is the host's search, asked once for the run whoever
needs it first. Its turns are its own, the setting afresh, never raised and never asked about: at that limit it ends
with what it said last, and its note says so. A limit nobody raised, a stuck loop, a full context end it as they end a
run. Its end is
the sub-agent's: `SUBAGENT_FINISHED` with its answer stored as a text of the run (`text#n`, `result.handle`) and its
figures, or `SUBAGENT_ERROR` with its code (`cancelled` for one stopped, by `runs/stopSubagent` or the timeline's Stop;
`closed` for one `close_agent` stopped). The run goes on either way.

**A question of any agent's ends the stretch** (WP-259; the engine's page, "how one agent's question stops the rest").
A child whose loop ends to ask (`Ask`: an approval, a role's model, a server's question, a limit of the run, the
search's permit) rests: its interrupts are kept here, the stretch is marked as ending to wait (`suspending`), and its
thread ends with nothing written. A round sure to ask says so before its tools run (`will_ask`), so the others need
not wait for them. Every other agent then comes to its next safe point, where none begins a new request: a child
rests there (`Suspend`), and a parent blocked in `wait_agent` or waiting for its agents is woken at once. At its own
safe point the parent waits until every child has rested or ended (`gate`), then ends its part of the stretch
(`Asking`, `AgentKind.run`) where a child that was not stopped rests on its question. Where none does (the round
that said it would ask was stopped, cut or failed, or the child that asked was stopped or closed at rest), nothing is
asked and nobody is paused: a child stopped at rest is written stopped or closed, its waiting calls given their
stopped result and the parent told as of any ending, and the others go on in the same stretch, unwritten, as does
the parent. `settle` then makes one `Ask` of every question open: the parent's own first, then each child's in the
order they were started, one interrupt for each limit of the run that more than one reached, its calls theirs
together (`_merged`), each given its full time to answer from the stretch's end (`RunContext.restamped`); and writes
each child that rested suspended, the one that asked with its interrupts' ids. A question and a pause never go out
together: a pause taken as a child asks is dropped, as a run of one agent drops a pause that meets its own question.
A message `send_input` sends a child at rest is kept, and written as its own before its suspended end. The calls of
the run's agents are counted together as they are settled (`held`, `agent.owner.Held`).

**The next stretch.** The parent's own calls are taken up first (`AgentKind._waiting`); the children that were working
are started again (`start_again`) once that has not ended the run, or before any of the tools of this part runs among
the calls taken up (each starts them first: none acts on a child suspended with no thread), each taking up its own
calls with the answers given for them (its context's `asked` and `resume` are the stretch's for its interrupts and the run's limits)
and going on. Where the parent's taking up ends the run (a limit nobody raised, a question nobody answered), each
child that was working is announced again and stopped, its calls that waited refused (`Executor.close_waiting`).

**A stretch's end.** Every child's thread is joined before the outcome reaches the engine, so every event of a child is
written before the stretch's closing event. At a pause or a question each working child comes to its next safe point
and is closed `suspended` (written by `settle`, once every child has come to rest); at the run's end with a child still
working (a limit nobody raised, a stuck loop, a full context, a failure) or a stop each is stopped and written
`SUBAGENT_ERROR` `cancelled`. A stop of the run that comes
while the parent's answer is kept (the run's hold) finds the children's ends still written, as long as the engine takes
them; once it takes nothing, its own close of the run ends each. A child's end that cannot be written for any other
reason (its answer's file) is written as a failure, never left to the engine, which would close it `suspended` for the
next stretch to start again.

**What the stretch spent** is the sum of what each agent said it had (`RunContext.spent` replaces the figure each time):
kept here by agent, with what each earlier loop of a child in the stretch ended with (one an interrupt, a message after
its answer or a start again followed: each loop counts from nothing), told to the engine as the sum, and added to the
parent's outcome.

**Agents in one folder** (WP-260). The OS calls of the run's agents are put in order between them as the executor puts
a reply's in order (`tools.executor`, through `held`); `write` refuses to replace a file another agent changed since
this one read it (`tools.os_write`); a child's changes are the run's, which Revert puts back with the others. In a run
that works in folders the parent is told to divide the work so that no two agents write the same files, and a child
that it is not alone there (`PARENT_FOLDERS`, `CHILD_FOLDERS`, `words`).

**Known limits.** The cost budget is checked against the log before each request and as calls are checked, so the
requests in flight in other agents may pass it, each by what one request costs; it is not held. A `wait_agent` call in
flight is held as one call toward Maximum tool calls until its result says it waited for nothing. A sub-agent
announced again forgets, in the engine, that it was stopped and the hooks it gave (`runs/stopSubagent`): each
of its loops gives its hooks under its id, and one started again can be stopped alone again.
"""
import json
import logging
import threading
import time
import uuid
from contextlib import ExitStack, contextmanager
from gettext import gettext as _
from typing import Any, Optional

from ..artifact_ids import artifact_url
from ..chat_run import INTERRUPTED, STOPPED as STOPPED_REPLY
from ..engine import events as ev
from ..engine import records as rec
from ..engine.run import Ask, Cancel, Fail, Finish, Paused, Stopped
from ..settings_policy import AGENTS_AT_ONCE
from ..tools import policy
from ..tools.executor import CONTENT_BYTES
from ..tools.tureen import MODEL, SHOWN, _AsksAModel
from ..tools.types import PAID, READ, ROLE, WAITING, Risk, Tool, ToolContext, ToolError, ToolResult
from . import owner as owners

log = logging.getLogger(__name__)

SPAWN, WAIT, SEND, CLOSE, LIST = 'spawn_agent', 'wait_agent', 'send_input', 'close_agent', 'list_agents'
# The tools of this part: never in a child's set.
NAMES = (SPAWN, WAIT, SEND, CLOSE, LIST)
# The key under Tureen's metadata of a sub-agent's `SUBAGENT_STARTED` that holds its record.
KEY = 'agent'
# The key under Tureen's metadata of the start of a parent's `user` text message that tells it a child has ended: the
# run's words, not the person's, and the child's id (WP-258).
TOLD = 'agentEnded'
# A sub-agent's state, as `wait_agent` and `list_agents` give it.
WORKING, ENDED, FAILED, STOPPED, CLOSED = 'working', 'ended', 'failed', 'stopped', 'closed'
# The states of a child that has ended and may be told of, or started again.
ENDINGS = (ENDED, FAILED, STOPPED)
# How long `wait_agent` waits by default, and at most.
SECONDS, MOST_SECONDS = 60, 600
# How often a wait looks for a pause asked or a stop.
SLICE = 0.25
# How long a stretch's end, or a close, waits for a child that was told to stop.
STOP_WAIT_SECONDS = 10.0
# The code of a sub-agent stopped (`SUBAGENT_ERROR`), and of one `close_agent` stopped.
CANCELLED, CLOSED_CODE = 'cancelled', 'closed'
# What `send_input` says of a child at rest while the run asks the user (a model reads it).
RESTING_NOTE = 'It waits while the run asks the user something, and takes the message when it goes on.'

# The words for a child, after the rules of the system prompt (proposed by WP-257; the user reads them at the stop).
# The rules say already that a call may wait for the user's approval (WP-259).
CHILD = ('You are a sub-agent: another agent of this run started you for the task below, and reads only your last '
         'answer. Do that task and no more. When you are done, answer in plain text with what you found or did.')
# The words for a parent offered `spawn_agent`, after the rules (proposed by WP-257 and WP-258; the user reads them at
# the stop).
PARENT = ('Sub-agents: spawn_agent starts another agent on a task of its own and answers at once, and the sub-agent '
          'works while you go on. wait_agent waits for one to end and gives you its answer. send_input sends a '
          'sub-agent more to do, close_agent ends one, and list_agents lists them. You are told when one ends, and the '
          'run does not end while one works. Delegate sparingly: start a sub-agent only for a part of the work that '
          'stands by itself and that its task describes whole, since it sees nothing of this conversation. Do the rest '
          'yourself. A sub-agent cannot start others.')
# Added to the words above for a run that works in folders, a New Agent's (proposed by the lead for WP-260; the user
# reads them at the stop): to a parent, and to a child.
PARENT_FOLDERS = 'Divide the work so that no two agents write the same files.'
CHILD_FOLDERS = ('You are not alone in this folder: other agents of this run may change files while you work. Do not undo '
                 'a change you did not make, and read a file again before you change it.')
# What the parent is told, in a message of its own, when a child ends (proposed by the lead for WP-258; the user reads
# them at the stop). Words a model reads: English. The handle is given as the rules of handles write it, {{text#n}}.
ENDED_WORDS = ('Sub-agent {name} has ended. Its answer is kept as {handle}: use wait_agent to read it, or pass '
               '{{{{{handle}}}}} on.')
FAILED_WORDS = 'Sub-agent {name} failed: {error}.'
STOPPED_WORDS = 'Sub-agent {name} was stopped.'

SPAWN_INPUT = {
    'type': 'object',
    'properties': {
        'task': {'type': 'string', 'minLength': 1,
                 'description': 'The whole task: the sub-agent sees nothing of this conversation but this.'},
        'name': {'type': 'string', 'minLength': 1, 'maxLength': 64,
                 'description': 'A name for it, free in this run; agent-N by default.'},
        'role': ROLE, 'model': MODEL,
        'tools': {'type': 'array', 'items': {'type': 'string', 'minLength': 1},
                  'description': 'Some of your tools by name, the only ones it may use; all of yours by default.'}},
    'required': ['task'],
    'additionalProperties': False,
}
WAIT_INPUT = {
    'type': 'object',
    'properties': {
        'agents': {'type': 'array', 'minItems': 1, 'items': {'type': 'string', 'minLength': 1},
                   'description': 'Sub-agents by id or name; every one of this run by default.'},
        'seconds': {'type': 'integer', 'minimum': 1, 'maximum': MOST_SECONDS,
                    'description': f'How long to wait at most; {SECONDS} by default.'}},
    'additionalProperties': False,
}

SEND_INPUT = {
    'type': 'object',
    'properties': {
        'agent': {'type': 'string', 'minLength': 1, 'description': 'The sub-agent, by agent id or name.'},
        'message': {'type': 'string', 'minLength': 1, 'description': 'What to send it.'},
        'interrupt': {'type': 'boolean',
                      'description': 'Stop what it is doing first, and have it go on at once with the message; '
                                     'false by default.'}},
    'required': ['agent', 'message'],
    'additionalProperties': False,
}
CLOSE_INPUT = {
    'type': 'object',
    'properties': {'agent': {'type': 'string', 'minLength': 1, 'description': 'The sub-agent, by agent id or name.'}},
    'required': ['agent'],
    'additionalProperties': False,
}
LIST_INPUT = {'type': 'object', 'properties': {}, 'additionalProperties': False}


def note(figures: dict) -> Optional[str]:
    """What the parent's model reads of how a child that ended without an answer of its own ended, from the figures
    its `SUBAGENT_FINISHED` carries (`limit`, `stuck`, `contextFull`): None for one that answered. Words a model
    reads: English, never the translated `note` a person reads."""
    limit = figures.get('limit')
    if isinstance(limit, dict):
        return (f'It stopped at the limit {limit.get("key")} ({limit.get("value")}), which nobody raised; its answer '
                'is the last thing it said.')
    if isinstance(figures.get('stuck'), str):
        return f'It was stopped as stuck in a loop ({figures["stuck"]}); its answer is the last thing it said.'
    if figures.get('contextFull'):
        return 'It stopped because its context was full; its answer is the last thing it said.'
    if figures.get('unanswered'):
        return 'It stopped at a question nobody answered; its answer is the last thing it said.'
    return None


class Suspend(Exception):
    """A child came to its safe point while its stretch ends to wait: it is closed `suspended`, and goes on in the
    next stretch. `ids`: the interrupts it waits on, where it asked."""

    def __init__(self, ids=()):
        super().__init__()
        self.ids = list(ids)


class Asking(Exception):
    """The parent came to its safe point while the stretch ends to ask: an agent of the run asked."""


def placeholder(name: str) -> str:
    """What a call of a placeholder says (`spawn_agent` outside an agent's run)."""
    return f'{name} is a tool of an agent\'s run alone; it cannot be called here.'


class SpawnAgent(_AsksAModel):
    """`spawn_agent`: the placeholder with no `Agents`, the live tool with one. Its model is the caller's, the
    parent's, unless the call names a role or a model, checked as `generate_text`'s."""
    name = SPAWN
    description = ('Start a sub-agent: another agent of this run that works on its task while you go on, and sees '
                   'nothing of this conversation but its task. Its model is yours unless role or model names another; '
                   'tools gives it some of your tools by name, all of them by default. Answers at once with its agent '
                   'id and name. wait_agent gives its answer. A sub-agent cannot start others.')
    input_schema = SPAWN_INPUT
    role = 'orchestrator'
    model_kind = 'chat'

    def __init__(self, app=None, settings=None, agents: Optional['Agents'] = None):
        super().__init__(app, settings)
        self.agents = agents
        self.title = _('Start a Sub-agent')

    def risk(self, args, ctx: ToolContext):
        if self.agents is None:
            raise ToolError(placeholder(self.name))
        if 'model' in args or 'role' in args:
            host_id, model = self.target(args, ctx)
        elif ctx.caller is not None:
            host_id, model = ctx.caller.host_id, ctx.caller.model
        else:
            raise ToolError('There is no model to start a sub-agent with. Name a role or a model.')
        return Risk(PAID if self.settings.is_paid(host_id) else READ, host_id=host_id, model=model)

    def run(self, args, ctx: ToolContext, cancel) -> ToolResult:
        if self.agents is None:
            return ToolResult(error=placeholder(self.name))
        try:
            host, model = self.checked(ctx)
        except ToolError as exc:
            return ToolResult(error=str(exc))
        return self.agents.spawn(args, ctx, host, model)


class WaitAgent(Tool):
    """`wait_agent`: the placeholder with no `Agents`, the live tool with one."""
    name = WAIT
    description = ('Wait for sub-agents of this run, by agent id or name (every one by default), until one of them '
                   f'has ended or seconds have passed ({SECONDS} by default). Gives each one\'s state and turns, and '
                   'the answer of each that ended, kept as text#n.')
    input_schema = WAIT_INPUT
    read_only = True

    def __init__(self, agents: Optional['Agents'] = None):
        self.agents = agents
        self.title = _('Wait for Sub-agents')

    def risk(self, args, ctx: ToolContext):
        if self.agents is None:
            raise ToolError(placeholder(self.name))
        return READ

    def run(self, args, ctx: ToolContext, cancel) -> ToolResult:
        if self.agents is None:
            return ToolResult(error=placeholder(self.name))
        return self.agents.wait(args, cancel)


class SendInput(Tool):
    """`send_input`: the placeholder with no `Agents`, the live tool with one. Of the class `paid` where the child's
    host is paid, else `read`, its host and model those it was started with."""
    name = SEND
    description = ('Send a sub-agent of this run more to do, by agent id or name. A working one takes the message at '
                   'its next step; with interrupt, it stops what it is doing first and goes on at once with the '
                   'message. One that has ended starts again on its own history with the message. Gives its state.')
    input_schema = SEND_INPUT

    def __init__(self, settings=None, agents: Optional['Agents'] = None):
        self.settings = settings
        self.agents = agents
        self.title = _('Send to a Sub-agent')

    def risk(self, args, ctx: ToolContext):
        if self.agents is None:
            raise ToolError(placeholder(self.name))
        target = self.agents.target_of(args.get('agent'))
        if target is None:
            return READ  # no such sub-agent: the call says so in words
        host_id, model = target
        return Risk(PAID if self.settings.is_paid(host_id) else READ, host_id=host_id, model=model)

    def run(self, args, ctx: ToolContext, cancel) -> ToolResult:
        if self.agents is None:
            return ToolResult(error=placeholder(self.name))
        return self.agents.send(args)


class CloseAgent(Tool):
    """`close_agent`: the placeholder with no `Agents`, the live tool with one."""
    name = CLOSE
    description = ('End a sub-agent of this run for good, by agent id or name: one that works is stopped. Nothing more '
                   'can be sent to it.')
    input_schema = CLOSE_INPUT

    def __init__(self, agents: Optional['Agents'] = None):
        self.agents = agents
        self.title = _('Close a Sub-agent')

    def risk(self, args, ctx: ToolContext):
        if self.agents is None:
            raise ToolError(placeholder(self.name))
        return READ

    def run(self, args, ctx: ToolContext, cancel) -> ToolResult:
        if self.agents is None:
            return ToolResult(error=placeholder(self.name))
        return self.agents.close(args)


class ListAgents(Tool):
    """`list_agents`: the placeholder with no `Agents`, the live tool with one."""
    name = LIST
    description = 'List the sub-agents of this run: each one\'s agent id, name, state and turns.'
    input_schema = LIST_INPUT
    read_only = True

    def __init__(self, agents: Optional['Agents'] = None):
        self.agents = agents
        self.title = _('List Sub-agents')

    def risk(self, args, ctx: ToolContext):
        if self.agents is None:
            raise ToolError(placeholder(self.name))
        return READ

    def run(self, args, ctx: ToolContext, cancel) -> ToolResult:
        if self.agents is None:
            return ToolResult(error=placeholder(self.name))
        return self.agents.listed()


def agent_tools() -> list:
    """The placeholders, to register under `tools.registry.AGENTS`."""
    return [SpawnAgent(), WaitAgent(), SendInput(), CloseAgent(), ListAgents()]


def _value(metadata: Any) -> Optional[dict]:
    """Figures as an agent said them: metadata, or a function giving it."""
    try:
        found = metadata() if callable(metadata) else metadata
    except Exception:
        log.exception('The figures an agent gave could not be had')
        return None
    return found if isinstance(found, dict) else None


def _cost(metadata: Any) -> Optional[dict]:
    found = ((_value(metadata) or {}).get(ev.TUREEN) or {}).get('cost')
    return found if isinstance(found, dict) else None


class _Child:
    """One sub-agent of the run, as this stretch knows it."""

    def __init__(self, child_id: str, name: str, number: int, record: Optional[dict], call_id: Optional[str],
                 state: str, metadata: Optional[dict] = None):
        self.id, self.name, self.number, self.record, self.call_id = child_id, name, number, record, call_id
        self.state = state
        self.metadata = metadata
        self.result: Optional[dict] = None  # its SUBAGENT_FINISHED's result: the handle of its answer
        self.answer: Optional[str] = None  # its answer's text, once read
        self.figures: dict = {}  # what its SUBAGENT_FINISHED's figures say under Tureen's key (a limit, stuck...)
        self.error: Optional[str] = None  # a failure's words, as the loop gave them
        self.thread: Optional[threading.Thread] = None
        self.context: Optional['Child'] = None
        self.inbox: list = []  # what `send_input` sent it and it has not taken yet
        self.told = True  # whether the parent knows of its last ending (none: True)
        self.stop_asked = False  # stopped alone, closed, or by the stretch's end: its loop is not started again
        self.closing = False  # stopped by `close_agent`: its end is written `closed`
        self.finishing = False  # its end is being written
        self.rested: Any = None  # come to rest as the stretch ends to wait (`Suspend`, or its `Ask`): `settle` writes


class _Cuttable:
    """A child's reply as it is written (`Child.text`): its end, whether the loop writes it or the engine closes it,
    marked `chat_run.INTERRUPTED` where an interrupt cut it (stopped). Everything else is the stream's."""

    def __init__(self, streamed: Any, child: 'Child'):
        self._streamed, self._child = streamed, child

    def __getattr__(self, name: str) -> Any:
        return getattr(self._streamed, name)

    def closing(self, metadata: Any):
        self._streamed.closing(lambda: self._child.marked(_value(metadata)))

    def end(self, **fields):
        if 'metadata' in fields:
            fields['metadata'] = self._child.marked(fields['metadata'])
        self._streamed.end(**fields)

    def __enter__(self):
        return self

    def __exit__(self, kind, value, trace):
        if kind is None:
            self.end()


class Child(owners.Owned):
    """The run's context as one child writes through it and reads one stretch of its loop (see the module); a child
    an interrupt cut goes on with another. `resumed`: the child's first loop in a stretch after the one it was working
    in when that ended, which takes up what it left waiting, with the stretch's answers."""

    def __init__(self, agents: 'Agents', child: _Child, record: dict, task: str = '', resumed: bool = False):
        super().__init__(agents.context, child.id, child.name)
        self.agents = agents
        self.request = record
        self.message = {'parts': [{'text': task}]}
        self.first = False
        self.resumed = resumed
        ids = {item['id'] for item in self.asked()}
        self.resume: list = [entry for entry in agents.context.resume if entry.get('interruptId') in ids]
        self.stopped = False
        self.interrupted = False
        self.unspoken = False  # it reasoned and began no reply after: an interrupt then leaves a reply to mark
        self._hooks: list = []
        self._lock = threading.Lock()

    def steering(self) -> list:
        """The messages the parent sent this child (`send_input`), taken: each written here as the child's own `user`
        text message. The person's messages are the parent's."""
        taken = self.agents.take(self.owner)
        for text in taken:
            with self.text(role='user') as message:
                message.write(text)
        return taken

    def asked(self) -> list:
        """The interrupts the stretch before ended with that are this child's to take up: its own, and the run's
        limits (which name every agent's calls); none but in its first loop after that stretch."""
        if not self.resumed:
            return []
        return [item for item in self.context.asked()
                if item.get(owners.KEY) == self.owner or (item.get('reason') == ev.LIMIT and owners.KEY not in item)]

    @property
    def held(self) -> owners.Held:
        return self.agents.held

    def will_ask(self):
        self.agents.will_ask()

    def text(self, role='assistant', name=None, subagent=None, message_id=None, metadata=None, batch=0.0):
        streamed = super().text(role, name, subagent, message_id, metadata, batch)
        if role == 'user':
            return streamed
        self.unspoken = False
        return _Cuttable(streamed, self)

    def reasoning(self, subagent=None, message_id=None, batch=0.0):
        self.unspoken = True
        return super().reasoning(subagent, message_id, batch)

    def marked(self, metadata: Any) -> Any:
        """A reply's end's `metadata` with `INTERRUPTED` where an interrupt cut it: it ended stopped."""
        ours = (metadata or {}).get(ev.TUREEN) if isinstance(metadata, dict) else None
        if not self.interrupted or not isinstance(ours, dict) or ours.get('status') != STOPPED_REPLY:
            return metadata
        return {**metadata, ev.TUREEN: {**ours, INTERRUPTED: True}}

    @property
    def stopping(self) -> bool:
        return self.stopped or self.interrupted or self.context.stopping

    def check(self):
        self.context.check()
        if self.stopped or self.interrupted:
            raise Stopped()

    def safe_point(self):
        """Never takes the run's pause: a stop, or the stretch's end to wait (`Suspend`). While a pause is asked and
        not yet taken, the child waits here for the stretch's end: to wait (`Suspend`), or not (a stop)."""
        self.check()
        with self.agents.lock:
            while not self.agents.suspending and self.context.pause_asked():
                self.agents.lock.wait(SLICE)
                self.check()
            if self.agents.suspending:
                raise Suspend()

    @contextmanager
    def keeping(self):
        """Not the run's hold, which lasts to the stretch's end: the child's end is written under a short one."""
        self.check()
        yield

    def spent(self, usage=None, metadata=None):
        self.agents.spend(self.owner, usage, metadata)

    def on_cancel(self, hook: Any, subagent=None):
        """The run's stop calls `hook`, and so does this child's (`stop`, `cut`), and `runs/stopSubagent` of its id:
        the engine forgets a stop of it, and the hooks given before, once it is announced again (WP-258), so a hook
        given here is never called for a stop of an earlier stretch of its loop that `send_input` started again."""
        with self._lock:
            self._hooks.append(hook)
            ended = self.stopped or self.interrupted
        self.context.on_cancel(hook, subagent=self.owner)
        if ended:
            _call(hook)

    def stop(self):
        """Stop this child alone: its stop flag, then every hook it gave."""
        self._halt(cut=False)

    def cut(self):
        """Stop what this stretch of the child's loop is doing, and not the child (`send_input` with `interrupt`)."""
        self._halt(cut=True)

    def _halt(self, cut: bool):
        with self._lock:
            if cut:
                self.interrupted = True
            else:
                self.stopped = True
            hooks = list(self._hooks)
        for hook in hooks:
            _call(hook)


def _call(hook):
    try:
        (hook.cancel if hasattr(hook, 'cancel') else hook)()
    except Exception:
        log.exception('A cancel hook raised')


class Parent(owners.Owned):
    """The run's context as its first agent writes through it: what it spent goes to `Agents`, which tells the
    engine the sum; and it is told, at its safe point, of each child that ended."""

    def __init__(self, agents: 'Agents'):
        super().__init__(agents.context, None)
        self.agents = agents

    def spent(self, usage=None, metadata=None):
        self.agents.spend(None, usage, metadata)

    @property
    def held(self) -> owners.Held:
        return self.agents.held

    def will_ask(self):
        self.agents.will_ask()

    def safe_point(self):
        """The run's: where an agent of the run asked or said it will, every child is waited for to come to rest
        (`Agents.gate`), and the stretch ends to ask (`Asking`) where a question is open, before any pause; a pause
        taken here is the children's to wait for too, at once, so that none of them goes past its own safe point
        between the two."""
        self.context.check()
        self.agents.gate()  # not under the lock: it writes, and starts threads
        with self.agents.lock:
            try:
                self.context.safe_point()
            except Paused:
                self.agents.suspending = True
                self.agents.lock.notify_all()
                raise

    def steering(self) -> list:
        """The messages sent to the run, taken (`RunContext.steering`), then a message of the run's for each child
        that ended and was not told of (`Agents.tell`): what the next request holds that is new."""
        return [*self.context.steering(), *self.agents.tell()]


class Agents:
    """A run's sub-agents in one stretch of its parent (see the module). `kind` is the loop (`AgentKind`), `context`
    the stretch's `RunContext`."""

    def __init__(self, kind, context):
        self.kind, self.context = kind, context
        self.parent = Parent(self)
        self.lock = threading.Condition()
        self.children: dict = {}  # id -> _Child, in the order they were started
        self.suspending = False  # the stretch ends to wait: an agent asked, or will, or the parent took a pause
        # The calls of the run's agents allowed and not yet in the log.
        self.held = owners.Held(self.lock, lambda: self.suspending or self.context.stopping)
        self._started = False  # the children working when the stretch before ended were started again
        self._askers: Optional[set] = None  # the children whose questions the stretch ends with, once `gate` decided
        self.parent_tools: list = []  # the parent's tools switched on, those of this part left out
        self._spent: dict = {}  # owner -> (usage, metadata), what each agent's loop said last
        self._banked: list = []  # (usage, metadata) each earlier loop of a child in this stretch ended with

    # The tools.

    def tools(self) -> list:
        return [SpawnAgent(self.kind.app, self.kind.settings, self), WaitAgent(self),
                SendInput(self.kind.settings, self), CloseAgent(self), ListAgents(self)]

    def offered(self, names) -> None:
        """The parent's tools switched on in this stretch: what a child's `tools` may name."""
        self.parent_tools = [name for name in names if name not in NAMES]

    # What the log holds.

    def will_ask(self) -> None:
        """An agent's round will end the stretch with a question: every other agent comes to its next safe point."""
        with self.lock:
            self.suspending = True
            self.lock.notify_all()

    def read(self) -> None:
        """Read the run's sub-agents from the log, with what the parent was told of their endings and which were
        closed; none is started (`start_again`)."""
        calls: dict = {}  # the parent's call id -> its tool's name
        for _sequence, event in self.context.history():
            kind = event['type']
            mine = owners.mine(event)
            if kind == ev.SUBAGENT_STARTED:
                ours = ((event.get('metadata') or {}).get(ev.TUREEN) or {}).get(KEY)
                if not isinstance(ours, dict):
                    continue
                found = self.children.get(event['subagentRunId'])
                if found is None:
                    self.children[event['subagentRunId']] = _Child(
                        event['subagentRunId'], event.get('name') or '', int(ours.get('number') or 0), ours,
                        event.get('parentToolCallId'), FAILED, event.get('metadata'))
                else:
                    found.state, found.told = FAILED, True  # announced again: its end follows, or the run failed
            elif kind in (ev.SUBAGENT_FINISHED, ev.SUBAGENT_ERROR) and event['subagentRunId'] in self.children:
                child = self.children[event['subagentRunId']]
                if kind == ev.SUBAGENT_ERROR:
                    code = event.get('code')
                    child.state = CLOSED if code == CLOSED_CODE else STOPPED if code == CANCELLED else FAILED
                    child.error = event.get('message') if child.state == FAILED else None
                    child.told = child.state == CLOSED
                elif (event.get('outcome') or {}).get('type') == 'suspended':
                    child.state = WORKING
                else:
                    child.state, child.result, child.told = ENDED, event.get('result'), False
                    child.figures = dict(((event.get('metadata') or {}).get(ev.TUREEN)) or {})
            elif mine and kind == ev.TEXT_MESSAGE_START and event.get('role') == 'user':
                told = ((event.get('metadata') or {}).get(ev.TUREEN) or {}).get(TOLD)
                if told in self.children:
                    self.children[told].told = True
            elif mine and kind == ev.TOOL_CALL_START:
                calls[event['toolCallId']] = event.get('toolCallName')
            elif mine and kind == ev.TOOL_CALL_RESULT and calls.get(event['toolCallId']) in (WAIT, CLOSE):
                self._read_result(calls[event['toolCallId']], event.get('content'))

    def start_again(self) -> None:
        """Once the parent's own calls were taken up and the run goes on: start again under its id each child that
        was working when the stretch before ended, to take up its own calls and go on. Once a stretch."""
        with self.lock:
            if self._started:
                return
            self._started = True
            due = [child for child in self.children.values() if child.state == WORKING and child.thread is None]
        for child in due:
            self.context.subagent(child.name, child.id, metadata=child.metadata, parent_tool_call_id=child.call_id)
            self._begin(child, self._record(child.record or {}), resumed=True)

    def before_request(self, owner: Optional[str]) -> None:
        """Where an agent of the run asked or said it will, none begins a new request: a child (`owner`) rests
        (`Suspend`); the parent comes to its safe point (`Parent.safe_point`), which ends its part of the stretch
        where a question is open, or takes a pause asked, or goes on once the children that rested went on."""
        with self.lock:
            if not self.suspending:
                return
            if owner is not None:
                raise Suspend()
        self.parent.safe_point()

    def gate(self) -> None:
        """At the parent's safe point, where an agent of the run asked or said it will (`suspending`): wait until
        every child has come to rest or ended; then end the parent's part of the stretch to ask (`Asking`) where a
        child that was not stopped meanwhile rests on its question. Where none does (the round that said it will ask
        was stopped, cut or failed, or its child was stopped or closed after it asked), nothing is asked: each child
        that rested and was stopped is written stopped or closed (the parent is told as of any ending), the others
        go on in this stretch, unannounced and unwritten, and so does the parent; a pause asked is left to the
        parent's safe point to take. Called by the parent, without `lock` held."""
        with self.lock:
            if not self.suspending:
                return
            while any(self._busy(child) for child in self.children.values()) and not self.context.stopping:
                self.lock.wait(SLICE)
            self.context.check()
            askers = {child.id for child in self.children.values()
                      if isinstance(child.rested, Ask) and not child.stop_asked}
            if askers:
                self._askers = askers
                raise Asking()
            if self.context.pause_asked():
                return
            self.suspending = False
            resting = [child for child in self.children.values() if child.rested is not None]
        for child in resting:
            if child.stop_asked:
                self._ended_at_rest(child, Cancel())
            else:
                self._go_on(child)

    @staticmethod
    def _busy(child: _Child) -> bool:
        """Whether the child's thread runs and has not come to rest."""
        return child.thread is not None and child.thread.is_alive() and child.rested is None

    def _go_on(self, child: _Child) -> None:
        """A child that rested at its safe point as nothing was asked goes on in this stretch, in a fresh loop of its
        own, as after an answer (`_again`)."""
        with self.lock:
            self._bank(child.id)
            child.context = Child(self, child, self._record(child.record or {}))
            child.rested, child.finishing = None, False
            thread = child.thread = threading.Thread(target=self._work, args=(child,), name='TureenSubagent',
                                                     daemon=True)
        thread.start()

    def _read_result(self, name: str, content: Any) -> None:
        """What a parent's `wait_agent` result told it (each ending it gave), or what its `close_agent` result
        closed, read back from the log."""
        try:
            found = json.loads(content) if isinstance(content, str) else None
        except ValueError:
            return  # an error's words: nothing was given nor closed
        if not isinstance(found, dict):
            return
        for given in found.get('agents') or () if name == WAIT else (found,):
            child = self.children.get(given.get('agent')) if isinstance(given, dict) else None
            if child is None:
                continue
            if name == CLOSE and given.get('state') == CLOSED:
                child.state, child.told = CLOSED, True
            elif name == WAIT and given.get('state') == child.state and child.state in ENDINGS:
                child.told = True

    def _record(self, ours: dict) -> dict:
        """A child's record: the parent's, with the child's target and tools."""
        return {**self.context.request, 'target': ours.get('target'), 'tools': list(ours.get('tools') or ())}

    def _named(self, one: Any) -> Optional[_Child]:
        return next((child for child in self.children.values() if one in (child.id, child.name)), None)

    def _unknown(self, one: Any) -> ToolResult:
        if not self.children:
            return ToolResult(error='No sub-agent has been started in this run.')
        return ToolResult(error=f'No sub-agent of this run is named {one}. Its sub-agents are: '
                                f'{", ".join(child.name for child in self.children.values())}.')

    def _working(self) -> int:
        return sum(1 for child in self.children.values() if child.state == WORKING)

    # Starting one.

    def most(self) -> int:
        found = policy.setting_of(dict(self.context.settings), self.context.profile, AGENTS_AT_ONCE)
        return found if isinstance(found, int) and not isinstance(found, bool) and found >= 1 else 3

    @staticmethod
    def _too_many(working: int, then: str) -> ToolResult:
        agents = 'sub-agent is' if working == 1 else 'sub-agents are'
        return ToolResult(error=f'{working} {agents} working, the most this run allows at once. Wait for one to end '
                                f'with wait_agent, then {then}.')

    def spawn(self, args: dict, ctx: ToolContext, host: dict, model: str) -> ToolResult:
        """Start a child on `args['task']` with the model the policy checked (`host`, `model`): its id and name, or why
        not in words."""
        self.start_again()  # its count is of children that run
        named = args.get('tools')
        names = list(dict.fromkeys(named)) if named is not None else list(self.parent_tools)
        lacking = [name for name in names if name not in self.parent_tools]
        if lacking:
            return ToolResult(error=f'{lacking[0]} is not among your tools, so a sub-agent cannot have it. Yours are: '
                                    f'{", ".join(self.parent_tools) or "none"}.')
        with self.lock:
            working = self._working()
            if working >= self.most():
                return self._too_many(working, 'start another')
            number = len(self.children) + 1
            taken = {name for child in self.children.values() for name in (child.name, child.id)}
            wanted = args.get('name')
            if isinstance(wanted, str) and wanted.strip() and wanted not in taken:
                name = wanted
            else:
                free = number
                while f'agent-{free}' in taken:
                    free += 1  # a name given before, or an id, took it: the next that is free
                name = f'agent-{free}'
            child_id = str(uuid.uuid4())
            target = rec.target(host['id'], model, host.get('name'), host.get('hostname'))
            ours = {'name': name, 'number': number, 'target': target, 'tools': names}
            child = _Child(child_id, name, number, ours, ctx.call_id, WORKING, ev.tureen_metadata(**{KEY: ours}))
            self.children[child_id] = child
        try:
            self.context.subagent(name, child_id, metadata=child.metadata, parent_tool_call_id=ctx.call_id)
            with owners.Owned(self.context, child_id).text(role='user') as message:
                message.write(args['task'])
        except BaseException:
            with self.lock:
                child.state = FAILED
            raise
        self._begin(child, self._record(ours), args['task'])
        return ToolResult(structured={'agent': child_id, 'name': name}, host=host['id'], model=model)

    def _begin(self, child: _Child, record: dict, task: str = '', resumed: bool = False) -> None:
        """Start the child's loop, just announced (again), on its thread."""
        context = Child(self, child, record, task, resumed)
        with self.lock:
            self._bank(child.id)
            child.context = context
            stopped = child.stop_asked
        # `runs/stopSubagent` stops it alone, whichever stretch of its loop runs then; given again each time it is
        # announced, as the engine forgets the hooks given before.
        self.context.on_cancel(lambda: self._stop(child), subagent=child.id)
        if stopped:
            context.stop()
        thread = child.thread = threading.Thread(target=self._work, args=(child,), name='TureenSubagent', daemon=True)
        thread.start()

    def _stop(self, child: _Child, closing: bool = False) -> None:
        """Stop the child alone (`runs/stopSubagent`, `close_agent`, the stretch's end): its loop is not started
        again."""
        with self.lock:
            child.stop_asked = True
            child.closing = child.closing or closing
            context = child.context
        if context is not None:
            context.stop()

    def _work(self, child: _Child) -> None:
        """The child's loop on its thread, again for as long as it goes on (`_again`), then its end written: failed
        where going on raised, and its state an ending whatever happens, so that a parent waiting is woken; or, where
        it came to rest as the stretch ends to wait (`_rest`), nothing written: `settle` writes it."""
        rested = False
        try:
            while True:
                context = child.context
                assert context is not None
                try:
                    outcome: Any = self.kind._stretch(context)
                except Suspend as suspended:
                    outcome = suspended
                except Stopped:
                    outcome = Cancel()
                except BaseException as exc:
                    log.exception('A sub-agent of run %s raised', self.context.task_id)
                    outcome = Fail(str(exc) or _('Error occurred.'))
                try:
                    if not self._again(child, context, outcome):
                        break
                except Exception as exc:
                    log.exception('A sub-agent of run %s could not go on', self.context.task_id)
                    with self.lock:
                        child.finishing = True
                    outcome = Fail(str(exc) or _('Error occurred.'))
                    break
            rested = self._rest(child, outcome)
            if rested:
                return
            if isinstance(outcome, (Suspend, Ask)):
                outcome = Cancel()  # stopped alone, or the run stopped, as it came to rest: it asks nothing
            try:
                self._ended(child, outcome)
            except Stopped:
                pass  # the engine takes nothing more: its own close of the run ends the sub-agent
            except Exception:
                # Not left to the engine, which would close it `suspended` and the next stretch start it again.
                log.exception('The end of a sub-agent of run %s could not be written', self.context.task_id)
                try:
                    self._ended(child, Fail(_('Error occurred.')))
                except Exception:
                    log.exception('Nor could its failure be written')
        finally:
            with self.lock:
                if not rested:
                    if child.state == WORKING:
                        child.state = STOPPED if child.context is not None and child.context.stopping else FAILED
                    child.finishing = False
                self.lock.notify_all()

    def _rest(self, child: _Child, outcome: Any) -> bool:
        """Whether the child came to rest as its stretch ends to wait: at its safe point (`Suspend`), or asking
        (`Ask`), whose interrupts `settle` makes the stretch's; kept for `gate` or `settle` to write, unless the run or
        the child was stopped meanwhile: then not (False), and `_work` writes its end now, stopped (or closed), its
        question if any left unasked and its waiting calls given their stopped result."""
        if not isinstance(outcome, (Suspend, Ask)):
            return False
        with self.lock:
            if self.context.stopping or child.stop_asked:
                return False
            child.rested = outcome
            if isinstance(outcome, Ask):
                self.suspending = True
            self.lock.notify_all()
            return True

    def _again(self, child: _Child, context: 'Child', outcome: Any) -> bool:
        """Whether the child's loop goes on, in a fresh stretch of its own, rather than end: after an interrupt
        (`send_input`), what it left open closed first and the reply that was cut marked; or after an answer given
        while a message waited for it. Else its end is to be written (`finishing`), for a `send_input` meanwhile to
        wait for."""
        with self.lock:
            cut = context.interrupted
            more = isinstance(outcome, Finish) and bool(child.inbox)
            if isinstance(outcome, (Suspend, Ask)) or self.context.stopping or child.stop_asked or not (cut or more):
                child.finishing = True
                return False
        if cut:
            try:
                with self.context.holding():
                    self.context.close_owned(child.id)
                    if context.unspoken:
                        self._unsaid(child)
            except Stopped:
                with self.lock:
                    child.finishing = True
                return False
        with self.lock:
            if child.stop_asked:
                child.finishing = True
                return False
            self._bank(child.id)
            child.context = Child(self, child, self._record(child.record or {}))
        return True

    def _unsaid(self, child: _Child) -> None:
        """A request cut as its model reasoned, before it said anything: an empty reply of the child's, ended
        stopped and marked `INTERRUPTED`, so that the reasoning is that reply's (`chat_run.context_of`: what a stretch
        thought before a reply began is that reply's) and is left out with it, never given to the child's next
        reply. Nothing it carried for its provider was written: a reply not given whole carries nothing."""
        message = owners.Owned(self.context, child.id).text()
        message.end(metadata=ev.tureen_metadata(status=STOPPED_REPLY, **{INTERRUPTED: True}))

    def _ended(self, child: _Child, outcome: Any) -> None:
        """Write the child's end as its loop's outcome says (see the module), under a short hold; once a stop of the
        run was asked, with none, for as long as the engine still takes what is written (the parent's answer being kept
        under the run's hold): `Stopped` once it does not, and its close of the run ends the sub-agent."""
        with ExitStack() as held:
            try:
                held.enter_context(self.context.holding())
            except Stopped:
                pass  # a stop was asked: written while the engine takes it, else `Stopped` again
            self._ending(child, outcome)

    def _ending(self, child: _Child, outcome: Any) -> None:
        context = self.context
        if isinstance(outcome, Suspend) and context.stopping:
            outcome = Cancel()  # a stop came as it waited: no sub-agent of a stopped run waits for the next stretch
        if not (isinstance(outcome, Suspend) and outcome.ids):
            context.close_owned(child.id)  # one that asked keeps its calls open for their answers
        self._kept(child)
        told = False
        if isinstance(outcome, Suspend):
            context.emit(ev.subagent_finished(child.id, ev.subagent_suspended(outcome.ids)))
            state, told = WORKING, child.told
        elif isinstance(outcome, Finish):
            text = ''.join(part.get('text', '') for artifact in outcome.artifacts
                           for part in artifact.get('parts', ()) if isinstance(part, dict))
            row = context.store_artifact(text.encode('utf-8'), 'text/plain', 'text')
            result = {'handle': row['name'], 'artifactUrl': artifact_url(row['id'])}
            context.emit(ev.subagent_finished(child.id, result=result, metadata=outcome.metadata or None))
            child.result, child.answer, state = result, text, ENDED
            child.figures = dict(((outcome.metadata or {}).get(ev.TUREEN)) or {})
        elif isinstance(outcome, (Cancel, Ask)) or (isinstance(outcome, Fail) and child.stop_asked):
            if child.closing:  # `close_agent` stopped it: the parent did it, and is not told
                context.emit(ev.subagent_error(child.id, _('Stopped'), CLOSED_CODE))
                child.error, state, told = None, CLOSED, True
            else:
                context.emit(ev.subagent_error(child.id, _('Stopped'), CANCELLED))
                child.error, state = None, STOPPED
        else:
            failure = outcome if isinstance(outcome, Fail) else Fail(_('Error occurred.'))
            context.emit(ev.subagent_error(child.id, failure.message, failure.code, metadata=failure.metadata))
            child.error, state = failure.message, FAILED
        with self.lock:
            child.state, child.told = state, told

    def _kept(self, child: _Child) -> None:
        """The messages sent to the child that it never took, written as its own before its end, so that a later
        stretch of it, or a `send_input` that starts it again, reads them."""
        for text in self.take(child.id):
            with owners.Owned(self.context, child.id).text(role='user') as message:
                message.write(text)

    def take(self, owner: Optional[str]) -> list:
        """The messages kept for the child `owner`, taken."""
        with self.lock:
            child = self.children.get(owner)
            if child is None or not child.inbox:
                return []
            taken, child.inbox = child.inbox, []
            return taken

    # Talking to one, closing one, listing them.

    def target_of(self, one: Any) -> Optional[tuple]:
        """(host id, model) of the child named `one`, or None for none."""
        with self.lock:
            child = self._named(one)
        target = (child.record or {}).get('target') if child is not None else None
        return (target.get('hostId'), target.get('model')) if isinstance(target, dict) else None

    def send(self, args: dict) -> ToolResult:
        """`send_input`: the message kept for a working child, which takes it at its next safe point (cut first with
        `interrupt`); one that has ended started again with it, if fewer than the most at once work; a closed one
        refused in words. The child's id, name and state."""
        self.start_again()
        restart = cut = None
        with self.lock:
            child = self._named(args.get('agent'))
            if child is None:
                return self._unknown(args.get('agent'))
            if child.rested is not None and not child.stop_asked and child.state == WORKING:
                # At rest while the run asks: kept, and written as its own before its suspended end, or taken as it
                # goes on.
                child.inbox.append(args['message'])
                return ToolResult(structured={'agent': child.id, 'name': child.name, 'state': WORKING,
                                              'note': RESTING_NOTE})
            until = time.monotonic() + STOP_WAIT_SECONDS
            while child.finishing and time.monotonic() < until and not self.suspending:
                self.lock.wait(SLICE)  # its end is being written: sent to once it has ended
            if child.state == CLOSED or child.closing:
                return ToolResult(error=f'Sub-agent {child.name} is closed: nothing more can be sent to it.')
            if child.finishing:
                return ToolResult(error=f'Sub-agent {child.name} is ending and did not take the message. Wait for it '
                                        'to end with wait_agent, then send it again.')
            # An ending the parent was not told of: this result names its answer's handle, as the telling would.
            handle = (child.result or {}).get('handle') if child.state == ENDED and not child.told else None
            if child.state == WORKING:
                child.inbox.append(args['message'])
                cut = child.context if args.get('interrupt') else None
            else:
                working = self._working()
                if working >= self.most():
                    return self._too_many(working, f'send to {child.name} again')
                child.inbox.append(args['message'])
                child.state, child.told, child.stop_asked, restart = WORKING, True, False, child
            found = {'agent': child.id, 'name': child.name, 'state': child.state}
            if handle:
                found['handle'] = handle
        if cut is not None:
            cut.cut()
        if restart is not None:
            try:
                self.context.subagent(restart.name, restart.id, metadata=restart.metadata,
                                      parent_tool_call_id=restart.call_id)
            except BaseException:
                with self.lock:
                    restart.state, restart.inbox = FAILED, []
                raise
            self._begin(restart, self._record(restart.record or {}))
        return ToolResult(structured=found)

    def close(self, args: dict) -> ToolResult:
        """`close_agent`: a working child stopped and its end written `closed`; one that had ended closed. Its id,
        name and state, `closed`; one closed already is no error."""
        self.start_again()
        with self.lock:
            child = self._named(args.get('agent'))
            if child is None:
                return self._unknown(args.get('agent'))
            working = child.state == WORKING or child.finishing
            if not working:
                child.state, child.told, child.inbox = CLOSED, True, []
        state = CLOSED
        if working:
            self._stop(child, closing=True)
            thread = child.thread
            if thread is not None:
                thread.join(STOP_WAIT_SECONDS)
            with self.lock:
                if thread is None or not thread.is_alive():
                    child.state, child.told = CLOSED, True
                state = child.state  # one that has not ended yet is still working: its end is written `closed`
        return ToolResult(structured={'agent': child.id, 'name': child.name, 'state': state})

    def listed(self) -> ToolResult:
        """`list_agents`: each child's id, name, state and turns."""
        from .loop import turns  # late: the loop imports this module
        self.start_again()
        with self.lock:
            states = [(child, child.state) for child in self.children.values()]
        return ToolResult(structured={'agents': [{'agent': child.id, 'name': child.name, 'state': state,
                                                  'turns': turns(self.context, owner=child.id)}
                                                 for child, state in states]})

    # Telling the parent, and waiting with it.

    def tell(self) -> list:
        """A `user` text message of the parent's own for each child that ended and was not told of, marked `TOLD`
        with its id: what was written, in order."""
        with self.lock:
            due = [child for child in self.children.values() if child.state in ENDINGS and not child.told]
            for child in due:
                child.told = True
        made = []
        for child in due:
            words = self._words(child)
            with self.context.text(role='user', metadata=ev.tureen_metadata(**{TOLD: child.id})) as message:
                message.write(words)
            made.append(words)
        return made

    def _words(self, child: _Child) -> str:
        if child.state == ENDED:
            words = ENDED_WORDS.format(name=child.name, handle=(child.result or {}).get('handle'))
            said = note(child.figures)
            return f'{words} {said}' if said else words
        if child.state == FAILED:
            return FAILED_WORDS.format(name=child.name, error=(child.error or 'no reason given').rstrip('.'))
        return STOPPED_WORDS.format(name=child.name)

    def wait_for_any(self) -> bool:
        """The parent answered with no call (decision 30): while a child works, wait until one ends, a message comes
        for the run (taken, `RunContext.steering`), a pause is asked, an agent asks or the run is stopped. True for
        the parent to go round (to its safe point, to be told and asked again); False when no child works and every
        ending was told, and the run may end."""
        with self.lock:
            if not self._working() and not any(child.state in ENDINGS and not child.told
                                               for child in self.children.values()):
                return False
        while True:
            with self.lock:
                if any(child.state in ENDINGS and not child.told for child in self.children.values()):
                    return True
                if not self._working():
                    return False
                if self.context.stopping or self.context.pause_asked() or self.suspending:
                    return True
                self.lock.wait(SLICE)
            if self.context.steering():
                return True

    # Waiting.

    def wait(self, args: dict, cancel: Any) -> ToolResult:
        """`wait_agent`: until one of the children named that was working as the wait began has ended, the seconds
        have passed, or the stretch must end (a stop, a pause asked, an agent's question); each one's state as it is
        then. With none of them working as it begins, at once. A wait that comes back with none of those it waited for ended is marked
        `waiting` in its facts (`tools.types.only_waited`): no move for the stuck check, and not counted. Each ending
        it gives is one the parent is not told of again."""
        self.start_again()  # a call taken up after an answer waits on children that run
        with self.lock:
            every = list(self.children.values())
            if not every:
                return ToolResult(error='No sub-agent has been started in this run.')
            named = args.get('agents')
            chosen: list = []
            for one in named if named is not None else [child.id for child in every]:
                found = self._named(one)
                if found is None:
                    return self._unknown(one)
                if found not in chosen:
                    chosen.append(found)
            awaited = [child for child in chosen if child.state == WORKING]
            until = time.monotonic() + (args.get('seconds') or SECONDS)
            while awaited and all(child.state == WORKING for child in awaited):
                left = until - time.monotonic()
                if left <= 0 or (cancel is not None and cancel.is_cancelled()) or self.context.stopping \
                        or self.context.pause_asked() or self.suspending:
                    break
                self.lock.wait(min(SLICE, left))
            states = [(child, child.state) for child in chosen]
            for child, state in states:
                if state in ENDINGS:
                    child.told = True
            nothing = bool(awaited) and all(child.state == WORKING for child in awaited)
        return ToolResult(structured={'agents': self._shown([self._state(child, state) for child, state in states])},
                          facts={WAITING: True} if nothing else None)

    def _state(self, child: _Child, state: str) -> dict:
        from .loop import turns  # late: the loop imports this module
        found: dict = {'agent': child.id, 'name': child.name, 'state': state,
                       'turns': turns(self.context, owner=child.id)}
        if state == ENDED and child.result is not None:
            found['answer'] = self._answer(child)
            found['handle'] = child.result.get('handle')
            said = note(child.figures)
            if said:
                found['note'] = said
        elif state == FAILED and child.error:
            found['error'] = child.error  # a stopped one's state says it all: no translated word goes to the model
        return found

    def _answer(self, child: _Child) -> str:
        """A child's answer: as it ended in this stretch, else read from its text."""
        if child.answer is None:
            handle = (child.result or {}).get('handle')
            try:
                row = self.context.artifact_named(handle) if isinstance(handle, str) else None
                child.answer = self.context.read_artifact(row['id'])[0].decode('utf-8') if row else ''
            except (KeyError, UnicodeDecodeError):
                child.answer = ''
        return child.answer

    @staticmethod
    def _shown(states: list) -> list:
        """Each answer cut at `SHOWN` characters, marked with its handle; then cut further, evenly, until the whole
        fits `CONTENT_BYTES`."""
        whole = {id(found): found.get('answer') for found in states}

        def cut(most: int) -> list:
            made = []
            for found in states:
                text = whole[id(found)]
                if isinstance(text, str) and len(text) > most:
                    found = dict(found, answer=text[:most] + f'\n… (cut here; the whole answer is {found["handle"]})')
                made.append(found)
            return made
        most = SHOWN
        made = cut(most)
        while most > 0 and len(json.dumps({'agents': made}, ensure_ascii=False, separators=(',', ':'))
                               .encode('utf-8')) > CONTENT_BYTES:
            most = most * 3 // 4
            made = cut(most)
        return made

    # What was spent.

    def spend(self, owner: Optional[str], usage=None, metadata=None) -> None:
        """What the agent `owner`'s loop says it spent so far (each loop says its own sum, `RunContext.spent`); the
        engine is told the sum over every agent, with what each earlier loop of a child in this stretch ended with
        (`_bank`)."""
        with self.lock:  # told under the lock, so that two agents' sums reach the engine in the order made
            self._spent[owner] = (usage, metadata)
            told = [*self._banked, *self._spent.values()]
            parent = self._spent.get(None, (None, None))[1]

            def figures():
                ours = dict(((_value(parent) or {}).get(ev.TUREEN) or {}))
                cost = ev.add_costs(*(_cost(metadata) for _usage, metadata in told))
                if cost is not None:
                    ours['cost'] = cost
                return ev.tureen_metadata(**ours) if ours else None
            self.context.spent(ev.add_usage(*(usage for usage, _metadata in told)), figures)

    def _bank(self, owner: str) -> None:
        """A child's loop is followed by another of the same child in this stretch (an interrupt, a message after its
        answer, a start again): what the one before said it spent is kept, for the next starts from nothing. Called
        with `lock` held."""
        if owner in self._spent:
            self._banked.append(self._spent.pop(owner))

    def _children_spent(self) -> tuple:
        with self.lock:
            told = [*self._banked, *(value for owner, value in self._spent.items() if owner is not None)]
        return [usage for usage, _metadata in told], [_cost(metadata) for _usage, metadata in told]

    # The stretch's end.

    def settle(self, outcome: Any, waiting: bool) -> Any:
        """Bring every working child to its end before the stretch's: to its next safe point when the stretch ends to
        wait (`waiting`: a pause, or a question, the parent's `Ask` or none where a child asked), else
        stopped (the run ends: a limit nobody raised, a stuck loop, a full context, a failure, a stop); join each
        thread; write each child that came to rest (one stopped or closed at rest, stopped or closed, asking nothing),
        and, where the run ends, stop each that was working and was not started again (`_close_unstarted`). Then the
        stretch's outcome: where it ends to wait, one `Ask` of every question open (`_merged`), each given its full
        time to answer from now and any pause dropped; or `outcome` where none is (None for a pause, which the engine
        writes); else `outcome` with what the children spent added (a finish, a failure, a stop)."""
        with self.lock:
            working = [child for child in self.children.values() if child.thread is not None
                       and child.thread.is_alive()]
            if waiting:
                self.suspending = True
                self.lock.notify_all()
        for child in working:
            if not waiting:
                self._stop(child)
        for child in working:
            began = time.monotonic()
            while child.thread is not None and child.thread.is_alive():
                child.thread.join(SLICE)
                if self.context.stopping and time.monotonic() - began > STOP_WAIT_SECONDS:
                    log.warning('A sub-agent of run %s took no notice of its stop; its thread is left to end by itself',
                                self.context.task_id)
                    break
        asked = list(outcome.interrupts) if waiting and isinstance(outcome, Ask) else []
        with self.lock:
            rested = [child for child in self.children.values() if child.rested is not None]
            # Those `gate` decided the stretch asks for; else each that rests on its question and was not stopped.
            askers = self._askers if self._askers is not None else {
                child.id for child in rested if isinstance(child.rested, Ask) and not child.stop_asked}
        if waiting:
            for child in rested:
                if isinstance(child.rested, Ask) and child.id in askers:
                    asked += child.rested.interrupts
        merged, ids = self._merged(asked)
        for child in rested:
            found = child.rested
            if not waiting or (child.stop_asked and child.id not in askers):
                found = Cancel()  # stopped or closed at rest: it asks nothing, its waiting calls are stopped
            elif isinstance(found, Ask):
                found = Suspend(dict.fromkeys(ids[item['id']] for item in found.interrupts))
            self._ended_at_rest(child, found)
        if not waiting:
            self._close_unstarted()
        if waiting:
            # A question and a pause never go out together: the pause is dropped where a question is open, as a run
            # of one agent drops a pause that meets its own question. Each question's time to answer runs from here.
            merged = [self.context.restamped(item) for item in merged]
            return self.context.ask(merged) if merged else outcome
        if isinstance(outcome, (Finish, Fail, Cancel)) and (outcome.usage is not None or outcome.metadata is not None):
            usages, costs = self._children_spent()
            outcome.usage = ev.add_usage(outcome.usage, *usages)
            ours = dict((outcome.metadata or {}).get(ev.TUREEN) or {})
            cost = ev.add_costs(ours.get('cost'), *costs)
            if cost is not None:
                ours['cost'] = cost
            outcome.metadata = {**(outcome.metadata or {}), ev.TUREEN: ours} if ours else outcome.metadata
        return outcome

    def _ended_at_rest(self, child: _Child, outcome: Any) -> None:
        """Write the end of a child that came to rest (`_rest`), as its stretch's end says: suspended, with the ids of
        the interrupts it waits on where it asked, or stopped."""
        try:
            self._ended(child, outcome)
        except Stopped:
            pass  # the engine takes nothing more: its own close of the run ends the sub-agent
        except Exception:
            log.exception('The end of a sub-agent of run %s could not be written', self.context.task_id)
        finally:
            with self.lock:
                child.rested, child.finishing = None, False
                self.lock.notify_all()

    def _close_unstarted(self) -> None:
        """The run ends before the children that were working were started again in this stretch (its first agent's
        taking up ended it, or failed): each is announced again, its calls that waited on the stretch before's
        questions refused (`Executor.close_waiting`), and stopped, so that none is left suspended in a run that will
        not go on: written on after a stop was asked for as long as the engine takes it (the parent's answer kept
        under the run's hold); once it takes nothing more, they are left as the log has them."""
        with self.lock:
            due = [child for child in self.children.values() if child.state == WORKING and child.thread is None]
        for child in due:
            try:
                with ExitStack() as held:
                    try:
                        held.enter_context(self.context.holding())
                    except Stopped:
                        pass  # a stop was asked: written while the engine takes it (the parent's hold), as `_ended`
                    self.context.subagent(child.name, child.id, metadata=child.metadata,
                                          parent_tool_call_id=child.call_id)
                    self.kind.app.executor.close_waiting(owners.Owned(self.context, child.id, child.name), child.id)
                    self.context.emit(ev.subagent_error(child.id, _('Stopped'), CANCELLED))
            except Stopped:
                return
            except Exception:
                log.exception('A sub-agent of run %s could not be stopped as the run ended', self.context.task_id)
            with self.lock:
                child.state = STOPPED

    @staticmethod
    def _merged(items: list) -> tuple:
        """The interrupts of a stretch's end, in order, with one for each limit of the run that more than one agent
        reached (its key and path; `Executor._limit`): the first kept, naming every agent's calls waiting on it.
        (the interrupts, each given interrupt's id to the id it is asked under)."""
        made: list = []
        ids: dict = {}
        firsts: dict = {}  # (key, path): the index in `made` of a limit's interrupt
        for item in items:
            ours = (item.get('metadata') or {}).get(ev.TUREEN) or {}
            limit = ours.get('limit') if item.get('reason') == ev.LIMIT else None
            if isinstance(limit, dict):
                key = (limit.get('key'), limit.get('path'))
                if key in firsts:
                    first = made[firsts[key]]
                    kept = first['metadata'][ev.TUREEN]
                    calls = list(dict.fromkeys([*(kept.get('calls') or ()), *(ours.get('calls') or ())]))
                    made[firsts[key]] = {**first,
                                         'metadata': {**first['metadata'], ev.TUREEN: {**kept, 'calls': calls}}}
                    ids[item['id']] = first['id']
                    continue
                firsts[key] = len(made)
            made.append(item)
            ids[item['id']] = item['id']
        return made, ids


def words(child: bool, folders: bool) -> str:
    """The words of this part in an agent's system prompt: a child's (`CHILD`) or a parent's (`PARENT`), each with
    those for a run that works in folders (`folders`) after it."""
    said, more = (CHILD, CHILD_FOLDERS) if child else (PARENT, PARENT_FOLDERS)
    return f'{said} {more}' if folders else said


def delegates(record: dict) -> bool:
    """Whether a run's record switches on a tool of this part."""
    return any(name in NAMES for name in record.get('tools') or ())


__all__ = ['Agents', 'Asking', 'CHILD', 'CHILD_FOLDERS', 'CLOSE', 'Child', 'CloseAgent', 'ENDED_WORDS', 'FAILED_WORDS',
           'KEY', 'LIST', 'ListAgents', 'NAMES', 'PARENT', 'PARENT_FOLDERS', 'Parent', 'SEND', 'SPAWN', 'STOPPED_WORDS',
           'SendInput', 'SpawnAgent', 'Suspend', 'TOLD', 'WAIT', 'WaitAgent', 'agent_tools', 'delegates', 'placeholder',
           'words']
