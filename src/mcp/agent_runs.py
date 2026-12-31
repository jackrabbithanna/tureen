"""A saved agent's run as a tool of Tureen's MCP server (step 16, WP-359): `run_agent`, `wait_agent_run` and
`stop_agent_run`, by which an outside client gives a task to an agent the person allowed and gets its answer. No widgets.

**What is offered.** Only the saved agents of the setting `mcp_server.agents`, each entry with the folders its runs work
in, and only while the agent is there and would be laid with no more than when the person allowed it
(`agent.allowance`; `allowed`). While none is, the three tools are neither listed nor called, and the server is as it was without them. One with a folder that no
granted one holds now is not named in the list and cannot be started; a call by its name says so (`Entry.granted`). They
are defined here alone, never in the registry, so that no other list of tools has them (a model's, a command's, the
window's). A client learns nothing of an agent it is not allowed: the words for one are those for one there is not
(`no_agent`).

**The run** is the agent's, as `tureen run --agent NAME` starts it (`agent.laying`): its model, instructions, tools,
those for files and commands among them, recipes and skills. Of the client's request it takes the agent's name and the
task, taken as text, and nothing else. It has the `mcp` profile, and is told from a client's own calls by its record's
kind alone (`agent`; `tools.executor.client_agent`), in a session of its own, titled by the client and the agent, so the
client's calls go on meanwhile and the agent reads none of them. The agent's settings are the request's, which may only
tighten what the profile has (`laying.tightened`); it never runs without a limit of tool calls, nor longer than
`MOST_MINUTES`; a limit it reaches ends it. Every question it comes to is for Tureen's window, never the client.

**How many.** One unfinished run for each client (its lane: a first-form connection, or a second-form client's name) and
`MOST_RUNS` in all, so the window's own runs keep room in the engine.

**Whose it is.** A run answers to the lane that started it: its id is no use to any other, which is told there is no such
run. Over HTTP in the second form a lane is the name a client says it has, which it could say falsely: whoever holds the
token is trusted.

**When its client goes.** A run nobody will hear of is stopped. On a connection that lasts (the bridge's line, a first-form
HTTP session) that is when it closes (`Desk.close`). Over HTTP, where a client may go and nothing say so, a run is also
under a lease: stopped once `LEASE_SECONDS` pass after the last `run_agent` or `wait_agent_run` for it was answered,
one waiting for the person among them; one thread watches every lease (`AgentRuns._watch`). A run started as a task
(below) has neither: it goes on to its end, its limits or `tasks/cancel`.

**When the person takes the word back**, a run under way of an agent the setting no longer names is stopped, a task's
too: the notice that the setting changed is heard here (`AgentRuns._listen`), from the first run on. Nothing else about
the agent or its entry stops one: it runs as it was laid.

**Tasks** (the extension `io.modelcontextprotocol/tasks` of revision 2026-07-28, second form alone): `run_agent` from a
client that says it takes them is answered at once with a task, its id the run's, and `tasks/get` gives the tool's result
once the run has ended. An ended run is remembered for `REMEMBERED_SECONDS`, in memory alone: a restart forgets every one.

What a client reads is protocol text, in English, but for the engine's own words of a run refused or failed."""
import contextlib
import logging
import os
import threading
import time
import uuid
from gettext import gettext as _
from typing import Any, Callable, Iterator, Optional

from .. import called
from ..agent import allowance, laying
from ..cli.output import clean
from ..engine import events as ev
from ..engine import records as rec
from ..engine.errors import EngineError, InvalidParamsError, InvalidRequestError, TaskNotCancelableError
from ..engine.names import MARKED, SETTINGS_CHANGED
from ..settings_registry import MCP_AGENTS
from ..tools import paths
from . import jsonrpc

log = logging.getLogger(__name__)

RUN, WAIT, STOP = NAMES = ('run_agent', 'wait_agent_run', 'stop_agent_run')
TASKS_GET, TASKS_CANCEL, TASKS_UPDATE = TASK_METHODS = ('tasks/get', 'tasks/cancel', 'tasks/update')
# The second form's `resultType` of a call answered with a task.
TASK = 'task'

# How many agent runs outside clients may have under way at once, every client's together.
MOST_RUNS = 2
# The longest such a run works, whatever the agent's settings and the profile's say.
MOST_MINUTES = allowance.MOST_MINUTES
# How long after the last answer about it a run started over HTTP goes on with nobody waiting for it.
LEASE_SECONDS = 120
# How long `run_agent` waits for the run's end, and `wait_agent_run` where it names no time; the longest it may name.
WAIT_SECONDS, MOST_WAIT_SECONDS = 60, 600
# How long `stop_agent_run` waits for the run to have stopped.
STOP_SECONDS = 10.0
# How soon a run whose agent clients may no longer start is looked at again, where its stop failed.
WITHDRAWN_SECONDS = 20.0
# How often a call with a progress token is told the run goes on, where nothing else is to be said.
PROGRESS_SECONDS = 15.0
# How long an ended run can be asked for, and what a task's `ttlMs` says.
REMEMBERED_SECONDS = 3600.0
POLL_MS = 5000
# The calls that may wait on one run at once.
MOST_WAITING = 32
MOST_TASK = 32_000  # characters of a task
SHOWN = 8000  # characters of an answer in one result
DESCRIBED = 200  # characters of an agent's own description in the tool's
MOST_CHANGED = 200  # names of changed files in a result
TITLE = 80  # a session's title, as the engine cuts it
FINISHED = 'finished'  # why a stream of events ended once its run had (`feed.FINISHED`)

WORKING, WAITING, COMPLETED, FAILED, CANCELLED = 'working', 'waiting', 'completed', 'failed', 'cancelled'

WAITS_IN_WINDOW = 'waiting for an answer in Tureen\'s window'
STOPPED_BY_CLIENT = 'It was stopped by this client.'
STOPPED_IN_TUREEN = 'It was stopped in Tureen.'
CLIENT_GONE = 'It was stopped as the connection of its client closed.'
WITHDRAWN = 'It was stopped, as the user no longer lets clients start this agent.'
UNFOLLOWED = 'It was stopped, as it could no longer be followed.'
RECORD_GONE = 'The run\'s record is no longer in Tureen.'
NOT_GRANTED = ('The folder this agent works in, or one it may reach, is no longer granted in Tureen, so it cannot be '
               'started. The user can grant it again in Tureen\'s Preferences.')
NO_CALL_LIMIT = ('This agent has no limit of tool calls, and an outside client\'s run of an agent is never without one, so '
                 'it is not started. The user can set one in Tureen\'s Preferences.')
TOO_MANY_RUNS = ('{0} agent runs of outside clients are under way in Tureen, the most there may be at once. Call '
                 'run_agent again once one has ended.')
TOO_MANY_WAITING = 'Too many calls are waiting for this run ({0}); wait for one to be answered.'
TASK_NOT_FOUND = 'Failed to retrieve task: Task not found'
MARKED_TASKS = ('This connection comes from a process Tureen started, such as a command its agent ran; it may not use '
                'tasks')


def lease_words() -> str:
    return f'It was stopped, as its client did not call wait_agent_run within {LEASE_SECONDS} seconds.'


def _shown(text: Any, most: int) -> str:
    said = ' '.join(clean(str(text)).split())
    return said if len(said) <= most else said[:most - 1] + '…'


def failed(words: str) -> dict:
    return {'content': [{'type': 'text', 'text': words}], 'isError': True}


# What is offered.

class Entry:
    """An entry of `mcp_server.agents` whose saved agent (`found`, as `agents/get` gives it) is there and has no more than
    when the person allowed it, with the folder its runs work in and the others they may reach."""

    def __init__(self, found: dict, folder: str, others: list):
        self.found, self.folder, self.others = found, folder, others
        self.name: str = found['name']

    def granted(self, engine) -> bool:
        """Whether each of its folders is held by one granted now."""
        return allowance.not_granted(engine, (self.folder, *self.others)) is None


def _uses_plan(engine, found):
    document = found['document']
    targets = [document.get('target'), *(document.get('roles') or {}).values()]
    if not document.get('target') and not (document.get('roles') or {}).get('orchestrator'):
        targets.append(engine.settings_store.role_binding('orchestrator').value)
    return any(target and (engine.host_store.get_host(target['hostId']) or {}).get('provider') == 'chatgpt'
               for target in targets)


def allowed(engine) -> list:
    """The entries of the setting whose agent is there, and has no more than when the person allowed it: one widened since
    is not what they allowed, and is allowed again in Preferences."""
    return [Entry(one.found, one.entry['folder'], list(one.entry['folders']))
            for one in allowance.standings(engine) if one.allowed and one.found is not None and not _uses_plan(engine, one.found)]


def no_agent(name: str, entries: list) -> str:
    """What is said of an agent not offered: the same whether there is one of that name or not."""
    return (f'No agent named {_shown(name, 200)} can be started here. The agents that can: '
            f'{", ".join(_shown(entry.name, 200) for entry in entries) or "none"}.')


def definitions(entries: list) -> list:
    """The three tools, as `tools/list` gives them, for the agents that can be started now, of which there may be
    none while one is allowed."""
    agents = '\n'.join(f'- {_shown(entry.name, 200)}' + (f': {_shown(entry.found["document"]["description"], DESCRIBED)}'
                                                         if entry.found['document'].get('description') else '')
                       for entry in entries) or 'none can be started now'
    run_id = {'type': 'string', 'description': 'The runId run_agent gave.'}
    return [
        {'name': RUN, 'title': 'Run an Agent',
         'description': 'Give a task to one of the user\'s own agents in Tureen, which works through it with its tools '
                        'and answers. It knows nothing of this conversation: say in the task everything it needs. It '
                        'works in folders the user chose for it, may change files and run commands there, and the user '
                        'may be asked in Tureen\'s window before it does. A run that has not ended after '
                        f'{WAIT_SECONDS} seconds is answered with its runId: call {WAIT} with it. One run at a time. '
                        f'The agents:\n{agents}',
         'inputSchema': {'type': 'object', 'additionalProperties': False, 'required': ['agent', 'task'], 'properties': {
             'agent': {'type': 'string', 'description': 'The agent\'s name, one of those listed.'},
             'task': {'type': 'string', 'minLength': 1, 'maxLength': MOST_TASK,
                      'description': 'What the agent is to do, with everything it needs to know.'}}},
         'annotations': {'readOnlyHint': False, 'destructiveHint': True, 'idempotentHint': False,
                         'openWorldHint': True}},
        {'name': WAIT, 'title': 'Wait for an Agent',
         'description': f'Wait for a run {RUN} started to end, and get its answer; or, where it has not ended in time, '
                        f'what it is doing. An answer longer than {SHOWN} characters comes in parts: call again with '
                        'the offset it gives.',
         'inputSchema': {'type': 'object', 'additionalProperties': False, 'required': ['runId'], 'properties': {
             'runId': run_id,
             'seconds': {'type': 'integer', 'minimum': 0, 'maximum': MOST_WAIT_SECONDS, 'default': WAIT_SECONDS,
                         'description': 'How long to wait at most.'},
             'offset': {'type': 'integer', 'minimum': 0, 'default': 0,
                        'description': 'The character of the answer to begin at.'}}},
         'annotations': {'readOnlyHint': True, 'openWorldHint': False}},
        {'name': STOP, 'title': 'Stop an Agent',
         'description': f'Stop a run {RUN} started. What it has changed stays as it is.',
         'inputSchema': {'type': 'object', 'additionalProperties': False, 'required': ['runId'],
                         'properties': {'runId': run_id}},
         'annotations': {'readOnlyHint': False, 'destructiveHint': False, 'idempotentHint': True,
                         'openWorldHint': False}}]


def unfit(name: str, arguments: dict) -> Optional[str]:
    """Why a call's arguments do not fit its tool, or None."""
    takes = {RUN: ('agent', 'task'), WAIT: ('runId', 'seconds', 'offset'), STOP: ('runId',)}[name]
    for given in arguments:
        if given not in takes:
            return f'it takes no {_shown(given, 100)}'
    for text in ('agent', 'task') if name == RUN else ('runId',):
        value = arguments.get(text)
        if not isinstance(value, str) or not value.strip():
            return f'{text} is text, and not empty'
    if name == RUN and len(arguments['task']) > MOST_TASK:
        return f'task is at most {MOST_TASK} characters, and this one has {len(arguments["task"])}'
    for number, most in (('seconds', MOST_WAIT_SECONDS), ('offset', None)):
        value = arguments.get(number, 0)
        if isinstance(value, bool) or not isinstance(value, int) or value < 0 or (most is not None and value > most):
            return f'{number} is a whole number from 0' + (f' to {most}' if most is not None else '')
    return None


# The run's request.

class Refused(Exception):
    """A run that is not started, in words the client's model reads."""


def title(client: str, agent: str) -> str:
    """The title of the run's session: its client's (`server.session_title`) and the agent's name, the client's cut
    where both do not fit."""
    named = _shown(agent, TITLE // 2)
    return _('{0}: {1}').format(_shown(client, TITLE - len(named) - 2), named)


def request_of(engine, entry: Entry, profile: str, client: str) -> dict:
    """The request record of a run of the agent, as the module says, `client` the name of the client that starts it,
    which the record keeps beside the agent's (`startedFor`). Refused where it would have no limit of calls."""
    if _uses_plan(engine, entry.found):
        raise Refused('This model is not allowed.')
    found, document = entry.found, entry.found['document']
    around = allowance.Around(engine)
    lay = laying.laid(found, around.recipes)
    tools, _unlisted = laying.own_tools(document, around.listed)
    overrides = allowance.bounded(lay.settings, engine.settings_store.registry,
                                  allowance.profile_values(engine, profile), MOST_MINUTES)
    if overrides is None:
        raise Refused(NO_CALL_LIMIT)
    return rec.request_record(
        'agent', target=lay.target, system=lay.system, thinking=lay.thinking, tools=tools, overrides=overrides,
        allowed_models=document.get('allowedModels'), roles=lay.session.get('roles'), folder=entry.folder,
        allowed_folders=entry.others or None, skills=lay.skills, speed=lay.speed, verbosity=lay.verbosity,
        agent_recipes=lay.recipes if laying.sub_agents_on(tools, lambda: around.default) else None,
        started_for={'client': _shown(client, TITLE // 2), 'agent': _shown(entry.name, TITLE // 2)})


# The runs.

class Run:
    """One agent's run a client started, from before the engine has it (`task_id` None) until it is forgotten. What it
    holds is read and changed under its `AgentRuns.cond`."""

    def __init__(self, engine, lane, entry: Entry, is_task: bool, leased: bool):
        self.engine, self.lane, self.agent = engine, lane, entry.name
        self.agent_id: str = entry.found['id']
        # Resolved as the engine resolves them for the run (`paths.run_folders`), since its changes name real paths.
        self.folder, self.others = paths.resolve(entry.folder), [paths.resolve(path) for path in entry.others]
        self.is_task = is_task
        self.leased = leased and not is_task
        self.task_id: Optional[str] = None
        self.created = self.updated = time.time()
        self.settled = False  # the engine has it, or it was not started: `task_id` says which
        self.stopping = False
        self.why: Optional[str] = None  # who stopped it, in words
        self.over = False
        self.ended: Optional[float] = None  # when, by the monotonic clock
        self.doing = 'starting'
        self.waiting = False  # for the person, in Tureen's window
        self.waiters = 0  # calls being answered about it: its lease does not run meanwhile
        self.deadline: Optional[float] = None  # when its lease ends
        self.usage: Optional[list] = None
        self.costs: list = []
        self.figures: dict = {}  # its last closing event's
        self.error: Optional[str] = None

    @property
    def phrase(self) -> str:
        return WAITS_IN_WINDOW if self.waiting else self.doing


class AgentRuns:
    """Every agent's run outside clients started, the daemon's one record of them (`server.Sessions.agent_runs`): what
    is under way, for the limits; what ended within `REMEMBERED_SECONDS`, to be asked for; the leases; and the word that
    an agent is no longer allowed."""

    def __init__(self) -> None:
        self.cond = threading.Condition()
        self._under_way: list = []
        self._ended: list = []
        self._watching = False
        self._listening = False

    def reserve(self, run: Run):
        """Count `run` as under way, before the engine is asked, so that two calls at once never pass a limit; Refused
        past one."""
        while True:
            with self.cond:
                same = next((other for other in self._under_way if other.lane is run.lane), None)
                if same is None:
                    if len(self._under_way) >= MOST_RUNS:
                        raise Refused(TOO_MANY_RUNS.format(MOST_RUNS))
                    self._under_way.append(run)
                    return
                # It is named by its id, which it has once the engine took it.
                self.cond.wait_for(lambda: same.settled or same.over, STOP_SECONDS)
                if same.over:
                    continue
                named = f'the run {same.task_id}' if same.task_id else 'a run that is starting'
            raise Refused(f'This client already has an agent\'s run under way, {named}, and may have one at a time. '
                          f'Wait for it with {WAIT}, or stop it with {STOP}.')

    def find(self, lane, run_id: str, task: bool = False) -> Optional[Run]:
        """The run of that id `lane` started (`task`: as a task); None for any other, whoever has it."""
        with self.cond:
            self._forget()
            return next((run for run in (*self._under_way, *self._ended) if run.task_id == run_id
                         and run.lane is lane and (run.is_task or not task)), None)

    def of(self, lane) -> bool:
        with self.cond:
            self._forget()
            return any(run.lane is lane for run in (*self._under_way, *self._ended))

    def _forget(self):
        since = time.monotonic() - REMEMBERED_SECONDS
        self._ended = [run for run in self._ended if run.ended is not None and run.ended > since]

    def finish(self, run: Run):
        """The run has ended, or was not started: it counts no more, and one the engine had can be asked for."""
        with self.cond:
            if run.over:
                return
            run.over = run.settled = True
            run.waiting, run.deadline, run.ended, run.updated = False, None, time.monotonic(), time.time()
            if run in self._under_way:
                self._under_way.remove(run)
            self._forget()
            if run.task_id is not None:
                self._ended.append(run)
            self.cond.notify_all()

    def stop(self, run: Run, why: str):
        """Stop a run, once, on a thread of its own, since the engine's cancel waits for it to stop. One the engine does
        not have yet is stopped by its starter as soon as it does (`started`). Where the stop fails, a later one tries
        again (`_not_stopped`)."""
        with self.cond:
            if run.over or run.stopping:
                return
            run.stopping, run.why = True, why
            begun = run.task_id is not None
        if begun:
            self._cancel(run)

    def started(self, run: Run, task: dict):
        with self.cond:
            run.task_id, run.settled = task['id'], True
            stopping = run.stopping
            self.cond.notify_all()
        if stopping:
            self._cancel(run)

    def _cancel(self, run: Run, then: Callable[[], None] = lambda: None):
        def cancel():
            try:
                run.engine.cancel_task({'id': run.task_id})
            except TaskNotCancelableError:
                pass  # it ended meanwhile
            except Exception as error:
                self._not_stopped(run, error)
            finally:
                then()
        try:
            threading.Thread(target=cancel, name='TureenMcpCancel', daemon=True).start()
        except RuntimeError as error:  # no thread to be had
            self._not_stopped(run, error)
            then()

    def _not_stopped(self, run: Run, error: Exception):
        """A stop failed: unless the run is over, the next one (its client's, its connection's end) is tried as the first
        was, and a run whose lease had ended has another, at whose end the watcher tries again."""
        log.warning('An outside client\'s agent run %s could not be stopped: %s', run.task_id, error)
        with self.cond:
            if run.over:
                return
            run.stopping = False
            withdrawn = run.why == WITHDRAWN
            if withdrawn:
                run.why = None  # the next stop says why; the agent may be allowed again by then
            if run.leased and not run.waiters:
                run.deadline = time.monotonic() + LEASE_SECONDS
            self.cond.notify_all()

        if withdrawn:
            again = threading.Timer(WITHDRAWN_SECONDS, self._withdrawn, (run.engine,))
            again.daemon = True
            try:
                again.start()
            except RuntimeError:  # no thread to be had: the next change of the setting looks again
                log.warning('An outside client\'s agent run %s is not stopped', run.task_id)

    # The person's word taken back.

    def listen(self, engine):
        """Hear from now on that the agents allowed changed, once for the daemon's engine; asked before each run starts.
        A stream that ended while the engine goes on (a slow reader's) is begun again, and what it missed looked for."""
        with self.cond:
            if self._listening:
                return
            self._listening = True

        def ended(record):
            with self.cond:
                self._listening = False
            if not engine.stopped:
                try:
                    self.listen(engine)
                except EngineError:  # it stopped meanwhile
                    return
                self._withdrawn(engine)
        try:
            engine.listen_changes(lambda item: self._changed(engine, item), ended)
        except BaseException:
            with self.cond:
                self._listening = False
            raise

    def _changed(self, engine, item: dict):
        if item['method'] == SETTINGS_CHANGED and MCP_AGENTS in (item['params'].get('keys') or ()):
            self._withdrawn(engine)

    def _withdrawn(self, engine):
        """Stop each run under way of an agent the setting no longer names. Never raises: a stream's reader that did would
        be closed."""
        try:
            named = {entry['agent'] for entry in allowance.entries(engine)}
        except Exception:
            log.warning('The agents outside clients may start could not be read', exc_info=True)
            return
        with self.cond:
            gone = [run for run in self._under_way if run.agent_id not in named]
        for run in gone:
            self.stop(run, WITHDRAWN)

    # Following a run.

    def follow(self, run: Run):
        """Hear the run's events until it ends. One that cannot be heard is stopped: nobody would see its end."""
        try:
            run.engine.subscribe_events({'taskId': run.task_id}, lambda item: self._event(run, item.get('event') or {}),
                                        lambda record: self._stream_ended(run, record.get('reason')))
        except Exception as error:
            self._stream_ended(run, str(error))

    def _stream_ended(self, run: Run, reason: Optional[str]):
        if reason == FINISHED:
            self.finish(run)
            return
        log.warning('An outside client\'s agent run %s could not be followed to its end (%s)', run.task_id, reason)
        with self.cond:
            run.why = run.why or UNFOLLOWED
        self._cancel(run, lambda: self.finish(run))

    def _event(self, run: Run, event: dict):
        """What an event says of how far the run is: the tool it calls by name, never what it was given; and, as a
        stretch closes, what that stretch spent and how it ended."""
        kind = event.get('type')
        if kind in (ev.RUN_FINISHED, ev.RUN_ERROR):
            figures = (event.get('metadata') or {}).get(ev.TUREEN) or {}
            with self.cond:
                run.usage = ev.add_usage(run.usage, event.get('usage'))
                run.costs.append(figures.get('cost'))
                run.figures, run.updated = figures, time.time()
                run.error = event.get('message') if kind == ev.RUN_ERROR else None
                run.waiting = (event.get('outcome') or {}).get('type') == 'interrupt'
                self.cond.notify_all()
            return
        if kind == ev.RUN_STARTED:
            said = 'started'
        elif kind == ev.TOOL_CALL_START:
            said = f'calling {_shown(called.of_start(event), 100)}'
        elif kind == ev.TOOL_CALL_RESULT:
            said = 'reading what a tool gave'
        elif kind == ev.TEXT_MESSAGE_START:
            said = 'writing'
        else:
            return
        with self.cond:
            run.doing, run.waiting, run.updated = said, False, time.time()
            self.cond.notify_all()

    # The leases.

    @contextlib.contextmanager
    def held(self, run: Run) -> Iterator[None]:
        """While a call about the run is being answered, its lease does not run; it begins again as the last such call
        has been, or its client has gone."""
        with self.cond:
            if run.waiters >= MOST_WAITING:
                raise Refused(TOO_MANY_WAITING.format(MOST_WAITING))
            run.waiters += 1
            run.deadline = None
            self.cond.notify_all()
        try:
            yield
        finally:
            with self.cond:
                run.waiters -= 1
                starting = False
                if run.leased and not run.over and not run.waiters:
                    run.deadline = time.monotonic() + LEASE_SECONDS
                    starting, self._watching = not self._watching, True
                self.cond.notify_all()
            if starting:
                try:
                    threading.Thread(target=self._watch, name='TureenMcpLease', daemon=True).start()
                except RuntimeError:  # no thread to be had: the next lease tries again
                    log.warning('The leases of outside clients\' agent runs are not watched', exc_info=True)
                    with self.cond:
                        self._watching = False

    def _watch(self):
        """The one thread for every lease: it stops each run whose lease has ended, and ends itself once no leased run is
        under way. Whatever ends it otherwise, the next lease starts another; not in a `finally`, which would clear the
        mark of a watcher started since this one found nothing to watch."""
        try:
            self._watch_leases()
        except BaseException:
            with self.cond:
                self._watching = False
            raise

    def _watch_leases(self):
        while True:
            with self.cond:
                leased = [run for run in self._under_way if run.leased]
                if not leased:
                    self._watching = False
                    return
                now = time.monotonic()
                late = [run for run in leased if run.deadline is not None and run.deadline <= now]
                if not late:
                    nearest = min((run.deadline for run in leased if run.deadline is not None), default=None)
                    self.cond.wait(None if nearest is None else nearest - now)
                    continue
                for run in late:
                    run.deadline = None
            for run in late:
                try:
                    self.stop(run, lease_words())
                except Exception as error:  # one that cannot be stopped does not end the watch of the others
                    self._not_stopped(run, error)


# What a client is told of a run.

def _answer_of(task: dict) -> str:
    """The run's answer: the text of the artifact it ended on."""
    return '\n\n'.join(''.join(part['text'] for part in artifact.get('parts') or () if isinstance(part.get('text'), str))
                       for artifact in task.get('artifacts') or ())


def _why(run: Run, state: str) -> Optional[str]:
    """Why a run ended other than by answering, in words; None for one that answered."""
    if state == CANCELLED:
        return run.why or STOPPED_IN_TUREEN
    limit = run.figures.get('limit')
    if isinstance(limit, dict):
        ended = f'It stopped at the limit {limit.get("key")} ({limit.get("value")}), which is not raised for a client\'s run'
        return f'{ended}.' if state == FAILED else f'{ended}; its answer is the last thing it said.'
    if state == FAILED:
        return run.error or 'It failed.'
    if run.figures.get('planNotApproved'):
        return 'It stopped as its plan was not approved; its answer is the last thing it said.'
    from ..agent.subagents import note  # the loop's own module, loaded with the first agent's run
    return note(run.figures)


def _named(run: Run, path: str) -> str:
    """A changed file as its client is told of it, never where it lies on the computer: from the working folder; in
    another of the run's folders, from that folder's own name; elsewhere, where the person let the agent write, its name
    alone."""
    if paths.within(path, run.folder):
        return os.path.relpath(path, run.folder)
    holders = [folder for folder in run.others if paths.within(path, folder)]
    if holders:
        holder = max(holders, key=len)
        return os.path.join(os.path.basename(holder), os.path.relpath(path, holder))
    return os.path.basename(path)


def _changed(run: Run) -> tuple:
    """(the files the run changed and nobody put back, by `_named`, how many more there are)."""
    changes = run.engine.list_changes({'runId': run.task_id})['changes']
    names = [_named(run, path) for path in dict.fromkeys(change['path'] for change in changes if not change['reverted'])]
    return names[:MOST_CHANGED], max(len(names) - MOST_CHANGED, 0)


def ending(run: Run) -> tuple:
    """(an ended run's state, its task, None where its session was deleted since)."""
    try:
        task = run.engine.get_task({'id': run.task_id})
    except EngineError:
        return (CANCELLED if run.stopping else FAILED), None
    state = task['status']['state']
    return (COMPLETED if state == rec.COMPLETED else CANCELLED if state == rec.CANCELED else FAILED), task


def result_of(run: Run, offset: int = 0) -> dict:
    """The `tools/call` result about a run: its answer from `offset` once it has ended, else what it is doing."""
    if not run.over:
        state = WAITING if run.waiting else WORKING
        doing = run.phrase
        # With nobody waiting, a run started over HTTP is stopped: its client is told so each time.
        then = (f'Call {WAIT} within {LEASE_SECONDS} seconds, or the run is stopped.' if run.leased else
                f'Call {WAIT} with this runId to wait for its answer.')
        said = doing if run.waiting else f'working, {doing}'
        return {'content': [{'type': 'text', 'text': f'The run {run.task_id} of {_shown(run.agent, 200)} has not ended: '
                                                     f'it is {said}. {then}'}],
                'structuredContent': {'runId': run.task_id, 'state': state, 'doing': doing, 'next': then},
                'isError': False}
    state, task = ending(run)
    answer = _answer_of(task) if task is not None else ''
    why = _why(run, state) if task is not None else RECORD_GONE
    part, after = answer[offset:offset + SHOWN], offset + SHOWN
    made: dict = {'runId': run.task_id, 'state': state, 'answer': part}
    lines = [f'The run {run.task_id} of {_shown(run.agent, 200)}: {state}.']
    if after < len(answer):
        made.update(more=True, offset=after)
        lines.append(f'The answer goes on: call {WAIT} with offset {after} for the next part.')
    if why:
        made['why'] = clean(why)
        lines.append(made['why'])
    spent: dict = {'inputTokens': sum(entry.get('inputTokens') or 0 for entry in run.usage or ()),
                   'outputTokens': sum(entry.get('outputTokens') or 0 for entry in run.usage or ())}
    cost = ev.add_costs(*run.costs)
    lines.append(f'Spent: {spent["inputTokens"]} tokens in, {spent["outputTokens"]} out'
                 + (f', {cost["amount"]:.4f} {cost["currency"]}.' if cost else '.'))
    if cost:
        spent['cost'] = cost
    made['spent'] = spent
    changed, more = _changed(run) if task is not None else ([], 0)
    made['changed'] = changed
    if changed:
        lines.append(f'Files changed: {", ".join(clean(name) for name in changed)}'
                     + (f', and {more} more.' if more else '.'))
    if more:
        made['changedMore'] = more
    return {'content': [*([{'type': 'text', 'text': part}] if part else []), {'type': 'text', 'text': '\n'.join(lines)}],
            'structuredContent': made, 'isError': state == FAILED}


def task_of(run: Run) -> dict:
    """A run as the extension's task: `working` until it has ended, while it waits for the person too, since it is not
    the client that is to answer; `completed` with a result that says so where the run failed, as a tool's failure is a
    result; `cancelled` where it was stopped."""
    state, result = WORKING, None
    if run.over:
        state = CANCELLED if ending(run)[0] == CANCELLED else COMPLETED
        if state == COMPLETED:
            result = {**result_of(run), 'resultType': 'complete'}
    made: dict = {'taskId': run.task_id, 'status': state, 'createdAt': rec.timestamp(run.created),
            'lastUpdatedAt': rec.timestamp(run.updated), 'ttlMs': int(REMEMBERED_SECONDS * 1000), 'pollIntervalMs': POLL_MS}
    if state == WORKING:
        made['statusMessage'] = f'The agent is {run.phrase if run.waiting else f"working, {run.doing}"}.'
    elif state == CANCELLED:
        made['statusMessage'] = run.why or STOPPED_IN_TUREEN
    if result is not None:
        made['result'] = result
    return made


def takes_tasks(capabilities: Any) -> bool:
    """Whether a second-form request's client capabilities say it takes tasks."""
    extensions = capabilities.get('extensions') if isinstance(capabilities, dict) else None
    return isinstance(extensions, dict) and isinstance(extensions.get(jsonrpc.TASKS), dict)


# A connection's calls.

class _Asked:
    """One `tools/call` of the three being answered."""

    def __init__(self, request_id, token, modern: bool):
        self.request_id, self.token, self.modern = request_id, token, modern
        self.run: Optional[Run] = None  # the run it started, which goes with it until it is answered
        self.gone = False  # cancelled, or its connection closed
        self.count = 0  # the progress notifications sent


class Desk:
    """A connection's side of the agents' runs: its three tools, and the tasks. `leased`: it is over HTTP, where a
    client may go unseen. `lasting`: it outlives a request, so a run it started ends with it; a second-form POST over HTTP
    does not, and its runs have their lease alone."""

    def __init__(self, connection, leased: bool, lasting: bool):
        self.connection, self.leased, self.lasting = connection, leased, lasting
        self.kept: list = []  # the runs that end with the connection

    @property
    def runs(self) -> AgentRuns:
        return self.connection.sessions.agent_runs

    def tools(self, off: list) -> list:
        """The tools to list beside the registry's: none while no agent is allowed, as `takes`."""
        engine = self.connection.engine
        entries = allowed(engine)
        startable = [entry for entry in entries if entry.granted(engine)]
        return [tool for tool in definitions(startable) if tool['name'] not in off] if entries else []

    def takes(self, name: str, lane, off: list) -> bool:
        """Whether a call of `name` is this one's to answer: any while an agent is allowed, one whose folder is no
        longer granted too, since its client is told so; the last two also for a client that has a run. Else the name is
        a tool's there is not, as it is without agents."""
        if name not in NAMES or name in off:
            return False
        return bool(allowed(self.connection.engine)) or (name != RUN and self.runs.of(lane))

    def working(self) -> bool:
        """Whether a run that ends with the connection is under way."""
        with self.runs.cond:
            return any(not run.over for run in self.kept)

    def call(self, request_id, name: str, arguments: dict, token, lane, modern: bool, as_task: bool) -> Optional[dict]:
        """A `tools/call` of one of the three: its result where its arguments do not fit, else None, answered on a thread
        of its own, so that nothing else on the connection, nor of the client's session, waits for it."""
        misfit = unfit(name, arguments)
        if misfit is not None:
            return failed(f'The arguments do not fit {name}: {misfit}.')
        asked, calls = _Asked(request_id, token, modern), self.connection.calls
        if not calls.begin(request_id, lambda: self._gone(asked)):
            raise InvalidRequestError('The id is already in use on this connection')
        if self.connection._closed.is_set():  # after `begin`, as for any call: one after it cancels this
            calls.end(request_id)
            raise InvalidRequestError('The connection has closed')
        try:
            threading.Thread(target=self._serve, args=(asked, name, arguments, lane, as_task), name='TureenMcpAgent',
                             daemon=True).start()
        except RuntimeError:
            calls.end(request_id)
            raise
        return None

    def _gone(self, asked: _Asked):
        """The call was cancelled, or its connection closed, before its answer: a run it started, whose id its client
        never had, is stopped; a run it only waited for goes on, under its lease where it has one."""
        with self.runs.cond:
            asked.gone = True
            run = asked.run
            self.runs.cond.notify_all()
        if run is not None:
            self.runs.stop(run, STOPPED_BY_CLIENT)

    def _serve(self, asked: _Asked, name: str, arguments: dict, lane, as_task: bool):
        try:
            if name == RUN:
                self._run(asked, arguments, lane, as_task)
                return
            run = self.runs.find(lane, arguments['runId'].strip())
            if run is None:
                self._answer(asked, failed(f'This client has no agent\'s run {_shown(arguments["runId"], 100)}.'))
                return
            with self.runs.held(run):
                if name == STOP:
                    self.runs.stop(run, STOPPED_BY_CLIENT)
                    self._wait(asked, run, STOP_SECONDS)
                else:
                    self._wait(asked, run, arguments.get('seconds', WAIT_SECONDS))
                self._answer(asked, result_of(run, arguments.get('offset', 0)))
        except Refused as refused:
            self._answer(asked, failed(str(refused)))
        except EngineError as error:
            self._answer(asked, error=error)
        except Exception:
            log.exception('A call about an agent\'s run could not be answered')
            self._answer(asked, error=EngineError('Internal error'))

    def _run(self, asked: _Asked, arguments: dict, lane, as_task: bool):
        """`run_agent`: start the run, and answer once it has ended, or it has not in time, or at once with its task."""
        connection, runs = self.connection, self.runs
        engine, profile = connection.engine, connection.caller.profile
        entries = allowed(engine)
        name = arguments['agent'].casefold()
        entry = next((entry for entry in entries if entry.name.casefold() == name), None)
        if entry is None:
            raise Refused(no_agent(arguments['agent'], [entry for entry in entries if entry.granted(engine)]))
        if not entry.granted(engine):
            raise Refused(NOT_GRANTED)
        record = request_of(engine, entry, profile, lane.client)
        try:
            run = Run(engine, lane, entry, as_task, self.leased)
        except paths.PathError:
            raise Refused(NOT_GRANTED) from None
        runs.listen(engine)
        runs.reserve(run)
        try:
            if not any(held['agent'] == run.agent_id for held in allowance.entries(engine)):
                # Taken back since it was looked for; from here on the notice finds the run.
                raise Refused(no_agent(arguments['agent'], [one for one in allowed(engine) if one.granted(engine)]))
            with runs.cond:
                if asked.gone or connection._closed.is_set():
                    return  # nothing started: `finally` gives its place back
                asked.run = run
                if self.lasting and not as_task:
                    self.kept = [kept for kept in self.kept if not kept.over] + [run]
            context_id = str(uuid.uuid4())
            message = rec.message(str(uuid.uuid4()), rec.ROLE_USER, [rec.text_part(arguments['task'])],
                                  context_id=context_id)
            task = engine.send(rec.send_params(message, record), profile, connection.holder,
                               title=title(lane.title, entry.name))
            if task['status']['state'] == rec.REJECTED:
                said = task['status'].get('message') or {}
                raise Refused(''.join(part.get('text', '') for part in said.get('parts') or ())
                              or 'The run was refused.')
            runs.started(run, task)
        finally:
            if run.task_id is None:
                runs.finish(run)
        with runs.held(run):
            runs.follow(run)
            if as_task:
                sent = self._answer(asked, task_of(run), kind=TASK)
            else:
                self._wait(asked, run, WAIT_SECONDS)
                sent = self._answer(asked, result_of(run))
        if not sent and as_task:
            runs.stop(run, CLIENT_GONE)  # its client never had the task's id

    def _wait(self, asked: _Asked, run: Run, seconds: float):
        """Until the run has ended, `seconds` have passed or the call is gone; a call with a progress token is told what
        the run does, as that changes and every `PROGRESS_SECONDS`."""
        cond, until = self.runs.cond, time.monotonic() + seconds
        told: Optional[str] = None
        tell = time.monotonic()
        while True:
            with cond:
                while not run.over and not asked.gone:
                    now = time.monotonic()
                    if now >= until or asked.token is not None and (run.phrase != told or now >= tell):
                        break
                    cond.wait((min(until, tell) if asked.token is not None else until) - now)
                if run.over or asked.gone or time.monotonic() >= until:
                    return
                told, tell = run.phrase, time.monotonic() + PROGRESS_SECONDS
                asked.count += 1
            self.connection.send(jsonrpc.progress(asked.token, asked.count, f'The agent is {told}'), asked.request_id)

    def _answer(self, asked: _Asked, result: Optional[dict] = None, error: Optional[EngineError] = None,
                kind: str = 'complete') -> bool:
        """Send the call's answer, once, unless it is gone; whether it was sent. From then on the run is no longer the
        call's: a cancel that comes late stops nothing."""
        connection = self.connection
        if not connection.calls.end(asked.request_id) or connection._closed.is_set():
            return False
        if error is not None:
            connection.answer_error(asked.request_id, error, asked.modern)
        else:
            connection.answer_call(asked.request_id, result, asked.modern, kind)
        return True

    def task(self, method: str, params: dict, lane) -> dict:
        """The result of `tasks/get`, `tasks/cancel` or `tasks/update` (the second form's fields apart). A task of
        another client is one there is not. Nothing is asked of a client through a task, so an update tells it nothing."""
        if self.connection.caller.marked:
            from .server import MarkedConnectionError
            raise MarkedConnectionError(MARKED_TASKS, {'reason': MARKED})
        if not takes_tasks(params['_meta'][jsonrpc.META_CAPABILITIES]):
            raise jsonrpc.MissingRequiredClientCapabilityError({'extensions': {jsonrpc.TASKS: {}}})
        task_id = params.get('taskId')
        if not isinstance(task_id, str) or not task_id:
            raise InvalidParamsError('taskId is a string')
        run = self.runs.find(lane, task_id, task=True)
        if run is None:
            raise InvalidParamsError(TASK_NOT_FOUND)
        if method == TASKS_GET:
            return task_of(run)
        if method == TASKS_CANCEL:
            self.runs.stop(run, STOPPED_BY_CLIENT)
        return {}

    def close(self):
        """The connection has ended: so does each run it started and that is no task."""
        with self.runs.cond:
            kept, self.kept = self.kept, []
        for run in kept:
            self.runs.stop(run, CLIENT_GONE)
