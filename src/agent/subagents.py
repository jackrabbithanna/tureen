"""A sub-agent in an agent's run (step 10, WP-257): `spawn_agent` starts another agent of the run on a task of its own,
and `wait_agent` waits for one to end. No widgets.

**The tools are the loop's own.** A tool cannot reach its run (`tools.types.ToolContext` has no `RunContext`), so the
two are registered as placeholders under the source `agents` (`tools.registry.AGENTS`, listed only for an agent's run,
`agent.presets.listed(agents=True)`, never a recipe's, never offered to an outside MCP client), and each stretch of a
run that has them on, the loop puts the live ones, made around this module's `Agents`, in their place
(`ToolSet.putting`). So a call of either is written, checked, asked about, counted and answered by the executor as any
tool's. A call that reaches a placeholder (`tureen tools call`) ends in words. `spawn_agent` is of the class `read`, or
`paid` where the child's host is paid, its host and model checked by the policy as `generate_text`'s are; `wait_agent` is
of the class `read`. Each counts toward Maximum tool calls as any call the policy let run, as `find_tools` does, but
for a wait that came back with nothing it waited for.

**A wait** waits for those of the children it names (every one, by default) that were working as it began: until one
of them ends, its seconds pass, the run is stopped or a pause is asked; with none of them working, it answers at once.
Its result gives each one's state (`working`, `ended`, `failed`, `stopped`), its turns, and for one that ended its
answer (cut to fit) and handle, with a `note` in the model's words where it ended at a limit nobody raised, stuck or
with its context full; a failure's own words as `error`; a stopped one nothing more. A wait that came back with none of
those it waited for ended is marked `waiting` in its result's facts (`tools.types.WAITING`): it is no move of the
model's for the stuck check (`agent.stuck`), and is not counted toward Maximum tool calls (`Executor._fold`), so that a
model that waits in short slices is neither stopped as stuck nor spends its calls. A wait that gave an ending, or had
nothing to wait for, is a move and a call as any.

**`Agents`** is made as the parent's stretch starts (`AgentKind.run`) and holds the run's sub-agents for that stretch.
It reads the log for them: each is announced with `SUBAGENT_STARTED`, its record under Tureen's key (`KEY`: name,
number, target, tools) and `parentToolCallId` the spawn's call; its state is its last end. Each that was working when
the stretch before ended (finished `suspended`) is announced again under its id, first in the stretch, and goes on.
Nothing is kept between stretches that the log does not hold, so a new engine on the same store goes on the same way.

**A child** is the same loop (`AgentKind._stretch`) on a thread of its own, handed a `Child`: the run's context as the
child writes through it (`agent.owner.Owned`, its owner the child's `subagentRunId`), its record the parent's with its
own target and tools, never the tools of this part, whatever its record names (no children of children). Its first
message is its task, a `user` text message of its own; its turns are its own steps. It takes no message sent to the run
and never takes a pause; it has nobody to ask (`tools.executor.can_ask`): a call that would be asked about is refused in
words its model reads, a server's question is declined, the host's search is offered only where the run's permit says
so already. A limit nobody raised, a stuck loop, a full context end it as they end a run. Its end is the sub-agent's:
`SUBAGENT_FINISHED` with its answer stored as a text of the run (`text#n`, `result.handle`) and its figures, or
`SUBAGENT_ERROR` with its code (`cancelled` for one stopped, by `runs/stopSubagent` or the timeline's Stop). The run
goes on either way.

**A stretch's end.** Every child's thread is joined before the outcome reaches the engine, so every event of a child is
written before the stretch's closing event. At a pause or a question each working child comes to its next safe point
and is closed `suspended`; at the parent's answer, a failure or a stop each is stopped and written `SUBAGENT_ERROR`
`cancelled`. A stop of the run that comes while the parent's answer is kept (the run's hold) finds the children's ends
still written, as long as the engine takes them; once it takes nothing, its own close of the run ends each. A child's end
that cannot be written for any other reason (its answer's file) is written as a failure, never left to the engine, which
would close it `suspended` for the next stretch to start again. **The parent's reply with no call while a child works ends the run here:** each working child is stopped
first. WP-258 replaces this with a run that waits for its agents.

**What the stretch spent** is the sum of what each agent said it had (`RunContext.spent` replaces the figure each time):
kept here by agent, told to the engine as the sum, and added to the parent's outcome.

**Known limits, for WP-259.** Maximum tool calls and the cost budget are counted from the log: the calls being settled at
the same time by other agents are not yet there, so the limits may be passed by the calls in flight in other agents. A
reply that calls `wait_agent` beside a call that is asked about puts its question only once the wait has answered.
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

SPAWN, WAIT = 'spawn_agent', 'wait_agent'
# The tools of this part: never in a child's set.
NAMES = (SPAWN, WAIT)
# The key under Tureen's metadata of a sub-agent's `SUBAGENT_STARTED` that holds its record.
KEY = 'agent'
# A sub-agent's state, as `wait_agent` gives it.
WORKING, ENDED, FAILED, STOPPED = 'working', 'ended', 'failed', 'stopped'
# How long `wait_agent` waits by default, and at most.
SECONDS, MOST_SECONDS = 60, 600
# How often a wait looks for a pause asked or a stop.
SLICE = 0.25
# How long a stretch's end waits for a child that was told to stop.
STOP_WAIT_SECONDS = 10.0
# The code of a sub-agent stopped (`SUBAGENT_ERROR`).
CANCELLED = 'cancelled'

# The words for a child, after the rules of the system prompt (proposed by WP-257; the user reads them at the stop).
CHILD = ('You are a sub-agent: another agent of this run started you for the task below, and reads only your last '
         'answer. Do that task and no more. When you are done, answer in plain text with what you found or did. You '
         'cannot ask the user anything: a call that would need the user\'s approval is refused.')
# The words for a parent offered `spawn_agent`, after the rules (proposed by WP-257; the user reads them at the stop).
PARENT = ('Sub-agents: spawn_agent starts another agent on a task of its own and answers at once, and the sub-agent '
          'works while you go on. wait_agent waits for one to end and gives you its answer. Delegate sparingly: start '
          'a sub-agent only for a part of the work that stands by itself and that its task describes whole, since it '
          'sees nothing of this conversation. Do the rest yourself. A sub-agent cannot start others.')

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
    next stretch."""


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


def agent_tools() -> list:
    """The placeholders, to register under `tools.registry.AGENTS`."""
    return [SpawnAgent(), WaitAgent()]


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


class Child(owners.Owned):
    """The run's context as one child writes through it and reads its stretch (see the module)."""

    def __init__(self, agents: 'Agents', child: _Child, record: dict, task: str = ''):
        super().__init__(agents.context, child.id)
        self.agents = agents
        self.request = record
        self.message = {'parts': [{'text': task}]}
        self.first = False
        self.resume: list = []
        self.stopped = False
        self._hooks: list = []
        self._lock = threading.Lock()

    def steering(self) -> list:
        return []  # the person's messages are the parent's

    def asked(self) -> list:
        return []

    @property
    def stopping(self) -> bool:
        return self.stopped or self.context.stopping

    def check(self):
        self.context.check()
        if self.stopped:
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
        with self._lock:
            self._hooks.append(hook)
            stopped = self.stopped
        self.context.on_cancel(hook, subagent=self.owner)
        if stopped:
            _call(hook)

    def stop(self):
        """Stop this child alone: its stop flag, then every hook it gave."""
        with self._lock:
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
    engine the sum."""

    def __init__(self, agents: 'Agents'):
        super().__init__(agents.context, None)
        self.agents = agents

    def spent(self, usage=None, metadata=None):
        self.agents.spend(None, usage, metadata)

    def safe_point(self):
        """The run's: a pause taken here is the children's to wait for too, at once, so that none of them goes past
        its own safe point between the two."""
        with self.agents.lock:
            try:
                self.context.safe_point()
            except Paused:
                self.agents.suspending = True
                self.agents.lock.notify_all()
                raise


class Agents:
    """A run's sub-agents in one stretch of its parent (see the module). `kind` is the loop (`AgentKind`), `context`
    the stretch's `RunContext`."""

    def __init__(self, kind, context):
        self.kind, self.context = kind, context
        self.parent = Parent(self)
        self.lock = threading.Condition()
        self.children: dict = {}  # id -> _Child, in the order they were started
        self.suspending = False
        self.parent_tools: list = []  # the parent's tools switched on, those of this part left out
        self._spent: dict = {}  # owner -> (usage, metadata), what each agent said last

    # The tools.

    def tools(self) -> list:
        return [SpawnAgent(self.kind.app, self.kind.settings, self), WaitAgent(self)]

    def offered(self, names) -> None:
        """The parent's tools switched on in this stretch: what a child's `tools` may name."""
        self.parent_tools = [name for name in names if name not in NAMES]

    # What the log holds.

    def resume(self) -> None:
        """Read the run's sub-agents from the log, and start again under its id each that was working when the
        stretch before ended."""
        for _sequence, event in self.context.history():
            kind = event['type']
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
                    found.state = FAILED  # announced again: its end follows, or the run failed
            elif kind in (ev.SUBAGENT_FINISHED, ev.SUBAGENT_ERROR) and event['subagentRunId'] in self.children:
                child = self.children[event['subagentRunId']]
                if kind == ev.SUBAGENT_ERROR:
                    child.state = STOPPED if event.get('code') == CANCELLED else FAILED
                    child.error = event.get('message') if child.state == FAILED else None
                elif (event.get('outcome') or {}).get('type') == 'suspended':
                    child.state = WORKING
                else:
                    child.state, child.result = ENDED, event.get('result')
                    child.figures = dict(((event.get('metadata') or {}).get(ev.TUREEN)) or {})
        for child in [child for child in self.children.values() if child.state == WORKING]:
            record = self._record(child.record or {})
            self.context.subagent(child.name, child.id, metadata=child.metadata, parent_tool_call_id=child.call_id)
            self._begin(child, record)

    def _record(self, ours: dict) -> dict:
        """A child's record: the parent's, with the child's target and tools."""
        return {**self.context.request, 'target': ours.get('target'), 'tools': list(ours.get('tools') or ())}

    # Starting one.

    def most(self) -> int:
        found = policy.setting_of(dict(self.context.settings), self.context.profile, AGENTS_AT_ONCE)
        return found if isinstance(found, int) and not isinstance(found, bool) and found >= 1 else 3

    def spawn(self, args: dict, ctx: ToolContext, host: dict, model: str) -> ToolResult:
        """Start a child on `args['task']` with the model the policy checked (`host`, `model`): its id and name, or why
        not in words."""
        named = args.get('tools')
        names = list(dict.fromkeys(named)) if named is not None else list(self.parent_tools)
        lacking = [name for name in names if name not in self.parent_tools]
        if lacking:
            return ToolResult(error=f'{lacking[0]} is not among your tools, so a sub-agent cannot have it. Yours are: '
                                    f'{", ".join(self.parent_tools) or "none"}.')
        with self.lock:
            working = sum(1 for child in self.children.values() if child.state == WORKING)
            if working >= self.most():
                agents = 'sub-agent is' if working == 1 else 'sub-agents are'
                return ToolResult(error=f'{working} {agents} working, the most this run allows at once. Wait for one '
                                        'to end with wait_agent, then start another.')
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

    def _begin(self, child: _Child, record: dict, task: str = '') -> None:
        context = child.context = Child(self, child, record, task)
        self.context.on_cancel(context.stop, subagent=child.id)  # `runs/stopSubagent` stops it alone
        thread = child.thread = threading.Thread(target=self._work, args=(child,), name='TureenSubagent', daemon=True)
        thread.start()

    def _work(self, child: _Child) -> None:
        """The child's loop on its thread, then its end written."""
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
            self._ended(child, outcome)
        except Stopped:
            pass  # the engine takes nothing more: its own close of the run ends the sub-agent
        except Exception:
            # Not left to the engine, which would close it `suspended` and the next stretch start it again: failed.
            log.exception('The end of a sub-agent of run %s could not be written', self.context.task_id)
            try:
                self._ended(child, Fail(_('Error occurred.')))
            except Exception:
                log.exception('Nor could its failure be written')
        finally:
            with self.lock:
                if child.state == WORKING:
                    child.state = STOPPED if context.stopping else FAILED
                self.lock.notify_all()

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
        context.close_owned(child.id)
        if isinstance(outcome, Suspend):
            context.emit(ev.subagent_finished(child.id, ev.subagent_suspended()))
            state = WORKING
        elif isinstance(outcome, Finish):
            text = ''.join(part.get('text', '') for artifact in outcome.artifacts
                           for part in artifact.get('parts', ()) if isinstance(part, dict))
            row = context.store_artifact(text.encode('utf-8'), 'text/plain', 'text')
            result = {'handle': row['name'], 'artifactUrl': artifact_url(row['id'])}
            context.emit(ev.subagent_finished(child.id, result=result, metadata=outcome.metadata or None))
            child.result, child.answer, state = result, text, ENDED
            child.figures = dict(((outcome.metadata or {}).get(ev.TUREEN)) or {})
        elif isinstance(outcome, (Cancel, Ask)) or (isinstance(outcome, Fail) and child.context is not None
                                                     and child.context.stopped):
            context.emit(ev.subagent_error(child.id, _('Stopped'), CANCELLED))
            child.error, state = None, STOPPED
        else:
            failure = outcome if isinstance(outcome, Fail) else Fail(_('Error occurred.'))
            context.emit(ev.subagent_error(child.id, failure.message, failure.code, metadata=failure.metadata))
            child.error, state = failure.message, FAILED
        with self.lock:
            child.state = state

    # Waiting.

    def wait(self, args: dict, cancel: Any) -> ToolResult:
        """`wait_agent`: until one of the children named that was working as the wait began has ended, the seconds
        have passed, or the stretch must end (a stop, a pause asked); each one's state as it is then. With none of
        them working as it begins, at once. A wait that comes back with none of those it waited for ended is marked
        `waiting` in its facts (`tools.types.only_waited`): no move for the stuck check, and not counted."""
        with self.lock:
            every = list(self.children.values())
            if not every:
                return ToolResult(error='No sub-agent has been started in this run.')
            named = args.get('agents')
            chosen: list = []
            for one in named if named is not None else [child.id for child in every]:
                found = next((child for child in every if one in (child.id, child.name)), None)
                if found is None:
                    return ToolResult(error=f'No sub-agent of this run is named {one}. Its sub-agents are: '
                                            f'{", ".join(child.name for child in every)}.')
                if found not in chosen:
                    chosen.append(found)
            awaited = [child for child in chosen if child.state == WORKING]
            until = time.monotonic() + (args.get('seconds') or SECONDS)
            while awaited and all(child.state == WORKING for child in awaited):
                left = until - time.monotonic()
                if left <= 0 or (cancel is not None and cancel.is_cancelled()) or self.context.stopping \
                        or self.context.pause_asked():
                    break
                self.lock.wait(min(SLICE, left))
            states = [(child, child.state) for child in chosen]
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
        """What the agent `owner` says it spent so far in the stretch; the engine is told the sum."""
        with self.lock:  # told under the lock, so that two agents' sums reach the engine in the order made
            self._spent[owner] = (usage, metadata)
            told = dict(self._spent)
            parent = told.get(None, (None, None))[1]

            def figures():
                ours = dict(((_value(parent) or {}).get(ev.TUREEN) or {}))
                cost = ev.add_costs(*(_cost(metadata) for _usage, metadata in told.values()))
                if cost is not None:
                    ours['cost'] = cost
                return ev.tureen_metadata(**ours) if ours else None
            self.context.spent(ev.add_usage(*(usage for usage, _metadata in told.values())), figures)

    def _children_spent(self) -> tuple:
        with self.lock:
            told = [value for owner, value in self._spent.items() if owner is not None]
        return [usage for usage, _metadata in told], [_cost(metadata) for _usage, metadata in told]

    # The stretch's end.

    def settle(self, outcome: Any, waiting: bool) -> Any:
        """Bring every working child to its end before the stretch's: to its next safe point when the stretch ends to
        wait (`waiting`: a pause, a question), else stopped; join each thread; then `outcome` with what the children
        spent added (a finish, a failure, a stop)."""
        with self.lock:
            working = [child for child in self.children.values() if child.thread is not None
                       and child.thread.is_alive()]
            if waiting:
                self.suspending = True
                self.lock.notify_all()
        for child in working:
            if not waiting and child.context is not None:
                child.context.stop()
        for child in working:
            began = time.monotonic()
            while child.thread is not None and child.thread.is_alive():
                child.thread.join(SLICE)
                if self.context.stopping and time.monotonic() - began > STOP_WAIT_SECONDS:
                    log.warning('A sub-agent of run %s took no notice of its stop; its thread is left to end by itself',
                                self.context.task_id)
                    break
        if isinstance(outcome, (Finish, Fail, Cancel)) and (outcome.usage is not None or outcome.metadata is not None):
            usages, costs = self._children_spent()
            outcome.usage = ev.add_usage(outcome.usage, *usages)
            ours = dict((outcome.metadata or {}).get(ev.TUREEN) or {})
            cost = ev.add_costs(ours.get('cost'), *costs)
            if cost is not None:
                ours['cost'] = cost
            outcome.metadata = {**(outcome.metadata or {}), ev.TUREEN: ours} if ours else outcome.metadata
        return outcome


def delegates(record: dict) -> bool:
    """Whether a run's record switches on a tool of this part."""
    return any(name in NAMES for name in record.get('tools') or ())


__all__ = ['Agents', 'CHILD', 'Child', 'KEY', 'NAMES', 'PARENT', 'Parent', 'SPAWN', 'SpawnAgent', 'Suspend', 'WAIT',
           'WaitAgent', 'agent_tools', 'delegates', 'placeholder']
