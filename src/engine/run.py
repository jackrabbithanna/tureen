"""A run kind: what every interaction type implements to run on the engine, and the context it is given.

A kind is a plain blocking function run on one of the engine's worker threads, once for each stretch. It is
written as "given the log and the answers, continue": nothing is held in memory between stretches, so after a
wait, and after a restart, it is called again with what the log says and what the person answered.

The engine, not the kind, writes `RUN_STARTED`, the event that closes the stretch, the run's states, and
whatever the kind left open. A kind emits the events in between, checks whether it is asked to stop, and
returns an outcome: finish, ask, leave tool calls to the user, end as stopped, or fail. An exception is a
failure.

A kind is made once, when the engine starts, and holds no run's state. One that needs the application's
services (connections, the model registry, the catalogue) is made from the application's context:
`Runtime(kinds=)` takes `RunKind` instances, or callables that are given the `AppContext` and return one.
Bytes a run was given or made are read through `RunContext.read_artifact`, never through the storage.
"""
import json
import threading
import time
import uuid
from contextlib import contextmanager
from dataclasses import dataclass, field
from typing import Any, Iterable, Optional

from . import events as ev
from . import records as rec
from .reader import RunReader
from .. import project_models
from ..markdown_syntax import named_blocks


class Stopped(Exception):
    """The run was stopped: nothing the kind writes now is kept. Raised by `emit` and `check`."""


class Paused(Exception):
    """A pause was asked and the kind reached a safe point. Raised by `safe_point`."""


# What a kind returns.

@dataclass
class Finish:
    """The stretch completed and the run with it. `artifacts` are A2A artifacts, the run's results."""
    artifacts: list = field(default_factory=list)
    usage: Optional[list] = None
    metadata: Optional[dict] = None
    result: Any = None


@dataclass
class Ask:
    """End the stretch to ask: one interrupt or more. The run waits for an approval if any interrupt is one."""
    interrupts: list


@dataclass
class Pending:
    """End the stretch leaving tool calls for the user to answer by hand."""
    tool_call_ids: list


@dataclass
class Cancel:
    """End the run as stopped, as `CancelTask` ends it, though no stop was asked of the run: what the kind did
    was stopped piece by piece (each subagent, by `runs/stopSubagent`). What is open is closed as a stop closes
    it; `usage` and `metadata` are what it used, as on a finish."""
    usage: Optional[list] = None
    metadata: Optional[dict] = None


@dataclass
class Fail:
    """The run could not go on. `usage` and `metadata` (Tureen's figures, a cost) are what it used before it
    failed, written on its RUN_ERROR as on a finish."""
    message: str
    code: Optional[str] = None
    usage: Optional[list] = None
    metadata: Optional[dict] = None


@dataclass
class Begun:
    """What a new run starts with once its kind has looked at it (`RunKind.begin`): its record and its message, the
    recipe layer its settings, roles and allowed models resolve with (`settings_store`'s `recipe`, None for none),
    and `refusal`, the words a person reads when it may not start (the run is then rejected)."""
    record: dict
    message: dict
    recipe: Optional[dict] = None
    refusal: Optional[str] = None


class RunKind:
    """The base of every kind of run. `name` is one of the request record's kinds (`records.KINDS`)."""
    name: str = ''
    # The kind of the session a run of this kind makes; None for its own name.
    session_kind: Optional[str] = None
    # Whether a message sent to a working run is taken (`steering`); a kind that has no use for one says False,
    # and the engine refuses such a message.
    steerable: bool = True
    # Whether the kind reaches a safe point (`RunContext.safe_point`), where a pause asked is taken; a kind that
    # never does says False, and the engine refuses a pause.
    pausable: bool = True

    def check(self, record: dict) -> None:
        """Refuse what the record's table of fields does not catch, with `records.InvalidRequest`."""

    def check_replaced(self, record: dict, turns: list) -> None:
        """Refuse, with `records.InvalidRequest`, a request whose `supersedes` names what this kind does not let a
        run replace; `turns` are the session's runs that hold a current message, in order, each as (its id, the ids
        of those messages). Asked only of a request that names some in a session there is. By default anything:
        the store skips an id that names no current message."""

    def fill(self, record: dict, session: Optional[dict]) -> dict:
        """The record a new run keeps, given the session it starts in (its run store row, None for a new one): what
        the request leaves out a kind may take from the session's settings, so that the run's own record says what it
        used however the session changes after. By default the record as it was sent."""
        return record

    def begin(self, record: dict, message: dict, profile: str) -> Begun:
        """After `fill`, before the settings are resolved: the record and message the run starts with, for `profile`,
        and the recipe layer it resolves with (`Begun`). By default as they are, with none."""
        return Begun(record, message)

    def compacts(self, record: dict) -> bool:
        """Whether a compact asked for while the run of `record` works is taken (`RunContext.compact_asked`)."""
        return False

    def steers(self, record: dict) -> bool:
        """Whether a run of `record` takes a message while it works; by default, whether the kind does."""
        return self.steerable

    def refuse(self, record: dict, settings: dict) -> Optional[str]:
        """Why a well-formed request is not allowed, for a person; None when it is. The run is then rejected."""
        return None

    def tools(self, record: dict) -> Optional[list]:
        """The tools offered to the model, as AG-UI's `Tool`; by default the record's, when it holds them so."""
        tools = record.get('tools')
        return tools if isinstance(tools, list) and tools and all(isinstance(t, dict) for t in tools) else None

    def title(self, record: dict, message: dict) -> Optional[str]:
        """The title of the session a run starts; None gives the engine's, the first line of the message's text."""
        return None

    def run(self, context: 'RunContext') -> Any:
        """Run one stretch and return its outcome; None is `Finish()`."""
        raise NotImplementedError

    def released(self, task_id: str) -> None:
        """The run has ended, however it ended (cancelled, deleted, failed, finished): let go of what the kind keeps
        for it outside the log, in this process (an outside server's question held: WP-159). Called once it is
        terminal, with the run's lock held: it must not block. By default nothing."""


class Streamed:
    """Something being written in pieces: a message, or reasoning. `write` sends a piece; `end` closes it.

    With `batch` seconds, pieces are gathered and sent as one at most that often, the first at once, as a
    window's stream is drawn. What is gathered goes no later than `batch` seconds after the last piece sent,
    though nothing more is written (the engine's timer sends it), with the next piece sent, at the end, or, when
    the engine closes the stream (a stop, a pause), ahead of the end it writes. Taking what is gathered and
    sending it is one step under the run's lock, so a close never loses a piece that was taken. A message's
    pieces may carry their tokens' log probabilities, sent with the text they belong to under Tureen's key and
    never stored; those that come with no text wait for some.
    """

    def __init__(self, context, start_type, key, subagent, ending, batch=0.0):
        self.id = key
        self._context, self._start, self._subagent, self._ending = context, start_type, subagent, ending
        self._batch = batch
        self._lock = threading.Lock()
        self._text = []
        self._logprobs = []
        self._sent = None  # when a piece was last taken to be sent; None before the first
        self._armed = False  # whether the engine's timer will send what is gathered
        self._closed = False

    def write(self, delta: str, logprobs=None):
        """Send a piece of text; `logprobs`, a message's, go with it, or with the next piece when it has no text."""
        with self._lock:
            # A closed stream takes nothing more; the run's send below says whether it was stopped.
            if not self._closed:
                if delta:
                    self._text.append(delta)
                if logprobs:
                    self._logprobs.extend(logprobs)
                if not self._text:
                    return
                if self._batch and self._sent is not None:
                    wait = self._sent + self._batch - time.monotonic()
                    if wait > 0:
                        if not self._armed:
                            self._armed = True
                            self._context.later(wait, self._due)
                        return
        self._context.send_stream(self)

    def _due(self):
        """The timer's: send what is gathered, unless the stream or its stretch has closed meanwhile."""
        with self._lock:
            self._armed = False
        self._context.send_stream(self, quietly=True)

    def flush(self):
        """Send what is gathered now."""
        self._context.send_stream(self)

    def take_piece(self, close=False):
        """The passing event carrying what is gathered, taken; None for none. Called by the engine with the run's
        lock held. `close` ends the stream: nothing written after is sent."""
        with self._lock:
            if self._closed:
                return None
            self._closed = close
            text, logprobs = ''.join(self._text), self._logprobs
            if not text:
                return None  # log probabilities with no text wait for some
            self._text, self._logprobs = [], []
            self._sent = time.monotonic()
        metadata = ev.tureen_metadata(logprobs=logprobs) if logprobs else None
        return ev.content_piece(self._start, self.id, text, self._subagent, metadata)

    def close(self):
        """Send nothing more: what is gathered is dropped."""
        with self._lock:
            self._closed = True

    def end(self, **fields):
        self.flush()
        self.close()
        for event in self._ending(**fields):
            self._context.emit(event)

    def closing(self, metadata):
        """What a message ends with if the engine closes it (a stop, a pause): its metadata, or a function of none
        that gives it then. Each call replaces the one before."""
        self._context.closing(self.id, metadata)

    def __enter__(self):
        return self

    def __exit__(self, kind, value, trace):
        if kind is None:
            self.end()


class Subagent:
    """A model of a comparison, a sub-recipe, or an outside MCP server started for a run (`tools.starting`): its
    events carry `id` as their `subagentRunId`."""

    def __init__(self, context, subagent_run_id):
        self.id = subagent_run_id
        self._context = context

    def finish(self, outcome=None, result=None, metadata=None):
        self._context.emit(ev.subagent_finished(self.id, outcome, result, metadata))

    def fail(self, message: str, code=None):
        self._context.emit(ev.subagent_error(self.id, message, code))


class RunContext:
    """What a kind is given for one stretch, and the one way it writes events.

    `request` is the request record with the settings the run started with; `settings` the values alone.
    `message` is the client's message that started the run, as echoed. `resume` and `tool_results` are the
    answers this stretch continues with; `first` says whether it is the run's first stretch. `profile` is the policy
    profile the run started from, which the engine wrote into its record (`tab` for a run kept before it did).
    """

    def __init__(self, run):
        self._run = run
        self.plan_access = getattr(run, 'plan_access', None)
        self.task_id: str = run.task_id
        self.context_id: str = run.context_id
        self.stretch_id: str = run.stretch_id
        self.kind: str = run.kind_name
        self.request: dict = run.request
        self.settings: dict = {key: item['value'] for key, item in run.request.get('settings', {}).items()}
        self.profile: str = rec.profile_of(run.request)
        self.message: Optional[dict] = run.message
        self.input: dict = run.input
        # The question of whether to begin at all is the engine's, and so is its answer (`engine.plan_work`): the run's kind sees neither.
        own = {item['id'] for item in run.last_asked if ev.asks_to_begin(item)}
        self.resume: list = [entry for entry in run.input.get('resume', []) if entry.get('interruptId') not in own]
        self.tool_results: list = [m for m in run.input['messages'] if m.get('role') == 'tool']
        self.first: bool = run.first_stretch
        self._read: list = []  # the run's stored events read so far (`_log`)
        self._whole = 0  # how many of them, from the first, can change no more
        self._read_lock = threading.Lock()
        self._details: Any = None  # what `context_details` has read of the session's events (`run_store.KeptDetails`)
        self._details_lock = threading.Lock()

    def starter_here(self) -> bool:
        """Whether the connection that started the run is still open (`Engine.starter_here`): a command's terminal
        answers only then. Always for a run started in process; never after a restart."""
        return self._run.engine.starter_here(self.task_id)

    def led(self, row: dict, model: Any) -> Optional[str]:
        """Why `model` on the host of `row`, the row a connection is made from, may not be asked by the run, in words: it is not
        what the run kept of it as it was sent, or what its project's default meant (`project_models`); None where it may. Looked at as
        each stretch reaches its model, and not again for that stretch's later requests."""
        engine = self._run.engine
        return engine.asking.refused(engine.run_store.get_session(self.context_id), self.request, row, model)

    def keeps(self, models: list) -> None:
        """Keep that the run is sent for these models too (`{hostId, model}` each), which were not known as it was sent (`project_models.SENT`): each
        with its host's facts as they are now, or as they were where the run was sent for another model of that host. One kept already, and
        one whose host is gone, is left."""
        engine = self._run.engine
        with self._run.lock:
            kept = list(self.request.get(project_models.SENT) or ())
            before = len(kept)
            for model in models:
                if project_models.sent_for({project_models.SENT: kept}, model['hostId'], model['model']) is not None:
                    continue
                known = next(({name: each[name] for name in project_models.FACTS} for each in kept if each['hostId'] == model['hostId']), None)
                if known is None:
                    row = engine.storage.get_host(model['hostId'])
                    known = engine.asking.facts(row) if row is not None else None
                if known is not None:
                    kept.append({'hostId': model['hostId'], 'model': model['model'], **known})
            if len(kept) == before:
                return
            engine.write(lambda: engine.run_store.keep_sent_for(self.task_id, kept))
            self.request[project_models.SENT] = kept

    def window_reachable(self) -> bool:
        """Whether a person at a window can be asked now (`Engine.window_reachable`): what an outside client's run,
        which a window alone answers, has somebody to ask by."""
        return self._run.engine.window_reachable()

    # Reading what the log says.

    def history(self) -> list:
        """The run's stored events so far, as (sequence, event): what pending work is read from, `log_rows`' events."""
        with self._read_lock:
            return [(row['sequence'], dict(row['event'])) for row in self._log()]

    def log_rows(self) -> list:
        """The run's stored events so far as `RunStore.read_events` gives them, each with its time, its stretch and a
        start's text, read from the store once in a stretch: the list, each row and its event are the caller's own, but
        what an event holds (its metadata, a value, a list) is shared by every caller and is not to be changed. Safe
        from any thread."""
        with self._read_lock:
            return [{**row, 'event': dict(row['event'])} for row in self._log()]

    def _log(self) -> list:
        """The rows kept, with what the store has after them. Called with `_read_lock` held.

        An event never changes once stored, but the text a start's row keeps (`content`) grows until what it opened
        has ended, which is written after its last text: so the first row still open, and every row after it, is read
        again, all in the one read."""
        last = self._read[self._whole - 1]['sequence'] if self._whole else 0
        # From the last whole one, which is there still unless the run was deleted.
        rows = self._run.read_events(last - 1 if last else 0)
        if last and (not rows or rows[0]['sequence'] != last):
            self._whole, rows = 0, self._run.read_events()
        elif last:
            del rows[0]
        self._read[self._whole:] = rows
        opened: dict = {}  # what is started and not ended: (its start's type, its key) -> how many rows are before it
        for number, row in enumerate(rows, self._whole):
            kind, event = row['type'], row['event']
            if kind in ev.CONTENT:
                opened[(kind, event[ev.CONTENT[kind][1]])] = number
            elif kind in ev.ENDS:
                opened.pop((ev.ENDS[kind], event[ev.CONTENT[ev.ENDS[kind]][1]]), None)
            elif kind == ev.RUN_ERROR:
                opened.clear()
        self._whole = min(opened.values(), default=len(self._read))
        return self._read

    def tree(self) -> dict:
        """The run so far as a reader folds its stored events, each message's and call's text included: what a
        kind that carries on from earlier stretches (a conversation's turns) reads them from."""
        reader = RunReader(self.task_id)
        reader.feed_rows(self._run.read_events())
        return reader.tree()

    def references(self) -> list:
        """The runs the message that started this one names in `referenceTaskIds`: what it follows on from."""
        return list((self.message or {}).get('referenceTaskIds') or [])

    def referenced(self, task_id: str) -> dict:
        """Another run of this session, read from the log as `tree()` reads this one: `taskId`, `kind`, `state`,
        `request`, `message` (the message that started it, its `referenceTaskIds` included) and `tree`. A run of
        another session, this run, or one not stored raises KeyError: a run reads only its own session."""
        row, rows, message = self._run.read_other(task_id)
        reader = RunReader(task_id)
        reader.feed_rows(rows)
        return {'taskId': task_id, 'kind': row['kind'], 'state': row['state'], 'request': row['request'],
                'message': message, 'tree': reader.tree()}

    def asked(self) -> list:
        """The interrupts the stretch before this one ended with; empty when it asked nothing."""
        return [item for item in self._run.last_asked if not ev.asks_to_begin(item)]

    def asked_to_begin(self) -> Optional[tuple]:
        """The question of whether to begin that the stretch before this one ended with, and its answer, None for none; None where it asked no such."""
        item = next((item for item in self._run.last_asked if ev.asks_to_begin(item)), None)
        return None if item is None else (item, next((entry for entry in self._run.input.get('resume', []) if entry.get('interruptId') == item['id']), None))

    def project_id(self) -> Optional[str]:
        """The project the run began in, wherever its session is now; None for none, and for one deleted since."""
        project = self._run.engine.project_store.of_run(self.task_id)
        return None if project is None else project['id']

    def keeps_tasks(self) -> bool:
        """Whether the run holds or reviews a task of a project's plan, or has (`plan_work_store`)."""
        return bool(self._run.engine.plan_work_store.kept(self.task_id))

    def done_task(self) -> Optional[dict]:
        """The task of its plan the run was sent for though it is done, where its agent is still to be told (`PlanWorkDatabase.done_task`); None for none."""
        return self._run.engine.plan_work_store.done_task(self.task_id)

    def done_task_told(self, number: int) -> None:
        """Keep that the agent was told of it."""
        engine = self._run.engine
        engine.write(lambda: engine.plan_work_store.done_task_told(self.task_id, number))

    def tasks_given(self, looks: Any) -> None:
        """Have the run go by each of its tasks that the request its first agent just answered gave as it is now (`looks`, `tools.plan_looks.PlanLooks`), so
        that nobody is asked about news the agent knew as it made its calls, nor is the session's next message refused for it (`PlanWorkDatabase.given`). A run
        that keeps none asks no more than that: most requests give something of a session's own plan."""
        engine = self._run.engine
        if looks.any and self.keeps_tasks() and engine.plan_work_store.behind(self.task_id, looks):
            engine.write(lambda: engine.plan_work_store.given(self.task_id, looks))

    def context_messages(self) -> list:
        """The session's current messages, as a model's context is built from them."""
        return self._run.context_messages()

    def context_details(self) -> dict:
        """What the session's current messages leave out, read in one go without folding any log
        (`RunStore.context_details`): each run's state and the closing figures of its last stretch, each
        stretch's thinking, each tool call's start, each result's mark. Each event is read from the store once in a
        stretch: what is given is the caller's own, but what an event's `ours` holds is shared by every caller and is
        not to be changed. Safe from any thread."""
        with self._details_lock:
            if self._details is None:
                self._details = self._run.kept_details()
            return self._run.context_details(self._details)

    def newest_activity(self, activity_type: str, runs: Optional[list] = None) -> dict:
        """The newest activity of `activity_type` of the first agents of the session's runs that hold its current
        messages (of the runs `runs` alone where given), and the session's newest run, read without folding any log
        (`RunStore.newest_activity`): what a run is given of the session's plan (`agent.plan.session_plan`), and the
        plan a summary that takes in earlier runs keeps."""
        return self._run.newest_activity(activity_type, runs)

    def read_artifact(self, artifact_id: str) -> tuple:
        """An artifact's (bytes, media type), for one the run made or was given in its message, or one another
        run of its session made or was given; any other, or one whose file is gone, raises KeyError."""
        return self._run.read_artifact(artifact_id)

    def keep_pages(self, artifact_id: str, pages: int) -> None:
        """Keep the pages of a PDF its row holds none of, counted as it was first read to be sent."""
        self._run.keep_pages(artifact_id, pages)

    def attachment_names(self, artifact_ids: list) -> dict:
        """The names of the files of attachments of the run's session, by their ids, where its messages give them
        (`RunStore.attachment_names`)."""
        return self._run.engine.run_store.attachment_names(self.context_id, artifact_ids)

    @staticmethod
    def new_id() -> str:
        return str(uuid.uuid4())

    # Writing.

    def emit(self, event: dict, artifacts: Iterable = ()) -> Optional[int]:
        """Write an event: checked, stored with `artifacts` (written `ArtifactFile`s it names) and sent to readers.

        Returns its sequence; None for a passing event, which is sent and not stored.
        """
        return self._run.emit(event, tuple(artifacts))

    def write_artifact(self, data: bytes, media_type: str, kind: Optional[str] = None):
        """Write bytes as an artifact's file; give it to the `emit` of the event that names it by `artifact_url`."""
        return self._run.write_artifact(data, media_type, kind)

    def store_artifact(self, data: bytes, media_type: str, kind: Optional[str] = None) -> dict:
        """Store bytes as an artifact the run has taken now, before any event names it (what a tool made, whose
        handle it must give back at once): its row, `id`, `media_type`, `size` and, with `kind`, `name`, its handle,
        the next of that kind in the session. Raises `Stopped` once the run is stopped; safe from any thread."""
        return self._run.store_artifact(data, media_type, kind)

    def artifact_named(self, handle: str) -> Optional[dict]:
        """The row of the artifact of this run's session with `handle` as its name, taken by a run of the session (a
        tool's result, a generated image); None for none, and for every handle of another session."""
        return self._run.artifact_named(handle)

    def handle(self, artifact_id: str) -> Optional[str]:
        """The handle (`image#3`) an artifact the run stored was given in its session, which is known once the
        event that named it is stored; None for one with no handle. One not the run's raises KeyError."""
        return self._run.handle(artifact_id)

    def store(self, job):
        """Run `job`, a function of none that writes through a store (a rule marked used), on the storage writer,
        as the engine's own writes are made, and return what it gave; what it raised is raised here."""
        return self._run.engine.write(job)

    def change_session(self, change) -> bool:
        """Change the run's session's own settings on the storage writer, in one transaction (`change(settings)` gives
        the new ones, which the settings store checks), told to every connection as the session's change; whether they
        changed. What it raised is raised here."""
        engine = self._run.engine
        changed = engine.write(lambda: engine.run_store.change_session_settings(self.context_id, change))
        if changed:
            engine._sessions_changed([self.context_id])
        return bool(changed)

    def keep_instructions(self, parts, phase: str, host_id: str, host: str, model: str, owner: Optional[str] = None) -> int:
        """Keep the system prompt a request of the run is about to be sent with, on the storage writer, unless the agent `owner`
        was sent the same last (`run_instructions`, WP-444): its number in the run."""
        engine = self._run.engine
        return engine.write(lambda: engine.instructions_store.keep(self.task_id, owner, parts, phase, host_id, host, model))

    def run_request(self) -> dict:
        """The run's own record, whichever agent of it asks (a sub-agent's context gives its own as `request`)."""
        return self.request

    def plan_approval(self) -> Optional[dict]:
        """The run's session's approval of its plan (`RunStore.approve_plan`'s mark: `{at, taskId, text, version?}`),
        or None (step 12, WP-285)."""
        session = self._run.engine.run_store.get_session(self.context_id)
        return (session or {}).get('plan_approval')

    def approve_plan(self, text: str, version: Optional[int] = None) -> bool:
        """Mark the run's session's plan approved, `version` the plan document's the person approved (None for steps with
        no document) and `text` its text, on the storage writer, told to every connection as the session's change: the
        one write of the mark, the loop's as the person approves (WP-285). Whether the session is there."""
        engine = self._run.engine
        approval = {'at': time.time(), 'taskId': self.task_id, 'text': text,
                    **({'version': version} if version is not None else {})}
        names = {block.source for block in named_blocks(text)}

        def write():
            # The version each diagram the text names is approved at (WP-401): its newest, with the approval.
            shown = {row['name']: row['version'] for row in engine.diagram_store.listed(self.context_id)
                     if row['name'] in names} if names else {}
            return engine.run_store.approve_plan(self.context_id, {**approval, 'diagrams': shown} if shown else approval)
        changed = engine.write(write)
        if changed:
            engine._sessions_changed([self.context_id])
        return bool(changed)

    def write_plan_document(self, make) -> tuple:
        """Write the next version of the run's session's plan document (WP-330, `RunStore.write_plan_document`) on the
        storage writer, as this run's: (the version without its text, whether it was written now). The version the
        session's approval names is never removed for it (WP-331). What `make` raised is raised here."""
        engine = self._run.engine

        def write():
            approved = ((engine.run_store.get_session(self.context_id) or {}).get('plan_approval') or {}).get('version')
            return engine.run_store.write_plan_document(self.context_id, self.task_id, make,
                                                        () if approved is None else (approved,))
        return engine.write(write)

    def write_diagram(self, name: str, make, agent_id: Optional[str] = None, agent_name: Optional[str] = None) -> tuple:
        """Write the next version of the run's session's diagram `name` (WP-401, `diagram_store.write`) on the storage
        writer, as this run's, by its sub-agent `agent_id` where one drew it: (the version without its source, whether it was
        written now). The version the session's approval names is never removed for it. What `make` raised is raised here."""
        engine = self._run.engine

        def write():
            approval = (engine.run_store.get_session(self.context_id) or {}).get('plan_approval') or {}
            approved = (approval.get('diagrams') or {}).get(name)
            return engine.diagram_store.write(self.context_id, self.task_id, name, make, agent_id, agent_name,
                                              () if approved is None else (approved,))
        return engine.write(write)

    def named_diagram(self, name: str) -> Optional[dict]:
        """The newest version of the run's session's diagram `name`, with its source; None for none, or a removed one."""
        return self._run.engine.diagram_store.get(self.context_id, name)

    def named_diagrams(self) -> list:
        """The run's session's diagrams that are not removed (`diagram_store.listed`)."""
        return self._run.engine.diagram_store.listed(self.context_id)

    def project_diagram_names(self) -> list:
        """The names of the diagrams of the project the run's session is in, which its plan document shows where the session has none of the name (WP-468); none for a session in no project."""
        engine = self._run.engine
        project_id = (engine.run_store.get_session(self.context_id) or {}).get('project_id')
        return [] if project_id is None else engine.project_diagram_store.names(project_id)

    def plan_document(self, version: Optional[int] = None) -> Optional[dict]:
        """The run's session's plan document with its text, its newest version that is not superseded or the one numbered
        `version` (`RunStore.plan_document`); None for none, or for one cleared."""
        return self._run.engine.run_store.plan_document(self.context_id, version)

    def check_diagram(self, source: str) -> dict:
        """Whether a Mermaid source can be drawn, and if not why (`Engine.draw_diagram`, its form that only checks): what a
        tool that writes one tells its model."""
        return self._run.engine.draw_diagram({'source': source, 'scheme': 'light', 'check': True})

    def draw_diagram(self, source: str, scheme: str) -> dict:
        """A Mermaid source drawn (`Engine.draw_diagram`), for a tool that makes a file of it."""
        return self._run.engine.draw_diagram({'source': source, 'scheme': scheme})

    def plan_document_cleared(self) -> bool:
        """Whether the agent cleared the run's session's plan document and wrote none since (WP-334)."""
        return self._run.engine.run_store.plan_document_cleared(self.context_id)

    def began_after(self, run_id: str, other: str) -> bool:
        """Whether the session's run `run_id` was started after its run `other`; False where either is not there."""
        runs = [self._run.engine.run_store.get_run(each) for each in (run_id, other)]
        return None not in runs and runs[0]['ordinal'] > runs[1]['ordinal']

    @staticmethod
    def artifact_url(file) -> str:
        return 'tureen:artifact/' + file.id

    def text(self, role='assistant', name=None, subagent=None, message_id=None, metadata=None, batch=0.0) -> Streamed:
        """Open a text message; with the role `user`, a message to the run, where it is taken into account.
        `metadata` is the start's: what the message is (a conversation's turn), known before any of it is said.
        `batch` gathers its pieces and sends them at most that many seconds apart (`Streamed`)."""
        message_id = message_id or self.new_id()
        self.emit(ev.text_message_start(message_id, role, name, subagent, metadata))
        return self._streamed(Streamed(self, ev.TEXT_MESSAGE_START, message_id, subagent,
                                       lambda metadata=None: [ev.text_message_end(message_id, subagent, metadata)],
                                       batch))

    def reasoning(self, subagent=None, message_id=None, batch=0.0) -> Streamed:
        """Open a model's thinking: the span and its one message."""
        message_id = message_id or self.new_id()
        self.emit(ev.reasoning_start(message_id, subagent))
        self.emit(ev.reasoning_message_start(message_id, subagent))
        return self._streamed(Streamed(
            self, ev.REASONING_MESSAGE_START, message_id, subagent,
            lambda: [ev.reasoning_message_end(message_id, subagent), ev.reasoning_end(message_id, subagent)], batch))

    def _streamed(self, streamed):
        if streamed._batch:
            self._run.add_stream(streamed)  # what it has gathered is sent before the engine closes it
        return streamed

    def tool_call(self, name: str, arguments: Any, parent=None, subagent=None, call_id=None, origin=None,
                  metadata=None) -> str:
        """Write a whole tool call: its start (with `metadata`, a model's own call under Tureen's key), its
        arguments in one piece, its end. Returns its id."""
        call_id = call_id or self.new_id()
        self.emit(ev.tool_call_start(call_id, name, parent, subagent, origin, metadata))
        text = arguments if isinstance(arguments, str) else json.dumps(arguments, ensure_ascii=False)
        if text:
            self.emit(ev.tool_call_args(call_id, text, subagent))
        self.emit(ev.tool_call_end(call_id, subagent))
        return call_id

    def tool_result(self, call_id: str, content, message_id=None, subagent=None, metadata=None) -> str:
        message_id = message_id or self.new_id()
        self.emit(ev.tool_call_result(message_id, call_id, content, subagent, metadata))
        return message_id

    @contextmanager
    def step(self, name: str, subagent=None):
        """A step of a loop, or a turn of a conversation."""
        self.emit(ev.step_started(name, subagent))
        yield
        self.emit(ev.step_finished(name, subagent))

    def subagent(self, name: str, subagent_run_id=None, metadata=None, **parents) -> Subagent:
        subagent_run_id = subagent_run_id or self.new_id()
        self.emit(ev.subagent_started(subagent_run_id, name, metadata=metadata, **parents))
        return Subagent(self, subagent_run_id)

    # Control. None of these waits.

    @property
    def stopping(self) -> bool:
        return self._run.stop.is_set()

    def check(self):
        """Raise `Stopped` if the run was stopped."""
        if self._run.stop.is_set():
            raise Stopped()

    def keeping(self):
        """A hold: what the kind has, it keeps, though a stop is asked meanwhile. Use as `with context.keeping():`
        around writing what cannot be had again (an answer paid for), and end the stretch from inside it.

        Entering raises `Stopped` if a stop was asked already: what comes after a stop is dropped. Once the hold
        is taken, a stop asked waits; what the kind writes is not refused; and the stretch ends as the kind
        returns, after which the stop finds the run ended. An exception out of the block ends the hold, and a
        stop waiting then closes the run as a stop does. A stop with a deadline (the engine's, a delete's) waits
        no longer than it; one without waits `HOLD_SECONDS` and then drops what the kind writes after.
        """
        return self._run.keeping()

    def holding(self):
        """A short hold, for one piece the kind must write whole (an answer paid for, ended with its figures):
        use as `with context.holding():`. Entering raises `Stopped` if a stop was asked already. Inside it, a stop
        asked waits, and what the kind writes is not refused; on leaving it, a stop waiting closes the run as a
        stop does, keeping what was written. Any number of threads may hold one at once. A stop waits for them no
        longer than `keeping` is waited for."""
        return self._run.holding()

    def send_stream(self, streamed, quietly=False):
        """Send what `streamed` has gathered, taken and sent under the run's lock. Raises `Stopped` as `emit`
        does, unless `quietly`; a stop asked and not yet carried out leaves it gathered, for the close to send."""
        self._run.send_stream(streamed, quietly)

    def later(self, delay: float, function):
        """Call `function` on the engine's timer thread `delay` seconds from now; not at all once it stops."""
        self._run.later(delay, function)

    def closing(self, message_id: str, metadata: Any):
        """What the text message `message_id`, open, ends with if the engine closes it: metadata, or a function
        of none that gives it then. Safe from any thread."""
        self._run.set_closing(message_id, metadata)

    def on_cancel(self, hook: Any, subagent=None):
        """Call `hook` the moment the run is stopped: a `Gio.Cancellable` (its `cancel`) or a function. With
        `subagent`, also the moment that subagent alone, or one it descends from, is stopped
        (`runs/stopSubagent`); a subagent with no such hook cannot be stopped alone."""
        self._run.add_cancel_hook(hook, subagent)

    def spent(self, usage=None, metadata=None):
        """Say what the stretch has used so far (`usage` a list of token usages, `metadata` its figures): the
        event that closes it carries this when the kind's own outcome says nothing, a stop's and a failure's
        included, so what was paid for is not lost. `metadata` may be a function, called as the stretch closes
        for figures that are known only then (how long it ran). Each call replaces the one before; safe from any
        thread."""
        self._run.spend(usage, metadata)

    def safe_point(self):
        """Where the kind could stop and carry on later: raises `Paused` if a pause was asked, `Stopped` if a stop."""
        self.check()
        if self._run.take_pause():
            raise Paused()

    def pause_asked(self) -> bool:
        """Whether a pause was asked that no safe point has taken yet; looking does not take it."""
        return self._run.pause_asked()

    def close_owned(self, owner: str):
        """End what the subagent `owner` left open in the stretch, as a stop ends it: its open calls, messages,
        reasoning and steps, and a `Stopped` result for each of its calls with none; the subagent's own end is the
        kind's to write. Raises `Stopped` once the run is stopped."""
        self._run.close_owned(owner)

    def steering(self) -> list:
        """Take the messages sent to the working run since the last call, writing each into the log here as a
        `user` text message. Returns the messages, as A2A messages."""
        return self._run.take_steering()

    def compact_asked(self) -> Optional[dict]:
        """Take the compact the person asked for since the last call (`Engine.compact_session`): `{'words'}`, theirs on
        what to keep, or None; None where none waits. It lives as a message sent to the run does before it is taken: in
        memory, until the stretch closes, which says in the log that it was not made."""
        return self._run.take_compact()

    # Ending.

    def interrupt(self, reason: str, message=None, tool_call_id=None, response_schema=None, options=None, risk=None,
                  interrupt_id=None, expires=True, subagent=None, metadata=None) -> dict:
        """An interrupt to ask with; it expires after `approval.wait_seconds` unless `expires` is False. `metadata`
        holds more of Tureen's own members, kept beside the options and the risk."""
        expires_at = self._run.expires_at() if expires else None
        return ev.interrupt(interrupt_id or self.new_id(), reason, message, tool_call_id, response_schema, expires_at,
                            options, risk, subagent, metadata)

    def restamped(self, item: dict) -> dict:
        """`item`, an interrupt `interrupt` made, its expiry counted again from now, by the same rule (an agent's
        question kept while the run's other agents finished their turns, WP-259); one that does not expire as it
        is."""
        if item.get('expiresAt') is None:
            return item
        return {**item, 'expiresAt': self._run.expires_at()}

    @staticmethod
    def ask(interrupts: Iterable[dict]) -> Ask:
        return Ask(list(interrupts))

    @staticmethod
    def pending(tool_call_ids: Iterable[str]) -> Pending:
        return Pending(list(tool_call_ids))

    @staticmethod
    def finish(artifacts: Iterable[dict] = (), usage=None, metadata=None, result=None) -> Finish:
        return Finish(list(artifacts), usage, metadata, result)

    @staticmethod
    def cancelled(usage=None, metadata=None) -> Cancel:
        return Cancel(usage, metadata)

    @staticmethod
    def fail(message: str, code=None, usage=None, metadata=None) -> Fail:
        return Fail(message, code, usage, metadata)

    def artifact(self, parts: Iterable[dict], name=None) -> dict:
        """A result of the run, as an A2A artifact with a new id; `name` is its handle (`text#1`)."""
        return rec.artifact(self.new_id(), parts, name=name)

