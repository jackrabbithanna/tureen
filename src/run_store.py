"""The run store: sessions, their runs' event logs, artifacts, and the rows derived from them.

Version 47 makes its tables (`database.migrate_engine`). Four of them take the names of the old sessions' tables, which it
drops first.

A run's log holds the AG-UI events it stored, numbered by `sequence`; `run_changes` holds what A2A saw,
numbered by `generation`, which the store writes into each change it keeps. An event, the change it brings and
what it implies for `messages`, their artifacts and search are written in one transaction. The derived rows can be dropped and written again from the log.
The store holds, in memory, what the log of a run it is writing implies so far (`_Held`), so that an event writes the rows
it changes alone; whatever does not match what is held is derived whole from the log.
"""
import json
import sqlite3
import time
import uuid
from dataclasses import dataclass, field
from gettext import gettext as _
from typing import Any, Optional

from . import called, project_models, run_costs
from .attached_text import is_text_type, served_of
from .citations import file_names
from .context import HOST
from .engine import events, records
from .engine.records import OPEN, TERMINAL, supersedes
from .history import QUICK
from .plan_work_store import start as start_work, words_at
from .project_comment_store import carry
from .project_store import (AUTOMATIC, ProjectError, ProjectGone, Work, check_open, check_plan, check_work, how_sent, how_worked,
                            work_of)
from .run_derived import DERIVING, READ, SEARCHED, Fold, fold_run
from .store_common import Repository

# A session's origin: the history's (`window`), a command's (`cli`), an outside client's (`mcp`), and a quick ask's
# (`history.QUICK`), which no list shows. `plan_approval` is the approval of its plan, `{at, taskId, text, version}` as
# JSON, which the engine alone writes (`approve_plan`, `clear_plan_approval`); null for a session with none. An artifact's
# `pages` are a PDF's, kept as it is stored; null for every other.
SCHEMA = '''
CREATE TABLE sessions(
    id TEXT PRIMARY KEY,
    kind TEXT NOT NULL,
    title TEXT NOT NULL,
    is_pinned INTEGER NOT NULL DEFAULT 0,
    origin TEXT NOT NULL DEFAULT 'window' CHECK(origin IN ('window', 'cli', 'mcp', 'quick')),
    settings TEXT NOT NULL DEFAULT '{}',
    created_at REAL NOT NULL,
    updated_at REAL NOT NULL,
    plan_approval TEXT);
CREATE INDEX sessions_recent ON sessions(is_pinned DESC, updated_at DESC, id);
CREATE TABLE runs(
    id TEXT PRIMARY KEY,
    session_id TEXT NOT NULL REFERENCES sessions(id) ON DELETE CASCADE,
    ordinal INTEGER NOT NULL,
    kind TEXT NOT NULL,
    state TEXT NOT NULL,
    status_message TEXT,
    generation INTEGER NOT NULL DEFAULT 1,
    last_sequence INTEGER NOT NULL DEFAULT 0,
    request TEXT NOT NULL,
    usage TEXT,
    created_at REAL NOT NULL,
    updated_at REAL NOT NULL,
    finished_at REAL,
    UNIQUE(session_id, ordinal));
CREATE UNIQUE INDEX runs_one_open ON runs(session_id)
    WHERE state IN ('TASK_STATE_SUBMITTED','TASK_STATE_WORKING',
                    'TASK_STATE_INPUT_REQUIRED','TASK_STATE_AUTH_REQUIRED');
CREATE INDEX runs_by_state ON runs(state, created_at DESC);
CREATE TABLE run_events(
    session_id TEXT NOT NULL,
    ordinal INTEGER NOT NULL,
    sequence INTEGER NOT NULL,
    stretch_id TEXT NOT NULL,
    type TEXT NOT NULL,
    at REAL NOT NULL,
    event TEXT NOT NULL,
    content TEXT,
    PRIMARY KEY(session_id, ordinal, sequence),
    FOREIGN KEY(session_id, ordinal) REFERENCES runs(session_id, ordinal) ON DELETE CASCADE
) WITHOUT ROWID;
CREATE TABLE run_changes(
    run_id TEXT NOT NULL REFERENCES runs(id) ON DELETE CASCADE,
    generation INTEGER NOT NULL,
    at REAL NOT NULL,
    change TEXT NOT NULL,
    PRIMARY KEY(run_id, generation)) WITHOUT ROWID;
CREATE TABLE artifacts(
    id TEXT PRIMARY KEY,
    session_id TEXT REFERENCES sessions(id) ON DELETE CASCADE,
    run_id TEXT REFERENCES runs(id) ON DELETE CASCADE,
    name TEXT,
    media_type TEXT NOT NULL,
    size INTEGER NOT NULL,
    sha256 TEXT NOT NULL,
    created_at REAL NOT NULL,
    pages INTEGER);
CREATE INDEX artifacts_by_run ON artifacts(run_id);
CREATE INDEX artifacts_by_session ON artifacts(session_id);
CREATE TABLE messages(
    uid TEXT PRIMARY KEY,
    session_id TEXT NOT NULL REFERENCES sessions(id) ON DELETE CASCADE,
    run_id TEXT NOT NULL REFERENCES runs(id) ON DELETE CASCADE,
    position INTEGER NOT NULL,
    is_current INTEGER NOT NULL DEFAULT 1,
    role TEXT NOT NULL,
    name TEXT,
    content TEXT NOT NULL DEFAULT '',
    tool_calls TEXT,
    tool_call_id TEXT);
CREATE UNIQUE INDEX messages_current ON messages(session_id, position) WHERE is_current;
CREATE INDEX messages_by_run ON messages(run_id);
CREATE TABLE message_artifacts(
    message_uid TEXT NOT NULL REFERENCES messages(uid) ON DELETE CASCADE,
    position INTEGER NOT NULL,
    artifact_id TEXT NOT NULL REFERENCES artifacts(id) ON DELETE CASCADE,
    PRIMARY KEY(message_uid, position)) WITHOUT ROWID;
CREATE VIRTUAL TABLE title_search USING fts5(session_id UNINDEXED, title, tokenize='unicode61');
CREATE VIRTUAL TABLE message_search USING fts5(session_id UNINDEXED, message_uid UNINDEXED, content, tokenize='unicode61');
CREATE TABLE drafts(
    id TEXT PRIMARY KEY,
    mode TEXT NOT NULL,
    session_id TEXT REFERENCES sessions(id) ON DELETE CASCADE,
    text TEXT NOT NULL,
    settings TEXT NOT NULL,
    targets TEXT NOT NULL,
    revision INTEGER NOT NULL,
    updated_at REAL NOT NULL);
CREATE TABLE draft_artifacts(
    draft_id TEXT NOT NULL REFERENCES drafts(id) ON DELETE CASCADE,
    position INTEGER NOT NULL,
    artifact_id TEXT NOT NULL REFERENCES artifacts(id) ON DELETE CASCADE,
    PRIMARY KEY(draft_id, position)) WITHOUT ROWID;
'''


# A session's plan document (step 14, WP-330, `agent.plan_document`), and a project plan's (step 25, WP-465, `project_plan_store`): the most
# bytes of UTF-8 one version may have, and how many versions are kept of one, the oldest removed as a newer is written.
MOST_DOCUMENT_BYTES = 256 * 1024
MOST_DOCUMENT_VERSIONS = 50
PLAN_DOCUMENTS = """CREATE TABLE plan_documents(
    session_id TEXT NOT NULL REFERENCES sessions(id) ON DELETE CASCADE,
    version INTEGER NOT NULL,
    run_id TEXT NOT NULL REFERENCES runs(id) ON DELETE CASCADE,
    at REAL NOT NULL,
    size INTEGER NOT NULL,
    text TEXT NOT NULL,
    PRIMARY KEY(session_id, version))"""


def fitted_document(text: str) -> str:
    """A text the model did not write with `write_plan`, as a version of the plan document keeps it: cleaned as outside
    text (`agent.plan.cleaned`), and cut to `MOST_DOCUMENT_BYTES`, saying so with an ellipsis, never refused."""
    from .agent.plan import cleaned
    text = cleaned(text)
    data = text.encode('utf-8')
    if len(data) <= MOST_DOCUMENT_BYTES:
        return text
    return data[:MOST_DOCUMENT_BYTES - len('…'.encode('utf-8'))].decode('utf-8', 'ignore') + '…'


# What a restart closes; the two waiting states are left to be answered.
UNFINISHED = (records.WORKING, records.SUBMITTED)
# A start event's row keeps, joined, the pieces that followed it: the passing event they replay as, and its key.
CONTENT = events.CONTENT
RUN_COLUMNS = ('id, session_id, ordinal, kind, state, status_message, generation, last_sequence, request, usage, '
               'created_at, updated_at, finished_at')
# What `context_details` reads of a message's end, under Tureen's key: whether it failed, and what a reply asked of
# the next request (`agent.loop`'s `again`, `callsAsText`, `cutPlan` and the stuck-loop warning's `warned`), which the notes sent
# with later requests are made from (`chat_run.context_of`). Never the whole metadata: it may hold log probabilities.
END_KEYS = ('status', 'again', 'callsAsText', 'cutPlan', 'warned')
ENDS = ', '.join(f"'{key}', json_extract(e.event, '$.metadata.\"{events.TUREEN}\".{key}')" for key in END_KEYS)
# Of a table `runs`: a compact made between runs that completed, whose summary is read.
# How many of the newest runs of agents are looked at for the context a host said a model was loaded with (`RunStore.learned_context`).
LEARNED_RUNS = 200
COMPACTED = f"(kind='{records.COMPACT}' AND state='{records.COMPLETED}')"
EVENT_COLUMNS = 'e.ordinal, e.sequence, e.stretch_id, e.type, e.at, e.event, e.content'
MESSAGE_COLUMNS = 'uid, run_id, position, role, name, content, tool_calls, tool_call_id'
# After these, a start event's content is already in a derived row.
CLOSING = ('TEXT_MESSAGE_END', 'TOOL_CALL_END', 'RUN_ERROR', 'SUBAGENT_ERROR')
# How many runs' folds are held at once, the least lately written let go first: one let go costs a whole derivation.
MOST_HELD = 16


# Over a session `s`: whether it is one the activity's sweep removes once it is old enough (`stale_sessions`), its one value the `keep`
# of `--save`; and when it was last active.
_SWEPT = f"""(s.origin IN ('cli','mcp') OR s.kind='tool')
    AND NOT EXISTS (SELECT 1 FROM runs r WHERE r.session_id=s.id AND r.state IN {OPEN})
    AND NOT EXISTS (SELECT 1 FROM runs r WHERE r.session_id=s.id AND json_extract(r.request,'$.keep')=?)"""
_LAST_ACTIVE = 'max(s.updated_at, coalesce((SELECT max(r.updated_at) FROM runs r WHERE r.session_id=s.id), 0))'


class RunStoreError(Exception):
    """A write the run store refuses."""


class SessionBusy(RunStoreError):
    """The session already has a run that is not finished."""


class DocumentTooLarge(RunStoreError):
    """A plan document over `MOST_DOCUMENT_BYTES`: its size in bytes, `size`."""

    def __init__(self, size):
        super().__init__(size)
        self.size = size


class RunFinished(RunStoreError):
    """The run has reached a terminal state and takes nothing more."""


class StaleGeneration(RunStoreError):
    """The run has moved on since the generation the caller saw (A2A's `ifGenerationMatch`)."""


class NotAStartEvent(RunStoreError):
    """Joined content belongs only on the row of a start event."""


class SessionGone(RunStoreError):
    """The session a draft names is gone."""


class SessionTaken(RunStoreError):
    """A request that may only make its session found one of that id already there."""


class QuickSession(RunStoreError):
    """A draft names a quick ask's session (origin `quick`), which keeps none."""


class DraftConflict(RunStoreError):
    """The draft is kept at a newer revision than the write's: `revision`, which is kept."""

    def __init__(self, revision):
        super().__init__(revision)
        self.revision = revision


@dataclass(frozen=True)
class RunChange:
    """A change A2A can see: its record as sent on `SubscribeToTask`, and what it sets on the run.

    The record is an item of A2A's stream; the store writes into it the generation the change brings the run
    to, and the change's time where the item has one and none is given. `state` None leaves the state as it is;
    a new state replaces `status_message` (A2A's `status.message`). `sent`, given, is what the run is sent for from then on
    (`project_models.SENT`).
    """
    record: Any
    state: Optional[str] = None
    status_message: Any = None
    usage: Any = None
    sent: Any = None


@dataclass
class _Held:
    """What the log of a run being written implies up to `sequence`, and what it was made with: `before`, the highest
    position of the session's other current messages and the messages the run replaces (`RunDatabase._before`), and
    `seen`, the connection that wrote it and what it had seen of the others' writes (`RunDatabase._seen`).
    `lacking` are the artifacts its messages name that had no row when they were written."""
    session_id: str
    fold: Fold
    sequence: int
    before: tuple
    seen: tuple
    lacking: set = field(default_factory=set)


@dataclass
class KeptDetails:
    """What one caller of `RunDatabase.context_details` has read of its session: `events` as it answered, and `given`,
    each user's message with the (ordinal, sequence) of the event that gave it, `served`, where the texts attached to one
    came from (`attached_text.Served`), by its id and theirs; `at`, the (ordinal, sequence) up to which
    neither can change any more, the first `whole` events; and `runs`, each run they are of (those that held a current
    message and the compacts that had completed), in order, as (ordinal, id, last sequence) when they were read. What is
    after `at` is dropped and read again each time."""
    events: list = field(default_factory=list)
    given: dict = field(default_factory=dict)
    served: dict = field(default_factory=dict)
    whole: int = 0
    at: tuple = (-1, 0)
    runs: list = field(default_factory=list)

    def stands(self, runs):
        """Whether what is kept is still what the session's runs `runs` have up to `at`: the same runs up to there, and
        nothing written since to one before the run it ends in, whose later events are read."""
        return ([run[:2] for run in runs if run[0] <= self.at[0]] == [run[:2] for run in self.runs if run[0] <= self.at[0]]
                and [run for run in runs if run[0] < self.at[0]] == [run for run in self.runs if run[0] < self.at[0]])


def plan_approval(value) -> Optional[dict]:
    """A session's approval of its plan as its row keeps it (`{at, taskId, text, version?, diagrams?}`, `version` the plan
    document's it approved, WP-331, and `diagrams` the version of each diagram that names, by name, WP-401), or None: none, or one not in that shape."""
    if isinstance(value, str):
        try:
            value = json.loads(value)
        except ValueError:
            return None
    if not isinstance(value, dict) or not isinstance(value.get('at'), (int, float)) or not isinstance(
            value.get('text'), str):
        return None
    return value


def _dump(value):
    return None if value is None else json.dumps(value, separators=(',', ':'))


def _called(row):
    """The tool a call's row (`tool`, and `call`, the model's own as its start keeps it) is a call of (`called`)."""
    kept = row['call'] if row['tool'] == called.CALL else None
    return called.of_kept(row['tool'], json.loads(kept)) if kept is not None else row['tool']


def _run(row):
    run = dict(row)
    for key in ('status_message', 'request', 'usage'):
        if run[key] is not None:
            run[key] = json.loads(run[key])
    return run


def _event(row):
    return dict(sequence=row['sequence'], stretch_id=row['stretch_id'], type=row['type'], at=row['at'],
                event=json.loads(row['event']), content=row['content'])



def _context_messages(conn, session_id):
    rows = conn.execute(f"""SELECT {', '.join('m.' + c for c in MESSAGE_COLUMNS.split(', '))},
            a.id AS artifact_id, a.media_type, a.pages, a.size
        FROM messages m LEFT JOIN message_artifacts ma ON ma.message_uid=m.uid
        LEFT JOIN artifacts a ON a.id=ma.artifact_id
        WHERE m.session_id=? AND m.is_current ORDER BY m.position, ma.position""", (session_id,)).fetchall()
    messages = []
    for row in rows:
        if not messages or messages[-1]['uid'] != row['uid']:
            message = {key: row[key] for key in MESSAGE_COLUMNS.split(', ')}
            message['tool_calls'] = None if row['tool_calls'] is None else json.loads(row['tool_calls'])
            message['artifacts'] = []
            messages.append(message)
        if row['artifact_id'] is not None:
            messages[-1]['artifacts'].append({'id': row['artifact_id'], 'media_type': row['media_type'],
                                              'pages': row['pages'],
                                              **({'size': row['size']} if is_text_type(row['media_type']) else {})})
    return messages


def replay(rows):
    """What a reader is sent for stored events, as (sequence, event); a passing event has no sequence.

    A start event with content is followed by one passing event holding all of it, so every reader,
    whenever it joined, appends the same text between the same two numbered events.
    """
    sent = []
    for row in rows:
        event = row['event']
        sent.append((row['sequence'], event))
        if row['content'] and row['type'] in CONTENT:
            _kind, key = CONTENT[row['type']]
            sent.append((None, events.content_piece(row['type'], event[key], row['content'], event.get('subagentRunId'))))
    return sent


class RunDatabase(Repository):
    """Sessions, their runs, each run's event log and its A2A changes. Callers write on the writer thread.

    The artifact store owns the files; this store tells it which rows go with a session or a draft.
    The settings store checks a session's settings before they are written.
    """

    def __init__(self, connections, artifacts, settings):
        super().__init__(connections)
        self.artifacts = artifacts
        self.settings = settings
        # run id -> `_Held`, the least lately written first. A transaction takes a run's out (`_fold_held`, into its `run`)
        # and puts it back once it has committed (`_keep`): one rolled back leaves none, never one ahead of the log.
        self._folds: dict = {}

    # Sessions. Listing, pinning and reading search come later.

    def create_session(self, session_id, kind, title, origin='window', settings=None, at=None):
        """Make a session, with its title's search entry."""
        self.settings.check_session(settings or {})
        at = time.time() if at is None else at
        with self._get_conn() as conn:
            conn.execute('BEGIN IMMEDIATE')
            self._insert_session(conn, session_id, kind, title, origin, settings, at)
            conn.commit()
        return self.get_session(session_id)

    def _insert_session(self, conn, session_id, kind, title, origin, settings, at, project_id=None,
                        plan=(None, AUTOMATIC, *Work())):
        conn.execute('INSERT INTO sessions(id,kind,title,origin,settings,created_at,updated_at,project_id,plan_id,plan_sent,plan_purpose,plan_task,plan_may_change) '
                     'VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)',
                     (session_id, kind, title, origin, _dump(settings or {}), at, at, project_id, *plan))
        self._index_title(conn, session_id)

    def rename_session(self, session_id, title):
        """Give a session a new title, and its search entry with it. Returns whether the session exists."""
        with self._get_conn() as conn:
            conn.execute('BEGIN IMMEDIATE')
            changed = conn.execute('UPDATE sessions SET title=? WHERE id=?', (title, session_id)).rowcount
            if changed:
                conn.execute('DELETE FROM title_search WHERE session_id=?', (session_id,))
                self._index_title(conn, session_id)
            conn.commit()
        return bool(changed)

    def set_session_settings(self, session_id, settings):
        """Replace a session's settings, once the settings store has checked them. Returns whether the session exists."""
        self.settings.check_session(settings)
        with self._get_conn() as conn:
            changed = conn.execute('UPDATE sessions SET settings=? WHERE id=?', (_dump(settings), session_id)).rowcount
            conn.commit()
        return bool(changed)

    def change_session_settings(self, session_id, change):
        """Change a session's settings in one transaction, so that no other write of them comes between the read
        and the write: `change(settings)` is given a copy and gives the new settings, which the settings store checks
        (raising its refusal, and nothing is written). Returns None for no session, else whether they changed."""
        with self._get_conn() as conn:
            conn.execute('BEGIN IMMEDIATE')
            try:
                changed = self._change_settings(conn, session_id, change)
            except BaseException:
                conn.rollback()
                raise
            conn.commit()
        return changed

    def _change_settings(self, conn, session_id, change):
        """The same in a caller's transaction."""
        row = conn.execute('SELECT settings FROM sessions WHERE id=?', (session_id,)).fetchone()
        if row is None:
            return None
        new = change(json.loads(row[0]))
        if new == json.loads(row[0]):
            return False
        self.settings.check_session(new)
        conn.execute('UPDATE sessions SET settings=? WHERE id=?', (_dump(new), session_id))
        return True

    def approve_plan(self, session_id, approval):
        """Mark a session's plan approved (WP-285): `approval` is `{at, taskId, text, version?, diagrams?}`, the version of
        the plan document approved and its text (WP-331), and the versions of the diagrams it names (WP-401). Only the run that asked writes it; no settings part can.
        Returns whether the session exists."""
        with self._get_conn() as conn:
            changed = conn.execute('UPDATE sessions SET plan_approval=? WHERE id=?',
                                   (_dump(approval), session_id)).rowcount
            conn.commit()
        return bool(changed)

    def clear_plan_approval(self, session_id):
        """Take a session's approval of its plan away, so that its next run plans first again (`sessions/update`'s
        `planAgain`). Returns whether there was one."""
        with self._get_conn() as conn:
            changed = conn.execute('UPDATE sessions SET plan_approval=NULL WHERE id=? AND plan_approval IS NOT NULL',
                                   (session_id,)).rowcount
            conn.commit()
        return bool(changed)

    # A session's plan document (WP-330): a version is superseded where the run that wrote it holds none of the session's
    # current messages (its turn was edited or made again), as `newest_activity` tells a run of now. A version of no bytes
    # is one the agent cleared the document with (WP-334), or the person (`sessions/clearPlanDocument`): while it is the
    # newest, the session has no document. One the person restored (`sessions/restorePlanDocument`) is as any other.

    _DOCUMENT = """SELECT version, run_id, at, size, {text}run_id NOT IN (
        SELECT run_id FROM messages WHERE session_id=? AND is_current) AS superseded
        FROM plan_documents WHERE session_id=? {where}"""

    def _documents(self, conn, session_id, where='', values=(), text=True):
        rows = conn.execute(self._DOCUMENT.format(text='text, ' if text else '', where=where),
                            (session_id, session_id, *values)).fetchall()
        return [dict(row, superseded=bool(row['superseded'])) for row in rows]

    def _newest_version(self, conn, session_id):
        return next((row for row in self._documents(conn, session_id, 'ORDER BY version DESC', text=False)
                     if not row['superseded']), None)

    def _current_document(self, conn, session_id):
        # The versions newest first without their text, then the one's text alone.
        found = self._newest_version(conn, session_id)
        return self._documents(conn, session_id, 'AND version=?', (found['version'],))[0] \
            if found and found['size'] else None

    def write_plan_document(self, session_id, run_id, make, keep=(), at=None):
        """Write the next version of a session's plan document, by its run `run_id`, in one transaction: `make(newest)`
        is given the newest version that is not superseded (as `plan_document` gives it; None for none) and gives the
        text; what it raises is raised, and a text over the bound raises `DocumentTooLarge`, with nothing written. A
        number is never used again. The oldest versions past `MOST_DOCUMENT_VERSIONS` are removed, but none whose
        number is in `keep`. A text the same as the newest one's, that this run wrote, makes no version. Returns (the
        version, without its text; whether it was written now)."""
        with self._get_conn() as conn:
            conn.execute('BEGIN IMMEDIATE')
            try:
                newest = self._current_document(conn, session_id)
                text = make(newest)
                size = len(text.encode('utf-8'))
                if size > MOST_DOCUMENT_BYTES:
                    raise DocumentTooLarge(size)
                if newest is not None and (newest['text'], newest['run_id']) == (text, run_id):
                    conn.rollback()
                    return {key: value for key, value in newest.items() if key != 'text'}, False
                numbers = [row[0] for row in conn.execute(
                    'SELECT version FROM plan_documents WHERE session_id=? ORDER BY version', (session_id,))]
                row = {'version': (numbers[-1] if numbers else 0) + 1, 'run_id': run_id,
                       'at': time.time() if at is None else at, 'size': size, 'superseded': False}
                conn.execute('INSERT INTO plan_documents(session_id, version, run_id, at, size, text) '
                             'VALUES (?,?,?,?,?,?)', (session_id, row['version'], run_id, row['at'], size, text))
                over = len(numbers) + 1 - MOST_DOCUMENT_VERSIONS
                removed = [number for number in numbers if number not in keep][:max(over, 0)]
                conn.executemany('DELETE FROM plan_documents WHERE session_id=? AND version=?',
                                 [(session_id, number) for number in removed])
            except BaseException:
                conn.rollback()
                raise
            conn.commit()
        return row, True

    def plan_document(self, session_id, version=None):
        """A session's plan document: its newest version that is not superseded, or the one numbered `version`,
        superseded or not, as `{version, run_id, at, size, text, superseded}`; None for none, and with no number where
        the newest is one that cleared the document."""
        with self._get_conn() as conn:
            if version is None:
                return self._current_document(conn, session_id)
            return next(iter(self._documents(conn, session_id, 'AND version=?', (version,))), None)

    def plan_document_cleared(self, session_id):
        """Whether the newest version of a session's plan document that is not superseded is one that cleared it."""
        with self._get_conn() as conn:
            found = self._newest_version(conn, session_id)
        return found is not None and not found['size']

    def plan_document_versions(self, session_id):
        """Every version kept of a session's plan document, newest first, each as `plan_document` gives it without its
        text."""
        with self._get_conn() as conn:
            return self._documents(conn, session_id, 'ORDER BY version DESC', text=False)

    def has_open_run(self, session_id):
        """Whether a run of the session is not finished: at work, or waiting for an answer or an approval."""
        with self._get_conn() as conn:
            return conn.execute(f'SELECT 1 FROM runs WHERE session_id=? AND state IN {OPEN}',
                                (session_id,)).fetchone() is not None

    def newest_kind(self, session_id):
        """The kind of the session's newest run that is no compact (`records.COMPACT`); None with none."""
        with self._get_conn() as conn:
            row = conn.execute('SELECT kind FROM runs WHERE session_id=? AND kind<>? ORDER BY ordinal DESC LIMIT 1',
                               (session_id, records.COMPACT)).fetchone()
        return None if row is None else row[0]

    def newest_request(self, session_id):
        """The request record of the session's newest run that is no compact; None with none."""
        with self._get_conn() as conn:
            row = conn.execute('SELECT request FROM runs WHERE session_id=? AND kind<>? ORDER BY ordinal DESC LIMIT 1',
                               (session_id, records.COMPACT)).fetchone()
        return None if row is None else json.loads(row[0])

    def sent_for(self, session_id, host_id, model):
        """What the session's newest run that was sent for this model of this host kept of it (`project_models.SENT`), a compact's
        too; None where none did."""
        with self._get_conn() as conn:
            row = conn.execute('''SELECT kept.value FROM runs r, json_each(r.request, ?) kept WHERE r.session_id=?
                AND json_extract(kept.value, '$.hostId')=? AND json_extract(kept.value, '$.model')=?
                ORDER BY r.ordinal DESC LIMIT 1''', (f'$.{project_models.SENT}', session_id, host_id, model)).fetchone()
        return None if row is None else json.loads(row[0])

    def keep_sent_for(self, run_id, entries):
        """What the run is sent for is `entries` now (`project_models.SENT`)."""
        with self._get_conn() as conn:
            conn.execute('UPDATE runs SET request=json_set(request, ?, json(?)) WHERE id=?',
                         (f'$.{project_models.SENT}', _dump(entries), run_id))
            conn.commit()

    def followed(self, run_id):
        """Whether a run of its session's that is no compact (`records.COMPACT`), whatever came of it, came after a run:
        a message was sent since, or a run began."""
        with self._get_conn() as conn:
            return conn.execute('''SELECT 1 FROM runs r JOIN runs one ON one.session_id=r.session_id
                WHERE one.id=? AND r.ordinal>one.ordinal AND r.kind<>?''', (run_id, records.COMPACT)).fetchone() is not None

    def move_to_history(self, session_id, origin='cli'):
        """A command's session (origin `cli`), or with `origin` `quick` a quick ask's, becomes one of the history's
        (`window`); any other is left. Returns whether it moved."""
        with self._get_conn() as conn:
            moved = self._move_to_history(conn, session_id, origin)
            conn.commit()
        return moved

    @staticmethod
    def _move_to_history(conn, session_id, origin='cli'):
        """The same in a caller's transaction."""
        return conn.execute("UPDATE sessions SET origin='window' WHERE id=? AND origin=?", (session_id, origin)).rowcount > 0

    def stale_sessions(self, before, limit, session_id=None):
        """The ids of the activity's sessions last active before `before` (a time), oldest first, `limit` at most, or
        whether `session_id` is one (a list of it, or empty): origin `cli` or `mcp`, and a `tool` run's of any origin;
        none with a run not finished, and none a run of which was asked to be kept in the history (`keep: history`,
        `--save`). A session's last activity is the later of its own time and its runs' last write."""
        with self._get_conn() as conn:
            return [row[0] for row in conn.execute(f"""SELECT s.id FROM sessions s
                WHERE {_SWEPT} AND (? IS NULL OR s.id=?) AND {_LAST_ACTIVE}<?
                ORDER BY s.updated_at, s.id LIMIT ?""",
                (records.HISTORY, session_id, session_id, before, limit))]

    def last_active(self, session_ids):
        """When each of these sessions that `stale_sessions` would give, once old enough, was last active, by its id: what
        its removal is reckoned from (`SessionCalls.list_sessions`)."""
        with self._get_conn() as conn:
            return {row[0]: row[1] for row in conn.execute(f"""SELECT s.id, {_LAST_ACTIVE}
                FROM json_each(?) w CROSS JOIN sessions s ON s.id=w.value WHERE {_SWEPT}""",
                (json.dumps(list(session_ids)), records.HISTORY))}

    def newest_write(self):
        """The latest time a session or a run was written, or None with neither."""
        with self._get_conn() as conn:
            return conn.execute('SELECT max(coalesce((SELECT max(updated_at) FROM sessions), 0),'
                                ' coalesce((SELECT max(updated_at) FROM runs), 0))').fetchone()[0] or None

    def unkept_sessions(self, limit=None, session_id=None):
        """The ids of the sessions a command asked not to keep, or whether `session_id` is one (a list of it, or
        empty): their first run's request says `keep: none` (which only the request that made a session may say),
        they are still the activity's (origin `cli`), nothing else was done in them (no second run but a compact), and
        each run has ended. A session continued or moved to the history is kept."""
        with self._get_conn() as conn:
            return [row[0] for row in conn.execute(f"""SELECT r.session_id FROM runs r
                JOIN sessions s ON s.id=r.session_id
                WHERE r.ordinal=1 AND json_extract(r.request,'$.keep')=? AND s.origin='cli'
                AND (? IS NULL OR r.session_id=?)
                AND NOT EXISTS (SELECT 1 FROM runs o WHERE o.session_id=r.session_id AND o.ordinal>1
                                AND o.kind<>'{records.COMPACT}')
                AND NOT EXISTS (SELECT 1 FROM runs o WHERE o.session_id=r.session_id AND o.state IN {OPEN})
                ORDER BY r.created_at, r.session_id LIMIT ?""",
                (records.NOT_KEPT, session_id, session_id, -1 if limit is None else limit))]

    def get_session(self, session_id):
        with self._get_conn() as conn:
            row = conn.execute('SELECT * FROM sessions WHERE id=?', (session_id,)).fetchone()
        if row is None:
            return None
        found = dict(row)
        return dict(found, settings=json.loads(row['settings']), plan_approval=plan_approval(found.get('plan_approval')))

    def delete_session(self, session_id):
        """Remove a session; its runs, events, changes, drafts and derived rows go by cascade.

        Its search entries, which nothing cascades into, its artifacts' rows, and the untaken ones its
        drafts held, are deleted in the same transaction; the artifacts' files are removed after it commits.
        """
        with self._get_conn() as conn:
            conn.execute('BEGIN IMMEDIATE')
            self._unindex_session(conn, session_id)
            ids = self.artifacts.delete_rows(conn, self.artifacts.held_by_session(conn, session_id))
            deleted = conn.execute('DELETE FROM sessions WHERE id=?', (session_id,)).rowcount
            conn.commit()
        for run_id in [run_id for run_id, held in list(self._folds.items()) if held.session_id == session_id]:
            self._folds.pop(run_id, None)
        self.artifacts.remove_files(ids)
        return bool(deleted)

    def discard_draft(self, draft_id, revision=None):
        """Discard a draft and the artifacts it held that no run has taken: the rows, then the files. With
        `revision`, a draft newer than it is kept and raises `DraftConflict`. Returns whether there was one."""
        with self._get_conn() as conn:
            conn.execute('BEGIN IMMEDIATE')
            found = conn.execute('SELECT revision FROM drafts WHERE id=?', (draft_id,)).fetchone()
            if found is None or (revision is not None and found[0] > revision):
                conn.rollback()
                if found is not None:
                    raise DraftConflict(found[0])
                return False
            ids = self._delete_draft_rows(conn, draft_id)
            conn.commit()
        self.artifacts.remove_files(ids)
        return True

    def _delete_draft_rows(self, conn, draft_id):
        """Delete a draft and the untaken artifacts no other draft names; the ids of their files, to remove."""
        ids = self.artifacts.delete_rows(conn, self._unshared(conn, draft_id, self.artifacts.held_by_draft(conn, draft_id)))
        conn.execute('DELETE FROM drafts WHERE id=?', (draft_id,))
        return ids

    # Drafts: what a form holds before it is sent, its attachments artifacts no run has taken yet.

    def get_draft_row(self, draft_id):
        """A draft, with `attachments`: its artifacts in order, each (id, media type), read in one snapshot, and
        `pages`, a PDF's stored count by its id where there is one; or None."""
        with self._get_conn() as conn:
            began = not conn.in_transaction
            if began:
                conn.execute('BEGIN')
            try:
                row = conn.execute('SELECT * FROM drafts WHERE id=?', (draft_id,)).fetchone()
                if row is None:
                    return None
                held = conn.execute("""SELECT a.id, a.media_type, a.pages FROM draft_artifacts d JOIN artifacts a
                    ON a.id=d.artifact_id WHERE d.draft_id=? ORDER BY d.position""", (draft_id,)).fetchall()
            finally:
                if began:
                    conn.rollback()
        return dict(row, settings=json.loads(row['settings']), targets=json.loads(row['targets']),
                    attachments=[(artifact_id, media_type) for artifact_id, media_type, _pages in held],
                    pages={artifact_id: pages for artifact_id, _type, pages in held if pages is not None})

    def adopt(self, file, session_id=None, draft_id=None):
        """A file written ahead of its row: the artifact the draft or the session holds already with the same bytes
        and type, the new file removed; else the file's own row, stored untaken. Returns (id, media type)."""
        try:
            with self._get_conn() as conn:
                conn.execute('BEGIN IMMEDIATE')
                found = self._held(conn, draft_id, session_id).get((file.sha256, file.media_type))
                if found is None:
                    found = self.artifacts.add(file, conn=conn)['id']
                conn.commit()
        except BaseException:
            self.artifacts.remove_files([file.id])
            raise
        if found != file.id:
            self.artifacts.remove_files([file.id])
        return found, file.media_type

    def save_named_draft(self, draft, attachments):
        """Keep a draft whose attachments are artifacts stored already, named by id in order; returns its revision.
        A draft older than the one kept is refused (`DraftConflict`, with the kept revision), and so is one whose
        session is gone (`SessionGone`). An id that cannot be named raises KeyError: one there is none of, one another session holds or a run of another session took, and an untaken one another draft
        holds (that draft's next send takes it). A draft of a quick ask's session is refused (`QuickSession`), and one whose
        project (`project_id`, of a draft with no session) is gone (`ProjectGone`).

        `plan_id` is the project plan a draft with no session works on, None for none, and `plan_sent` how that is sent: a plan that is
        gone is refused, and one of another project (`project_store.check_plan`). Where the draft names no `plan_id`, it keeps the one it has while
        it stays in its project, and works on none once it is moved. `plan_work` is what the work on it is for (`project_store.Work`; `TaskGone`, and `NotForTask` for a draft that is not an agent's), None or left out for what it was for
        on the same plan; and `plan_task_revision` the revision of the task as it was opened, None or left out for the one kept for the same task, and else the newest."""
        session_id = draft.get('session_id')
        with self._get_conn() as conn:
            conn.execute('BEGIN IMMEDIATE')
            found = conn.execute('SELECT origin FROM sessions WHERE id=?', (session_id,)).fetchone() if session_id else None
            if session_id and found is None:
                conn.rollback()
                raise SessionGone(session_id)
            if found is not None and found[0] == QUICK:
                conn.rollback()
                raise QuickSession(session_id)
            project_id = draft.get('project_id')
            if project_id is not None and not conn.execute('SELECT 1 FROM projects WHERE id=?', (project_id,)).fetchone():
                conn.rollback()
                raise ProjectGone(project_id)
            old = conn.execute('''SELECT revision, project_id, plan_id, plan_sent, plan_purpose, plan_task, plan_may_change, plan_task_revision, plan_task_was
                FROM drafts WHERE id=?''', (draft['id'],)).fetchone()
            if old and old[0] > draft.get('revision', 0):
                conn.rollback()
                raise DraftConflict(old[0])
            kept = old['plan_id'] if old is not None and not session_id and old['project_id'] == project_id else None
            plan_id = draft.get('plan_id', kept)
            work = how_worked(old, plan_id, draft.get('plan_work'))
            try:
                if plan_id is not None:
                    check_plan(conn, plan_id, project_id)
                check_work(conn, plan_id, work, draft['mode'])
            except ProjectError:
                conn.rollback()
                raise
            draft = {**draft, 'plan_id': plan_id, 'plan_sent': how_sent(old, plan_id, draft.get('plan_sent')),
                     'work': (*work, *self._opened(conn, old, plan_id, work, draft.get('plan_task_revision')))}
            named = []
            for artifact_id in attachments:
                row = conn.execute('SELECT id, session_id, run_id, media_type FROM artifacts WHERE id=?',
                                   (artifact_id,)).fetchone()
                other = row is not None and row['run_id'] is None and conn.execute(
                    'SELECT 1 FROM draft_artifacts WHERE artifact_id=? AND draft_id!=?', (artifact_id, draft['id'])).fetchone()
                if row is None or row['session_id'] not in (None, session_id) or other:
                    conn.rollback()
                    raise KeyError(artifact_id)
                named.append((row['id'], row['media_type']))
            removed = self._write_draft(conn, draft, session_id, named)
            conn.commit()
        self.artifacts.remove_files(removed)
        return draft.get('revision', 0)

    @staticmethod
    def _opened(conn, old, plan_id, work, revision):
        """(the revision a draft's task was opened at, its words then as `words_at` has them) of a draft kept as `old` before; (None, None) for no task."""
        if work.task is None:
            return None, None
        same = old is not None and old['plan_id'] == plan_id and old['plan_task'] == work.task
        if revision is None:
            revision = (old['plan_task_revision'] if same else None) or conn.execute(
                'SELECT revision FROM project_tasks WHERE plan_id=? AND number=?', (plan_id, work.task)).fetchone()[0]
        return revision, words_at(conn, plan_id, work.task, revision) or (
            old['plan_task_was'] if same and old['plan_task_revision'] == revision else None)

    def _write_draft(self, conn, draft, session_id, ids):
        """In a draft's transaction: its row, and its attachments `ids` in order; returns the ids of the files of the
        artifacts it no longer names that are removed, to remove once it commits."""
        conn.execute("""INSERT INTO drafts(id,mode,session_id,text,settings,targets,revision,updated_at,project_id,plan_id,plan_sent,
                plan_purpose,plan_task,plan_may_change,plan_task_revision,plan_task_was)
            VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?) ON CONFLICT(id) DO UPDATE SET mode=excluded.mode,
            session_id=excluded.session_id, text=excluded.text, settings=excluded.settings,
            targets=excluded.targets, revision=excluded.revision, updated_at=excluded.updated_at,
            project_id=excluded.project_id, plan_id=excluded.plan_id, plan_sent=excluded.plan_sent,
            plan_purpose=excluded.plan_purpose, plan_task=excluded.plan_task, plan_may_change=excluded.plan_may_change,
            plan_task_revision=excluded.plan_task_revision,
            plan_task_was=excluded.plan_task_was""",
                     (draft['id'], draft['mode'], session_id, draft.get('text', ''),
                      _dump(draft.get('settings') or {}), _dump(draft.get('targets') or []),
                      draft.get('revision', 0), time.time(), draft.get('project_id'), draft['plan_id'], draft['plan_sent'],
                      *draft['work']))
        before = [row[0] for row in conn.execute(
            'SELECT artifact_id FROM draft_artifacts WHERE draft_id=? ORDER BY position', (draft['id'],))]
        conn.execute('DELETE FROM draft_artifacts WHERE draft_id=?', (draft['id'],))
        conn.executemany('INSERT INTO draft_artifacts(draft_id,position,artifact_id) VALUES (?,?,?)',
                         [(draft['id'], position, artifact_id) for position, (artifact_id, _type) in enumerate(ids)])
        kept = {artifact_id for artifact_id, _type in ids}
        dropped = [artifact_id for artifact_id in before if artifact_id not in kept and
                   conn.execute('SELECT 1 FROM artifacts WHERE id=? AND run_id IS NULL', (artifact_id,)).fetchone()]
        return self.artifacts.delete_rows(conn, self._unshared(conn, draft['id'], dropped))

    def _held(self, conn, draft_id, session_id):
        """(sha256, media type) -> id of the artifacts the draft or session holds."""
        return {(row['sha256'], row['media_type']): row['id'] for row in conn.execute(
            """SELECT id, sha256, media_type FROM artifacts WHERE (session_id=? AND run_id IS NOT NULL)
               OR (id IN (SELECT artifact_id FROM draft_artifacts WHERE draft_id=?)
                   AND (run_id IS NULL OR session_id IS ?)) ORDER BY created_at""",
            (session_id, draft_id, session_id))}

    @staticmethod
    def _unshared(conn, draft_id, ids):
        """Of a draft's untaken artifacts, those no other draft names."""
        return [artifact_id for artifact_id in ids if not conn.execute(
            'SELECT 1 FROM draft_artifacts WHERE artifact_id=? AND draft_id!=?', (artifact_id, draft_id)).fetchone()]

    # Writing a run.

    def start_run(self, session_id, run_id, kind, request, change, at=None, changes=(), artifacts=(), session=None,
                  taken=(), draft=None, new_only=False, events=(), task_revision=None, carried=(), settle=None, to_history=False):
        """Accept a request, in one transaction: the session's next run, submitted, at generation 1 with its
        first change, stamped 1.

        `session` (a dict of `kind`, `title`, `origin` and, given, `settings`, already checked, and `project_id`) makes the
        session, with its title's search entry, when there is none of that id; one there already is refused (`SessionTaken`)
        when `session` gives settings or a project, which are only for a session the request makes. A project there is none
        of, or an archived one, is refused (`project_store.check_open`). The run's own project is the one its session is in
        now, and so is its project plan (`runs.plan_id`) and, but for a compact's, what the work on that is for, which no move of the session changes. A session made here
        works on the plan its `draft` worked on, sent as that said and for the same, where both are in one project. A run that is to do a task of the plan holds it, sent for as the
        task was at `task_revision`, None for the draft's revision where it makes the session and else for what the session's last run went by
        (`plan_work_store.start`, whose refusals are among those below). `changes` are `RunChange`s that follow, each its own generation (the arriving
        message; a refusal, which ends the run rejected). `artifacts` are `ArtifactFile`s already written: the
        request's attachments, whose rows are the run's; `taken` the ids of artifacts stored before, untaken (a
        draft's images, an upload), that the run takes. `draft` is the (id, revision) of the draft the message was
        written in: the artifacts the run takes leave it, and it is deleted when it is still at that revision (a
        newer one stays, as edits made since); an id there is none of is ignored. With `new_only` the run must make
        its session: one of that id already there is refused (`SessionTaken`). `events`, (stretch id, event) each, are its whole
        log, for a run that is over as it is written (a compact's undo), which `changes` then end. `carried` are the ids of the person's comments on a plan that the message was made of: those it does hold are marked as on
        their way in it (`project_comment_store.carry`), but for a run that is over as it is written. Of a session that is there already, `settle` changes the settings, as
        `change_session_settings` takes it, and with `to_history` a command's becomes one of the history's (`move_to_history`): with the run or not at all, since a run that was stored must not be taken for one
        that was not. A refusal (`SessionBusy`,
        `SessionTaken`) or any other failure leaves nothing: no session, no run, no change, no artifact row, the
        draft as it was.
        """
        at = time.time() if at is None else at
        with self._get_conn() as conn:
            conn.execute('BEGIN IMMEDIATE')
            opened = None  # the draft a new session is made of, where it works on the same plan
            if conn.execute('SELECT 1 FROM sessions WHERE id=?', (session_id,)).fetchone():
                if new_only or (session is not None and any(
                        session.get(key) is not None for key in ('settings', 'project_id'))):
                    raise SessionTaken(session_id)
            else:
                if session is None:
                    raise KeyError(session_id)
                project_id = session.get('project_id')
                if project_id is not None:
                    check_open(conn, project_id)
                opened = self._plan_of(conn, draft, project_id)
                if opened is not None:
                    check_work(conn, opened['plan_id'], work_of(opened), session['kind'])
                self._insert_session(conn, session_id, session['kind'], session['title'],
                                     session.get('origin', 'window'), session.get('settings'), at, project_id,
                                     *([(opened['plan_id'], opened['plan_sent'], *work_of(opened))] if opened is not None else []))
            ordinal = conn.execute('SELECT coalesce(max(ordinal),0)+1 FROM runs WHERE session_id=?',
                                   (session_id,)).fetchone()[0]
            try:
                works = kind != records.COMPACT
                conn.execute(f"""INSERT INTO runs({RUN_COLUMNS}, project_id, plan_id{', plan_sent, plan_purpose, plan_task, plan_may_change' if works else ''})
                    SELECT ?,?,?,?,'TASK_STATE_SUBMITTED',NULL,1,0,?,NULL,?,?,NULL, project_id, plan_id{', plan_sent, plan_purpose, plan_task, plan_may_change' if works else ''}
                    FROM sessions WHERE id=?""", (run_id, session_id, ordinal, kind, _dump(request), at, at, session_id))
            except sqlite3.IntegrityError:
                # runs_one_open: a session has at most one run that is not finished.
                if conn.execute(f'SELECT 1 FROM runs WHERE session_id=? AND state IN {OPEN}', (session_id,)).fetchone():
                    raise SessionBusy(session_id) from None
                raise
            # One that is over as it is written, rejected, takes no task, nor has one back: the session that had it in progress still has it.
            if works and not any(item.state in records.TERMINAL for item in changes):
                revision, was = (opened['plan_task_revision'], opened['plan_task_was']) if opened is not None else (None, None)
                if task_revision not in (None, revision):
                    revision, was = task_revision, None
                start_work(conn, run_id, session_id, revision, was)
                if carried:
                    arrives = next(item.record['messageUpdate']['message'] for item in changes if 'messageUpdate' in item.record)
                    carry(conn, carried, run_id, arrives['messageId'], ''.join(part['text'] for part in arrives['parts'] if 'text' in part))
            conn.execute('INSERT INTO run_changes(run_id,generation,at,change) VALUES (?,1,?,?)',
                         (run_id, at, _dump(records.stamp(change, 1, at))))
            conn.execute('UPDATE sessions SET updated_at=? WHERE id=?', (at, session_id))
            if settle is not None:
                self._change_settings(conn, session_id, settle)
            if to_history:
                self._move_to_history(conn, session_id)
            for file in artifacts:
                self.artifacts.add(file, run_id=run_id, at=at, conn=conn)
            for artifact_id in taken:
                self.artifacts.take(artifact_id, run_id, conn=conn)
            removed = self._consume_draft(conn, draft, taken) if draft else []
            run = self._read_run(conn, run_id)
            for stretch_id, event in events:
                self._append(conn, run, stretch_id, event, at)
            for item in changes:
                self._change(conn, run, item, at)
            held = run
            run = self._read_run(conn, run_id)
            held['state'] = run['state']  # one over as it is written is let go of, not held
            conn.commit()
            self._keep(held)
        self.artifacts.remove_files(removed)
        return run

    @staticmethod
    def _plan_of(conn, draft, project_id):
        """The row of `draft`, as `start_run` is given one, where the session made of it is to work on its project plan; else None."""
        found = conn.execute('''SELECT project_id, plan_id, plan_sent, plan_purpose, plan_task, plan_may_change, plan_task_revision, plan_task_was
            FROM drafts WHERE id=?''', (draft[0],)).fetchone() if draft else None
        return None if found is None or found['plan_id'] is None or found['project_id'] != project_id else found

    def _consume_draft(self, conn, draft, taken):
        """In a run's transaction: what the run takes leaves the draft, and the draft goes when it is still at the
        revision sent. Returns the ids of the files to remove once it commits."""
        draft_id, revision = draft
        conn.executemany('DELETE FROM draft_artifacts WHERE draft_id=? AND artifact_id=?',
                         [(draft_id, artifact_id) for artifact_id in taken])
        found = conn.execute('SELECT revision FROM drafts WHERE id=?', (draft_id,)).fetchone()
        if found is None or found[0] > revision:
            return []
        return self._delete_draft_rows(conn, draft_id)

    def drafts_holding(self, artifact_id):
        """The ids of the drafts that name an artifact."""
        with self._get_conn() as conn:
            return [row[0] for row in conn.execute('SELECT draft_id FROM draft_artifacts WHERE artifact_id=?',
                                                   (artifact_id,))]

    def append_event(self, run_id, stretch_id, event, at=None, change=None, artifacts=(), changes=(),
                     expected_generation=None, check=None):
        """Store an AG-UI event as the run's next and, given `RunChange`s, those changes with it.

        `change` and then each of `changes` is applied in order in the event's transaction, each its own
        generation: a closing event, its artifacts and its state are committed together or not at all.
        `artifacts` are the `ArtifactFile`s the event names, already written; their rows, with their
        handles, go in the event's transaction as the run's. Given `expected_generation`, it is refused
        unless the run is still at that generation. `check`, given the transaction's connection, is called before anything is written, and what it
        raises refuses the event. Returns the event's sequence and the run's generation after it.
        """
        at = time.time() if at is None else at
        applied = ([] if change is None else [change]) + list(changes)
        with self._get_conn() as conn:
            conn.execute('BEGIN IMMEDIATE')
            run = self._open_run(conn, run_id)
            if expected_generation is not None and run['generation'] != expected_generation:
                raise StaleGeneration(run_id, run['generation'])
            if check is not None:
                check(conn)
            # Before the event, so that the messages derived from it can name them.
            for file in artifacts:
                self.artifacts.add(file, run_id=run_id, at=at, conn=conn)
            sequence = self._append(conn, run, stretch_id, event, at)
            for item in applied:
                self._change(conn, run, item, at)
            conn.commit()
            self._keep(run)
        return sequence, run['generation']

    def record_change(self, run_id, change, at=None, expected_generation=None):
        """A change with no event, such as a message arriving or an artifact added. Returns the new generation.

        Given `expected_generation`, it is refused unless the run is still at that generation.
        """
        at = time.time() if at is None else at
        with self._get_conn() as conn:
            conn.execute('BEGIN IMMEDIATE')
            run = self._open_run(conn, run_id)
            if expected_generation is not None and run['generation'] != expected_generation:
                raise StaleGeneration(run_id, run['generation'])
            self._change(conn, run, change, at)
            conn.commit()
            self._keep(run)
        return run['generation']

    def set_content(self, run_id, sequence, content):
        """Keep the text so far of what a start event opened, on that event's row.

        Text set after what it belongs to has ended reaches the derived rows too.
        """
        with self._get_conn() as conn:
            conn.execute('BEGIN IMMEDIATE')
            run = self._open_run(conn, run_id)
            key = (run['session_id'], run['ordinal'], sequence)
            row = conn.execute('SELECT type FROM run_events WHERE session_id=? AND ordinal=? AND sequence=?', key).fetchone()
            if row is None:
                raise KeyError((run_id, sequence))
            if row['type'] not in CONTENT:
                raise NotAStartEvent(row['type'])
            conn.execute('UPDATE run_events SET content=? WHERE session_id=? AND ordinal=? AND sequence=?', (content, *key))
            if conn.execute(f'SELECT 1 FROM run_events WHERE session_id=? AND ordinal=? AND sequence>? AND type IN {CLOSING}',
                            key).fetchone():
                held = self._fold_held(run, run['last_sequence'])
                # Nothing is derived from a message or call still open, nor ever from reasoning.
                if held is None or not self._stands(conn, run, held) or (
                        row['type'] in READ and not held.fold.waits_for(sequence)):
                    self._derive(conn, run)
            conn.commit()
            self._keep(run)

    def close_interrupted(self, at=None):
        """Close the runs a stopped daemon left unfinished. Called by the process that owns the store, as it opens it.

        A working run's open stretch has each tool call of the run left unanswered closed and given an error result,
        then ends with RUN_ERROR; a submitted run gets RUN_ERROR as a stretch of its own. Both become failed.
        Runs waiting for an answer or an approval are left as they are. Returns the runs closed.
        """
        at = time.time() if at is None else at
        ids = [run['id'] for state in UNFINISHED for run in self.runs_in_state(state)]
        closed = []
        for run_id in ids:
            with self._get_conn() as conn:
                conn.execute('BEGIN IMMEDIATE')
                run = self._read_run(conn, run_id)
                if run is None or run['state'] not in UNFINISHED:
                    continue
                self._close(conn, run, at)
                run = self._read_run(conn, run_id)
                conn.commit()
            self._folds.pop(run_id, None)
            closed.append(run)
        return closed

    # The derived rows, again from the log.

    def rebuild_session(self, session_id):
        """Delete a session's messages and search entries and write them again from its log, in one transaction.

        Returns whether the session exists.
        """
        with self._get_conn() as conn:
            conn.execute('BEGIN IMMEDIATE')
            # By run, which `messages_by_run` serves; `messages` has no index on its session.
            conn.execute('DELETE FROM messages WHERE run_id IN (SELECT id FROM runs WHERE session_id=?)', (session_id,))
            self._unindex_session(conn, session_id)
            found = self._rebuild(conn, session_id)
            conn.commit()
        return found

    def rebuild_all(self):
        """Every session's derived rows and search entries written again from the log, in one transaction.

        Entries left behind for sessions that no longer exist go too. Returns the number of sessions.
        """
        with self._get_conn() as conn:
            conn.execute('BEGIN IMMEDIATE')
            for table in ('messages', 'message_search', 'title_search'):
                conn.execute(f'DELETE FROM {table}')
            ids = [row[0] for row in conn.execute('SELECT id FROM sessions ORDER BY created_at, id')]
            for session_id in ids:
                self._rebuild(conn, session_id)
            conn.commit()
        return len(ids)

    # Reading.

    def context_messages(self, session_id):
        """The session's current messages by position, as a model's context is built from them.

        Each has its artifacts in order, as dicts of `id`, `media_type` and `pages`, a text's with its `size`, and its
        `tool_calls` decoded.
        """
        with self._get_conn() as conn:
            return _context_messages(conn, session_id)

    def context_details(self, session_id, kept=None):
        """What the session's current messages leave out, for the runs that hold one, read in one query that
        folds no log and decodes no whole event, from one snapshot: `{'messages': context_messages,
        'runs': {run id: state}, 'events': [...]}`.

        The events of each compact made between runs (`records.COMPACT`) that completed are among them, in its place,
        though it holds no message and is not among `runs`: its summary is read as a run's own. One that is not
        completed, stopped or failed is not read. One that was undone (`events.COMPACT_UNDONE`, WP-342) is left out whole,
        and what undid it: what is read is what it would be had the compact never been made.

        `events` are, in order, each such run's starts of text, reasoning and tool calls, its message ends, the
        parts its replies carried (`REASONING_ENCRYPTED_VALUE`), its tool results and the events that close its
        stretches, each as `run_id`, `sequence`, `stretch_id`, `type`, `content` (the text kept so far, of a
        reasoning start alone), `message_id` (a carried part's `entityId`), `role`, `owner` (its subagent),
        `call_id`, `name`, `parent`, `code` (a closing error's), `value` (a carried part's `encryptedValue`), and
        `ours`: Tureen's metadata of a call's start, a result, a carried part or a closing event, and of a message's
        end what `END_KEYS` name, those it has; and each summary of an agent's earlier work (`CUSTOM` named
        `events.SUMMARY`), the old tool results a run trimmed (`events.TRIMMED`, WP-341), each plan a
        run was given (`events.PLAN_GIVEN`), the note of its project's plan (`events.PROJECT_NOTE`, WP-467), the news of that
        plan it was told as it worked (`events.PROJECT_NEWS`) and that earlier ones were left out (`events.PROJECT_NOTES_LEFT`), the skills Tureen loaded for one (`events.SKILLS_GIVEN`) and each answer to a plan's question
        (`events.PLAN_ANSWERED`), and each model a stretch was asked of where it is not the run's record's
        (`events.STRETCH_MODEL`, WP-289), its `value` as `ours` and its `name` as `name`. `given`: {message id: sequence} of the user's messages each
        stretch was given as it started (its `RUN_STARTED`), the first stretch to give one; a text attached to one has among
        its message's artifacts where it came from (`served`, `attached_text.Served`). Nothing else is read of
        `RUN_STARTED`, nor the task's changes.

        `kept`, a `KeptDetails` one caller gives each time, keeps the events read, so that each is read once: an event
        never changes once stored, but a reasoning start's text grows until it ends, so those from the first still open
        are read again. The messages and the runs' states are always read. What an event's `ours` holds is then
        shared by every answer, and is not to be changed."""
        kept = KeptDetails() if kept is None else kept
        ours = f'$.metadata."{events.TUREEN}"'
        with self._get_conn() as conn:
            began = not conn.in_transaction
            if began:
                conn.execute('BEGIN')  # one snapshot for the messages, the runs and their events
            try:
                messages = _context_messages(conn, session_id)
                held = 'SELECT DISTINCT run_id FROM messages WHERE session_id=? AND is_current'
                found = conn.execute(f"""SELECT ordinal, id, last_sequence, state, id IN ({held}) AS holds FROM runs
                                     WHERE session_id=? AND (id IN ({held}) OR {COMPACTED}) ORDER BY ordinal""",
                                     (session_id, session_id, session_id)).fetchall()
                runs = {row['id']: row['state'] for row in found if row['holds']}
                holding = [(row['ordinal'], row['id'], row['last_sequence']) for row in found]
                if not kept.stands(holding):
                    kept.whole, kept.at = 0, (-1, 0)
                kept.given = {uid: place for uid, place in kept.given.items() if place <= kept.at}
                kept.served = {uid: told for uid, told in kept.served.items() if uid in kept.given}
                after = (kept.at[0], *kept.at)
                rows = conn.execute(f"""SELECT r.ordinal, r.id AS run_id, e.sequence, e.stretch_id, e.type,
                        CASE WHEN e.type='REASONING_MESSAGE_START' THEN e.content END AS content,
                        CASE WHEN e.type='REASONING_ENCRYPTED_VALUE' THEN json_extract(e.event, '$.entityId')
                             ELSE json_extract(e.event, '$.messageId') END AS message_id,
                        json_extract(e.event, '$.role') AS role,
                        json_extract(e.event, '$.subagentRunId') AS owner,
                        json_extract(e.event, '$.toolCallId') AS call_id,
                        CASE WHEN e.type='CUSTOM' THEN json_extract(e.event, '$.name')
                             ELSE json_extract(e.event, '$.toolCallName') END AS name,
                        json_extract(e.event, '$.parentMessageId') AS parent,
                        json_extract(e.event, '$.code') AS code,
                        CASE WHEN e.type='REASONING_ENCRYPTED_VALUE' THEN json_extract(e.event, '$.encryptedValue')
                             END AS value,
                        CASE WHEN e.type IN ('TOOL_CALL_START', 'TOOL_CALL_RESULT', 'RUN_FINISHED', 'RUN_ERROR',
                                             'REASONING_ENCRYPTED_VALUE')
                             THEN json_extract(e.event, ?)
                             WHEN e.type='TEXT_MESSAGE_END'
                             THEN json_object({ENDS})
                             WHEN e.type='CUSTOM' THEN json_extract(e.event, '$.value') END AS ours
                    FROM runs r JOIN run_events e ON e.session_id=r.session_id AND e.ordinal=r.ordinal
                    WHERE r.session_id=? AND (r.id IN ({held}) OR {COMPACTED})
                      AND r.ordinal>=? AND e.sequence>CASE WHEN r.ordinal=? THEN ? ELSE 0 END
                      AND (e.type IN ('TEXT_MESSAGE_START', 'TEXT_MESSAGE_END', 'REASONING_MESSAGE_START',
                                      'REASONING_MESSAGE_END', 'REASONING_ENCRYPTED_VALUE', 'TOOL_CALL_START', 'TOOL_CALL_RESULT',
                                      'RUN_FINISHED', 'RUN_ERROR')
                           OR (e.type='CUSTOM' AND json_extract(e.event, '$.name') IN (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)))
                    ORDER BY r.ordinal, e.sequence""", (ours, session_id, session_id, *after, events.SUMMARY,
                                                       events.PLAN_GIVEN, events.PROJECT_NOTE, events.PROJECT_NEWS, events.PROJECT_NOTES_LEFT, events.SKILLS_GIVEN,
                                                       events.PLAN_ANSWERED, events.STRETCH_MODEL,
                                                       events.TRIMMED, events.COMPACT_UNDONE)).fetchall()
                for row in conn.execute(f"""SELECT r.ordinal, e.sequence, json_extract(e.event, '$.input.messages') AS given
                        FROM runs r JOIN run_events e ON e.session_id=r.session_id AND e.ordinal=r.ordinal
                        WHERE r.session_id=? AND r.id IN ({held}) AND e.type='RUN_STARTED'
                          AND r.ordinal>=? AND e.sequence>CASE WHEN r.ordinal=? THEN ? ELSE 0 END
                        ORDER BY r.ordinal, e.sequence""", (session_id, session_id, *after)):
                    for message in json.loads(row['given']) if isinstance(row['given'], str) else ():
                        if isinstance(message, dict) and message.get('role') == 'user' and isinstance(message.get('id'), str):
                            if message['id'] not in kept.given:
                                kept.given[message['id']] = (row['ordinal'], row['sequence'])
                                told = served_of(message.get('content'), events.TUREEN)
                                if told:
                                    kept.served[message['id']] = told
            finally:
                if began:
                    conn.rollback()
        for message in messages:
            told = kept.served.get(message['uid'], {})
            for artifact in message['artifacts']:
                if artifact['id'] in told:
                    artifact['served'] = told[artifact['id']]
        del kept.events[kept.whole:]
        opened = {}  # reasoning started and not ended: (run, message) -> how many events are before it, and its place
        for row in rows:
            item = dict(row)
            at = (item.pop('ordinal'), item['sequence'])
            key = (item['run_id'], item['message_id'])
            if item['type'] == events.REASONING_MESSAGE_END:
                opened.pop(key, None)
                continue
            if item['type'] in (events.RUN_FINISHED, events.RUN_ERROR):  # what a stretch leaves open grows no more
                opened = {one: place for one, place in opened.items() if one[0] != item['run_id']}
            if item['type'] == events.REASONING_MESSAGE_START:
                opened[key] = (len(kept.events), (at[0], at[1] - 1))
            item['ours'] = json.loads(item['ours']) if isinstance(item['ours'], str) else None
            if item['type'] == events.TEXT_MESSAGE_END:
                item['ours'] = {key: value for key, value in item['ours'].items() if value is not None} or None
            kept.events.append(item)
        kept.runs = holding
        end = (holding[-1][0], holding[-1][2]) if holding else (-1, 0)
        kept.whole, kept.at = min(opened.values(), default=(len(kept.events), end))
        passed = {run_id for item in kept.events if item['name'] == events.COMPACT_UNDONE
                  for run_id in (item['ours']['taskId'], item['run_id'])}
        return {'messages': messages, 'runs': runs,
                'events': [dict(item) for item in kept.events if item['run_id'] not in passed],
                'given': {uid: place[1] for uid, place in kept.given.items()}}

    def attachment_names(self, session_id, artifact_ids):
        """The names of the files of `artifact_ids`, by id, as the user's messages of the session's runs name them
        (`citations.file_names`); one no message names has none."""
        wanted, found = set(artifact_ids), {}
        with self._get_conn() as conn:
            for row in conn.execute("""SELECT json_extract(event, '$.input.messages') AS given FROM run_events
                    WHERE session_id=? AND type='RUN_STARTED' ORDER BY ordinal, sequence""", (session_id,)):
                for message in json.loads(row['given']) if isinstance(row['given'], str) else ():
                    named = file_names(message.get('content')) if isinstance(message, dict) else {}
                    found.update({artifact: name for artifact, name in named.items() if artifact in wanted})
        return found

    def newest_activity(self, session_id, activity_type, runs=None):
        """The newest activity of `activity_type` of a session's runs' first agents (no `subagentRunId`), among the
        runs that hold its current messages (and of those, the runs `runs` alone where given), read in one query that
        folds no log, from the newest event back to the first that is one: `{'newest': the id of the session's newest run that is no compact, or None, 'found': {'taskId': the run it
        is in, 'content': its content} or None}`."""
        with self._get_conn() as conn:
            began = not conn.in_transaction
            if began:
                conn.execute('BEGIN')  # one snapshot for the runs and the event
            try:
                newest = conn.execute('SELECT id FROM runs WHERE session_id=? AND kind<>? ORDER BY ordinal DESC '
                                      'LIMIT 1', (session_id, records.COMPACT)).fetchone()
                row = conn.execute("""SELECT r.id AS run_id, json_extract(e.event, '$.content') AS content
                    FROM run_events e JOIN runs r ON r.session_id=e.session_id AND r.ordinal=e.ordinal
                    WHERE e.session_id=? AND e.type=?
                      AND json_extract(e.event, '$.activityType')=?
                      AND json_extract(e.event, '$.subagentRunId') IS NULL
                      AND r.id IN (SELECT DISTINCT run_id FROM messages WHERE session_id=? AND is_current)
                      {named}
                    ORDER BY e.ordinal DESC, e.sequence DESC LIMIT 1""".format(
                    named='' if runs is None else f"AND r.id IN (NULL{', ?' * len(runs)})"),
                                   (session_id, events.ACTIVITY_SNAPSHOT, activity_type, session_id,
                                    *(runs or ()))).fetchone()
            finally:
                if began:
                    conn.rollback()
        found = None
        if row is not None:
            content = json.loads(row['content']) if isinstance(row['content'], str) else None
            found = {'taskId': row['run_id'], 'content': content}
        return {'newest': newest['id'] if newest is not None else None, 'found': found}

    def learned_context(self, host_id: str, model: str) -> Optional[int]:
        """The context the host last said this model was loaded with, by what the newest earlier run of an agent asked of it kept of a request (its
        reply's end, `context`): for a host that says it only once a model is loaded. None for none among the newest `LEARNED_RUNS` runs of agents. A run
        that was asked of more than one model is passed over, since a reply does not say which it is of."""
        ours = f'$.metadata."{events.TUREEN}".context'
        with self._get_conn() as conn:
            row = conn.execute("""SELECT json_extract(e.event, ?1 || '.limit') FROM (
                    SELECT session_id, ordinal, created_at, json_extract(request, '$.target.hostId') AS host, json_extract(request, '$.target.model') AS model FROM runs WHERE kind='agent' ORDER BY created_at DESC LIMIT ?2) r
                JOIN run_events e ON e.session_id=r.session_id AND e.ordinal=r.ordinal
                WHERE r.host=?3 AND r.model=?4 AND e.type='TEXT_MESSAGE_END'
                    AND json_extract(e.event, '$.subagentRunId') IS NULL AND json_extract(e.event, ?1 || '.source')=?5
                    AND NOT EXISTS (SELECT 1 FROM run_events m WHERE m.session_id=r.session_id AND m.ordinal=r.ordinal AND m.type='CUSTOM'
                                    AND json_extract(m.event, '$.name')=?6)
                ORDER BY r.created_at DESC, e.sequence DESC LIMIT 1""", (ours, LEARNED_RUNS, host_id, model, HOST, events.STRETCH_MODEL)).fetchone()
        return row[0] if row is not None and type(row[0]) is int and row[0] > 0 else None

    def outside_resources(self, session_id, server_id) -> list:
        """What the results of an outside MCP server's tools in a session name of its resources (WP-366), the newest
        first, a sub-agent's among them: for each result, (its content parts as kept, or None; the addresses among its
        facts, or None)."""
        ours = f'$.metadata."{events.TUREEN}"'
        with self._get_conn() as conn:
            rows = conn.execute('''SELECT json_extract(event, ?) AS content, json_extract(event, ?) AS given
                FROM run_events WHERE session_id=? AND type=? AND json_extract(event, '$.toolCallId') IN (
                    SELECT json_extract(event, '$.toolCallId') FROM run_events
                    WHERE session_id=? AND type=? AND json_extract(event, ?)=?)
                ORDER BY ordinal DESC, sequence DESC''',
                                (f'{ours}.content', f'{ours}.facts.resources', session_id, events.TOOL_CALL_RESULT,
                                 session_id, events.TOOL_CALL_START, f'{ours}.outside.serverId', server_id)).fetchall()
        return [tuple(json.loads(found) if isinstance(found, str) else None for found in (row['content'], row['given']))
                for row in rows]

    def stored_by(self, session_id, url):
        """The call of a session, a sub-agent's among them, that stored the artifact of the address `url` (WP-370): (its
        tool's name, its result's metadata under Tureen's key); None where the session's record has none."""
        ours = f'$.metadata."{events.TUREEN}"'
        with self._get_conn() as conn:
            row = conn.execute('''SELECT json_extract(s.event, '$.toolCallName') AS tool, json_extract(r.event, ?) AS ours,
                    json_extract(s.event, ?) AS call
                FROM run_events r JOIN run_events s ON s.session_id=r.session_id AND s.type=?
                    AND json_extract(s.event, '$.toolCallId')=json_extract(r.event, '$.toolCallId')
                WHERE r.session_id=? AND r.type=? AND EXISTS (SELECT 1 FROM json_each(r.event, ?) WHERE value=?)
                ORDER BY r.ordinal, r.sequence LIMIT 1''',
                               (ours, f'{ours}.call', events.TOOL_CALL_START, session_id, events.TOOL_CALL_RESULT, f'{ours}.artifactUrls',
                                url)).fetchone()
        return (_called(row), json.loads(row['ours'])) if row is not None else None

    def facts_of(self, run_id, key) -> list:
        """What the results of a run's calls keep under `key` among their facts, in order (`ToolResult.facts`)."""
        where = f'$.metadata."{events.TUREEN}".facts.{key}'
        with self._get_conn() as conn:
            rows = conn.execute('''SELECT json_extract(e.event, ?) AS kept FROM runs r JOIN run_events e
                ON e.session_id=r.session_id AND e.ordinal=r.ordinal
                WHERE r.id=? AND e.type=? AND json_extract(e.event, ?) IS NOT NULL ORDER BY e.sequence''',
                                (where, run_id, events.TOOL_CALL_RESULT, where)).fetchall()
        return [row['kept'] for row in rows]

    def look_before(self, session_id, run_id, path):
        """What the first agent of a session last saw of the file `path` in the runs before `run_id` (`tools.types.SAW`,
        WP-440), of those that hold its current messages, which its model is still given: (what it held, when the call that
        looked was written); None where it has no look at it there. The results are gone through from the newest back, and
        one is read as JSON only where its text holds the path as the store writes it: a session's results may be many
        megabytes, and this is asked while a file's lock is held."""
        from .tools.types import saw_in  # here: what reads the history alone loads no tool
        named = (_dump(path) or '').encode('utf-8')
        with self._get_conn() as conn:
            for row in conn.execute("""SELECT e.ordinal, e.at, CAST(e.event AS BLOB) AS event FROM run_events e
                    WHERE e.session_id=? AND e.type=? AND e.ordinal IN (SELECT ordinal FROM runs WHERE session_id=?
                        AND ordinal<(SELECT ordinal FROM runs WHERE id=?)
                        AND id IN (SELECT run_id FROM messages WHERE session_id=? AND is_current))
                    ORDER BY e.ordinal DESC, e.sequence DESC""",
                                    (session_id, events.TOOL_CALL_RESULT, session_id, run_id, session_id)):
                if named not in row['event']:
                    continue
                event = json.loads(row['event'])
                found = saw_in((event.get('metadata') or {}).get(events.TUREEN))
                if found is None or found[0] != path or event.get('subagentRunId'):
                    continue
                began = conn.execute("""SELECT at FROM run_events WHERE session_id=? AND ordinal=? AND type=?
                    AND json_extract(event, '$.toolCallId')=?""",
                                     (session_id, row['ordinal'], events.TOOL_CALL_START, event['toolCallId'])).fetchone()
                return found[1], began['at'] if began is not None else row['at']
        return None

    def calls_of(self, run_id=None, session_id=None) -> list:
        """The tool calls of a run, or of every run of a session, in order, each `{run_id, id, tool, agent}`: `agent`
        the name of the sub-agent that made it (its id where it has none), None for the run's first agent."""
        where, named = ('r.id=?', run_id) if run_id is not None else ('r.session_id=?', session_id)
        with self._get_conn() as conn:
            rows = conn.execute(f'''SELECT r.id AS run_id, e.type, json_extract(e.event, '$.toolCallId') AS id,
                    json_extract(e.event, '$.toolCallName') AS tool, json_extract(e.event, '$.subagentRunId') AS owner,
                    json_extract(e.event, '$.name') AS name,
                    CASE WHEN json_extract(e.event, '$.toolCallName')=? THEN json_extract(e.event, ?) END AS call
                FROM runs r JOIN run_events e ON e.session_id=r.session_id AND e.ordinal=r.ordinal
                WHERE {where} AND e.type IN (?, ?) ORDER BY r.ordinal, e.sequence''',
                                (called.CALL, f'$.metadata."{events.TUREEN}".call', named, events.TOOL_CALL_START,
                                 events.SUBAGENT_STARTED)).fetchall()
        names = {row['owner']: row['name'] for row in rows if row['type'] == events.SUBAGENT_STARTED}
        return [{'run_id': row['run_id'], 'id': row['id'], 'tool': _called(row),
                 'agent': (names.get(row['owner']) or row['owner']) if row['owner'] else None}
                for row in rows if row['type'] == events.TOOL_CALL_START]

    def outline_events(self, run_id, kinds) -> list:
        """The run's events of the types `kinds`, in order, a tool result's text left out: what says which tools were used and
        how each agent ended (`engine.outline`), without what a long run read and wrote."""
        with self._get_conn() as conn:
            rows = conn.execute(f'''SELECT CASE e.type WHEN ? THEN json_set(e.event, '$.content', '') ELSE e.event END AS event
                FROM runs r JOIN run_events e ON e.session_id=r.session_id AND e.ordinal=r.ordinal
                WHERE r.id=? AND e.type IN ({','.join('?' * len(kinds))}) ORDER BY e.sequence''',
                                (events.TOOL_CALL_RESULT, run_id, *kinds)).fetchall()
        return [json.loads(row['event']) for row in rows]

    def get_run(self, run_id):
        with self._get_conn() as conn:
            return self._read_run(conn, run_id)

    def turn_before(self, session_id, run_id, kind):
        """The session's newest run of `kind` before `run_id`, one another has taken the place of since among them, but
        none that was refused as it was sent; None where there is none."""
        with self._get_conn() as conn:
            row = conn.execute(f"""SELECT {RUN_COLUMNS} FROM runs WHERE session_id=? AND kind=?
                AND state<>'TASK_STATE_REJECTED' AND ordinal<(SELECT ordinal FROM runs WHERE id=?)
                ORDER BY ordinal DESC LIMIT 1""", (session_id, kind, run_id)).fetchone()
        return None if row is None else _run(row)

    def read_events(self, run_id, after=0, limit=None):
        """The run's stored events after a sequence, in order; the first `limit` of them, or all when None."""
        with self._get_conn() as conn:
            rows = conn.execute(f"""SELECT {EVENT_COLUMNS} FROM runs r JOIN run_events e
                ON e.session_id=r.session_id AND e.ordinal=r.ordinal
                WHERE r.id=? AND e.sequence>? ORDER BY e.sequence LIMIT ?""",
                                (run_id, after, -1 if limit is None else limit)).fetchall()
        return [_event(row) for row in rows]

    def read_session(self, session_id, limit=None, before=None):
        """A page of whole runs from the end: the newest `limit` runs before the ordinal `before`; all when None.

        Returns the runs oldest first, each with its `events` in order, and the `before` that reads the
        page before this one, None when this page holds the session's first run.
        """
        with self._get_conn() as conn:
            began = not conn.in_transaction
            if began:
                conn.execute('BEGIN')  # one snapshot for the runs and their events
            try:
                runs = [_run(row) for row in conn.execute(
                    f'SELECT {RUN_COLUMNS} FROM runs WHERE session_id=? AND ordinal<? ORDER BY ordinal DESC LIMIT ?',
                    (session_id, 2 ** 62 if before is None else before, -1 if limit is None else limit))]
                if not runs:
                    return [], None
                runs.reverse()
                low, high = runs[0]['ordinal'], runs[-1]['ordinal']
                events = {run['ordinal']: run.setdefault('events', []) for run in runs}
                for row in conn.execute(f"""SELECT {EVENT_COLUMNS} FROM run_events e
                        WHERE e.session_id=? AND e.ordinal BETWEEN ? AND ? ORDER BY e.ordinal, e.sequence""",
                        (session_id, low, high)):
                    events[row['ordinal']].append(_event(row))
                more = conn.execute('SELECT 1 FROM runs WHERE session_id=? AND ordinal<? LIMIT 1',
                                    (session_id, low)).fetchone()
            finally:
                if began:
                    conn.rollback()
        return runs, low if more else None

    def read_changes(self, run_id, after=0):
        """The run's A2A changes after a generation, in order, as (generation, at, record)."""
        with self._get_conn() as conn:
            rows = conn.execute('SELECT generation, at, change FROM run_changes WHERE run_id=? AND generation>? '
                                'ORDER BY generation', (run_id, after)).fetchall()
        return [(row['generation'], row['at'], json.loads(row['change'])) for row in rows]

    def runs_in_state(self, state, limit=None):
        """Runs in one A2A state, newest first."""
        with self._get_conn() as conn:
            rows = conn.execute(f'SELECT {RUN_COLUMNS} FROM runs WHERE state=? ORDER BY created_at DESC LIMIT ?',
                                (state, -1 if limit is None else limit)).fetchall()
        return [_run(row) for row in rows]

    def open_in_folders(self, kinds):
        """The runs of `kinds` that are not finished and name a working folder, the oldest first, for a look at who has one
        where (WP-440): `session_id`, the session's `title`, `state` and `folder`, as the run's request has it. A session
        has one at most (`runs_one_open`)."""
        with self._get_conn() as conn:
            rows = conn.execute(f'''SELECT r.session_id, s.title, r.state, json_extract(r.request, '$.folder') AS folder
                FROM runs r JOIN sessions s ON s.id=r.session_id
                WHERE r.state IN {OPEN} AND r.kind IN ({','.join('?' * len(kinds))})
                  AND json_type(r.request, '$.folder')='text' ORDER BY r.created_at, r.id''', tuple(kinds)).fetchall()
        return [dict(row) for row in rows]

    def list_runs(self, session_id=None, state=None, limit=None, offset=0):
        """Runs newest first, of one session, in one state, or both; and how many there are in all."""
        where, values = [], []
        for column, value in (('session_id', session_id), ('state', state)):
            if value is not None:
                where.append(f'{column}=?')
                values.append(value)
        clause = f'WHERE {" AND ".join(where)}' if where else ''
        with self._get_conn() as conn:
            total = conn.execute(f'SELECT count(*) FROM runs {clause}', values).fetchone()[0]
            rows = conn.execute(f'SELECT {RUN_COLUMNS} FROM runs {clause} ORDER BY created_at DESC, id LIMIT ? OFFSET ?',
                                (*values, -1 if limit is None else limit, offset)).fetchall()
        return [_run(row) for row in rows], total

    def used_ids(self, session_id, except_run=None):
        """The stretch ids and the message ids the session's runs have used, one run's left out: what a run's
        writer may not use again."""
        with self._get_conn() as conn:
            stretches = {row[0] for row in conn.execute(
                'SELECT DISTINCT e.stretch_id FROM run_events e JOIN runs r ON r.session_id=e.session_id '
                'AND r.ordinal=e.ordinal WHERE e.session_id=? AND r.id IS NOT ?', (session_id, except_run))}
            messages = {row[0] for row in conn.execute(
                'SELECT uid FROM messages WHERE run_id IN (SELECT id FROM runs WHERE session_id=? AND id IS NOT ?)',
                (session_id, except_run))}
        return stretches, messages

    def current_turns(self, session_id):
        """The session's runs that hold a current message, in the session's order, each as (its id, the ids of its
        current messages): what a request that replaces turns may name (`RunKind.check_replaced`)."""
        turns: dict = {}
        with self._get_conn() as conn:
            for row in conn.execute("""SELECT r.id, m.uid FROM messages m JOIN runs r ON r.id=m.run_id
                    WHERE m.session_id=? AND m.is_current ORDER BY r.ordinal, m.position""", (session_id,)):
                turns.setdefault(row[0], set()).add(row[1])
        return [(run_id, frozenset(uids)) for run_id, uids in turns.items()]

    def known_messages(self, uids):
        """Which of these message ids the database already holds, in any session."""
        uids = list(dict.fromkeys(uids))
        if not uids:
            return set()
        with self._get_conn() as conn:
            return {row[0] for row in conn.execute(
                f'SELECT uid FROM messages WHERE uid IN ({",".join("?" * len(uids))})', uids)}

    # Inside a transaction.

    @staticmethod
    def _read_run(conn, run_id):
        row = conn.execute(f'SELECT {RUN_COLUMNS} FROM runs WHERE id=?', (run_id,)).fetchone()
        return None if row is None else _run(row)

    def _open_run(self, conn, run_id):
        run = self._read_run(conn, run_id)
        if run is None:
            raise KeyError(run_id)
        if run['state'] in TERMINAL:
            raise RunFinished(run_id)
        return run

    def _append(self, conn, run, stretch_id, event, at):
        sequence, text = run['last_sequence'] + 1, _dump(event)
        conn.execute('INSERT INTO run_events(session_id,ordinal,sequence,stretch_id,type,at,event) VALUES (?,?,?,?,?,?,?)',
                     (run['session_id'], run['ordinal'], sequence, stretch_id, event['type'], at, text))
        conn.execute('UPDATE runs SET last_sequence=?, updated_at=? WHERE id=?', (sequence, at, run['id']))
        run['last_sequence'] = sequence
        # What the event implies for messages and search, in its transaction.
        self._follow(conn, run, event['type'], text)
        return sequence

    def _follow(self, conn, run, kind, text):
        """Bring the run's derived rows in line with the event just stored, `text` as its row has it: the rows it
        changed alone where what is held of the run is the log up to it, else all of them (`_derive`)."""
        sequence = run['last_sequence']
        held = self._fold_held(run, sequence - 1)
        if kind in DERIVING and (held is None or not self._stands(conn, run, held)):
            self._derive(conn, run)
            return
        if held is None:
            return
        held.sequence = sequence
        if kind not in READ:
            return

        def content(start):
            return conn.execute('SELECT content FROM run_events WHERE session_id=? AND ordinal=? AND sequence=?',
                                (run['session_id'], run['ordinal'], start)).fetchone()[0]
        # The event as the log gives it back, which nobody else holds; a start's text is read as what it opened ends.
        changed = held.fold.feed(kind, json.loads(text), sequence, content)
        self._supersede(conn, changed.superseded)
        for message in changed.messages:
            row = conn.execute(f'SELECT {MESSAGE_COLUMNS} FROM messages WHERE uid=? AND run_id=?',
                               (message.uid, run['id'])).fetchone()
            held.lacking |= self._write_message(conn, run, message, row)

    @staticmethod
    def _before(conn, run):
        """What a run's derivation is given of the session around it: the highest position of the other runs' current
        messages, and the messages it replaces."""
        last = conn.execute('SELECT position FROM messages WHERE session_id=? AND is_current AND run_id<>? '
                            'ORDER BY position DESC LIMIT 1', (run['session_id'], run['id'])).fetchone()
        return last[0] if last else 0, RunDatabase._replaced(conn, run)

    def _fold_held(self, run, sequence):
        """What is held of the run, taken out for this transaction, where it is the log up to `sequence`; else None."""
        held = run.get('fold') or self._folds.pop(run['id'], None)
        run['fold'] = held if held is not None and held.sequence == sequence else None
        return run['fold']

    def _stands(self, conn, run, held):
        """Whether what is held was made with the session around the run as it is now, no other connection has written
        since, and no artifact a message was written without has come."""
        return (held.seen == self._seen(conn) and held.before == self._before(conn, run)
                and not any(self._is_kept(conn, one) for one in held.lacking))

    @staticmethod
    def _seen(conn):
        """The connection, with SQLite's number that changes for it when another one, of any process, commits."""
        return conn, conn.execute('PRAGMA data_version').fetchone()[0]

    def _keep(self, run):
        """Once a transaction of the run's has committed: hold what it left, or let go of a run that has ended."""
        held = run.pop('fold', None)
        if run['state'] in TERMINAL:
            self._folds.pop(run['id'], None)
        elif held is not None:
            self._folds.pop(run['id'], None)
            self._folds[run['id']] = held
            for run_id in list(self._folds)[:-MOST_HELD]:
                self._folds.pop(run_id, None)

    @staticmethod
    def _is_kept(conn, artifact_id):
        return conn.execute('SELECT 1 FROM artifacts WHERE id=?', (artifact_id,)).fetchone() is not None

    def _derive(self, conn, run):
        """Bring the run's derived rows in line with its whole log, and hold what it implies."""
        rows = conn.execute(
            f'SELECT sequence, type, event, content FROM run_events WHERE session_id=? AND ordinal=? AND type IN {READ} '
            'ORDER BY sequence', (run['session_id'], run['ordinal'])).fetchall()
        texts = {row['sequence']: row['content'] for row in rows}
        before = self._before(conn, run)
        fold = fold_run(run['id'], ((row['type'], json.loads(row['event']), row['sequence']) for row in rows), *before,
                        texts.__getitem__)
        held = run['fold'] = _Held(run['session_id'], fold, run['last_sequence'], before, self._seen(conn))
        derived = fold.derived()
        self._supersede(conn, derived.superseded)
        stored = {row['uid']: row for row in conn.execute(
            f'SELECT {MESSAGE_COLUMNS} FROM messages WHERE run_id=?', (run['id'],))}
        wanted = {message.uid for message in derived.messages}
        for uid in stored.keys() - wanted:
            self._unindex(conn, uid)
            conn.execute('DELETE FROM messages WHERE uid=?', (uid,))
        for message in derived.messages:
            held.lacking |= self._write_message(conn, run, message, stored.get(message.uid))

    def _supersede(self, conn, uids):
        for uid in uids:
            if conn.execute('UPDATE messages SET is_current=0 WHERE uid=? AND is_current', (uid,)).rowcount:
                self._unindex(conn, uid)

    def _write_message(self, conn, run, message, row):
        """Write a message of the run where its row (`row`, None for none), its artifacts or its search entry differ.
        Returns the artifacts it names that there are none of."""
        values = (message.position, message.role, message.name, message.content, _dump(message.tool_calls),
                  message.tool_call_id)
        # A message names only artifacts that exist; one removed since is left out.
        artifacts = [(index, artifact_id) for index, artifact_id in enumerate(message.artifacts)
                     if self._is_kept(conn, artifact_id)]
        lacking = set(message.artifacts) - {artifact_id for _index, artifact_id in artifacts}
        if row is None:
            conn.execute(f'INSERT INTO messages(session_id, {MESSAGE_COLUMNS}) VALUES (?,?,?,?,?,?,?,?,?)',
                         (run['session_id'], message.uid, run['id'], *values))
        else:
            if (row['position'], row['role'], row['name'], row['content'], row['tool_calls'],
                    row['tool_call_id']) != values:
                conn.execute('UPDATE messages SET position=?, role=?, name=?, content=?, tool_calls=?, tool_call_id=? '
                             'WHERE uid=?', (*values, message.uid))
            if [tuple(item) for item in conn.execute('SELECT position, artifact_id FROM message_artifacts '
                                                     'WHERE message_uid=? ORDER BY position', (message.uid,))] != artifacts:
                conn.execute('DELETE FROM message_artifacts WHERE message_uid=?', (message.uid,))
            else:
                artifacts = []
        conn.executemany('INSERT INTO message_artifacts(message_uid,position,artifact_id) VALUES (?,?,?)',
                         [(message.uid, index, artifact_id) for index, artifact_id in artifacts])
        # Whether it is indexed now: a tool's result is when its content was parts, which a result's event
        # never changes once it is written.
        searched = row is not None and bool(row['content']) and (
            row['role'] in SEARCHED and not message.told or (row['role'] == 'tool' and message.written))
        if row is None or (searched, row['content']) != (message.searched, message.content):
            if searched:
                self._unindex(conn, message.uid)
            if message.searched:
                conn.execute('INSERT INTO message_search(session_id,message_uid,content) VALUES (?,?,?)',
                             (run['session_id'], message.uid, message.content))
        return lacking

    @staticmethod
    def _replaced(conn, run):
        """The (position, uid) of the messages the run names as replaced that were current before it.

        One that is not current now was current before the run unless a run between the two named it and
        wrote a message, since that is the only way a message stops being current.
        """
        replaced = []
        for uid in dict.fromkeys(supersedes(run['request'])):
            row = conn.execute("""SELECT m.position, m.is_current, r.ordinal FROM messages m JOIN runs r ON r.id=m.run_id
                WHERE m.uid=? AND m.session_id=? AND r.ordinal<?""", (uid, run['session_id'], run['ordinal'])).fetchone()
            if row is None:
                continue
            if not row['is_current'] and any(uid in supersedes(json.loads(between['request'])) for between in conn.execute(
                    """SELECT request FROM runs r WHERE session_id=? AND ordinal>? AND ordinal<?
                       AND request LIKE '%supersedes%' AND EXISTS (SELECT 1 FROM messages WHERE run_id=r.id)""",
                    (run['session_id'], row['ordinal'], run['ordinal']))):
                continue
            replaced.append((row['position'], uid))
        return replaced

    @staticmethod
    def _unindex(conn, uid):
        # By the id it holds, not by rowid: VACUUM may renumber the rowids of `messages`. An unindexed column
        # is read row by row, which only replacing a message, or text changed after its end, costs.
        conn.execute('DELETE FROM message_search WHERE message_uid=?', (uid,))

    def _rebuild(self, conn, session_id):
        if not conn.execute('SELECT 1 FROM sessions WHERE id=?', (session_id,)).fetchone():
            return False
        self._index_title(conn, session_id)
        for row in conn.execute(f'SELECT {RUN_COLUMNS} FROM runs WHERE session_id=? ORDER BY ordinal',
                                (session_id,)).fetchall():
            self._folds.pop(row['id'], None)
            self._derive(conn, _run(row))
        return True

    @staticmethod
    def _index_title(conn, session_id):
        conn.execute('INSERT INTO title_search(session_id,title) SELECT id,title FROM sessions WHERE id=?', (session_id,))

    @staticmethod
    def _unindex_session(conn, session_id):
        # The search tables have no foreign keys: nothing cascades into them.
        conn.execute('DELETE FROM title_search WHERE session_id=?', (session_id,))
        conn.execute('DELETE FROM message_search WHERE session_id=?', (session_id,))

    @staticmethod
    def _change(conn, run, change, at):
        if change.state is not None and change.state not in OPEN + TERMINAL:
            raise ValueError(change.state)
        generation = run['generation'] + 1
        sets, values = ['generation=?', 'updated_at=?'], [generation, at]
        if change.state is not None:
            sets += ['state=?', 'status_message=?', 'finished_at=?']
            values += [change.state, _dump(change.status_message), at if change.state in TERMINAL else None]
            run['state'] = change.state
        if change.usage is not None:
            sets.append('usage=?')
            values.append(_dump(change.usage))
        if change.sent is not None:
            sets.append('request=json_set(request, ?, json(?))')
            values += [f'$.{project_models.SENT}', _dump(change.sent)]
        conn.execute(f'UPDATE runs SET {", ".join(sets)} WHERE id=?', (*values, run['id']))
        if change.state in TERMINAL:
            run_costs.keep(conn, run['id'])  # its closing event is in the log by now
        conn.execute('INSERT INTO run_changes(run_id,generation,at,change) VALUES (?,?,?,?)',
                     (run['id'], generation, at, _dump(records.stamp(change.record, generation, at))))
        run['generation'] = generation

    def _close(self, conn, run, at):
        message = _('Interrupted')
        stretch = None
        if run['state'] == 'TASK_STATE_WORKING':
            stretch, unanswered = self._open_stretch(conn, run)
            for call, ended in unanswered:
                # A call cut off in its arguments is closed first; RUN_ERROR alone would leave it unanswered.
                if not ended:
                    self._append(conn, run, stretch, events.tool_call_end(call), at)
                self._append(conn, run, stretch, events.tool_call_result(
                    str(uuid.uuid4()), call, message, metadata=events.tureen_metadata(origin=events.ENGINE,
                                                                ending=events.ENDED_ERROR)), at)
        # With no stretch open, RUN_ERROR is one of its own: a stream may begin with it.
        self._append(conn, run, stretch or str(uuid.uuid4()), events.run_error(message, 'interrupted'), at)
        said = records.message(str(uuid.uuid4()), records.ROLE_AGENT, [records.text_part(message)],
                               context_id=run['session_id'], task_id=run['id'])
        record = records.status_update(run['id'], run['session_id'], records.status(records.FAILED, said))
        self._change(conn, run, RunChange(record, records.FAILED, said), at)

    @staticmethod
    def _open_stretch(conn, run):
        """The stretch the log leaves open, if any, and the run's calls with no result, in order, with whether each
        ended: those of earlier stretches too, which a stretch that ended to ask left open and the open one was to
        answer."""
        stretch, calls, answered = None, {}, set()
        for row in conn.execute('SELECT type, event FROM run_events WHERE session_id=? AND ordinal=? ORDER BY sequence',
                                (run['session_id'], run['ordinal'])):
            kind = row['type']
            if kind == 'RUN_STARTED':
                stretch = json.loads(row['event'])['runId']
            elif kind in ('RUN_FINISHED', 'RUN_ERROR'):
                stretch = None
            elif kind == 'TOOL_CALL_START':
                calls[json.loads(row['event'])['toolCallId']] = False
            elif kind == 'TOOL_CALL_END':
                call = json.loads(row['event'])['toolCallId']
                if call in calls:
                    calls[call] = True
            elif kind == 'TOOL_CALL_RESULT':
                answered.add(json.loads(row['event'])['toolCallId'])
        if stretch is None:
            return None, []
        return stretch, [(call, ended) for call, ended in calls.items() if call not in answered]
