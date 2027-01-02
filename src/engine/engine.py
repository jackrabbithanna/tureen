"""The engine: starts runs, writes their events, lets readers follow them, takes what is sent to them, stops them.

Its methods are the in-process form of the calls the specification gives (`SendMessage`, `GetTask`,
`ListTasks`, `CancelTask`, `SubscribeToTask`, `events/subscribe`, `runs/pause`, and `runs/stopSubagent`, which
the specification does not have yet): every argument and result is
the plain record that crosses the socket, and every refusal an `EngineError` carrying its code.

Threads. Each run's stretch runs on one of `MAX_RUNNING` worker threads; the next run waits, submitted. Every
write goes to the storage writer thread, which commits and then, still on that thread, hands the event or
change to the run's `Feed`, so readers see commits in commit order and never an event that is not stored.
A passing event is handed over by the run's own thread. Each reader has a thread of its own that calls its
function; the engine only puts into the reader's queue. One timer thread watches interrupts that expire.
`_Run.lock` keeps one run's writes in order (it is held for one write at a time, never around a step, and
never while the kind is called, `tools` included);
`Feed.lock` guards a run's readers and its text in progress; `Engine._lock` guards the tables of runs,
feeds and subscriptions. No lock is held while a reader's function or a kind is called.
"""
import base64
import dataclasses
import functools
import heapq
import itertools
import json
import logging
import queue
import threading
import time
import uuid
from contextlib import contextmanager, nullcontext
from datetime import datetime
from gettext import gettext as _
from typing import Any, Callable, NamedTuple, Optional, cast

import jsonschema
from gi.repository import Gio

from ..artifact_ids import URL_PREFIX, ArtifactError, parse_artifact_url
from ..history import QUICK
from .. import chatgpt_reasons, project_models, project_words, quick_model
from ..agent import presets
from ..providers import ProviderError, provider_class
from ..plan_work_store import TaskNews, agree, seen
from ..project_store import ProjectError
from ..run_store import KeptDetails, RunChange, RunFinished, SessionBusy, SessionTaken, StaleGeneration
from ..settings_registry import RECORD_COMMANDS
from ..settings_descriptors import MalformedSettings, SettingRefused
from ..tools import target as targets
from . import events as ev
from . import names, own, plan_work, plans
from . import project_models as models_led
from . import records as rec
from .errors import (ClientNotPermittedError, ContentTypeNotSupportedError, EngineError, SessionNotFoundError,
                     TaskGenerationMismatchError,
                     TaskNotCancelableError, TaskNotFoundError, UnsupportedOperationError, invalid)
from .feed import DELETED, ENDS, FINISHED, STOPPED, UNCLOSED, UNSUBSCRIBED, Feed, Outbox, key_of, replay_after
from .agents import AgentCalls
from .project_diagrams import ProjectDiagramCalls
from .project_plans import ProjectPlanCalls, not_started
from .projects import ProjectCalls, refused as project_refused
from .artifacts import ArtifactCalls
from .diagrams import DiagramCalls
from .drafts import DraftCalls
from .changes import ChangeCalls
from .folders import FolderCalls
from .hosts import HostCalls
from .imports import ImportCalls
from .instructions import InstructionCalls
from .jobs import JobCalls
from .library import LibraryCalls
from .models import ModelCalls
from .notes import NoteCalls
from .notices import NoticeCalls
from .ordering import ACTIVE, OrderViolation, StreamOrder
from .recipes import RecipeCalls
from .roles import RoleCalls
from .rules import RuleCalls
from .servers import ServerCalls
from .run import Ask, Cancel, Fail, Finish, Paused, Pending, RunContext, RunKind, Stopped
from .schema import SchemaViolation
from .sessions import SessionCalls, quick_refusal
from .settings import SettingCalls
from .settings_import import SettingImportCalls
from .skill_imports import SkillImportCalls
from .skill_making import SkillMakingCalls
from .skill_updates import SkillUpdateCalls
from .skillsmp import SkillsMPCalls
from .skills import SkillCalls
from .tools import ToolCalls
from .messages import MessageCalls
from .upkeep import UpkeepCalls

log = logging.getLogger(__name__)

# How many runs work at once, across sessions. The next waits in TASK_STATE_SUBMITTED for a worker.
MAX_RUNNING = 4
# How many live items a reader may have waiting before it is dropped.
QUEUE_LIMIT = 2000
# How often the text so far of something being written is kept on its start event's row, in seconds.
CONTENT_SECONDS = 1.0
# How long a subscription waits for the engine to hand on a number it has committed but not yet published.
PUBLISH_SECONDS = 2.0
# How long `stop` has, for its cancels' writes and for the threads to end. Other writes have no limit: a write
# waits as long as the writer works through its queue, however long another store's job takes (a rebuild, a
# sweep); only a writer stopped by a failed job, or closed, refuses it.
STOP_SECONDS = 5.0
# How long a stop with no deadline of its own waits for a kind keeping what it has (`RunContext.keeping`).
HOLD_SECONDS = 30.0
JOIN_GRACE_SECONDS = 1.0
# The code of a run closed unfinished: by a restart (`run_store`), or by a stop that interrupts.
INTERRUPTED = 'interrupted'
# An interrupt whose expiry could not be written is tried again after this, a few times; then a restart does it.
EXPIRY_RETRY_SECONDS = 2.0
EXPIRY_RETRIES = 3
# How long past its expiry an open question still keeps a daemon nobody is attached to, while its expiry is written
# (and tried again): after that it is a restart's to expire.
EXPIRY_LATE_SECONDS = EXPIRY_RETRY_SECONDS * (EXPIRY_RETRIES + 1)
# How many times a run or a feed is read again when the run moved while it was being read.
READ_TRIES = 5
# How long an interrupt waits when the run's settings say nothing, in seconds.
WAIT_SECONDS = 300

LIST_PAGE, LIST_MOST = 50, 100
PROFILE_ORIGIN = {'tab': 'window', 'cli': 'cli', 'mcp': 'mcp', 'agent': 'window'}
# The profile of a client of kind `command` (`names.CLIENT_KINDS`), and of no other kind.
COMMAND_PROFILE = 'cli'
# Who gave an answer the daemon's MCP server took from an outside client's own user (`answer_as_client`), as its
# resume entry's metadata says (`answeredBy`).
CLIENT = 'client'
# The kinds that run as an agent (`names.run_profile`).
AGENT_KINDS = names.AGENT_KINDS
TITLE_LENGTH = 80
# The kinds of session a compact is made in (`Engine.compact`).
COMPACTED = ('agent', 'chat')
# What a quick ask's session holds is a plain chat: a request naming any of these, with a value, is refused.
NOT_QUICK = ('preset', 'recipeId', 'recipeName', 'document', 'tools', 'toolNames', 'knowledge', 'askSearch')


class EngineFault(EngineError):
    """A write the engine could not make: the storage refused it or did not answer. An internal error (-32603)."""


class Holder:
    """A connection that may write, as the engine knows it (`Engine.holder`), its client's `kind` (`clientInfo.kind`):
    who started a run (the one connection beside a window that may answer it, `Engine.may_answer`), who is attached
    to be asked (`Engine.reachable`), and, for a command, the sessions its runs make that are not kept (`keep:
    none`): such a session is deleted once its run has ended and its holder has let go (`Engine.let_go`, as the
    connection closes), so the command reads what the run left before it goes. `gone` once let go."""
    __slots__ = ('gone', 'kind', 'notify', 'plan_listener', 'pending', 'discovery', 'signing', 'lock')

    def __init__(self, kind: str = 'command'):
        self.notify: Any = None
        self.plan_listener = False
        self.pending: dict = {}
        self.signing: Any = None
        self.discovery: set = set()
        self.lock = threading.Lock()
        self.gone = False
        self.kind = kind


class _Asking(NamedTuple):
    """A run's open question, as the engine holds it while the run waits: the number of the event that asked
    (`closing`), when it expires (seconds since the epoch; None for a question with no expiry, a pause), the run's
    `approval.wait_seconds`, and whether the connection that started the run answers its questions (a window's, or
    a command's with a terminal, `canAnswer`), rather than only a window (a command's `askWindow`, an outside
    client's); and whether the outside client that started it asks its own user (`records.asks_client`), whom the
    daemon's MCP server reaches for as long as the question is open."""
    closing: int
    expires: Optional[float]
    wait: float
    starter_answers: bool
    client: bool = False


def _wire(value):
    """A value as it crosses the socket: written to JSON and read back."""
    return json.loads(json.dumps(value, ensure_ascii=False, allow_nan=False))


def _said(text: str, code: Optional[str] = None, of_task: bool = False) -> dict:
    """`status.message`: a person is told why the run waits or failed; with `code` (`names.CODES`), a client is
    told why in its metadata, under Tureen's key (`{EXT: {code}}`): a rejection for a model not allowed says
    `refused`, which a command's exit status reads (`cli.runner`). `of_task`, that it says something of a task of a project's plan
    (`plan_work.untold`)."""
    ours: dict = {**({'code': code} if code else {}), **({ev.PLAN_TASK: True} if of_task else {})}
    return rec.message(str(uuid.uuid4()), rec.ROLE_AGENT, [rec.text_part(text)], metadata={rec.EXT: ours} if ours else None)


def _status(task_id, context_id, state, said=None) -> RunChange:
    return RunChange(rec.status_update(task_id, context_id, rec.status(state, said)), state, said)


def _raw(part: dict) -> bytes:
    raw = part['raw']
    return base64.b64decode((raw + '=' * (-len(raw) % 4)).replace('-', '+').replace('_', '/'))


def _when(text: str) -> float:
    return datetime.fromisoformat(text.replace('Z', '+00:00')).timestamp()


def _targets(record: dict) -> list:
    found = [record['target']] if 'target' in record else []
    found += record.get('targets', [])
    found += [participant['target'] for participant in record.get('participants', [])]
    return found


def _request_layer(record: dict) -> Optional[dict]:
    layer = {key: record[key] for key in ('overrides', 'allowedModels', 'roles') if key in record}
    return layer or None


def _settled(looks: list, settings: dict) -> dict:
    """A session's settings once a run may start of whose models `looks` were good or agreed to (`project_models.settled`)."""
    if not settings.get(project_models.PART):
        return settings
    part = models_led.settled(settings, looks)
    rest = {name: value for name, value in settings.items() if name != project_models.PART}
    return rest if part is None else {**rest, project_models.PART: part}


def _settings_for_new(context_id: str) -> Exception:
    return invalid(f'sessionSettings: the session {context_id} is there already; only a request that makes its session '
                   'gives it settings, and a session\'s settings are changed with sessions/update',
                   ('message', 'metadata', rec.EXT, 'sessionSettings'))


def _project_for_new(context_id: str) -> Exception:
    return invalid(f'projectId: the session {context_id} is there already; only a request that makes its session puts it in '
                   'a project, and a session is moved with sessions/update', ('message', 'metadata', rec.EXT, 'projectId'))


class _Reading:
    """What `chat_run.prepare` reads of a run's context, for a request no run is made of (`Engine.count_tokens`): it
    writes nothing, and what would fail the run is raised in its words. `led` is as `RunContext.led`."""
    task_id = None
    project_id: Optional[str] = None  # the project the run would begin in
    led: Any = None

    def __init__(self, engine, message: dict, context_id: Optional[str], values: dict):
        self._engine, self.message, self.context_id, self.settings = engine, message, context_id, values

    def read_artifact(self, artifact_id: str) -> tuple:
        """(bytes, media type) of an artifact the message or a run of its session holds, the message's checked before."""
        store = self._engine.artifact_store
        row = store.get(artifact_id)
        if row is None:
            raise KeyError(artifact_id)
        try:
            return store.read(artifact_id), row['media_type']
        except ArtifactError as exc:
            raise KeyError(artifact_id) from exc

    def keep_pages(self, _artifact_id: str, _pages: int) -> None:
        """Kept as the message is sent, not now."""

    def check(self) -> None:
        """Nothing stops it but its time."""

    def fail(self, words: str, *_args: Any, **_more: Any) -> None:
        raise ValueError(words)


def _no_summary() -> Exception:
    return UnsupportedOperationError(_('There is no earlier summary to rebuild from.'))


def _title(message: dict) -> str:
    text = next((part['text'] for part in message['parts'] if 'text' in part), '')
    line = text.strip().splitlines()[0] if text.strip() else ''
    return line[:TITLE_LENGTH]


def _without_draft(message: dict) -> dict:
    """The message as the run stores it: the draft it names is consumed, not kept."""
    metadata = {key: value for key, value in (message.get('metadata') or {}).items() if key != rec.EXT}
    kept = {key: value for key, value in message.items() if key != 'metadata'}
    return {**kept, 'metadata': metadata} if metadata else kept


def _params(params, allowed, required=()):
    if not isinstance(params, dict):
        raise invalid('The params are a JSON object')
    for key in params:
        if key not in allowed:
            raise invalid(f'No field {key!r}', (key,))
    for key in required:
        if key not in params:
            raise invalid(f'{key!r} is required', (key,))
    return params


def _text(params, key):
    value = params.get(key)
    if not isinstance(value, str) or not value:
        raise invalid(f'{key} names a task', (key,))
    return value


def _number(params, key, name='number'):
    value = params.get(key)
    if value is None:
        return None
    try:
        number = rec.read_int64(value)
    except rec.InvalidRecord:
        raise invalid(f'{key} is a {name}', (key,)) from None
    if number < 0:
        raise invalid(f'{key} is a {name}', (key,))
    return number


def task_from(row: dict, changes: list) -> dict:
    """The whole task, built from its A2A changes up to the last of `changes`: its status, artifacts and generation."""
    status, artifacts, updated = rec.status(rec.SUBMITTED), {}, row['created_at']
    for _generation, at, item in changes:
        (key, body), = item.items()
        if key == 'task':
            status = body['status']
            artifacts = {a['artifactId']: a for a in body.get('artifacts', [])}
        elif key == 'statusUpdate':
            status = body['status']
        elif key == 'artifactUpdate':
            artifact = body['artifact']
            known = artifacts.get(artifact['artifactId'])
            if body.get('append') and known is not None:
                artifact = {**known, 'parts': known['parts'] + artifact['parts']}
            artifacts[artifact['artifactId']] = artifact
        updated = at
    generation = changes[-1][0] if changes else 1
    return rec.task(row['id'], row['session_id'], status, generation, list(artifacts.values()),
                    created_at=rec.timestamp(row['created_at']), updated_at=rec.timestamp(updated))


class _Run:
    """One run the engine is writing, or may write again: its order, its flags, what was sent to it.

    Pending work is not kept here beyond a stretch: a `_Run` made again from the log, after a wait or a
    restart, carries on as the first did.
    """

    def __init__(self, engine: 'Engine', row: dict, kind: Optional[RunKind], feed: Feed, message=None):
        self.engine = engine
        self.run_store, self.artifact_store = engine.run_store, engine.artifact_store
        self.task_id, self.context_id = row['id'], row['session_id']
        self.kind_name, self.kind = row['kind'], kind
        self.request = row['request']
        self.message = message
        self.feed = feed
        self.lock = threading.RLock()
        self.stop = threading.Event()
        self.plan_access: plans.Access | None = None
        self._pause = threading.Event()
        self._hooks: list = []
        # Hooks of one subagent (`RunContext.on_cancel(hook, subagent=)`), called when it alone, or one it descends
        # from, is stopped too; and the subagents stopped so in this stretch.
        self._subagent_hooks: dict = {}
        self._stopped_subagents: set = set()
        self._steering: list = []
        # A compact the person asked for that the kind has not taken yet: `{'words': what to keep, or None}`.
        self._compact: Optional[dict] = None
        self._hooks_lock = threading.Lock()
        # What the kind said the stretch has used so far (`RunContext.spent`): (usage, metadata), written on the
        # event that closes it when the kind's own outcome says nothing, a stop's and a failure's included.
        self.told: tuple = (None, None)
        self.stretch_id = ''  # the stretch open now, or the last one
        self.input: dict = {}
        self.stretch_open = False
        self.terminal = row['state'] in rec.TERMINAL
        self.first_stretch = True
        self.pending_input: Optional[tuple] = None  # (messages, resume) for a stretch a worker opens
        self.last_asked: list = []
        self.last_pending: list = []
        self.fault: Optional[BaseException] = None
        self._cancels = 0  # cancels in progress, which close the run themselves
        # A hold the kind took (`RunContext.keeping`): from then until its stretch is written as it says, a stop
        # waits, and what the kind writes is not refused. Set when there is none.
        self._held = False
        # Short holds (`RunContext.holding`) taken and not yet left; a stop waits for these too.
        self._holds = 0
        self._hold_over = threading.Event()
        self._hold_over.set()
        self.write_until: Optional[float] = None  # a stopping engine's deadline for this run's writes
        self.expiry_failures = 0
        self.order = self._rebuild()
        current = self.run_store.get_run(self.task_id)
        if current is not None and current['state'] in rec.TERMINAL:
            self.terminal = True  # the row read before was older than the log
        if self.message is None:
            self.message = next((item['messageUpdate']['message'] for _g, _a, item in self.run_store.read_changes(self.task_id)
                                 if 'messageUpdate' in item), None)
        self._saved: dict = {}
        # What the kind said each text message it has open ends with if the engine closes it (a stop, a pause):
        # its metadata, or a function giving it then. Kept for the open stretch only.
        self._ends_with: dict = {}
        # The streams of the open stretch that gather their pieces, by key: what they hold is sent before the
        # engine closes them.
        self._streams: dict = {}

    # The order, from the log.

    def _rebuild(self) -> StreamOrder:
        stretches, messages = self.run_store.used_ids(self.context_id, except_run=self.task_id)
        order = StreamOrder(self.context_id, stretches, messages)
        self.spent_before = None
        for row in self.run_store.read_events(self.task_id):
            event = order.check(row['event'])
            if event['type'] in (ev.RUN_FINISHED, ev.RUN_ERROR):
                self.spent_before = ev.add_usage(self.spent_before, event.get('usage'))
            if event['type'] == ev.RUN_STARTED:
                self.first_stretch = False
                self.stretch_id, self.input = event['runId'], event['input']
            elif event['type'] in (ev.RUN_FINISHED, ev.RUN_ERROR):
                outcome = event.get('outcome', {})
                self.last_asked = outcome.get('interrupts', []) if outcome.get('type') == 'interrupt' else []
                self.last_pending = outcome.get('pendingToolCallIds', []) if outcome.get('type') == 'success' else []
                if self._only_asked_to_begin():
                    self.first_stretch = True
        self.stretch_open = order.state == ACTIVE
        return order

    def _only_asked_to_begin(self) -> bool:
        """Whether the last stretch did nothing but ask whether to begin (`plan_work`), so that the next is the first as the kind sees it."""
        return bool(self.last_asked) and all(ev.asks_to_begin(item) for item in self.last_asked)

    def _reset(self):
        """A write was refused or an event did not pass: the order, and what follows from it, are the log's again."""
        try:
            self.order = self._rebuild()
        except Exception:
            log.exception('The order of run %s could not be read back from the log', self.task_id)

    def read_events(self, after=0):
        return self.run_store.read_events(self.task_id, after)

    def read_other(self, task_id):
        """Another run of this run's session: (its row, its stored events, the message that started it). Any
        other run, this one, or one not stored raises KeyError."""
        row = self.run_store.get_run(task_id) if isinstance(task_id, str) and task_id != self.task_id else None
        if row is None or row['session_id'] != self.context_id:
            raise KeyError(task_id)
        message = next((item['messageUpdate']['message'] for _g, _a, item in self.run_store.read_changes(task_id)
                        if 'messageUpdate' in item), None)
        return row, self.run_store.read_events(task_id), message

    def tools(self):
        """What the kind offers the model in this stretch. Called before any lock is taken. A kind that leaves
        tools out as the run goes (`left_out(record, events)`: an outside server that did not start) has them taken
        from what it says."""
        if self.kind is None:
            return None
        offered = self.kind.tools(self.request)
        left_out = getattr(self.kind, 'left_out', None)
        if offered and left_out is not None:
            gone = left_out(self.request, [row['event'] for row in self.read_events()])
            if gone:
                offered = [tool for tool in offered if tool.get('name') not in gone] or None
        return offered

    def tools_or_error(self):
        """`tools()`, and what it raised: (None, the error) when the kind failed to say."""
        try:
            return self.tools(), None
        except BaseException as exc:
            log.exception('The kind %s could not say what tools it offers', self.kind_name)
            return None, exc

    def context_messages(self):
        return self.run_store.context_messages(self.context_id)

    def kept_details(self):
        return KeptDetails()

    def context_details(self, kept=None):
        return self.run_store.context_details(self.context_id, kept)

    def newest_activity(self, activity_type, runs=None):
        return self.run_store.newest_activity(self.context_id, activity_type, runs)

    def expires_at(self) -> str:
        wait = self.request.get('settings', {}).get('approval.wait_seconds', {}).get('value') or WAIT_SECONDS
        return rec.timestamp(time.time() + wait)

    def write_artifact(self, data, media_type, kind=None):
        return self.artifact_store.write(data, media_type, kind)

    def handle(self, artifact_id):
        """The handle (`image#3`) an artifact of this run was given as its row was stored; KeyError for one that
        is not this run's, None for one stored with no handle."""
        row = self.artifact_store.get(artifact_id)
        if row is None or row['run_id'] != self.task_id:
            raise KeyError(artifact_id)
        return row['name']

    def store_artifact(self, data, media_type, kind=None):
        """Write bytes as an artifact taken by this run, file then row, the row apart from any event; its row (with
        its handle as `name` when `kind` is given). Refused with `Stopped` once the run is stopped or ended. A row
        that could not be written leaves no file."""
        with self.lock:
            if self.stop.is_set() or self.terminal:
                raise Stopped()
        file = self.artifact_store.write(data, media_type, kind)
        try:
            return self.engine.write(lambda: self.artifact_store.add(file, run_id=self.task_id), until=self.write_until)
        except BaseException:
            self.artifact_store.remove_files([file.id])  # the row's job never ran, or ran and was rolled back
            raise

    def keep_pages(self, artifact_id, pages):
        """Keep a PDF's pages, counted as it was first read to be sent, on its row where it has none."""
        self.engine.write(lambda: self.artifact_store.set_pages(artifact_id, pages), until=self.write_until)

    def artifact_named(self, handle):
        """The row of the artifact of this run's session with the handle `handle`, one a run of the session took;
        None for none."""
        row = self.artifact_store.find(self.context_id, handle)
        return row if row is not None and row['run_id'] is not None else None

    def read_artifact(self, artifact_id):
        """(bytes, media type) of an artifact this run made or its message names, or one another run of its
        session made or was given (a chat sends an earlier turn's images again); KeyError for any other."""
        named = {part['url'] for part in (self.message or {}).get('parts', []) if isinstance(part.get('url'), str)}
        row = self.artifact_store.get(artifact_id)
        if row is None or (row['run_id'] != self.task_id and URL_PREFIX + artifact_id not in named
                           and not self._in_session(row['run_id'])):
            raise KeyError(artifact_id)
        try:
            return self.artifact_store.read(artifact_id), row['media_type']
        except ArtifactError as exc:
            raise KeyError(artifact_id) from exc

    def _in_session(self, run_id):
        """Whether `run_id` is a run of this run's session: one that holds an artifact (a draft's holds none)."""
        other = self.run_store.get_run(run_id) if isinstance(run_id, str) else None
        return other is not None and other['session_id'] == self.context_id

    # Control, from other threads. None of these waits for the kind.

    def add_cancel_hook(self, hook, subagent=None):
        with self._hooks_lock:
            self._hooks.append(hook)
            if subagent is not None:
                self._subagent_hooks.setdefault(subagent, []).append(hook)
            stopped = self.stop.is_set() or subagent in self._stopped_subagents
        if stopped:
            self._call(hook)

    def _announced(self, subagent) -> None:
        """A subagent announced, again where it ended in the stretch and goes on (Tureen, WP-258): the run forgets
        that it was stopped and the hooks it gave before, so that it can be stopped alone again by those it gives
        now. Called with `lock` held."""
        with self._hooks_lock:
            self._stopped_subagents.discard(subagent)
            self._subagent_hooks.pop(subagent, None)

    def stop_subagent(self, subagent) -> str:
        """Stop one subagent of the open stretch and every working one that descends from it: their hooks are
        called, and the kind ends each as it says, while the run goes on. Says `stopped`; `not-working` when no
        such subagent is working (or the run is being stopped); `no-hook` when the kind gave it no hook, so
        nothing would stop it. A subagent stopped already is not stopped again, and says `stopped`, until it is
        announced again (`_announced`)."""
        with self.lock:
            if not self.stretch_open or self.terminal or subagent not in self.order.active:
                return 'not-working'
            descendants = self.order.descendants(subagent) & self.order.active
        with self._hooks_lock:
            if self.stop.is_set():
                return 'not-working'
            if not self._subagent_hooks.get(subagent):
                return 'no-hook'
            stopping = [one for one in [subagent, *sorted(descendants)] if one not in self._stopped_subagents]
            self._stopped_subagents.update(stopping)
            hooks = [hook for one in stopping for hook in self._subagent_hooks.get(one, ())]
        for hook in hooks:
            self._call(hook)
        return 'stopped'

    def spend(self, usage=None, metadata=None):
        with self.lock:
            self.told = (usage or None, metadata or None)

    @staticmethod
    def _call(hook):
        try:
            (hook.cancel if hasattr(hook, 'cancel') else hook)()
        except Exception:
            log.exception('A cancel hook raised')

    def take_pause(self) -> bool:
        if self._pause.is_set():
            self._pause.clear()
            return True
        return False

    def pause_asked(self) -> bool:
        """Whether a pause was asked and not yet taken (`take_pause`), which this leaves as it is."""
        return self._pause.is_set()

    def ask_pause(self) -> bool:
        """Ask for a pause at the stretch's next safe point; False when no stretch is open to take it."""
        with self.lock:
            if not self.stretch_open or self.terminal or self.stop.is_set():
                return False
            self._pause.set()
            return True

    def add_steering(self, message):
        with self._hooks_lock:
            self._steering.append(message)

    def steering_ids(self):
        with self._hooks_lock:
            return {message['messageId'] for message in self._steering}

    def take_steering(self) -> list:
        with self._hooks_lock:
            taken, self._steering = self._steering, []
        for message in taken:
            text = ''.join(part['text'] for part in message['parts'] if 'text' in part)
            self.emit(ev.text_message_start(message['messageId'], 'user'))
            if text:
                self.emit(ev.text_message_content(message['messageId'], text))
            self.emit(ev.text_message_end(message['messageId']))
            self.engine.message_read(message['messageId'])
        return taken

    def ask_compact(self, words: Optional[str]):
        """Keep a compact asked for until the kind takes it (`take_compact`); one that waits already has its words
        replaced."""
        with self._hooks_lock:
            self._compact = {'words': words}

    def take_compact(self) -> Optional[dict]:
        with self._hooks_lock:
            taken, self._compact = self._compact, None
        return taken

    def _leave_compact(self, waits: bool):
        """As the stretch closes: say in the log that a compact asked for and not taken is not made. Nothing is written
        where none waits, nor of a run stopped before it began. Called with `lock` held."""
        if self.take_compact() is None or not self.stretch_open:
            return
        words = (_('Compact was not made: the run waits for an answer.') if waits else
                 _('Compact was not made: the run stopped or ended before its next request.'))
        self._write(ev.custom(ev.COMPACT, {'state': ev.COMPACT_LEFT, 'text': words}))

    # Writing: one path for every event.

    def emit(self, event: dict, artifacts=()):
        with self.lock:
            if (self.stop.is_set() and not self._held and not self._holds) or not self.stretch_open or self.terminal:
                raise Stopped()
            if self.fault is not None:
                raise EngineFault(f'The run has already failed: {self.fault}')
            try:
                self.order.check(event)
            except (OrderViolation, SchemaViolation) as exc:
                self.fault = exc
                self._reset()
                raise
            if event['type'] == ev.SUBAGENT_STARTED:
                self._announced(event['subagentRunId'])
            if event['type'] in ev.PASSING:
                self._passing(event)
                return None
            return self._store(event, artifacts=artifacts)

    def _passing(self, event):
        sequence, text = self.feed.passing(event)
        now = time.monotonic()
        if sequence is not None and now - self._saved.get(sequence, now) >= CONTENT_SECONDS:
            self._saved[sequence] = now
            task_id = self.task_id
            self.engine.submit(lambda: self.run_store.set_content(task_id, sequence, text))

    def _store(self, event, changes=(), artifacts=(), then: Optional[Callable] = None, expected=None, check: Optional[Callable] = None):
        """Store a checked event, and with it its changes, in one transaction; then hand them to the feed.

        Called with `lock` held. A refused write leaves the order as the log has it: a refusal of the
        generation, of a finished run or for a task that changed (`check`, `RunStore.append_event`'s) is raised as it is, anything else marks the run as failed.
        """
        changes = list(changes)
        kind = event['type']
        saves = []
        if kind in ENDS:
            sequence, text = self.feed.content(ENDS[kind], key_of(event))
            if sequence is not None and text:
                saves.append((sequence, text))
        elif kind == ev.RUN_ERROR:
            saves = [(sequence, text) for sequence, text in self.feed.contents() if text]
        at = time.time()
        stretch, task_id = self.stretch_id, self.task_id

        def job():
            for sequence, text in saves:
                self.run_store.set_content(task_id, sequence, text)
            sequence, generation = self.run_store.append_event(task_id, stretch, event, at, artifacts=list(artifacts),
                                                               changes=changes, expected_generation=expected, check=check)
            self.feed.stored(sequence, event)
            first = generation - len(changes) + 1
            for number, change in enumerate(changes, first):
                self.engine.published(self, number, rec.stamp(change.record, number, at), change.state)
            if then is not None:
                then()
            return sequence
        try:
            sequence = self.engine.write(job, until=self.write_until)
        except Exception as exc:
            self._reset()
            if isinstance(exc, (KeyError, RunFinished)) and self.engine.deleted(self.context_id):
                # Its session was deleted: nothing more of the run is kept, and nothing more is said of it.
                self.terminal, self.stretch_open = True, False
                self.engine.ended(self)
                raise Stopped() from None
            if isinstance(exc, RunFinished):
                # Another run in memory closed it: this one is finished too, and forgotten.
                self.terminal, self.stretch_open = True, False
                self.engine.ended(self)
            if isinstance(exc, (StaleGeneration, RunFinished, TaskNews)):
                raise
            self.fault = exc
            if isinstance(exc, EngineFault):
                raise
            raise EngineFault(str(exc)) from exc
        if kind in ev.CONTENT:
            self._saved[sequence] = time.monotonic()
        elif kind in (ev.TOOL_CALL_RESULT, ev.CUSTOM):
            self.engine.plan_version_given(task_id, sequence, event)
        return sequence

    def _change(self, change: RunChange, expected=None, then=None):
        at, task_id = time.time(), self.task_id

        def job():
            generation = self.run_store.record_change(task_id, change, at, expected_generation=expected)
            self.engine.published(self, generation, rec.stamp(change.record, generation, at), change.state)
            if then is not None:
                then()
            return generation
        return self.engine.write(job)

    def _write(self, event, *changes, then=None, expected=None, check=None):
        """An event the engine writes itself, with its changes: checked, then stored. Called with `lock` held."""
        try:
            self.order.check(event)
        except (OrderViolation, SchemaViolation):
            self._reset()
            raise
        return self._store(event, [change for change in changes if change is not None], then=then, expected=expected,
                           check=check)

    # Stretches.

    def open_stretch(self, messages=(), resume=None, working=True, tools=None, before=(), expected=None, then=None,
                     check=None):
        """Write `RUN_STARTED` echoing the request, and the results of tool calls the user answered. `lock` held.

        `tools` is what `tools()` gave, asked before the lock was taken. `before` are changes committed with
        `RUN_STARTED`, ahead of its WORKING (the answer that opens it), refused unless the run is at
        `expected`, and where `check`, given that transaction's connection, raises; `then` is called once they are, on the writer. Raises when `RUN_STARTED` is not stored, and then nothing has changed; a result that
        cannot be restated after it leaves the run failed, for the worker to close.

        The message of the first stretch is read by no agent where that is opened only to be closed (not `working`: a run stopped in the queue), nor where the run's session is being deleted, which a worker
        may find as it opens it. The comments on a plan that went in it are then the plan's again (`Engine.message_dropped`) before it is in the log: where that cannot be kept, this raises too, and the
        message never is. A session whose deletion began as `RUN_STARTED` was written is found after it.
        """
        first = not self.stretch_id
        if first and (not working or self.engine.deleted(self.context_id)):
            for sent in messages:
                if sent.get('role') == 'user':
                    self.engine.message_dropped(sent['id'], self.write_until)
        self._pause.clear()
        self.told = (None, None)
        # Consent precedes the kind's own unsent marker, even when Stop opens this stretch.
        if self.first_stretch and self.plan_access is not None and self.plan_access.bound:
            self.told = (None, ev.tureen_metadata(asked=False))
        with self._hooks_lock:
            self._subagent_hooks, self._stopped_subagents = {}, set()
        self.stretch_id = str(uuid.uuid4())
        self.input = ev.run_input(self.context_id, self.stretch_id, self.task_id, self.request, messages, tools, resume)
        working_change = _status(self.task_id, self.context_id, rec.WORKING) if working else None
        self._write(ev.run_started(self.context_id, self.stretch_id, self.input), *before, working_change,
                    then=then, expected=expected, check=check)
        self.stretch_open = True
        gone = first and self.engine.deleted(self.context_id)
        for sent in self.input['messages']:
            if sent['role'] == 'user':  # comments on a plan may have gone in it (`project_comment_store.carry`)
                if gone:
                    self._give_back(sent['id'])
                else:
                    self.engine.message_read(sent['id'])
        self._saved.clear()
        self._ends_with.clear()
        for streamed in self._streams.values():
            streamed.close()  # one of a stretch that ended: its timer finds it closed
        self._streams.clear()
        try:
            for given in messages:
                if given.get('role') == 'tool':
                    self._write(ev.tool_call_result(given['id'], given['toolCallId'], given['content']))
        except Exception:
            log.exception('A tool result could not be restated')
            self.fault = self.fault or EngineFault('A tool result could not be restated')

    def _close_open(self, mode: str, message: str = '', waits: bool = False):
        """End what the stretch left open: for a cancel, a pause or an ending kind; for an error only the calls. A
        compact asked for that the kind never took is said to be left; `waits`, that the run is to wait."""
        self._leave_compact(waits)
        order = self.order
        for call, owner in list(order.open['call'].items()):
            self._write(ev.tool_call_end(call, owner))
        if mode == 'error':
            for call, state in list(order.calls.items()):
                if state == 'ended':
                    self._write(ev.tool_call_result(str(uuid.uuid4()), call, message,
                                                    metadata=ev.tureen_metadata(origin=ev.ENGINE, ending=ev.ENDED_ERROR)))
            return
        for message_id, owner in list(order.open['message'].items()):
            self._send_gathered(message_id)
            self._write(self._closing_end(message_id, owner))
        for message_id, owner in list(order.open['reasoning'].items()):
            self._send_gathered(message_id)
            self._write(ev.reasoning_message_end(message_id, owner))
        for message_id, owner in list(order.open['span'].items()):
            self._write(ev.reasoning_end(message_id, owner))
        for owner, name in sorted(order.steps, key=lambda step: (step[0] is None, str(step[0]), step[1])):
            self._write(ev.step_finished(name, owner))
        for subagent in sorted(order.active):
            if mode == 'cancel':
                self._write(ev.subagent_error(subagent, _('Stopped'), 'cancelled'))
            else:
                self._write(ev.subagent_finished(subagent, ev.subagent_suspended()))
        if mode == 'cancel':
            for call, state in list(order.calls.items()):
                if state == 'ended':
                    self._write(ev.tool_call_result(str(uuid.uuid4()), call, _('Stopped'),
                                                    metadata=ev.tureen_metadata(origin=ev.ENGINE, ending=ev.ENDED_CANCELLED)))

    def close_owned(self, owner):
        """End what one owner (a subagent, never None) left open in the stretch, as a stop ends it for all
        (`_close_open('cancel')`): its open calls, messages (with what they gathered), reasoning and steps, and a
        `Stopped` result for each of its calls ended with none, those it started in an earlier stretch and took up in
        this one too (WP-259). Its subagent's own end is the kind's to write. Raises `Stopped` as `emit` does."""
        with self.lock:
            if (self.stop.is_set() and not self._held and not self._holds) or not self.stretch_open or self.terminal:
                raise Stopped()
            order = self.order
            for call, who in list(order.open['call'].items()):
                if who == owner:
                    self._write(ev.tool_call_end(call, owner))
            for message_id, who in list(order.open['message'].items()):
                if who == owner:
                    self._send_gathered(message_id)
                    self._write(self._closing_end(message_id, owner))
            for message_id, who in list(order.open['reasoning'].items()):
                if who == owner:
                    self._send_gathered(message_id)
                    self._write(ev.reasoning_message_end(message_id, owner))
            for message_id, who in list(order.open['span'].items()):
                if who == owner:
                    self._write(ev.reasoning_end(message_id, owner))
            for who, name in sorted(order.steps, key=lambda step: str(step[1])):
                if who == owner:
                    self._write(ev.step_finished(name, owner))
            for call, state in list(order.calls.items()):
                if state == 'ended' and order.call_owners.get(call) == owner:
                    self._write(ev.tool_call_result(str(uuid.uuid4()), call, _('Stopped'), owner,
                                                    metadata=ev.tureen_metadata(origin=ev.ENGINE,
                                                                                ending=ev.ENDED_CANCELLED)))

    def add_stream(self, streamed):
        self._streams[streamed.id] = streamed

    def _send_gathered(self, key):
        """Send what a stream the kind left open has gathered and not sent, as the last of its pieces, and close
        it. Called with `lock` held."""
        streamed = self._streams.pop(key, None)
        if streamed is None:
            return
        try:
            event = streamed.take_piece(close=True)
            if event is not None:
                self.order.check(event)
                self._passing(event)
        except Exception:
            log.exception('What stream %s gathered could not be sent', key)

    def send_stream(self, streamed, quietly=False):
        """Take what `streamed` has gathered and send it, as one step under `lock`: a close comes before or
        after, never between, so a piece taken is never lost. A stop asked and not yet carried out leaves what
        is gathered for the close to send."""
        with self.lock:
            if (self.stop.is_set() and not self._held and not self._holds) or not self.stretch_open or self.terminal:
                if quietly:
                    return
                raise Stopped()
            if self.fault is not None:
                if quietly:
                    return
                raise EngineFault(f'The run has already failed: {self.fault}')
            event = streamed.take_piece()
            if event is None:
                return
            try:
                self.order.check(event)
            except (OrderViolation, SchemaViolation) as exc:
                if quietly:
                    log.warning('A piece of stream %s was refused: %s', streamed.id, exc)
                    return
                self.fault = exc
                self._reset()
                raise
            self._passing(event)

    def later(self, delay, function):
        self.engine.later(delay, function)

    def set_closing(self, message_id, metadata):
        """What the text message `message_id` ends with if the engine closes it: metadata, or a function of none
        that gives it then (None for none)."""
        self._ends_with[message_id] = metadata

    def _closing_end(self, message_id, owner):
        """The end the engine writes for an open text message: with what the kind said it ends with, or bare
        when that cannot be had or is not metadata."""
        given = self._ends_with.pop(message_id, None)
        try:
            return ev.text_message_end(message_id, owner, given() if callable(given) else given)
        except Exception:
            log.exception('The metadata a kind gave for closing message %s could not be had', message_id)
            return ev.text_message_end(message_id, owner)

    def _finished(self, outcome, *changes, **fields):
        self._write(ev.run_finished(self.context_id, self.stretch_id, outcome, **fields), *changes)
        self.stretch_open = False
        self.spent_before = ev.add_usage(self.spent_before, fields.get('usage'))

    def end(self, outcome):
        """Close the stretch as the kind's outcome says; a stretch already closed by a stop is left as it is. A message sent and not taken is dropped. Returns the ids of those where the run waits now, for
        the caller to give back what went in them (`_give_back`) once it has done with the stretch; where the run is over, its state says that they were not read."""
        dropped: list = []
        with self.lock:
            if self.terminal or (not self.stretch_open and self.fault is None):
                return []
            try:
                self._end(outcome)
            except Stopped:
                pass  # its session was deleted under it
            except Exception as exc:
                log.exception('A run could not end as its kind said')
                self.fault = self.fault or exc
                self._close_failed(exc)
            finally:
                self._pause.clear()
                with self._hooks_lock:
                    dropped, self._steering, self._hooks, self._subagent_hooks = self._steering, [], [], {}
                    self._compact = None
            return [] if self.terminal else [message['messageId'] for message in dropped]

    def _give_back(self, message_id):
        """The run read this message in vain, or not at all: the comments on a plan that went in it are the plan's again (`Engine.message_dropped`), and the run goes on where that cannot be kept."""
        try:
            self.engine.message_dropped(message_id)
        except Exception:
            log.exception('What was sent to the run %s in a message that no agent reads could not be given back', self.task_id)

    def _end(self, outcome):
        if self.fault is not None:
            self._fail(Fail(_('Error occurred.'), 'engine'), str(self.fault))
        elif isinstance(outcome, Fail):
            self._fail(outcome)
        elif isinstance(outcome, Paused):
            self._close_open('pause', waits=True)
            asked = [ev.interrupt(str(uuid.uuid4()), ev.PAUSED)]
            self._wait(asked, rec.INPUT_REQUIRED, _said(_('Paused')))
        elif isinstance(outcome, Ask):
            self._close_open('pause', waits=True)
            approval = any(item['reason'] == ev.APPROVAL for item in outcome.interrupts)
            message = next((item['message'] for item in outcome.interrupts if item.get('message')), None)
            self._wait(outcome.interrupts, rec.AUTH_REQUIRED if approval else rec.INPUT_REQUIRED,
                       _said(message, of_task=any(ev.plan_task(item) for item in outcome.interrupts)) if message else None)
        elif isinstance(outcome, Cancel):
            self._close_cancelled(*self._figures(outcome.usage, outcome.metadata))
        elif isinstance(outcome, Pending):
            self._close_open('pause', waits=True)
            usage, metadata = self._figures()
            self._finished(ev.success(outcome.tool_call_ids),
                           self._spending(_status(self.task_id, self.context_id, rec.INPUT_REQUIRED), usage),
                           usage=usage, metadata=metadata)
            self.last_asked, self.last_pending = [], list(outcome.tool_call_ids)
        else:
            done = outcome if isinstance(outcome, Finish) else Finish()
            usage, metadata = self._figures(done.usage, done.metadata)
            self._close_open('pause')
            # The closing event, its artifacts and COMPLETED in one transaction: a crash leaves all or none.
            changes = [RunChange(rec.artifact_update(self.task_id, self.context_id, artifact))
                       for artifact in done.artifacts]
            changes.append(self._spending(RunChange(rec.status_update(self.task_id, self.context_id,
                                                                      rec.status(rec.COMPLETED)), rec.COMPLETED), usage))
            self._closing(ev.run_finished(self.context_id, self.stretch_id, ev.success(), usage=usage,
                                          result=done.result, metadata=metadata), changes)

    def _spending(self, change: RunChange, usage) -> RunChange:
        """`change` carrying what the run has used in all, this stretch's `usage` added to the stretches' before:
        each closing event says what its stretch used, and the run's row what the run did. A stretch that used
        nothing leaves the row as it was."""
        if not usage:
            return change
        return dataclasses.replace(change, usage=ev.add_usage(self.spent_before, usage))

    def _figures(self, usage=None, metadata=None):
        """What a closing event says the stretch used: the kind's outcome's, or else what it said it had spent
        (metadata it gave as a function is had now, as the stretch closes)."""
        told_usage, told_metadata = self.told
        if callable(told_metadata):
            try:
                told_metadata = told_metadata() or None
            except Exception:
                log.exception('The figures a kind gave for run %s could not be had', self.task_id)
                told_metadata = None
        return usage or told_usage, metadata or told_metadata

    def _wait(self, interrupts, state, said):
        # What the stretch said it had spent is kept on the end that waits, as on any other end.
        usage, metadata = self._figures()
        self._finished(ev.interrupted(interrupts), self._spending(_status(self.task_id, self.context_id, state, said), usage),
                       usage=usage, metadata=metadata)
        self.last_asked, self.last_pending = list(interrupts), []
        self.engine.arm(self)

    def _closing(self, event: dict, changes: list):
        """The stretch's last event with the terminal state, in one transaction; then every stream ends, and a
        session not kept goes (`Engine.unkept_ended`)."""
        self._write(event, *changes, then=self.feed.finish)
        self.terminal, self.stretch_open = True, False
        self.engine.ended(self)
        if rec.keep_of(self.request) == rec.NOT_KEPT or (
                # A compact's record says nothing of keeping, and its session's command may have gone while it worked.
                self.kind_name == rec.COMPACT and self.engine.run_store.unkept_sessions(session_id=self.context_id)):
            self.engine.unkept_ended(self.context_id)

    def _fail(self, failure: Fail, detail: Optional[str] = None):
        """RUN_ERROR, after the calls the stretch leaves unanswered are given the failure as their result."""
        if self.stretch_open:
            self._close_open('error', failure.message)
        else:
            self.stretch_id = str(uuid.uuid4())  # a stretch that could not start: RUN_ERROR is one of its own
        said = _said(failure.message, of_task=ev.plan_task({'metadata': failure.metadata}) is not None)
        usage, metadata = self._figures(failure.usage, failure.metadata)
        failed = self._spending(RunChange(rec.status_update(self.task_id, self.context_id, rec.status(rec.FAILED, said)),
                                          rec.FAILED, said), usage)
        self._closing(ev.run_error(detail or failure.message, failure.code, usage=usage, metadata=metadata), [failed])

    def _close_failed(self, exc: BaseException):
        """Close the run as failed; when even that cannot be written, end its streams and leave it to a restart."""
        try:
            self._fail(Fail(_('Error occurred.'), 'engine'), str(exc))
        except Exception:
            log.exception('A run could not be closed; a restart closes it')
            self.terminal, self.stretch_open = True, False
            self.feed.finish(UNCLOSED)
            self.engine.ended(self)

    # The hold.

    @contextmanager
    def keeping(self):
        """Hold off a stop while the kind keeps what it already has; see `RunContext.keeping`."""
        with self._hooks_lock:
            if self.stop.is_set():
                raise Stopped()
            self._held = True
            self._hold_over.clear()
        try:
            yield
        except BaseException:
            self.release_hold()  # an error lets a stop waiting close the run
            raise

    @contextmanager
    def holding(self):
        """A short hold, left with the block; see `RunContext.holding`."""
        with self._hooks_lock:
            if self.stop.is_set():
                raise Stopped()
            self._holds += 1
            self._hold_over.clear()
        try:
            yield
        finally:
            with self._hooks_lock:
                self._holds = max(0, self._holds - 1)
                if not self._holds and not self._held:
                    self._hold_over.set()

    def release_hold(self, every=False):
        """End the stretch's hold; with `every`, the short holds too (a stop that waited too long)."""
        with self._hooks_lock:
            self._held = False
            if every:
                self._holds = 0
            if not self._holds:
                self._hold_over.set()

    def halt(self):
        """Tell the kind to stop: the flag, then the hooks. Nothing is written."""
        with self._hooks_lock:
            self.stop.set()
            hooks = list(self._hooks)
        for hook in hooks:
            self._call(hook)

    def cancel(self, timeout: Optional[float] = None, working_only=False, interrupted: Optional[str] = None) -> str:
        """Stop at once: the hooks are called, the stretch is closed here, and what the kind writes after is dropped.

        Returns `cancelled`; `finished` when the run had ended first; `late` when, given `timeout`, the run's
        lock was not had in time; `waiting` when `working_only` left a run that waits for an answer as it is.
        A cancel whose writes fail closes the run as failed and raises. With `interrupted`, the run is closed as a
        restart closes one it finds unfinished, failed with the code `interrupted`, `interrupted` its message.
        """
        until = None if timeout is None else time.monotonic() + max(0.0, timeout)
        with self._hooks_lock:
            self._cancels += 1
        try:
            self.halt()
            # A kind keeping what it has is let write it and end as it says; the run is then found finished.
            # Past the bound the hold is ended: what the kind writes after is dropped, as after any stop.
            if not self._hold_over.wait(HOLD_SECONDS if until is None else max(0.0, until - time.monotonic())):
                log.warning('Run %s held off its stop too long; what it writes now is dropped', self.task_id)
                self.release_hold(every=True)
                if until is not None:
                    return 'late'
            tools, _error = self.tools_or_error()  # a closing stretch does without them
            if not self.lock.acquire(timeout=-1 if until is None else max(0.0, until - time.monotonic())):
                return 'late'
            self.write_until = until
            try:
                if self.terminal:
                    return 'finished'
                if working_only and not self.stretch_open and self.pending_input is None:
                    return 'waiting'
                try:
                    if not self.stretch_open:
                        messages, resume = self.pending_input or ((), None)
                        if self.last_asked and resume is None:
                            resume = [ev.resume_entry(item['id'], ev.CANCELLED) for item in self.last_asked]
                        self.open_stretch(messages, resume, working=False, tools=tools)
                        self.pending_input = None
                    if interrupted is not None:
                        self._fail(Fail(interrupted, INTERRUPTED))
                    else:
                        # What the stretch was told it cost is kept though it was stopped.
                        self._close_cancelled(*self._figures())
                except RunFinished:
                    raise
                except Exception as exc:
                    log.exception('A run could not be cancelled')
                    self.fault = self.fault or exc
                    self._close_failed(exc)
                    raise
                return 'cancelled'
            finally:
                self.write_until = None
                self.lock.release()
        finally:
            with self._hooks_lock:
                self._cancels -= 1

    def _close_cancelled(self, usage, metadata):
        """Close what is open as a stop does, then the stretch and the run as cancelled. Called with `lock` held."""
        self._close_open('cancel')
        self._closing(ev.run_finished(self.context_id, self.stretch_id, ev.cancelled(), usage=usage, metadata=metadata),
                      [self._spending(RunChange(rec.status_update(self.task_id, self.context_id, rec.status(rec.CANCELED)),
                                                rec.CANCELED), usage)])

    def _after_stop(self):
        """The kind has returned from a stop. A cancel closes the run; one that could not is closed here, as failed."""
        with self.lock:
            with self._hooks_lock:
                cancelling = self._cancels > 0
            # A stopping engine cancels it, or leaves it to the restart rule when it cannot in time.
            if not self.terminal and not cancelling and not self.engine.stopped:
                self._close_failed(self.fault or EngineFault('The run was stopped and not closed'))

    def step(self):
        """On a worker: open the stretch if the run has not started, run the kind, and end as it says."""
        tools, error = self.tools_or_error()
        with self.lock:
            if self.terminal or self.engine.stopped:
                return  # a stop that came first closes it, or a restart does
            if self.stop.is_set():
                self._after_stop()
                return
            if error is not None:
                self.pending_input = None
                self.fault = self.fault or error
                self.end(None)
                return
            if not self.stretch_open:
                messages, resume = self.pending_input or ((), None)
                try:
                    self.open_stretch(messages, resume, tools=tools)
                    self.pending_input = None
                except Exception as exc:
                    log.exception('A stretch could not open')
                    self.pending_input = None
                    self.fault = self.fault or exc
                    self.end(None)
                    return
            if self.fault is not None:
                self.end(None)
                return
        try:
            try:
                # Before anything is sent to a model, and before a host is asked anything.
                outcome = plan_work.begin(self.engine, RunContext(self)) if self.first_stretch else None
                if outcome is None:
                    if self.plan_access is not None:
                        self.plan_access.begin()
                    outcome = self.kind.run(RunContext(self)) if self.kind is not None else Fail(_('Error occurred.'))
            except ClientNotPermittedError as exc:
                outcome = Fail(exc.message, names.LIMIT if (exc.data or {}).get('recovery') == 'usage' else names.REFUSED)
            except Stopped:
                outcome = None
            except Paused as paused:
                outcome = paused
            except BaseException as exc:  # SystemExit and the like too: the run fails, the worker goes on
                log.exception('A run of kind %s raised', self.kind_name)
                outcome = Fail(str(exc) or _('Error occurred.'))
            # A stop that came while the kind held it off waits for the kind's own end.
            if self.stop.is_set() and not (self._held and outcome is not None):
                self._after_stop()
                return
            dropped = self.end(outcome)
            self.first_stretch = self.first_stretch and self._only_asked_to_begin()
        finally:
            self.release_hold()
        for message_id in dropped:  # last: it writes, and the run may be answered meanwhile
            self._give_back(message_id)


class _Timers:
    """The one thread that calls what is due later: interrupts that expire, pieces of a stream gathered too long.
    It ends with the engine and keeps nothing alive; what is not due by then is never called."""

    def __init__(self, fire):
        self._fire = fire
        self._heap: list = []
        self._count = itertools.count()
        self._cond = threading.Condition()
        self._stopped = False
        self.thread = threading.Thread(target=self._loop, name='TureenEngineTimers', daemon=True)

    def add(self, when: float, task_id: str, closing: int):
        """Expire the interrupts of `task_id` at `when` (seconds since the epoch) if it still waits at `closing`."""
        self.call_at(when, lambda: self._fire(task_id, closing))

    def call_at(self, when: float, function):
        with self._cond:
            if self._stopped:
                return
            heapq.heappush(self._heap, (when, next(self._count), function))
            self._cond.notify()

    def stop(self):
        with self._cond:
            self._stopped = True
            self._heap.clear()
            self._cond.notify()

    def _loop(self):
        while True:
            with self._cond:
                while not self._stopped and (not self._heap or self._heap[0][0] > time.time()):
                    self._cond.wait(None if not self._heap else max(0.0, self._heap[0][0] - time.time()))
                if self._stopped:
                    return
                _when, _n, function = heapq.heappop(self._heap)
            try:
                function()
            except Exception:
                log.exception('Something due later could not be done')


class Engine(plans.PlanCalls, SessionCalls, DraftCalls, ArtifactCalls, HostCalls, ModelCalls, JobCalls, SettingCalls,
             SettingImportCalls, RuleCalls, RoleCalls, RecipeCalls, AgentCalls, ProjectCalls, ProjectPlanCalls, ProjectDiagramCalls, SkillCalls, SkillImportCalls, SkillUpdateCalls,
             SkillMakingCalls, SkillsMPCalls, ServerCalls, FolderCalls, ChangeCalls, NoteCalls, ToolCalls, LibraryCalls, ImportCalls, DiagramCalls, NoticeCalls,
             InstructionCalls, MessageCalls, UpkeepCalls):
    """Runs and their events, for every frontend. Construct over the storage, register kinds, `start`, `stop`.

    Tureen's own calls on sessions, drafts and artifacts, hosts, models, jobs, settings, rules, recipes, saved agents,
    projects, their plans and their diagrams, skills, outside MCP servers, granted folders, file changes, notes, tools, the knowledge library, diagrams and the store itself are
    its too (`sessions`, `drafts`, `artifacts`, `hosts`, `models`, `jobs`, `settings`, `settings_import`, `rules`, `roles`,
    `recipes`, `agents`, `projects`, `project_plans`, `project_diagrams`, `skills`, `skill_imports`, `skill_updates`, `skill_making`, `skillsmp`, `servers`, `folders`, `changes`, `notes`, `tools`,
    `library`, `imports`, `diagrams`, `messages`, `upkeep`, and their notices, `notices`). The calls on hosts, models and the library need
    `context`, the application's services the window or daemon made the storage with, and `tools/list` lists its tools;
    the library's work runs as this engine's jobs."""

    def __init__(self, storage, kinds=(), max_running=MAX_RUNNING, queue_limit=QUEUE_LIMIT, round_trip=False,
                 context=None):
        self.storage = storage
        self.context = context
        stores = storage.db
        self.run_store, self.settings_store, self.artifact_store = stores.runs, stores.settings, stores.artifacts
        self.connections, self.host_store, self.rule_store = stores.connections, stores.hosts, stores.rules
        self.recipe_store, self.server_store, self.folder_store = stores.recipes, stores.servers, stores.folders
        self.agent_store, self.skill_store = stores.agents, stores.skills
        self.change_store, self.note_store, self.diagram_store = stores.changes, stores.notes, stores.diagrams
        self.project_store, self.instructions_store = stores.projects, stores.instructions
        self.project_plan_store, self.project_task_store = stores.project_plans, stores.project_tasks
        self.plan_work_store, self.project_diagram_store = stores.plan_work, stores.project_diagrams
        self.project_text_store = stores.project_texts
        self.project_comment_store = stores.project_comments
        # The question before a model a project's default did not mean is used (WP-436).
        self.asking = models_led.Asking(lambda host_id: self.storage.get_host(host_id),
                                        lambda host_id: self.settings_store.is_paid(host_id),
                                        lambda role: self.settings_store.role_binding(role).value,
                                        self._bound_roles, self._named_host)
        self.note_store.changed = self._notes_changed
        if hasattr(self.folder_store, 'changed'):
            self.folder_store.changed = self._folders_changed
        self.max_running = max_running
        self.queue_limit = queue_limit
        # A test mode: every argument, result and delivered item goes through JSON and back.
        self.round_trip = round_trip
        self._kinds: dict = {}
        self._lock = threading.Lock()
        self._skills_lock = threading.Lock()  # `engine.skills`: one change of a skill at a time
        self._runs: dict = {}
        self._feeds: dict = {}
        self._subscriptions: dict = {}  # id -> (Feed or None, Outbox)
        self._listeners: dict = {}      # id -> Outbox
        self._deleted: set = set()      # sessions deleted while the engine runs: no run starts in them again
        # Sessions not kept (`keep: none`) whose run started here: id -> [its Holder or None, whether the run ended].
        self._unkept: dict = {}
        # Who started each run in this engine's life: its connection's Holder, or None for a caller in process. A
        # run not here was started before a restart: its starter is gone (`starter_here`).
        self._starters: dict = {}
        self._attached: set = set()     # the Holders of the connections open now that may write
        self._asking: dict = {}         # task id -> _Asking, while its question is open
        # Who tells a person that a run waits when no client that may answer it is attached (PM7): set by the daemon,
        # called with the run's id, True when a person can be told (WP-109's notification). None for an engine with
        # no daemon around it (in process: its caller is in its own process, and is always there to be asked).
        self.notifier: Optional[Callable[[str], bool]] = None
        # Whether a person could be told now by a notification that a run waits, with no window attached (the
        # daemon's: a notification service there, and `notify.approval` on), before anything is asked
        # (`window_reachable`). None for an engine with no daemon around it.
        self.teller: Optional[Callable[[], bool]] = None
        # Sends an agent's message to the person from the daemon (`engine.messages`, WP-372), given its notice
        # (`notifications.Notice`): True when a service took it. None for an engine with no daemon around it.
        self.messenger: Optional[Callable[[Any], bool]] = None
        # The version of Tureen the daemon around it is, written in the settings file it exports (`settings/export`).
        # None for an engine with no daemon around it.
        self.version: Optional[str] = None
        # The mode commands are in (step 7, WP-176): the daemon's start-up check (`tools.contain.decide`, a `Check`),
        # set as it starts and again when `agent.contain` changes; `folders/list` gives it. None for an engine with no
        # daemon around it, where nothing decided it.
        self.containment: Any = None
        # Whether a stdio MCP server may run in a sandbox (WP-188): the same start-up check, made for servers alone
        # where `agent.contain` is off, since that setting is the agent's commands'. None until it is made.
        self.server_containment: Any = None
        self._ids = itertools.count(1)
        self._queue: queue.Queue = queue.Queue()
        self._workers: list = []
        self._busy = 0
        self._timers = _Timers(self._expire)
        self._started = self._stopped = False
        self._init_sessions()
        self._init_project_plans()
        self._init_artifacts()
        self._init_jobs()
        self._init_notices()
        self._init_settings()
        self._init_setting_imports()
        self._init_imports()
        self._init_skill_imports()
        self._init_skill_updates()
        self._init_skillsmp()
        self._init_servers()
        self._init_diagrams()
        self._init_projects()
        self._init_messages()
        self._init_upkeep()
        if context is not None:
            storage.hosts_changed = self._hosts_changed
            context.knowledge.attach(self)
            context.knowledge.listeners.append(self._library_changed)
        for kind in kinds:
            self.register(kind)

    # Kinds.

    def register(self, kind: RunKind):
        """Make a kind of run startable. Its name is one of the request record's kinds, which say what it takes."""
        if kind.name not in rec.KINDS:
            raise ValueError(f'{kind.name!r} is not a kind of request record')
        with self._lock:
            self._kinds[kind.name] = kind

    def kind(self, name) -> Optional[RunKind]:
        with self._lock:
            return self._kinds.get(name)

    # Starting and stopping.

    def start(self):
        if self._started:
            raise RuntimeError('The engine can start only once')
        self._started = True
        for number in range(self.max_running):
            worker = threading.Thread(target=self._work, name=f'TureenEngineRun{number + 1}', daemon=True)
            worker.start()
            self._workers.append(worker)
        self._timers.thread.start()
        for state in rec.WAITING:
            for row in self.run_store.runs_in_state(state):
                self._rearm(row)
        self._comments_left()
        return self

    def stop(self, deadline: Optional[float] = None, interrupted: Optional[str] = None):
        """Take no new run, stop the working ones (cancelled, closed), leave the waiting ones, end every stream.
        With `interrupted`, the working ones are closed as interrupted instead, the text saying why (a take-over by
        a later version, PM7, or the daemon told to end by SIGTERM or SIGINT, WP-237): failed with the code
        `interrupted`, as a restart closes them.

        Returns the names of threads still alive when the deadline passed: a kind that ignored its stop.
        """
        deadline = STOP_SECONDS if deadline is None else deadline
        end = time.monotonic() + deadline
        with self._lock:
            if self._stopped:
                return []
            self._stopped = True
            runs = list(self._runs.values())
        self._timers.stop()
        self._unsubscribe_settings()
        jobs_left = self._stop_jobs()
        if self.context is not None:
            self.context.knowledge.detach(self)
        for run in runs:
            run.halt()
        if self.storage.writer.error is not None:
            # Nothing can be written: the working runs are left to the restart rule, which closes them.
            log.warning('The storage is not taking writes; the runs still working are closed when Tureen starts')
        else:
            # One deadline for every cancel: a run whose lock is not had in time is left to the restart rule.
            for run in runs:
                try:
                    if run.cancel(max(0.0, end - time.monotonic()), working_only=True,
                                  interrupted=interrupted) == 'late':
                        log.warning('Run %s could not be stopped in time', run.task_id)
                except Exception:
                    log.exception('A run could not be stopped')
        for _worker in self._workers:
            self._queue.put(None)
        with self._lock:
            outboxes = [outbox for _feed, outbox in self._subscriptions.values()] + list(self._listeners.values())
            outboxes += self._end_session_listeners()
            outboxes += self._end_change_listeners()
            self._subscriptions.clear()
            self._listeners.clear()
            self._feeds.clear()
        for outbox in outboxes:
            outbox.end(STOPPED)
        self._sweep_uploads(every=True)
        self._sweep_previews(every=True)
        self._sweep_imports(every=True)
        self._stop_skillsmp()
        self._stop_diagrams()
        self._cancel_searches(every=True)
        if self.storage.writer.error is None:
            self._drop_exports()  # the timer that would have removed them has stopped
        threads = self._workers + [self._timers.thread] + [outbox.thread for outbox in outboxes] + jobs_left
        # The threads have what is left of the deadline, and a moment more: cancels that used all of it were
        # given up, and the threads only have to see that.
        join_end = max(end, time.monotonic() + JOIN_GRACE_SECONDS)
        for thread in threads:
            if thread.is_alive() and thread is not threading.current_thread():
                thread.join(max(0.0, join_end - time.monotonic()))
        left = [thread.name for thread in threads if thread.is_alive()]
        if left:
            log.warning('Engine threads still running after stop: %s', ', '.join(left))
        self._remove_downloads()  # once the fetches that wrote there have ended
        self._remove_scratch()
        return left

    @property
    def idle(self) -> bool:
        """No run queued or working, and no job working. A run counts from the moment it is queued."""
        with self._lock:
            return self._busy == 0 and self._working_jobs == 0

    @property
    def stopped(self) -> bool:
        with self._lock:
            return self._stopped

    def _check_open(self):
        if not self._started or self._stopped:
            raise UnsupportedOperationError('The engine is not running')

    # Writing on the storage writer.

    def write(self, job, until: Optional[float] = None):
        """Run `job` on the writer thread and wait for it; its error is handed back, so the writer is left clean.

        Refused at once while the writer is stopped by another store's failed job, or closed. A write waits for
        as long as the writer works through the jobs ahead of it; one still queued when the writer stops, or
        when `until` (a `time.monotonic()` deadline, a stopping engine's) passes, is abandoned: it never runs,
        even after the writer's retry, so its caller may undo what it prepared. One already running is waited for.
        """
        writer = self.storage.writer
        if writer.error is not None:
            raise EngineFault(f'The storage is not taking writes: {writer.error}')
        if until is not None and time.monotonic() >= until:
            raise EngineFault('The engine is stopping and has no time left to write')
        guard, state = threading.Lock(), ['queued']

        def guarded():
            with guard:
                if state[0] == 'abandoned':
                    return False, EngineFault('The write was abandoned')
                state[0] = 'running'
            try:
                return True, job()
            except Exception as exc:
                return False, exc
        try:
            future = writer.submit(guarded)
        except Exception as exc:
            raise EngineFault(f'The storage did not take the write: {exc}') from exc
        while True:
            try:
                ok, value = future.result(0.05)
                break
            except TimeoutError:
                pass
            late = until is not None and time.monotonic() > until
            if writer.error is not None or writer.closed or late:
                with guard:
                    if state[0] == 'queued':
                        state[0] = 'abandoned'
                        reason = (writer.error if writer.error is not None
                                  else 'the engine is stopping' if late else 'it is closed')
                        raise EngineFault(f'The storage did not take the write: {reason}')
        if not ok:
            raise value
        return value

    def submit(self, job):
        """Run `job` on the writer thread without waiting; a failure is logged. Dropped while the writer is stopped."""
        def guarded():
            try:
                job()
            except Exception:
                log.debug('A deferred write failed', exc_info=True)
        if self.storage.writer.error is not None:
            return
        try:
            self.storage.writer.submit(guarded)
        except RuntimeError:
            pass

    def published(self, run, generation: int, item: dict, state: Optional[str]):
        """On the writer, after a change commits: to the run's watchers, and to every listener when the state moved, and to the windows of what the run works on."""
        run.feed.change(generation, item)
        if state is not None or generation == 1:
            self._notice(run.context_id, run.task_id)
        if state in rec.TERMINAL and run.kind_name == 'agent':
            self._agent_ended()
        if state is not None:
            self.plan_work_changed(run.task_id)

    def _notice(self, context_id, task_id):
        with self._lock:
            listeners = list(self._listeners.items())
        for listener, outbox in listeners:
            if not outbox.put({'contextId': context_id, 'taskId': task_id}):
                with self._lock:
                    self._listeners.pop(listener, None)

    # The runs in memory.

    @staticmethod
    def _moved(before: dict, now: Optional[dict]) -> bool:
        return (now is None or now['state'] in rec.TERMINAL or now['last_sequence'] != before['last_sequence']
                or now['generation'] != before['generation'])

    def _feed(self, task_id: str) -> Feed:
        """The run's live side. One made for a finished run is not kept: nothing more will be written to it.

        The row is read outside the engine's lock; a feed made from it and kept is checked against the row
        again, and dropped and made again when the run moved meanwhile (another thread's run ended it).
        """
        for _try in range(READ_TRIES):
            with self._lock:
                feed = self._feeds.get(task_id)
            if feed is not None:
                return feed
            row = self.run_store.get_run(task_id)
            if row is None:
                raise TaskNotFoundError(f'No task {task_id}')
            made = Feed(task_id, row['session_id'], row['last_sequence'], row['generation'],
                        row['state'] in rec.TERMINAL)
            if made.terminal:
                return made
            with self._lock:
                kept = self._feeds.setdefault(task_id, made)
            if kept is not made:
                return kept
            if not self._moved(row, self.run_store.get_run(task_id)):
                return made
            with self._lock:
                live = self._runs.get(task_id)
                if self._feeds.get(task_id) is made and (live is None or live.feed is not made or live.terminal):
                    del self._feeds[task_id]
        raise EngineFault(f'Run {task_id} kept changing while it was read')

    def _run_for(self, row: dict) -> _Run:
        """The run in memory, made from the log when it is not. The log is read outside the engine's lock.

        A run made and kept is checked against its row again, holding its lock so nothing writes through it
        first; when the run moved meanwhile it is dropped and made again, and when it ended it is returned
        finished and not kept.
        """
        task_id = row['id']
        for _try in range(READ_TRIES):
            with self._lock:
                run = self._runs.get(task_id)
            if run is not None:
                return run
            fresh = self._row(task_id)
            feed = self._feed(task_id)
            made = _Run(self, fresh, self.kind(fresh['kind']), feed)
            if made.terminal:
                return made
            with made.lock:
                with self._lock:
                    if self._stopped:
                        raise UnsupportedOperationError('The engine is not running')
                    kept = self._runs.setdefault(task_id, made)
                if kept is not made:
                    return kept
                again = self.run_store.get_run(task_id)
                if not self._moved(fresh, again):
                    return made
                with self._lock:
                    if self._runs.get(task_id) is made:
                        del self._runs[task_id]
                if again is not None and again['state'] in rec.TERMINAL:
                    made.terminal = True
                    return made
        raise EngineFault(f'Run {task_id} kept changing while it was read')

    def ended(self, run: _Run):
        with self._lock:
            if self._runs.get(run.task_id) is run:
                del self._runs[run.task_id]
            if self._feeds.get(run.task_id) is run.feed:
                del self._feeds[run.task_id]
            self._asking.pop(run.task_id, None)
            self._starters.pop(run.task_id, None)
        self._released(run)

    def plan_work_changed(self, task_id: str):
        """Tell the windows of the plans the run `task_id` works on, took a task of or was sent comments on that it did not read: as it is made, takes its task, begins, waits, goes on and ends. Never from inside a transaction."""
        try:
            self._tell_plans(self.plan_work_store.plans_of_run(task_id))
        except Exception:
            log.exception('The plans the run %s works on could not be told of', task_id)

    def plan_version_given(self, task_id: str, sequence: int, event: dict):
        """Tell the windows of a plan the run `task_id` works on where its event `sequence`, which is stored, gave it a newer version of the document than it had
        (`PlanWorkDatabase.newly_given`). Never from inside a transaction."""
        try:
            given = self.plan_work_store.newly_given(task_id, sequence, event)
            if given is not None:
                self._tell_plans([given])
        except Exception:
            log.exception('That the run %s was given a version of a plan could not be told', task_id)

    def message_read(self, message_id: str):
        """Take away the comments on a project's plan that a run was sent in this message, which is stored in its log, and tell the plan's windows. Never from inside a transaction."""
        try:
            self._comments_read(message_id)
        except Exception:
            log.exception('That the message %s was read could not be told', message_id)

    def _released(self, run: _Run):
        """Close the ChatGPT connections of the run, or keep its first for the session's next (`chatgpt_lines`), and tell its
        kind that it has ended (`RunKind.released`)."""
        if self._lines is not None:
            try:
                self._lines.run_ended(run.task_id, plans.ending(run))
            except Exception:
                log.exception('The ChatGPT connections of run %s could not be closed', run.task_id)
        if run.kind is None:
            return
        try:
            run.kind.released(run.task_id)
        except Exception:
            log.exception('The kind %s could not let go of what it kept for run %s', run.kind_name, run.task_id)

    def _enqueue(self, run: _Run) -> bool:
        """Queue a stretch for a worker; refused once the engine is stopping. A queued run counts as busy."""
        with self._lock:
            if self._stopped:
                return False
            self._busy += 1
            self._queue.put(run)
        return True

    @property
    def _lines(self):
        """The connections kept for runs on a ChatGPT plan; None for an engine with no application around it."""
        return getattr(self.context, 'lines', None)

    def _work(self):
        while True:
            run = self._queue.get()
            if run is None:
                return
            try:
                run.step()
            except BaseException:
                log.exception('A run failed outside its kind')
            finally:
                with self._lock:
                    self._busy -= 1

    def _row(self, task_id) -> dict:
        row = self.run_store.get_run(task_id)
        if row is None:
            raise TaskNotFoundError(f'No task {task_id}')
        return row

    # Interrupts that expire.

    def later(self, delay: float, function):
        """Call `function` on the timer thread `delay` seconds from now, unless the engine stops first."""
        self._timers.call_at(time.time() + max(0.0, delay), function)

    def arm(self, run: _Run):
        """A run's stretch has ended asking (`last_asked`): its question is open, expiring at the earliest expiry of
        its interrupts. Somebody must be able to be told of it (`reachable`): else it is closed at once, unanswered,
        as at its expiry (PM7). A question with no expiry (a pause) is never closed so."""
        times = [_when(item['expiresAt']) for item in run.last_asked if 'expiresAt' in item]
        closing = run.feed.last_sequence
        expires = min(times) if times else None
        if expires is not None:
            self._timers.add(expires, run.task_id, closing)
        self._asked(run.task_id, run.request, closing, expires)
        if expires is not None and not self.reachable(run.task_id):
            self._close_at_once(run.task_id, closing)

    def _rearm(self, row):
        rows = self.run_store.read_events(row['id'])
        if not rows or rows[-1]['type'] != ev.RUN_FINISHED:
            return
        outcome = rows[-1]['event']['outcome']
        if outcome.get('type') != 'interrupt':
            return
        times = [_when(item['expiresAt']) for item in outcome.get('interrupts', []) if 'expiresAt' in item]
        expires = min(times) if times else None
        if expires is not None:
            self._timers.add(expires, row['id'], rows[-1]['sequence'])
        self._asked(row['id'], row['request'], rows[-1]['sequence'], expires)

    def _asked(self, task_id: str, request: dict, closing: int, expires: Optional[float]):
        wait = (request.get('settings', {}).get('approval.wait_seconds', {}).get('value') or WAIT_SECONDS) \
            if isinstance(request, dict) else WAIT_SECONDS
        profile = rec.profile_of(request)
        # A command's run is answered by its starter with a terminal (`canAnswer`); an outside client's never by its
        # starter, the MCP connection, which has no engine call (a window alone answers it).
        answers = (profile == COMMAND_PROFILE and request.get('canAnswer') is True
                   or profile not in (COMMAND_PROFILE, names.MCP))
        with self._lock:
            self._asking[task_id] = _Asking(closing, expires, float(wait), answers, rec.asks_client(request))

    def _settled(self, task_id: str, closing: int):
        """The question `closing` asked is no longer open: answered, expired, or gone with the run's stretch."""
        with self._lock:
            asking = self._asking.get(task_id)
            if asking is not None and asking.closing == closing:
                del self._asking[task_id]

    # Who may answer, and who can be told.

    def holder(self, kind: str = 'command') -> Holder:
        """A holder for a connection that may write, its client's `kind`: given with each run it starts and each
        answer it sends (`send`), counted as attached (`reachable`) until let go as it closes (`let_go`)."""
        made = Holder(kind)
        with self._lock:
            self._attached.add(made)
        return made

    def let_go(self, holder: Holder):
        """The connection `holder` stands for has closed: it no longer answers the runs it started, and no longer
        counts as attached, so each open question that nobody can now be told of is closed at once (`reachable`).
        Each session not kept whose run has ended is deleted, and each whose run has not is deleted when it ends."""
        with self._lock:
            with holder.lock:
                holder.gone = True
                holder.pending.clear()
                signing, holder.signing = holder.signing, None
                discovery = list(holder.discovery)
                holder.notify = None
            active = self._ending_with(holder)
            # Those that wait keep no connection for a window that has gone, unless they may use the plan without it.
            left = [run.task_id for run in self._runs.values() if run.plan_access is not None
                    and run.plan_access.holder is holder and not run.plan_access.goes_on]
            self._attached.discard(holder)
            for task_id in [task_id for task_id, held in self._starters.items() if held is holder]:
                del self._starters[task_id]
            ended = [context_id for context_id, (held, done, _task) in self._unkept.items() if held is holder and done]
            for context_id in ended:
                del self._unkept[context_id]
            stopped = self._stopped
        if signing:
            signing[2].cancel()
            if not stopped:
                self._hosts_changed(signing[0])
        for cancel in discovery:
            cancel.cancel()
        if stopped:
            return
        for run in active:
            run.cancel(working_only=True)
        if self._lines is not None:
            for task_id in left:
                self._lines.run_left(task_id, chatgpt_reasons.LEFT)
            self._lines.window_gone(holder)
        for context_id in ended:
            self._drop_unkept(context_id)
        self._close_unreachable()

    def _ending_with(self, holder: Optional[Holder]) -> list:
        """The runs at work that use a ChatGPT plan and may not once `holder`'s connection closes. `_lock` held."""
        return [run for run in self._runs.values() if run.plan_access is not None
                and run.plan_access.holder is holder and run.plan_access.used and not run.plan_access.goes_on
                and (run.stretch_open or run.pending_input is not None)]

    def starter_here(self, task_id: str) -> bool:
        """Whether the connection that started run `task_id` is still open: always for a run started in process
        (no connection), never for one started before a restart, or by a connection that has closed since."""
        with self._lock:
            if task_id not in self._starters:
                return False
            holder = self._starters[task_id]
        return holder is None or not holder.gone

    def may_answer(self, task_id: str, kind: str, holder: Optional[Holder]) -> bool:
        """Whether a caller of client kind `kind`, on the connection `holder` (None in process), may answer run
        `task_id`'s question (decision 12): a window, whichever started the run, or the very connection that started
        it while it is open. A caller in process has no connection: it is a window by its profile, or else the
        starter of the runs started in process in this engine's life, and of no other. The kind is the client's own
        claim (step 5 proves it). An outside client (`mcp`) never answers: a window answers its runs (WP-136)."""
        if kind == names.WINDOW:
            return True
        if kind == names.MCP:
            return False
        if holder is not None and holder.gone:
            return False
        with self._lock:
            return task_id in self._starters and self._starters[task_id] is holder

    def reachable(self, task_id: str) -> bool:
        """Whether somebody can be told that run `task_id` waits for an answer (PM7): always, for an engine with no
        `notifier` (in process); else a window attached, or the connection that started the run while it is attached
        and answers its questions (not a command's run that only a window answers, `askWindow`), or else the notifier,
        which tells a person by a notification (WP-109's: until then it says False). A question an outside client asks
        its own user (`records.asks_client`, WP-137) is reachable while it is open, through the daemon's MCP server,
        and nobody else is told of it. Asked when the question is asked (`arm`), and again for every open question
        each time a connection closes (`let_go`)."""
        notifier = self.notifier
        if notifier is None:
            return True
        with self._lock:
            asking = self._asking.get(task_id)
            if asking is not None and asking.client:
                return True
            if any(holder.kind == names.WINDOW for holder in self._attached):
                return True
            starter = self._starters.get(task_id)
        if asking is not None and asking.starter_answers and starter is not None and not starter.gone:
            return True
        try:
            return bool(notifier(task_id))
        except Exception:
            log.exception('Whether a person can be told that run %s waits could not be found', task_id)
            return False

    def window_reachable(self) -> bool:
        """Whether a person at a window can be asked now, before anything is asked: a window attached, or else a
        notification the daemon can send (`teller`). Never for an engine with no daemon around it and no window
        attached. Asked as a run of a profile a window alone answers (an outside client's) would ask
        (`executor.can_ask`): with nobody, its call is refused at once."""
        with self._lock:
            if any(holder.kind == names.WINDOW for holder in self._attached):
                return True
        teller = self.teller
        if teller is None:
            return False
        try:
            return bool(teller())
        except Exception:
            log.exception('Whether a person can be told of a question could not be found')
            return False

    def held_by_questions(self, alone: float) -> bool:
        """Whether an open question keeps a daemon nobody has been attached to for `alone` seconds (PM7): one whose
        expiry has not passed (nor `EXPIRY_LATE_SECONDS` after it, while it is closed); one with no expiry for its run's
        `approval.wait_seconds` from when nobody was attached, after which the daemon may go and the run waits, stored,
        for the next one."""
        now = time.time()
        with self._lock:
            open_ = list(self._asking.values())
        return any(now < asking.expires + EXPIRY_LATE_SECONDS if asking.expires is not None else alone < asking.wait
                   for asking in open_)

    def _close_unreachable(self):
        """Close at once every open question with an expiry that nobody can now be told of."""
        if self.notifier is None:
            return
        with self._lock:
            open_ = [(task_id, asking.closing) for task_id, asking in self._asking.items()
                     if asking.expires is not None]
        for task_id, closing in open_:
            if not self.reachable(task_id):
                self._close_at_once(task_id, closing)

    def _close_at_once(self, task_id: str, closing: int):
        log.info('Nobody can be told that run %s waits for an answer: its question is closed unanswered', task_id)
        self._timers.call_at(time.time(), functools.partial(self._expire, task_id, closing, True))

    def _expire(self, task_id: str, closing: int, unattended: bool = False):
        """Nobody answered in time: every open interrupt is abandoned, and the kind is called to carry on. With
        `unattended`, it was closed before its time, nobody being there to be told of it (`reachable`): each resume
        entry says so in its metadata (`unattended`), for a command to say why."""
        if self._stopped:
            return
        row = self.run_store.get_run(task_id)
        if row is None or row['state'] not in rec.WAITING or row['last_sequence'] != closing:
            self._settled(task_id, closing)
            return
        try:
            run = self._run_for(row)
        except UnsupportedOperationError:
            return
        if run.kind is None:
            return
        tools, error = run.tools_or_error()
        with run.lock:
            if self.stopped or run.stretch_open or run.terminal or run.feed.last_sequence != closing:
                return
            if error is not None:
                run.fault = run.fault or error  # the stretch to open cannot be: the run fails cleanly
                run.end(None)
                return
            said = ev.tureen_metadata(unattended=True) if unattended else None
            entries = [ev.resume_entry(item['id'], ev.CANCELLED, metadata=said) for item in run.last_asked]
            try:
                run.open_stretch((), entries, tools=tools)
            except RunFinished:
                return
            except Exception:
                # Nothing was written: the run still waits, and may be answered; the expiry is tried again.
                run.fault = None
                run.expiry_failures += 1
                if run.expiry_failures <= EXPIRY_RETRIES:
                    log.exception('An interrupt of run %s could not expire; it is tried again', task_id)
                    self._timers.call_at(time.time() + EXPIRY_RETRY_SECONDS,
                                         functools.partial(self._expire, task_id, closing, unattended))
                else:
                    log.exception('An interrupt of run %s could not expire; a restart expires it', task_id)
                return
            run.expiry_failures = 0
        self._enqueue(run)
        self._settled(task_id, closing)  # once the run counts as busy: a daemon's life is never between the two

    # The calls. Each takes and returns plain records.

    def _in(self, value):
        return _wire(value) if self.round_trip else value

    def _out(self, value):
        return _wire(value) if self.round_trip else value

    def _wrap(self, function):
        if function is None or not self.round_trip:
            return function
        return lambda item: function(_wire(item))

    def send(self, params: Any, profile: str = 'tab', holder: Optional[Holder] = None,
             title: Optional[str] = None) -> dict:
        """`SendMessage`: start a run, steer a working one, or answer a waiting one. Returns the task. `profile` is
        the sender's, from its kind (`names.CLIENT_KINDS`: `cli` is a command's alone). A marked sender never comes
        here: `SendMessage` writes, and the server refuses a marked connection every call that writes. `holder` is
        the sender's connection (`holder(kind)`): the starter of the runs it starts, the one connection beside a
        window that may answer them (`may_answer`), and what a session not kept waits for; without one (in process)
        such a session is deleted as its run ends, and the sender is what its profile says (`names.IN_PROCESS_KINDS`:
        `tab` a window). `title` is the title of the session a run started here makes, given by the daemon's own MCP
        server in process (no client sends one); without it the kind titles the session."""
        self._check_open()
        params = self._in(params)
        try:
            sent = rec.read_send(params)
        except rec.InvalidRecord as exc:
            raise invalid(str(exc), exc.path) from None
        if sent.use == 'start':
            return self._out(self._start(sent, profile, holder, title))
        if sent.use == 'steer':
            return self._out(self._steer(sent, holder))
        kind = holder.kind if holder is not None else names.IN_PROCESS_KINDS.get(profile, profile)
        return self._out(self._answer(sent, kind, holder))

    def _start(self, sent, profile, holder=None, title=None) -> dict:
        """Start a run. A command's own fields (`records.COMMAND_FIELDS`: `canAnswer`, `askWindow`, `yes`, `keep`) are
        refused from any other sender. `holder`, the sender's connection, is kept as the run's starter (`may_answer`,
        `starter_here`) while the run lives in this engine. The daemon marks the run `typed` when it is a `tool` run
        a command started (an unmarked one: the server refuses the marked): its one call is the one the user typed,
        which the policy does not ask about (`tools.policy`). The mark is kept in the run's record beside its settings and profile, never taken from the
        client (`records.DAEMON_FIELDS`), so a later stretch and a restart read it from the record as kept.

        An agent's run from the window starts from the profile `agent` (`AGENT_KINDS`).

        A message that makes its session may give it its settings (`sessionSettings` in its metadata, checked as
        `sessions/update` checks `settings`; refused for a session there already): they are the run's session layer
        from its start (`_starting_session`) and are stored as the new session's in the run's own transaction.

        It may name the project its session is made in as well (`projectId` beside them), from a window or a command alone
        (`_check_project`): there and active as the session is made, in the same transaction, else nothing is made. A run
        takes the project its session is in as it is stored (`RunDatabase.start_run`), and its record that project's collections
        (`projectCollections`, `project_words`) and its plans that are not finished (`projectPlans`).

        What the request leaves out the kind may fill from the session's settings (`RunKind.fill`: an agent's tools,
        folders and system prompt), here, before the record is kept: a later stretch and a restart read what the run
        started with, however the session's settings change meanwhile.

        Where a command's session is kept (`keep`, `_keeping`): `none` only for a session the request makes, and
        then the session is deleted once the run has ended, however it ends, and `holder` has let go; `history`
        makes the session the history's (origin `window`), or moves a command's session there.

        A quick ask's session (origin `quick`) is made by a window's request that says `quick` (`_check_quick`), and
        every later run of it is written as one (`quick` in its record), however it is asked for."""
        record, message = sent.request, sent.message
        caller = holder if holder is not None else Holder(names.IN_PROCESS_KINDS.get(profile, profile))
        profile = names.run_profile(profile, record['kind'])
        if profile != COMMAND_PROFILE:
            for key in rec.COMMAND_FIELDS:
                if key in record:
                    raise invalid(f'{key}: only a command may send {key}', ('metadata', rec.EXT, key))
        if profile != names.MCP:
            for key in rec.MCP_FIELDS:
                if key in record:
                    raise invalid(f'{key}: only an outside client\'s run may carry {key}', ('metadata', rec.EXT, key))
        self._check_says(caller, sent.chosen, sent.agreed, ('message', 'metadata', rec.EXT), sent.named)
        self._check_says_tasks(caller, sent)
        context_id = message.get('contextId')
        session = self.run_store.get_session(context_id) if context_id else None
        quick = rec.is_quick(record) or (session is not None and session['origin'] == QUICK)
        if quick:
            self._check_quick(record, message, session, caller)
            record = {**record, 'quick': True}
            if 'quickProvider' in record and not quick_model.matches(self, record):
                raise ClientNotPermittedError(quick_model.changed(), {'reason': 'quickModel'})
        elif 'quickProvider' in record or 'quickGeneration' in record:
            raise invalid('quick: only a quick ask names its displayed host', ('metadata', rec.EXT, 'quick'))
        if sent.project_id is not None:
            self._check_project(sent.project_id, session, quick, caller)
        kind = self.kind(record['kind'])
        if kind is None:
            raise invalid(f"kind: no run of kind {record['kind']!r} can be started here", ('metadata', rec.EXT, 'kind'))
        try:
            kind.check(record)
            if session is not None and rec.supersedes(record):
                # What a request replaces is checked against the session's current turns as they are when it is
                # read; the store's own rule (`RunStore._replaced`) still decides what is replaced when the run is
                # stored.
                kind.check_replaced(record, self.run_store.current_turns(context_id))
        except rec.InvalidRecord as exc:
            raise invalid(str(exc), exc.path) from None
        if message['role'] != rec.ROLE_USER:
            raise invalid("message/role: a message that starts a run is the user's", ('message', 'role'))
        if self.run_store.known_messages([message['messageId']]):
            raise invalid('message/messageId: the id is already used', ('message', 'messageId'))
        # The session as this run starts in it: the one stored, or the one the request makes, with the settings it
        # gives it (`sessionSettings`). Its settings are the run's session layer, and the new session's as stored.
        starting = self._starting_session(session, sent.session_settings, kind.session_kind or record['kind'])
        settings = starting['settings'] if starting is not None else None
        record = kind.fill(record, starting)
        if 'runGrants' in record:
            self._run_grants(record)  # a command's folders granted for this run alone, checked before anything is kept
        keep = self._keeping(record, profile, session)
        if keep is not None:
            record = {**record, 'keep': keep}
        # The kind's look at what starts (a recipe's run: its document checked, its values filled, its message
        # written), and the recipe layer it resolves with.
        record, message, resolved, refusal, code = self._begun(
            kind, record, message, profile, settings, lambda record: plans.permitted(record, holder, profile))
        carried = sent.session_settings
        settled: Optional[Callable[[dict], dict]] = None
        layered: dict = settings or {}
        if refusal is None and not quick:
            # Before anything of the message is stored: a model whose host is not what the person knew it as is asked about first.
            part = layered.get(project_models.PART)
            if session is None and part and project_models.answered(part):
                raise invalid(f'sessionSettings: {project_models.PART}: a yes is said in {project_models.AGREED}',
                              ('message', 'metadata', rec.EXT, 'sessionSettings'))
            looks = self.asking.looks(settings, record, sent.chosen, None if record['kind'] == 'tool' else self._sent_before(context_id),
                                      sent.named, profile, self._leads(record, resolved, profile, settings))
            models_led.check(looks, sent.agreed, part['project'] if part else None)
            if part:
                settled = functools.partial(_settled, looks)
                if session is None:
                    carried = settled(layered)
            if looks:
                record = {**record, project_models.SENT: models_led.kept(looks)}
        # These callers share a window's settings profile. A later window answer
        # must not promote their run, even after a daemon restart.
        if caller.kind in ('search', 'notification'):
            record = {**record, 'noPlan': True}
        typed = record['kind'] == 'tool' and profile == COMMAND_PROFILE
        record = rec.with_settings(record, resolved, profile, typed) if refusal is None else record
        # Named artifacts are checked before any bytes are written, so a refusal leaves no file behind.
        taken = self._named_artifacts(message['parts'], context_id, sent.draft)
        title = None if session is not None else (title or self._session_title(kind, record, message))[:TITLE_LENGTH]
        files, parts = [], []
        for part in message['parts']:
            if 'raw' in part:
                file = self.artifact_store.write(_raw(part), part.get('mediaType') or 'application/octet-stream')
                files.append(file)
                kept = {key: part[key] for key in ('mediaType', 'filename', 'metadata') if key in part}
                parts.append({**kept, 'url': 'tureen:artifact/' + file.id})
            else:
                parts.append(part)
        task_id = str(uuid.uuid4())
        context_id = context_id or str(uuid.uuid4())
        echoed = {**_without_draft(message), 'parts': parts, 'taskId': task_id, 'contextId': context_id}
        feed = Feed(task_id, context_id, 0, 0, False)
        row = {'id': task_id, 'session_id': context_id, 'kind': record['kind'], 'request': record,
               'state': rec.SUBMITTED}
        run = None
        if keep == rec.NOT_KEPT:
            with self._lock:  # an entry another request of the same new id holds is left to it
                self._unkept.setdefault(context_id, [holder, False, task_id])
        if refusal is None:
            # Made and found before the run is stored, so a cancel or a steer that reads the new row finds
            # this one; its lock is held until the row is stored, so they wait for it.
            run = _Run(self, row, kind, feed, echoed)
            run.plan_access = plans.Access(run, holder)
            run.pending_input = ([rec.user_message_from(echoed)], None)
        with self._lock:
            if self._stopped or context_id in self._deleted:
                stopped = True
            else:
                stopped = False
                self._feeds[task_id] = feed
                if run is not None:
                    self._runs[task_id] = run
        if stopped:
            self._unkeep(context_id, keep, task_id)
            self.artifact_store.remove_files([file.id for file in files])
            if self.deleted(context_id):
                raise UnsupportedOperationError('contextId: the session was deleted',
                                                {'reason': names.SESSION_DELETED})
            raise UnsupportedOperationError('The engine is not running')
        at = time.time()
        stored: list = []  # the run's changes, once they are

        def job():
            if refusal is None and profile != names.MCP and project_words.finds_collections(record):
                # Read here, on the writer, so that they are those of the project the run is stored with.
                told = self.project_store.collections_told(context_id, sent.project_id)
                if told is not None:
                    record[project_words.COLLECTIONS] = told  # the record the run made above goes by is this one
            if refusal is None and presets.told_of_plans(record, profile):
                plans_told = self.project_plan_store.plans_told(context_id, sent.project_id)
                if plans_told is not None:
                    record[project_words.PLANS] = plans_told
            # One transaction: the session when it is new, the run, its changes, the attachments' rows.
            first = rec.task_item(rec.task(task_id, context_id, rec.status(rec.SUBMITTED), 1))
            following = [RunChange(rec.message_update(task_id, context_id, echoed))]
            if refusal is not None:
                following.append(_status(task_id, context_id, rec.REJECTED, _said(refusal, code)))
            new = None if session is not None else {
                'kind': kind.session_kind or record['kind'], 'title': title,
                'origin': (QUICK if quick else 'window' if keep == rec.HISTORY
                           else PROFILE_ORIGIN.get(profile, 'window')),
                'settings': carried, 'project_id': sent.project_id}
            # Moved only with a run that starts: a rejected turn changes nothing of where the session is kept.
            moved = (new is None and keep == rec.HISTORY and refusal is None
                     and (self.run_store.get_session(context_id) or {}).get('origin') == 'cli')
            self.run_store.start_run(context_id, task_id, record['kind'], record, first, at, changes=following,
                                     artifacts=files, session=new, taken=taken, draft=sent.draft,
                                     new_only=keep == rec.NOT_KEPT, task_revision=sent.task_revision, carried=sent.carried,
                                     settle=settled if new is None else None, to_history=moved)  # with the run, which would else find no yes (`RunContext.led`)
            changes: list = [(1, rec.stamp(first, 1, at), rec.SUBMITTED)]
            changes += [(generation, rec.stamp(change.record, generation, at), change.state)
                        for generation, change in enumerate(following, 2)]
            stored.extend((generation, at, item) for generation, item, _state in changes)
            for generation, item, state in changes:
                feed.change(generation, item)
                if state is not None:
                    self._notice(context_id, task_id)
            if new is not None or moved:
                self._sessions_changed([context_id])
            if refusal is not None:
                feed.finish()
        try:
            with run.lock if run is not None else nullcontext():
                try:
                    self.write(job)
                except BaseException:
                    if run is not None:
                        run.terminal = True  # what waits for the lock finds nothing to do
                    raise
        except SessionBusy:
            self._forget(task_id, run, files)
            self._unkeep(context_id, keep, task_id)
            raise UnsupportedOperationError('contextId: the session has a run that is not finished',
                                            {'reason': names.SESSION_BUSY}) from None
        except SessionTaken:
            self._forget(task_id, run, files)
            self._unkeep(context_id, keep, task_id)
            if sent.session_settings is not None:
                raise _settings_for_new(context_id) from None
            if sent.project_id is not None:
                raise _project_for_new(context_id) from None
            raise invalid('keep: none is for a session the request makes, and this one is there already',
                          ('metadata', rec.EXT, 'keep')) from None
        except Exception as exc:
            # The write ran and failed, or was abandoned before it ran: either way no row names the files.
            self._forget(task_id, run, files)
            self._unkeep(context_id, keep, task_id)
            if isinstance(exc, EngineError):
                raise
            if isinstance(exc, ProjectError):  # deleted or archived since it was looked at, or a task of its plan not to be had
                raise not_started(exc) from None
            raise EngineFault(f'The request could not be stored: {exc}') from exc
        try:
            self.plan_work_changed(task_id)
            if session is not None:
                self.kept(context_id)  # a session not kept that has a second turn is kept from now on
            task = self._just_stored(task_id, context_id, stored)  # before it is queued: a session not kept may be gone once the run has ended
        finally:  # whatever fails above: the run is stored, and its session busy until it has ended
            if run is not None:
                with self._lock:
                    if not run.terminal:  # one that ended at once is forgotten (`ended`)
                        self._starters[task_id] = holder
                self._enqueue(run)  # a stop that came first has cancelled it
            else:
                with self._lock:
                    self._feeds.pop(task_id, None)
                if keep == rec.NOT_KEPT:
                    self.unkept_ended(context_id)  # rejected: the run has ended
        return task

    def compact_session(self, params: Any, holder=None) -> dict:
        """`sessions/compact` (step 15, WP-337): the person's Compact of an agent's session or of a chat (WP-338), with their
        words on what to keep (`keepWords`). With no run of the session under way a run of the kind `compact` is `started` (`compact`),
        written by `target` or, without one, the model the settings name or the session's own
        (`agent.compact_run.CompactKind.writer`). While an agent's run works it `waits`: that run makes it before its next
        request, by the same rule with its own settings, or says in its log that it was not made; one that waits
        already has its words replaced. `nothing` where there is too little to win: no run is started and no model asked.
        `figures` are what the session's next request is reckoned to hold (`tokens`), its older part (`older`), the least
        that is worth it (`least`), and the model's context where known (`limit`).

        `dryRun` writes nothing, starts nothing, hands a run nothing and asks no model: it answers what the call would,
        `ready` in place of `started`, with the figures always, also while a run is under way (`waits`: reckoned from the
        run's last measured request and what its log holds since); and `attached` where the part to be summarised holds
        pictures, PDFs or attached texts, which are no longer sent once it is; and `writer`, the model that is to write the summary, where that
        is one the settings name and not the session's own; and `earlier` where a summary is in force that the session can be
        rebuilt without.

        `rebuild` summarises the session's full history again, with no earlier summary in its place (WP-343,
        `agent.summary.Rebuild`): between runs only. With `dryRun` it answers what that would do, and about how many
        `requests` to the model it takes (left out where the person is to be asked first about the model that writes, whose host is asked nothing before that); `tokens` is still what the next request holds now. Refused, in words, where no
        summary is in force and while a run works, and beside `turn`.

        `turn` is a chat's Autocompact (WP-339): the new message a client is about to send, of which the engine cannot
        know, by its model (the session's own, for this), its context and its tokens. It is `started` only where the chat's setting is on
        and the message would nearly fill that context (`agent.compact_run.CompactKind._due`), else `nothing`; with
        `dryRun`, `ready` in its place. It carries what the message will say of its model (`modelChosen`, `modelsAgreed`,
        `project_models`), and is refused where that message would be (ProjectModelsError). Refused for an agent's session, whose run does it itself, and beside `keepWords` or
        `target`.

        Refused, in words: a session that is neither, a quick ask's, a run that waits for an answer or asks no model of its
        own, any run of a chat (its turns are compacted between them only), and a compact under way."""
        given = own.params('sessions/compact', self._in(params))
        self._check_open()
        context_id, dry = given['contextId'], given.get('dryRun') is True
        words = given.get('keepWords', '').strip() or None
        session = self.run_store.get_session(context_id)
        if session is None:
            raise SessionNotFoundError(_('Conversation no longer exists.'), {'contextId': context_id})
        if session['kind'] not in COMPACTED:
            raise UnsupportedOperationError(_('Only a chat or an agent’s session can be compacted.'))
        if session['origin'] == QUICK:
            raise UnsupportedOperationError("A quick ask's session is not compacted")
        chosen: Optional[tuple] = ()
        turn, agreed = given.get('turn'), []
        if turn is not None:
            if session['kind'] != 'chat':
                raise invalid("turn: an agent's run compacts by itself", ('turn',))
            for key in ('keepWords', 'target', 'rebuild', project_models.AGREED):
                if key in given:
                    raise invalid(f'{key}: not given with a turn', (key,))
            turn = dict(turn)
            chosen, agreed = project_models.chosen_all(turn.pop(project_models.CHOSEN, None)), turn.pop(project_models.AGREED, [])
            for key, reads in ((project_models.CHOSEN, chosen is not None),
                               (project_models.AGREED, project_models.agreed_reads(agreed))):
                if not reads:
                    raise invalid(f'turn: {key}', ('turn', key))
            self._check_says(holder or Holder(names.WINDOW), chosen, agreed, ('turn',))
        elif project_models.AGREED in given:
            agreed = given[project_models.AGREED]
            if not project_models.agreed_reads(agreed):
                raise invalid(project_models.AGREED, (project_models.AGREED,))
            self._check_says(holder or Holder(names.WINDOW), None, agreed, ())
        kind: Any = self.kind(rec.COMPACT)
        if kind is None:
            raise UnsupportedOperationError('No run of kind compact can be started here')
        waits, rebuild = self.run_store.has_open_run(context_id), given.get('rebuild') is True
        if waits:
            self._ask_compact(context_id, words, 'target' in given, dry or rebuild, session['kind'] == 'chat', holder)
            if rebuild:
                raise UnsupportedOperationError(
                    _('A run of this session is under way. Wait for it or stop it, then rebuild from the full history.'),
                    {'reason': names.SESSION_BUSY})
        if dry:
            asked = {'reason': kind.automatic, 'turn': turn} if turn is not None else {'rebuild': True} if rebuild else {}
            look = kind.look(asked, self.run_store.context_details(context_id), self.run_store)
            if rebuild and look.found is None:
                raise _no_summary()
            writer, named = self._compact_writer(kind, asked, look, session, waits)
            requests = self._compact_requests(kind, asked, look, session, given.get('target') or writer) if rebuild else None
            return self._out({'state': 'waits' if waits else 'ready' if look.worth else 'nothing',
                              'figures': look.figures(), **({'attached': True} if look.attached else {}),
                              **({'writer': writer} if named and 'target' not in given else {}),
                              **({'earlier': True} if look.found is not None and not waits else {}),
                              **({'requests': requests} if requests is not None else {'writerChanged': True} if rebuild else {})})
        if waits:
            return self._out({'state': 'waits'})
        made = self.compact(context_id, given.get('target'), keep_words=words, rebuild=rebuild, holder=holder, agreed=agreed) if turn is None else \
            self.compact(context_id, reason=kind.automatic, turn=turn, holder=holder, chosen=chosen or (), agreed=agreed)
        if made['task'] is None:
            return self._out({'state': 'nothing', 'figures': made['nothing']})
        return self._out({'state': 'started', 'taskId': made['task']['id']})

    @staticmethod
    def _check_says(caller: Holder, chosen: Any, agreed: Any, path: tuple, named: bool = False):
        """Refuse what only a window may say of the models of a run: that one is the person's own choice, and that they said yes; and
        what only a command may, that the person named the run's model in it (`named`). A command that Tureen's own agent started
        starts no run at all: its connection is marked, and the server refuses its call before it comes here."""
        for key, said in ((project_models.CHOSEN, chosen), (project_models.AGREED, agreed)):
            if said and caller.kind != names.WINDOW:
                raise invalid(f'{key}: only the window may send {key}', (*path, key))
        if named and caller.kind != 'command':
            raise invalid(f'{project_models.NAMED}: only a command may send {project_models.NAMED}', (*path, project_models.NAMED))

    @staticmethod
    def _check_says_tasks(caller: Holder, sent: Any):
        """Refuse what only a window may say of a project's plan: which revision of a task a message was written for, what the person chose of one that changed, and which comments a message carries."""
        for key, said in ((rec.TASK_REVISION, sent.task_revision), (rec.TASKS_AGREED, sent.tasks), (rec.CARRIED, sent.carried or None)):
            if said is not None and caller.kind != names.WINDOW:
                raise invalid(f'{key}: only the window may send {key}', ('message', 'metadata', rec.EXT, key))

    def _sent_before(self, context_id: Optional[str]) -> Optional[Callable]:
        """What an earlier run of the session kept of a model it was sent for, by its host's id and its name (`RunStore.sent_for`)."""
        return functools.partial(self.run_store.sent_for, context_id) if context_id else None

    def _leads(self, record: dict, resolved: dict, profile: str, settings: Optional[dict]) -> list:
        """(what leads there, the model) of each model a run of `record` is sent for beside its own and its roles' (`project_models.looks`):
        those its recipe's steps name outright; and the one Model for Compact names, in the settings `resolved`, for a run that makes requests of its own, and for a
        chat's turn from a window with Autocompact on, before which the chat may be compacted. One a step names by a result of a step
        before it is not known yet: the player says it as it comes to it (`RunContext.keeps`)."""
        from ..agent import summary as summaries
        from ..settings_registry import CHAT_AUTOCOMPACT
        values = {key: item['value'] for key, item in resolved.items()}
        if models_led.has_steps(record):
            return [(project_models.RECIPE, model) for model in models_led.step_models(record, self._named_host)]
        if record['kind'] not in ('agent', 'recipe') and not (
                record['kind'] == 'chat' and profile == 'tab' and values.get(CHAT_AUTOCOMPACT)):
            return []
        own = record.get('target') or self._bound_roles(settings or {}, record, profile).get(models_led.ORCHESTRATOR)
        layer = _request_layer(record)
        choice = summaries.chosen(values, own, lambda host_id, model: self.settings_store.is_allowed(
            profile, host_id, model, session=settings, recipe=record.get('recipeLayer'), request=layer))
        return [(project_models.COMPACT, choice.target)] if choice is not None and choice.allowed else []

    def _bound_roles(self, settings: dict, record: dict, profile: str) -> dict:
        """The model of each role a run of `record` may ask one by, as the executor resolves it (`tools.executor`). A role for embeddings is no
        such: nothing of a run asks by it."""
        layer = {key: record[key] for key in ('roles', 'allowedModels') if record.get(key) is not None}
        found = {role['name']: self.settings_store.resolve_role(role['name'], profile, session=settings, recipe=record.get('recipeLayer'),
                                                                request=layer or None).value
                 for role in self.settings_store.roles() if role['kind'] != 'embedding'}
        return {role: model for role, model in found.items() if model}

    def _named_host(self, name: Any) -> Optional[str]:
        """The id of the host a call names, as the tools find it (`tools.target`); None for none."""
        try:
            return targets.host_id(self.storage.get_all_hosts(), self.settings_store.host_by_short_name, name) if isinstance(name, str) else None
        except targets.NoTarget:
            return None

    def count_tokens(self, params: Any) -> dict:
        """`sessions/countTokens` (WP-349): the tokens (`tokens`) the host of a chat's next request counts in it before it is
        sent, at a person's word (Count Exactly). The params are what `SendMessage` would send it with: the draft as its
        message, in the session it names or in none yet, and the request's record, `supersedes` among it, checked as that
        call checks them. The host is asked within `chat_run.ASKED_COUNT_SECONDS`, and answers nothing else.

        Nothing is stored, no run is made, no source searched and no outside server started: what those would add is not
        counted. Refused, in words: a kind other than a chat's, a host whose type counts nothing, and whatever the turn would
        be refused for before its host is asked. What the host says against it is its `HostError`."""
        from ..chat_run import ASKED_COUNT_SECONDS
        given = own.params('sessions/countTokens', self._in(params))
        self._check_open()
        try:
            sent = rec.read_send(given)
        except rec.InvalidRecord as exc:
            raise invalid(str(exc), exc.path) from None
        record: Any = sent.request
        message, kind = sent.message, cast(Any, self.kind('chat'))
        if sent.use != 'start' or record['kind'] != 'chat' or kind is None:
            raise UnsupportedOperationError("Only a chat's next request can be counted")
        context_id = message.get('contextId')
        session = self.run_store.get_session(context_id) if context_id else None
        if context_id and session is None:
            raise SessionNotFoundError(_('Conversation no longer exists.'), {'contextId': context_id})
        if session is not None and session['kind'] != 'chat':
            raise UnsupportedOperationError("Only a chat's next request can be counted")
        parts, target = message['parts'], record['target']
        if any('text' not in part and not str(part.get('url')).startswith(URL_PREFIX) for part in parts):
            raise invalid('message/parts: text, or an artifact by its URL', ('message', 'parts'))
        self._named_artifacts(parts, context_id, sent.draft)
        files = [self.artifact_store.get(parse_artifact_url(part['url'])) for part in parts if 'url' in part]
        details = self.run_store.context_details(context_id) if context_id else {'messages': [], 'runs': {}, 'events': []}
        replaced = set(rec.supersedes(record))
        if replaced:
            kept = [row for row in details['messages'] if row['uid'] not in replaced]
            details = dict(details, messages=kept,
                           runs={run_id: details['runs'][run_id] for run_id in {row['run_id'] for row in kept}})
        settings, layer = session['settings'] if session is not None else None, _request_layer(record)
        try:
            kind.check(record)
            resolved = self.settings_store.resolve_all('tab', session=settings, request=layer)
        except rec.InvalidRecord as exc:
            raise invalid(str(exc), exc.path) from None
        except (MalformedSettings, SettingRefused) as exc:
            raise UnsupportedOperationError(str(exc)) from None
        host = self._host_row(target['hostId'])
        if not provider_class(host['provider']).capabilities.exact_count:
            raise UnsupportedOperationError(_('This server does not offer this operation.'))
        refusal = (kind.refuse(record, resolved) if self.settings_store.is_allowed(
            'tab', target['hostId'], target['model'], session=settings, request=layer) else _('This model is not allowed.'))
        if refusal is not None:
            raise UnsupportedOperationError(refusal)
        values = {key: item['value'] for key, item in resolved.items()}
        reading = _Reading(self, message, context_id, values)
        reading.project_id = session['project_id'] if session is not None else sent.project_id
        part = ((sent.session_settings if session is None else settings) or {}).get(project_models.PART)
        if part is not None and not project_models.reads(part):
            raise invalid(f'sessionSettings: {project_models.PART}', ('message', 'metadata', rec.EXT, 'sessionSettings'))
        looks = [look for look in self.asking.looks({**(settings or {}), **({project_models.PART: part} if part else {})}, record, sent.chosen,
                                                    self._sent_before(context_id)) if look.role is None]  # its roles are asked nothing
        models_led.check(looks, sent.agreed, part['project'] if part else None)
        judged = {**record, project_models.SENT: models_led.kept(looks)}
        reading.led = lambda row, model: self.asking.refused(None, judged, row, model)
        try:
            connection, count = kind.count_request(record, ''.join(part.get('text', '') for part in parts), files, details,
                                                   values, reading, Gio.Cancellable())
        except (ValueError, ProviderError) as exc:
            raise UnsupportedOperationError(str(exc) or _('Error occurred.')) from None
        return self._out({'tokens': self.on_host(connection, count, ASKED_COUNT_SECONDS)})

    def undo_compact(self, params: Any) -> dict:
        """`sessions/undoCompact` (step 15, WP-342): the session's latest compact between runs is undone, so that every later
        request is built as if it had never been made (`agent.compact_run.CompactKind.undoable`). Nothing is removed: a run of the kind
        `compact` of its own (`taskId`), written completed in one transaction, names it, and no model is asked. What the
        compact cost stays spent, and the old tool results it trimmed first stay trimmed (`agent.trimming`). `figures` are
        what the next request is reckoned to hold now, as `sessions/compact` says them.

        `taskId`, given, is the compact's own run, for a client that shows one to undo no other. Refused, in words: a session
        that is neither a chat's nor an agent's, a quick ask's, one with a run or a compact under way, one with no compact
        between runs in force, and one where a message was sent or a run began since."""
        given = own.params('sessions/undoCompact', self._in(params))
        self._check_open()
        context_id = given['contextId']
        session = self.run_store.get_session(context_id)
        if session is None:
            raise SessionNotFoundError(_('Conversation no longer exists.'), {'contextId': context_id})
        if session['kind'] not in COMPACTED:
            raise UnsupportedOperationError(_('Only a chat or an agent’s session can be compacted.'))
        if session['origin'] == QUICK:
            raise UnsupportedOperationError("A quick ask's session is not compacted")
        kind: Any = self.kind(rec.COMPACT)
        if kind is None:
            raise UnsupportedOperationError('No run of kind compact can be started here')
        busy = UnsupportedOperationError(
            _('A run or a compact of this session is under way. Wait for it or stop it, then undo.'),
            {'reason': names.SESSION_BUSY})
        task_id, stretch = str(uuid.uuid4()), str(uuid.uuid4())

        def job():
            # On the writer thread, which writes every run's start: what is checked still stands as it is written.
            if self.deleted(context_id):
                raise SessionNotFoundError(_('Conversation no longer exists.'), {'contextId': context_id})
            if self.run_store.has_open_run(context_id):
                raise busy
            found, still = kind.undoable(self.run_store.context_details(context_id), self.run_store)
            if found is None or given.get('taskId', found.task_id) != found.task_id:
                raise UnsupportedOperationError(_('There is no compact to undo.'))
            if not still:
                raise UnsupportedOperationError(
                    _('A message was sent or a run began since the compact, so it can no longer be undone.'))
            made = self.run_store.get_run(found.task_id)['request']
            record = dict(rec.request_record(rec.COMPACT, target=made['target']),
                          **{key: made[key] for key in ('profile',) if key in made})
            self.run_store.start_run(
                context_id, task_id, rec.COMPACT, record,
                rec.task_item(rec.task(task_id, context_id, rec.status(rec.SUBMITTED), 1)),
                changes=[_status(task_id, context_id, rec.COMPLETED)], events=[(stretch, event) for event in (
                    ev.run_started(context_id, stretch, ev.run_input(context_id, stretch, task_id, record)),
                    ev.custom(ev.COMPACT_UNDONE, {'taskId': found.task_id, 'sequence': found.sequence}),
                    ev.run_finished(context_id, stretch, ev.success()))])
        try:
            self.write(job)
        except SessionBusy:
            raise busy from None
        self._notice(context_id, task_id)
        look = kind.look({}, self.run_store.context_details(context_id), self.run_store)
        return self._out({'taskId': task_id, 'figures': look.figures()})

    def _compact_writer(self, kind: Any, record: dict, look: Any, session: dict, waits: bool = False) -> tuple:
        """`CompactKind.writer` for the compact of `record` in `session`, by the settings it is made with: the session's as
        they are now, or, where a run under way makes it (`waits`), that run's."""
        if look.last is None:
            return look.target, False
        request, settings = look.last['request'], session['settings']
        profile, recipe = rec.profile_of(request), request.get('recipeLayer')
        if waits:
            values = {key: item['value'] for key, item in (request.get('settings') or {}).items()}
        else:
            values = {key: item['value'] for key, item in self._compact_settings(profile, settings).items()}
        return kind.writer(record, look, values, lambda host_id, model: self.settings_store.is_allowed(
            profile, host_id, model, session=settings, recipe=recipe if waits else None))

    def _compact_requests(self, kind: Any, record: dict, look: Any, session: dict, target: Optional[dict]) -> Optional[int]:
        """`CompactKind.requests` for the compact of `record` in `session`, by the settings it is made with now. None where the compact would be
        refused until the person says yes to `target`: its host, which is asked for the model's context, is asked nothing before."""
        if look.last is None:
            return 0
        profile = rec.profile_of(look.last['request'])
        if target is not None and any(found.role is None and found.asked is not None for found in self.asking.looks(
                session['settings'], {'kind': rec.COMPACT}, (), self._sent_before(session['id']), profile=profile,
                leads=[(project_models.COMPACT, target)])):
            return None
        settings = self._compact_settings(profile, session['settings'])
        return kind.requests(record, look, target, {key: item['value'] for key, item in settings.items()})

    def _compact_settings(self, profile: str, settings: dict) -> dict:
        try:
            return self.settings_store.resolve_all(profile, session=settings)
        except (MalformedSettings, SettingRefused) as exc:
            raise UnsupportedOperationError(str(exc)) from None

    def _ask_compact(self, context_id: str, words: Optional[str], targeted: bool, dry: bool, chat: bool, holder=None):
        """Hand a compact asked for to the session's run under way; with `dry`, only refuse as that would. A `chat`'s run is
        handed none."""
        busy = {'reason': names.SESSION_BUSY}
        waiting = UnsupportedOperationError(
            _('This chat waits for an answer. Answer it or stop it first, then compact.') if chat else
            _('A run of this session waits for an answer. Answer it or stop it first, then compact.'), busy)
        with self._lock:
            run = next((run for run in self._runs.values() if run.context_id == context_id and not run.terminal), None)
        row = self.run_store.get_run(run.task_id) if run is not None else None
        if run is None and not self.run_store.has_open_run(context_id):
            raise UnsupportedOperationError(_('The run was just ending. Try again.'), busy)
        if run is None or row is None or row['state'] in rec.WAITING:
            raise waiting  # one no worker has is one that waits, since before a restart too
        if row['kind'] == rec.COMPACT:
            raise UnsupportedOperationError(_('This session is being compacted already.'), busy)
        if chat:
            raise UnsupportedOperationError(_('A reply is on its way in this chat. Wait for it or stop it, then compact.'),
                                            busy)
        if run.kind is None or not run.kind.compacts(row['request']):
            raise UnsupportedOperationError('This run asks no model of its own, and takes no compact', busy)
        if targeted:
            raise invalid("target: a compact during a run is written by the run's own model", ('target',))
        if dry:
            return
        with run.lock:
            state = (self.run_store.get_run(run.task_id) or row)['state']
            if state in rec.WAITING:
                raise waiting
            if run.terminal or run.stop.is_set() or state not in (rec.SUBMITTED, rec.WORKING):
                raise UnsupportedOperationError(_('The run was just ending. Try again.'), busy)
            self._check_owner(run, holder)
            run.ask_compact(words)

    def compact(self, context_id: str, target: Optional[dict] = None, outline: Optional[str] = None, share: Optional[int] = None,
                reason: Optional[str] = None, keep_words: Optional[str] = None, turn: Optional[dict] = None,
                rebuild: bool = False, holder=None, chosen: tuple = (), agreed: Any = ()) -> dict:
        """Compact the agent's session or chat `context_id` with no run of it under way (step 15, WP-336): a run of the kind
        `compact` (`agent.compact_run`) is started, given no message, in which the model `target` (`records.target`; None,
        the one `CompactKind.writer` chooses) summarises the session's earlier work for every later request. In process
        only: a client's call is `compact_session`.

        `outline` is what the model is told to write, `share` the percent of the room kept word for word, `reason` what
        the summary's record says of why; each left out is an agent's run's own or a chat's, the reason that it was asked for.
        `keep_words` are the person's on what to keep, at most `records.KEEP_WORDS` characters, added to the outline.
        `turn` is the message a chat's Autocompact is made for, and `rebuild` that it reads the full history
        (`compact_session`), of whose model `chosen` and `agreed` say what the message will (`project_models`).

        Returns `{'task': the task}`, or, where there is too little to win, `{'task': None, 'nothing': figures}` with no
        run started and no model asked (`agent.compact_run.Look.figures`). Refused: a session there is none of, one that
        is neither, a quick ask's, one with a run that is not finished, a model the session may not use, and a rebuild
        where no summary is in force.

        The run's policy profile is that of the session's last agent's run or turn, and its settings are the session's by that
        profile as they are now. The cost budget among them is checked before each request of a rebuild but
        the first, and not before the one request of any other. The models it may use are the
        profile's and the session's: what the last run's own request narrowed further is not carried over."""
        self._check_open()
        session = self.run_store.get_session(context_id)
        if session is None:
            raise SessionNotFoundError(_('Conversation no longer exists.'), {'contextId': context_id})
        if session['kind'] not in COMPACTED or session['origin'] == QUICK:
            raise UnsupportedOperationError("contextId: only a chat or an agent's session is compacted, and no quick ask's")
        kind: Any = self.kind(rec.COMPACT)
        if kind is None:
            raise UnsupportedOperationError('No run of kind compact can be started here')
        busy = UnsupportedOperationError('contextId: the session has a run that is not finished',
                                         {'reason': names.SESSION_BUSY})
        if self.run_store.has_open_run(context_id):
            raise busy
        given = {key: value for key, value in (('share', share), ('reason', reason), ('turn', turn),
                                                   ('rebuild', rebuild or None)) if value is not None}
        look = kind.look(given, self.run_store.context_details(context_id), self.run_store)
        if rebuild and look.found is None:
            raise _no_summary()
        writer, named = self._compact_writer(kind, given, look, session)
        target = target or writer
        if look.last is None or target is None:
            return {'task': None, 'nothing': look.figures()}
        try:
            record = rec.request_record(rec.COMPACT, target=target, outline=outline, share=share, reason=reason,
                                        keep_words=keep_words, turn=turn, rebuild=rebuild or None)
        except rec.InvalidRecord as exc:
            raise invalid(str(exc), exc.path) from None
        profile, settings = rec.profile_of(look.last['request']), session['settings']
        resolved = self._compact_settings(profile, settings)
        if not self.settings_store.is_allowed(profile, target['hostId'], target['model'], session=settings):
            raise UnsupportedOperationError(_('This model is not allowed.'), {'reason': names.REFUSED})
        if not look.worth:
            return {'task': None, 'nothing': look.figures()}
        # Where the one Model for Compact names cannot write, the session's own does (`agent.compact_run`): both are sent for.
        own = (turn or {}).get('target') or look.target
        leads: list = []
        if own is None or not models_led.same(own, target):
            leads.append((project_models.COMPACT, target))
            if own is not None and named and models_led.same(writer, target):
                leads.append((None, own))
        looks = [look for look in self.asking.looks(settings, record, chosen, self._sent_before(context_id), profile=profile, leads=leads)
                 if look.role is None]
        part = settings.get(project_models.PART)
        models_led.check(looks, agreed, part['project'] if part else None)
        if looks:
            record = {**record, project_models.SENT: models_led.kept(looks)}
        record = rec.with_settings(record, resolved, profile)
        task_id = str(uuid.uuid4())
        feed = Feed(task_id, context_id, 0, 0, False)
        run = _Run(self, {'id': task_id, 'session_id': context_id, 'kind': rec.COMPACT, 'request': record,
                          'state': rec.SUBMITTED}, kind, feed)
        run.plan_access = plans.Access(run, holder)
        run.pending_input = ([], None)
        with self._lock:
            if self._stopped or context_id in self._deleted:
                raise UnsupportedOperationError('The engine is not running, or the session was deleted')
            self._feeds[task_id] = feed
            self._runs[task_id] = run
        at = time.time()
        first = rec.task_item(rec.task(task_id, context_id, rec.status(rec.SUBMITTED), 1))
        stored = rec.stamp(first, 1, at)

        def job():
            self.run_store.start_run(context_id, task_id, rec.COMPACT, record, first, at, settle=functools.partial(_settled, looks) if part else None)
            feed.change(1, stored)
            self._notice(context_id, task_id)
        try:
            with run.lock:  # a stop that finds the run waits until its row is stored
                try:
                    self.write(job)
                except BaseException:
                    run.terminal = True
                    raise
        except SessionBusy:
            self._forget(task_id, run, [])
            raise busy from None
        except Exception as exc:
            self._forget(task_id, run, [])
            if isinstance(exc, EngineError):
                raise
            raise EngineFault(f'The request could not be stored: {exc}') from exc
        try:
            self.plan_work_changed(task_id)
            task = self._just_stored(task_id, context_id, [(1, at, stored)])
        finally:  # as in `_start`
            self._enqueue(run)
        return {'task': self._out(task)}

    @staticmethod
    def _check_quick(record: dict, message: dict, session: Optional[dict], caller: Holder):
        """Refuse a run of a quick ask's session that is not one: from anyone but a window, `quick` on a session there
        already that is not a quick ask's, and anything but a plain chat (`NOT_QUICK`, and a part of the message that
        is not text: an attachment)."""
        refusal = quick_refusal(caller)
        if refusal is not None:
            raise refusal
        if session is not None and session['origin'] != QUICK:
            raise invalid("quick: only a request that makes its session makes a quick ask's",
                          ('metadata', rec.EXT, 'quick'))
        for key in NOT_QUICK:
            if record.get(key):
                raise invalid(f"{key}: a quick ask's session holds a plain chat, with no tools, knowledge, attachments, "
                              'preset or recipe', ('metadata', rec.EXT, key))
        if record['kind'] != 'chat':
            raise invalid("kind: a quick ask's session holds a plain chat", ('metadata', rec.EXT, 'kind'))
        for index, part in enumerate(message['parts']):
            if 'text' not in part:
                raise invalid(f"message/parts/{index}: a quick ask's session takes text alone, no attachment",
                              ('message', 'parts', index))

    def _check_project(self, project_id: str, session: Optional[dict], quick: bool, caller: Holder):
        """Refuse a message that names a project (`projectId`): from anyone but a window or a command, for a session there
        already, for a quick ask's, and for a project there is none of or an archived one."""
        if caller.kind not in (names.WINDOW, 'command'):
            raise ClientNotPermittedError('Only the window or a command may start a session in a project')
        if session is not None:
            raise _project_for_new(session['id'])
        if quick:
            raise invalid("projectId: a quick ask's session is in no project",
                          ('message', 'metadata', rec.EXT, 'projectId'))
        try:
            self.project_store.check_open(project_id)
        except ProjectError as exc:
            raise project_refused(exc) from None

    def _begun(self, kind, record: dict, message: dict, profile: str, settings: Optional[dict], permitted: Callable) -> tuple:
        """What a run of `kind` starts with, or why it cannot: (its record, its message, its settings resolved, the refusal's words or
        None, their code or None). `settings` are its session's, and `permitted(record)` says whether it may ask a ChatGPT plan. It
        writes nothing: a run that starts and the preview of one (`InstructionCalls.instructions_preview`) are judged alike."""
        begun = kind.begin(record, message, profile)
        record, message, recipe, refusal = begun.record, begun.message, begun.recipe, begun.refusal
        code, resolved = None, {}
        layer = _request_layer(record)
        try:
            if refusal is None:
                resolved = self.settings_store.resolve_all(profile, session=settings, recipe=recipe, request=layer,
                                                           yes=record.get('yes', ()))
        except MalformedSettings as exc:
            raise invalid(str(exc), ('metadata', rec.EXT)) from None
        except SettingRefused as exc:
            refusal = str(exc) if exc.layer != 'recipe' else _('This recipe cannot run here: {0}').format(exc)
        if refusal is None:
            for target in _targets(record):
                if ((self.host_store.get_host(target['hostId']) or {}).get('provider') == 'chatgpt'
                        and not permitted(record)):
                    refusal, code = plans.refused().message, names.REFUSED
                    break
                if not self.settings_store.is_allowed(profile, target['hostId'], target['model'],
                                                      session=settings, recipe=recipe, request=layer):
                    refusal, code = _('This model is not allowed.'), names.REFUSED
                    break
        return record, message, resolved, kind.refuse(record, resolved) if refusal is None else refusal, code

    def _starting_session(self, session: Optional[dict], carried: Optional[dict], kind: str) -> Optional[dict]:
        """The session a run starts in, as its start reads it: `session`, the one stored; else, for the session the
        request makes, `{kind, settings}` with the settings it gives it (`carried`), checked as `sessions/update`
        checks a session's settings; None for a new session given none. Settings given for a session there already
        are refused, never ignored: its settings are changed with `sessions/update`."""
        if carried is None:
            return session
        path = ('message', 'metadata', rec.EXT, 'sessionSettings')
        if session is not None:
            raise _settings_for_new(session['id'])
        try:
            self.settings_store.check_session(carried)
        except (MalformedSettings, SettingRefused) as exc:
            raise invalid(f'sessionSettings: {exc}', path) from None
        return {'kind': kind, 'settings': carried}

    def _keeping(self, record, profile, session) -> Optional[str]:
        """Where a command's session is kept (`records.KEEPS`), as its request is to be stored; None for any other
        sender's. A command that says nothing is given `activity` for a new session, or `none` with the setting
        `activity.record_commands` off; for a session there already, nothing. `none` for a session there already is
        refused: a command deletes only the session it makes."""
        if profile != COMMAND_PROFILE:
            return None
        keep = rec.keep_of(record)
        if session is not None:
            if keep == rec.NOT_KEPT:
                raise invalid('keep: none is for a session the request makes, and this one is there already',
                              ('metadata', rec.EXT, 'keep'))
            return keep
        if keep is not None:
            return keep
        try:
            recording = self.settings_store.resolve(RECORD_COMMANDS, profile).value
        except Exception:
            log.exception('Whether to record commands could not be read; this one is recorded')
            recording = True
        return rec.ACTIVITY if recording else rec.NOT_KEPT

    def _unkeep(self, context_id, keep, task_id):
        """Forget a session not kept whose run was never stored: the entry this request made, and no other's."""
        if keep == rec.NOT_KEPT:
            with self._lock:
                held = self._unkept.get(context_id)
                if held is not None and held[2] == task_id:
                    del self._unkept[context_id]

    # Sessions not kept.

    def kept(self, context_id: str):
        """Something else was done in a session not kept (a second turn, a move to the history): it is kept from now
        on, and nothing here deletes it. The store says the same (`RunStore.unkept_sessions`), for the next start."""
        with self._lock:
            self._unkept.pop(context_id, None)

    def unkept_ended(self, context_id: str):
        """A run of a session not kept has ended: the session is deleted now, unless the connection that started it
        is still open, whose closing deletes it (`let_go`). One whose run ended as the engine stops is left to the
        next start (`delete_unkept`), and so is one whose run ended through neither `_Run._closing` nor a rejection:
        a run that could not be closed (`_Run._close_failed`, closed at the next start) or one another run in memory
        closed (`RunFinished`, whose closing calls this)."""
        with self._lock:
            held = self._unkept.get(context_id)
            if held is not None and held[0] is not None and not held[0].gone:
                held[1] = True
                return
            self._unkept.pop(context_id, None)
            if self._stopped:
                return
        self._drop_unkept(context_id)

    def _drop_unkept(self, context_id: str) -> bool:
        """Delete a session not kept, if the store says it is one still (`RunStore.unkept_sessions`)."""
        try:
            return self._delete_if(context_id, lambda: bool(self.run_store.unkept_sessions(session_id=context_id)))
        except Exception:
            log.exception('A session not to be kept could not be deleted; it is when Tureen starts again')
            return False

    def _delete_if(self, context_id: str, still, tell: bool = True) -> bool:
        """Delete the session if `still()`, asked in the writer once the session is marked (`_deleted`), so that no
        run starts in it from then: a run started before is seen there, or here in memory (its feed). Unmarked when
        it is not deleted, however that comes about. Returns whether it was deleted."""
        with self._lock:
            if context_id in self._deleted:
                return False  # deleted already, or being deleted
            self._deleted.add(context_id)
            busy = any(feed.context_id == context_id for feed in self._feeds.values())
        deleted = False
        try:
            if not busy and self.write(still):
                deleted = self._delete_session(context_id, tell=tell)
        finally:
            if not deleted:
                with self._lock:
                    self._deleted.discard(context_id)
        return deleted

    def delete_unkept(self) -> int:
        """Delete the sessions not kept whose runs have all ended, and that no open connection waits for: what a
        stop or a crash left. For the daemon to call as it starts. Returns how many were deleted."""
        deleted = 0
        for context_id in self.run_store.unkept_sessions():
            with self._lock:
                if context_id in self._unkept:
                    continue
            if self._drop_unkept(context_id):
                deleted += 1
        return deleted

    # Sessions.

    def deleted(self, context_id) -> bool:
        with self._lock:
            return context_id in self._deleted

    def read_session(self, params: Any) -> dict:
        """`sessions/read`: a page of the session's runs from the end, each its row with `ordinal` and `events`,
        oldest first, and `before`, the cursor of the page before it (None: this is the first)."""
        params = _params(self._in(params), ('contextId', 'limit', 'before'), ('contextId',))
        runs, before = self.run_store.read_session(_text(params, 'contextId'), _number(params, 'limit'),
                                                   _number(params, 'before'))
        return self._out({'runs': runs, 'before': before})

    def get_run(self, params: Any) -> Optional[dict]:
        """`runs/get`: the run's row (`session_id`, `ordinal`, `state`, `request`, `status_message`), or None."""
        params = _params(self._in(params), ('taskId',), ('taskId',))
        return self._out(self.run_store.get_run(_text(params, 'taskId')))

    def read_events(self, params: Any) -> list:
        """`events/read`: the run's stored rows after `after`, in order, each with its `sequence`, `event` and
        the `content` of a start; with `limit`, at most that many. A page shorter than `limit` is the last: the next
        is asked with `after` set to the last row's `sequence`."""
        params = _params(self._in(params), ('taskId', 'after', 'limit'), ('taskId',))
        limit = _number(params, 'limit')
        if limit == 0:
            raise invalid('limit is a number above 0', ('limit',))
        rows = self.run_store.read_events(_text(params, 'taskId'), _number(params, 'after') or 0, limit)
        return self._out(rows)

    def delete_session(self, params: Any, deadline: Optional[float] = None) -> dict:
        """`sessions/delete`: refuse new runs in the session, cancel its unfinished runs within one deadline, then
        delete it with its log, derived rows, artifacts, search entries and drafts. Its streams end `deleted`
        and listeners are told. A run not cancelled in time is halted and what it writes after is dropped.
        Returns `{deleted}`: whether there was such a session.

        A stopped engine, whose runs `stop` has closed or left waiting, still deletes while the storage is open:
        a delete asked for just before the process quits is not lost."""
        if not self._started:
            raise UnsupportedOperationError('The engine is not running')
        params = _params(self._in(params), ('contextId',), ('contextId',))
        return self._out({'deleted': self._delete_session(_text(params, 'contextId'), deadline)})

    def _delete_session(self, context_id: str, deadline: Optional[float] = None, tell: bool = True) -> bool:
        """As `delete_session`; with `tell` false the sessions' notice, and that of the plans they worked on, is left to the caller (`sessions/deleteAll`
        names every session it deleted in one)."""
        end = time.monotonic() + (STOP_SECONDS if deadline is None else deadline)
        with self._lock:
            stopped = self._stopped
            self._deleted.add(context_id)
            runs = {} if stopped else {run.task_id: run for run in self._runs.values() if run.context_id == context_id}
        rows, _total = self.run_store.list_runs(context_id)
        for row in rows:
            if not stopped and row['state'] not in rec.TERMINAL and row['id'] not in runs:
                try:
                    runs[row['id']] = self._run_for(row)
                except EngineError:
                    pass  # it ended meanwhile
        for run in runs.values():
            run.halt()
        for run in runs.values():
            try:
                if run.cancel(max(0.0, end - time.monotonic())) == 'late':
                    log.warning('Run %s could not be stopped before its session was deleted', run.task_id)
                    run.terminal = True  # what it writes now is dropped
            except Exception:
                log.exception('A run could not be stopped before its session was deleted')
                run.terminal = True
            self._released(run)  # a run that ended in time was let go already; once more is nothing
        if self._lines is not None:
            self._lines.session_deleted(context_id)  # what its last run left for a next one
        worked = self._also_told(self.plan_work_store.plans_of_sessions, [context_id]) if tell else []
        try:
            found = self.write(lambda: self.run_store.delete_session(context_id))
        except BaseException:
            with self._lock:
                self._deleted.discard(context_id)  # it is there still, and takes the next message
            raise
        with self._lock:
            feeds = [feed for feed in self._feeds.values() if feed.context_id == context_id]
            for feed in feeds:
                del self._feeds[feed.task_id]
            for task_id in [task_id for task_id, run in self._runs.items() if run.context_id == context_id]:
                del self._runs[task_id]
        for feed in feeds:
            feed.finish(DELETED)
        if found and rows:
            self._notice(context_id, rows[0]['id'])  # the newest: its task is gone, as the whole session is
        if found and tell:
            self._sessions_changed([context_id])
            self._tell_plans(worked)
        return bool(found)

    def _named_artifacts(self, parts, context_id, draft=None) -> list:
        """The untaken artifacts the message names by `tureen:artifact/<id>`, which the run takes as it is stored.

        One the session's runs already hold is named again and stays theirs. Refused: one there is none of, one
        another session's run holds or whose row is another session's, and one held by a draft other than the
        send's own.
        """
        taken = []
        for index, part in enumerate(parts):
            url = part.get('url')
            if not isinstance(url, str) or not url.startswith(URL_PREFIX):
                continue
            try:
                row = self.artifact_store.get(parse_artifact_url(url))
            except ValueError:
                row = None
            held = row is not None and row['run_id'] is not None
            other = row is not None and row['session_id'] not in (None, context_id)
            drafts = [] if row is None or held else self.run_store.drafts_holding(row['id'])
            if row is None or other or any(draft is None or name != draft[0] for name in drafts):
                raise invalid(f'message/parts/{index}/url: no artifact {url!r} can be named here',
                              ('message', 'parts', index, 'url'))
            if not held and row['id'] not in taken:
                taken.append(row['id'])
        return taken

    @staticmethod
    def _session_title(kind, record, message) -> str:
        try:
            title = kind.title(record, message)
        except Exception:
            log.exception('A kind could not title its session')
            title = None
        return (title or _title(message))[:TITLE_LENGTH]

    def _forget(self, task_id, run, files):
        with self._lock:
            self._feeds.pop(task_id, None)
            if run is not None and self._runs.get(task_id) is run:
                del self._runs[task_id]
        self.artifact_store.remove_files([file.id for file in files])

    @staticmethod
    def _check_owner(run, holder, resume=False):
        access = run.plan_access
        if access is not None and access.bound and access.holder is not holder:
            if resume and access.holder is not None and plans.window(holder):
                if access.holder.kind == 'command':
                    if access.responder is holder and not access.holder.gone:
                        return
                elif access.holder.gone:
                    return
            raise plans.refused()

    def _plan_listener(self):
        with self._lock:
            return next((h for h in self._attached if h.plan_listener and plans.window(h)), None)

    def _steers(self, row: dict) -> bool:
        """Whether the run of `row` is of a kind that takes a message while it works."""
        kind = self.kind(row['kind'])
        return kind is None or kind.steers(row['request'])

    def _takes_message(self, task_id: str, state: str, holder=None) -> bool:
        """Whether a run in this state would take a message of this connection's now (`_steer`): it works, nobody is stopping it, its kind takes one, and it uses no ChatGPT plan by another
        connection."""
        if state != rec.WORKING:
            return False
        with self._lock:
            run = self._runs.get(task_id)
        row = self.run_store.get_run(task_id)
        if row is None or not self._steers(row):
            return False
        if run is None:
            return True
        try:
            self._check_owner(run, holder)
        except ClientNotPermittedError:
            return False
        return not (run.terminal or run.stop.is_set())

    def _steer(self, sent, holder=None) -> dict:
        self._give_message(sent, holder)
        return self._task(sent.message['taskId'])

    def _give_message(self, sent, holder=None) -> None:
        """Hand a working run a message, which its agent is given with its next request. Raised, it was not handed over."""
        message = sent.message
        row = self._row(message['taskId'])
        if message.get('contextId', row['session_id']) != row['session_id']:
            raise invalid('message/contextId: not the session of the task', ('message', 'contextId'))
        if row['state'] in rec.TERMINAL:
            raise UnsupportedOperationError('The task has finished and takes no further message')
        if row['state'] in rec.WAITING:
            raise invalid('A waiting run is answered with resume entries or tool results', ('message', 'parts'))
        if any('text' not in part for part in message['parts']):
            raise ContentTypeNotSupportedError('A message to a working run holds text only')
        run = self._run_for(row)
        if not self._steers(row):
            raise UnsupportedOperationError('This kind of run takes no message while it works')
        if (self.run_store.known_messages([message['messageId']]) or message['messageId'] in run.order.messages
                or message['messageId'] in run.steering_ids()):
            raise invalid('message/messageId: the id is already used', ('message', 'messageId'))

        def taken():
            run.add_steering(message)
        with run.lock:
            if row['state'] != rec.WORKING or run.terminal or run.stop.is_set():
                raise UnsupportedOperationError('The run is not working')
            current = self._row(row['id'])
            if current['state'] != rec.WORKING:
                raise UnsupportedOperationError('The run is not working')
            self._check_owner(run, holder)
            self._guarded_change(run, RunChange(rec.message_update(row['id'], row['session_id'], message)),
                                 sent.if_generation_match, taken)

    def _guarded_change(self, run, change, expected, then=None):
        try:
            return run._change(change, expected, then)
        except StaleGeneration:
            raise TaskGenerationMismatchError('The task has moved on since the generation given') from None
        except RunFinished:
            raise UnsupportedOperationError('The task has finished and takes no further message') from None

    def answer_as_client(self, task_id: str, entries: list) -> dict:
        """In process, the daemon's MCP server's alone (no call reaches it): the answer of an outside client's own
        user to the question of a run that client started asking its user (`records.asks_client`, WP-137), each
        resume entry marked in its metadata as the client's user's (`answeredBy`: `CLIENT`). Taken as any answer is
        (`_answer`); refused, `ClientNotPermittedError` with `notYours`, for any other run."""
        self._check_open()
        marked = []
        for entry in entries:
            metadata = entry.get('metadata') or {}
            marked.append({**entry, 'metadata': {**metadata, ev.TUREEN: {**(metadata.get(ev.TUREEN) or {}),
                                                                         'answeredBy': CLIENT}}})
        try:
            sent = rec.read_send({'message': rec.resume_message(str(uuid.uuid4()), task_id, marked)})
        except rec.InvalidRecord as exc:
            raise invalid(str(exc), exc.path) from None
        return self._out(self._answer(sent, names.MCP, None, client=True))

    def _answer(self, sent, kind: str, holder: Optional[Holder], client: bool = False) -> dict:
        """An answer to a waiting run: taken from a window, or from the connection that started the run
        (`may_answer`); for a run whose outside client asks its own user, from that client alone, through the daemon's
        MCP server (`client`: `answer_as_client`); from anyone else refused, `ClientNotPermittedError` with
        `data.reason` `notYours`, before anything else is looked at, and the question stays open, its generation as
        it was."""
        message = sent.message
        row = self._row(message['taskId'])
        if message.get('contextId', row['session_id']) != row['session_id']:
            raise invalid('message/contextId: not the session of the task', ('message', 'contextId'))
        if rec.asks_client(row['request']) != client:
            raise ClientNotPermittedError('The run does not ask an outside client' if client else
                                          'Only the outside client that started the run may answer it',
                                          {'reason': names.NOT_YOURS})
        if not client and not self.may_answer(row['id'], kind, holder):
            raise ClientNotPermittedError('Only a window, or the connection that started the run, may answer it',
                                          {'reason': names.NOT_YOURS})
        self._check_says(holder or Holder(kind), sent.chosen, sent.agreed, ('message', 'metadata', rec.EXT), sent.named)
        self._check_says_tasks(holder or Holder(kind), sent)
        if row['state'] in rec.TERMINAL:
            raise UnsupportedOperationError('The task has finished and takes no further message')
        run = self._run_for(row)
        if run.kind is None:
            raise UnsupportedOperationError(f"No run of kind {row['kind']!r} can carry on here")
        entries = sent.answers.get(rec.RESUME, [])
        results = sent.answers.get(rec.TOOL_RESULTS, [])
        tools, error = run.tools_or_error()
        with run.lock:
            current = self._row(row['id'])
            if current['state'] in rec.WAITING:
                self._check_plan_version(run, entries)  # first: its words say more than that the run moved on
            if sent.if_generation_match is not None and current['generation'] != sent.if_generation_match:
                raise TaskGenerationMismatchError('The task has moved on since the generation given')
            if current['state'] not in rec.WAITING or run.stretch_open or run.terminal:
                raise UnsupportedOperationError('The run is not waiting for an answer')
            self._check_owner(run, holder, resume=True)
            # A tool answer from a window never transfers a command's ownership.
            if rec.profile_of(run.request) == COMMAND_PROFILE:
                with self._lock:
                    holder = self._starters.get(run.task_id)
            for target in _targets(run.request):
                host_id = target['hostId']
                if (self.host_store.get_host(host_id) or {}).get('provider') == 'chatgpt':
                    profile = rec.profile_of(run.request)
                    session = self.run_store.get_session(run.context_id)
                    if not plans.permitted(run.request, holder, profile) or not self.settings_store.is_allowed(
                            profile, host_id, target['model'], session=session['settings'] if session else None,
                            recipe=run.request.get('recipeLayer'), request=_request_layer(run.request)):
                        raise plans.refused()
                elif run.plan_access is not None and host_id in run.plan_access.hosts:
                    raise plans.refused()
            self._check_answers(run, entries, results)
            if self.stopped:  # a stop that came while the answer was checked leaves the run waiting
                raise UnsupportedOperationError('The engine is not running')
            if error is not None:
                # The stretch the answer opens cannot be: the run fails cleanly, and the task says so.
                run.fault = run.fault or error
                run.end(None)
                return self._task(row['id'])
            # Before the answer is taken, and so before a tool it allows runs: a model whose host is not what the run kept is asked about.
            looks = [] if client or not models_led.goes_on(run.request, run.last_asked or [], entries, results) else self._waiting_looks(run)
            models_led.check(looks, sent.agreed, self._led_project(run), waits=True)
            # And after that, the tasks of a project's plan the run works on, where the answer lets a call change something (`plan_work`).
            entries, message, look = self._look_at_tasks(run, sent, entries, message, client)
            # Everything is checked: the answer and the stretch it opens are one transaction, so a refusal
            # here changes nothing.
            before, now = run.request.get(project_models.SENT), models_led.agreed_since(run.request, looks) if looks else None
            taken = RunChange(rec.message_update(row['id'], row['session_id'], _without_draft(message) if sent.agreed or sent.tasks else message), sent=now)
            closing, opened = run.feed.last_sequence, False
            try:
                if now is not None:
                    run.request[project_models.SENT] = now  # the stretch goes by it
                access = plans.Access(run, holder)
                if not any(item.get('reason') == ev.PAUSED for item in run.last_asked):
                    access.carry(run.plan_access)
                run.open_stretch(results, entries or None, tools=tools, before=[taken], expected=current['generation'],
                                 then=functools.partial(self._settle_agreed, row['session_id'], looks) if looks else None, check=look)
                opened = True
                run.plan_access = access
            except StaleGeneration:
                raise TaskGenerationMismatchError('The task has moved on since the generation given') from None
            except RunFinished:
                raise UnsupportedOperationError('The task has finished and takes no further message') from None
            except TaskNews as exc:  # changed as the answer was on its way
                raise plan_work.changed(exc.tasks) from None
            except EngineFault:
                run.fault = None  # nothing was written: the run still waits, and may be answered again
                raise
            finally:
                if not opened and now is not None:  # the run is as it was
                    run.request.pop(project_models.SENT)
                    if before is not None:
                        run.request[project_models.SENT] = before
        self._enqueue(run)
        self._settled(row['id'], closing)  # once the run counts as busy, as at an expiry
        return self._task(row['id'])

    def _look_at_tasks(self, run, sent, entries: list, message: dict, client: bool) -> tuple:
        """(the answers as they are taken, the message that keeps them, what looks at the run's tasks once more in the transaction that stores them, None for nothing to look at).
        ProjectTaskChangedError where a task changed and the person has not said what is to be done of that."""
        let = [] if client else plan_work.lets(run.last_asked or (), entries)
        if not let:
            return entries, message, None
        agreed, tasks = {tuple(task[key] for key in rec.TASK_SEEN) for task in (sent.tasks or {}).get('tasks') or ()}, self.plan_work_store.news(run.task_id)
        if any(seen(task) not in agreed for task in tasks):
            raise plan_work.changed(tasks)
        not_run = sent.tasks is not None and not sent.tasks['run']
        # The words go into the result of the call alone: a sub-agent's are not the first agent's, which is told of the tasks with its next request.
        own = any(item['id'] in let and item.get('subagentRunId') is None for item in run.last_asked or ())
        if not_run:
            entries = plan_work.withheld(entries, run.last_asked, let, tasks, self.plan_work_store.review(run.task_id) is not None)
            message = plan_work.rewritten(message, entries)
        return entries, message, lambda conn: agree(conn, run.task_id, agreed, told=not_run and own)

    def _waiting_looks(self, run) -> list:
        """The looks at the models of a run that waits, of which the person is asked before an answer to it is taken (`project_models.Asking.waiting`). A
        quick ask's are not looked at, as at its send."""
        if rec.is_quick(run.request):
            return []
        settings, profile = (self.run_store.get_session(run.context_id) or {}).get('settings'), rec.profile_of(run.request)
        return self.asking.waiting(settings, run.request, profile,
                                   self._leads(run.request, run.request.get('settings') or {}, profile, settings))

    def _led_project(self, run) -> Optional[str]:
        """The project whose default the session of `run` was begun with, None for none."""
        settings = (self.run_store.get_session(run.context_id) or {}).get('settings') or {}
        return (settings.get(project_models.PART) or {}).get('project')

    def _settle_agreed(self, context_id: str, looks: list):
        """Keep the yes said with an answer as the project's default's too, on the writer, once the answer is taken. The run goes by what it keeps itself: were
        this not written, only the next message would ask again."""
        try:
            self.run_store.change_session_settings(context_id, functools.partial(_settled, looks))
        except Exception:
            log.exception('What was agreed to with an answer could not be kept for the session %s', context_id)

    @staticmethod
    def _check_plan_version(run, entries):
        """An answer to a plan's question that names another version of the plan document than the run now asks about, from
        a window or a terminal still showing an older question (WP-331), is refused in words, and the question stands."""
        from ..agent import plan_first
        found = plan_first.outdated(entries, run.last_asked or ())
        if found is not None:
            raise TaskGenerationMismatchError(plan_first.outdated_words(*found), {'reason': names.PLAN_VERSION})

    def _check_answers(self, run, entries, results):
        if run.last_asked:
            if results:
                raise invalid('The run asks questions: it is answered with resume entries', ('message', 'parts'))
            missing, unknown = ev.uncovered(entries, run.last_asked)
            if missing or unknown or len(entries) != len(run.last_asked):
                raise invalid(f'The resume entries must answer every open interrupt once: {missing} unanswered, '
                              f'{unknown} not asked', ('message', 'parts'))
            asked = {item['id']: item for item in run.last_asked}
            for entry in entries:
                schema = asked[entry['interruptId']].get('responseSchema')
                if entry['status'] == ev.RESOLVED and schema is not None:
                    try:
                        jsonschema.validate(entry.get('payload'), schema)
                    except jsonschema.ValidationError as exc:
                        raise invalid(f"The answer to {entry['interruptId']} does not fit its schema: {exc.message}",
                                      ('message', 'parts')) from None
                    if ev.ticks_unasked(asked[entry['interruptId']], entry.get('payload')):
                        raise invalid(f"The approval {entry['interruptId']} has no boxes to tick", ('message', 'parts'))
            return
        if entries or not results:
            raise invalid('The run waits for the results of tool calls', ('message', 'parts'))
        calls = [result['toolCallId'] for result in results]
        if sorted(calls) != sorted(run.last_pending) or len(set(calls)) != len(calls):
            raise invalid(f'The tool results must answer each of {run.last_pending} once', ('message', 'parts'))
        ids = [result['id'] for result in results]
        if (len(set(ids)) != len(ids) or self.run_store.known_messages(ids)
                or any(uid in run.order.messages for uid in ids)):
            raise invalid('A tool message id is already used', ('message', 'parts'))

    def get_task(self, params: Any) -> dict:
        """`GetTask`: the task, with its status, artifacts and generation."""
        params = _params(self._in(params), ('id', 'historyLength'), ('id',))
        return self._out(self._task(_text(params, 'id')))

    def _task(self, task_id) -> dict:
        row = self._row(task_id)
        return task_from(row, self.run_store.read_changes(task_id))

    def _just_stored(self, task_id: str, context_id: str, stored: list) -> dict:
        """The task of a run that was stored now, for who sent it: as it is read, or else as it was `stored`, its changes as `RunStore.read_changes` gives them. Told of a fault, the sender would send it again."""
        try:
            return self._task(task_id)
        except TaskNotFoundError:
            raise  # its session was deleted meanwhile
        except Exception:
            log.exception('The run %s was stored, and could not be read for the answer', task_id)
            return task_from({'id': task_id, 'session_id': context_id, 'created_at': stored[0][1]}, _wire(stored))  # a copy, as one that is read

    def list_tasks(self, params: Any = None) -> dict:
        """`ListTasks`: newest first, by `contextId` and by `status`, a page at a time."""
        params = _params(self._in(params or {}), ('contextId', 'status', 'pageSize', 'pageToken', 'historyLength'))
        state = params.get('status')
        if state is not None and state not in rec.STATES:
            raise invalid('status is a task state', ('status',))
        size = _number(params, 'pageSize') or LIST_PAGE
        if size > LIST_MOST:
            raise invalid(f'pageSize is at most {LIST_MOST}', ('pageSize',))
        token = params.get('pageToken') or '0'
        if not isinstance(token, str) or not token.isdigit():
            raise invalid('pageToken is one a listing gave', ('pageToken',))
        offset = int(token)
        rows, total = self.run_store.list_runs(params.get('contextId'), state, size, offset)
        tasks = [task_from(row, self.run_store.read_changes(row['id'])) for row in rows]
        following = offset + len(rows)
        return self._out({'tasks': tasks, 'nextPageToken': str(following) if following < total else '',
                          'pageSize': size, 'totalSize': total})

    def cancel_task(self, params: Any) -> dict:
        """`CancelTask`: stop the run at once. A stopped stretch ends `cancelled`; the task is canceled."""
        self._check_open()
        params = _params(self._in(params), ('id', 'metadata'), ('id',))
        row = self._row(_text(params, 'id'))
        if row['state'] in rec.TERMINAL:
            raise TaskNotCancelableError('The task has already finished')
        try:
            done = self._run_for(row).cancel()
        except RunFinished:
            done = 'finished'
        if done == 'finished':
            raise TaskNotCancelableError('The task finished before the cancel took effect')
        return self._out(self._task(row['id']))

    def pause(self, params: Any) -> dict:
        """`runs/pause`: the run finishes what it is in the middle of and waits. Returns when the request is taken."""
        self._check_open()
        params = _params(self._in(params), ('taskId',), ('taskId',))
        row = self._row(_text(params, 'taskId'))
        with self._lock:
            run = self._runs.get(row['id'])
        if run is not None and run.kind is not None and not run.kind.pausable:
            raise UnsupportedOperationError('This kind of run has no point where it can pause')
        if row['state'] != rec.WORKING or run is None or not run.ask_pause():
            raise UnsupportedOperationError('Only a working run can be paused')
        return self._out({})

    def stop_subagent(self, params: Any) -> dict:
        """`runs/stopSubagent` `{taskId, subagentRunId}`: stop one subagent of a working run, and every working
        subagent that descends from it, as `CancelTask` stops the run; the run goes on, and its kind ends each as
        stopped. Returns `{}` when the stop is asked. UnsupportedOperationError when the run is not working, or
        the subagent is not working in its open stretch, or the run is being stopped; and when its kind gave the
        subagent no way to be stopped alone. A subagent asked twice before it ends is answered `{}` again."""
        self._check_open()
        params = _params(self._in(params), ('taskId', 'subagentRunId'), ('taskId', 'subagentRunId'))
        row = self._row(_text(params, 'taskId'))
        with self._lock:
            run = self._runs.get(row['id'])
        said = run.stop_subagent(_text(params, 'subagentRunId')) if row['state'] == rec.WORKING and run else 'not-working'
        if said == 'no-hook':
            raise UnsupportedOperationError('This subagent cannot be stopped alone')
        if said != 'stopped':
            raise UnsupportedOperationError('Only a working subagent can be stopped')
        return self._out({})

    # Following.

    def subscribe_events(self, params: Any, deliver: Callable[[dict], Any], closed: Optional[Callable] = None,
                         request_id: Any = None, replayed: Optional[Callable[[int], Any]] = None) -> int:
        """`events/subscribe`: the stored log after `lastSeenSequence`, then the live events, in envelopes.

        Stays open across stretches and waits; ends when the run is terminal and its last event is sent.
        Returns the subscription, for `unsubscribe`. `replayed(n)`, if given, is told before anything is
        delivered how many items come first from the log, ahead of every live one (the socket tells a client).
        """
        self._check_open()
        params = _params(self._in(params), ('taskId', 'lastSeenSequence'), ('taskId',))
        task_id = _text(params, 'taskId')
        after = _number(params, 'lastSeenSequence', 'sequence') or 0
        feed = self._feed(task_id)
        self._published(task_id, feed, sequence=after)
        subscription = next(self._ids)
        rid = subscription if request_id is None else request_id
        outbox = Outbox(self._wrap(deliver), self._wrap(closed), self.queue_limit,
                        {'requestId': rid, 'taskId': task_id}, f'TureenEngineReader{subscription}')
        with feed.lock:
            last, terminal = feed.last_sequence, feed.terminal
            if after > last:
                raise invalid(f'lastSeenSequence: the run has {last} events', ('lastSeenSequence',))
            open_text = {sequence: ''.join(entry[3]) for sequence, entry in feed.open.items()}
            if not terminal:
                feed.readers[subscription] = (outbox, rid)
        rows = [row for row in self.run_store.read_events(task_id) if row['sequence'] <= last]
        items = [{'requestId': rid, 'taskId': task_id, 'event': event,
                  **({} if sequence is None else {'sequence': sequence})}
                 for sequence, event in replay_after(rows, after, open_text)]
        outbox.prepend(items)
        if replayed is not None:
            replayed(len(items))
        self._follow(subscription, feed, outbox, terminal)
        return subscription

    def subscribe_task(self, params: Any, deliver: Callable[[dict], Any], closed: Optional[Callable] = None,
                       request_id: Any = None, replayed: Optional[Callable[[int], Any]] = None) -> int:
        """`SubscribeToTask`: A2A's own stream, by `generation`: the whole task first, or what follows
        `lastSeenGeneration`. A waiting state does not end it; a terminal one does. `replayed` as for
        `subscribe_events`."""
        self._check_open()
        params = _params(self._in(params), ('id', 'lastSeenGeneration', 'metadata'), ('id',))
        task_id = _text(params, 'id')
        after = _number(params, 'lastSeenGeneration', 'generation')
        row = self._row(task_id)
        feed = self._feed(task_id)
        self._published(task_id, feed, generation=after or 0)
        subscription = next(self._ids)
        rid = subscription if request_id is None else request_id
        outbox = Outbox(self._wrap(deliver), self._wrap(closed), self.queue_limit,
                        {'requestId': rid, 'taskId': task_id}, f'TureenEngineWatcher{subscription}')
        with feed.lock:
            last, terminal = feed.last_generation, feed.terminal
            if after is not None and after > last:
                raise invalid(f'lastSeenGeneration: the task is at {last}', ('lastSeenGeneration',))
            if not terminal:
                feed.watchers[subscription] = (outbox, rid)
        changes = [change for change in self.run_store.read_changes(task_id) if change[0] <= last]
        if after is None:
            items = [rec.task_item(task_from(row, changes))]
        else:
            items = [item for generation, _at, item in changes if generation > after]
        outbox.prepend({'requestId': rid, 'update': item} for item in items)
        if replayed is not None:
            replayed(len(items))
        self._follow(subscription, feed, outbox, terminal)
        return subscription

    def _published(self, task_id, feed, sequence=0, generation=0):
        """Wait, briefly and holding no lock, for a number the store has and the feed has not yet been handed:
        a client that read the log or the task just now may know it. A number the store does not have is
        refused at once (by the caller, under the feed's lock); so is one the feed never reaches."""
        with feed.lock:
            if feed.last_sequence >= sequence and feed.last_generation >= generation:
                return
        row = self._row(task_id)
        if row['last_sequence'] < sequence or row['generation'] < generation:
            return
        feed.wait_published(sequence, generation, PUBLISH_SECONDS)

    def _follow(self, subscription, feed, outbox, terminal):
        if terminal:
            outbox.end(FINISHED)
        with self._lock:
            stopped = self._stopped
            if not stopped:
                self._subscriptions[subscription] = (feed, outbox)
                self._sweep()
        if stopped:  # the engine stopped since the call was taken: the stream ends at once
            feed.leave(subscription)
            outbox.end(STOPPED)
        outbox.start()

    def _sweep(self):
        # Called with the lock held: forget streams that have ended.
        for subscription in [s for s, (_f, outbox) in self._subscriptions.items()
                             if outbox.thread.ident is not None and not outbox.thread.is_alive()]:
            del self._subscriptions[subscription]

    def listen(self, deliver: Callable[[dict], Any], closed: Optional[Callable] = None) -> int:
        """`notifications/tasks/list_changed`: `deliver` gets `{contextId, taskId}` whenever a run is added to a
        session or a run's state changes; `closed`, if given, the record of why it stopped (`slow` when it fell
        behind and was dropped). Returns the subscription, for `unsubscribe`."""
        self._check_open()
        subscription = next(self._ids)
        outbox = Outbox(self._wrap(deliver), self._wrap(closed), self.queue_limit, {'requestId': subscription},
                        f'TureenEngineListener{subscription}')
        with self._lock:
            stopped = self._stopped
            if not stopped:
                self._listeners[subscription] = outbox
        if stopped:
            outbox.end(STOPPED)
        outbox.start()
        return subscription

    def unsubscribe(self, subscription: int):
        """End a stream, or a listener: its `closed` is called with the reason `unsubscribed`."""
        if self._unsubscribe_sessions(subscription) or self._unsubscribe_changes(subscription):
            return
        with self._lock:
            found = self._subscriptions.pop(subscription, None)
            listener = self._listeners.pop(subscription, None)
        if listener is not None:
            listener.end(UNSUBSCRIBED, drain=False)
        if found is not None:
            feed, outbox = found
            feed.leave(subscription)
            outbox.end(UNSUBSCRIBED, drain=False)
