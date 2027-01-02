"""The tasks of a project's plan (step 25, WP-465): what is to be done, each with its section of the plan's document, its status and its
result, and which run is at work on it. No widgets, and nothing of the engine's inside. A session's own steps are `agent.plan`'s.

**A task** has a number, given as it is made and never again in its plan, also once it was taken out (`project_plans.next_task`), and a
place in the list. A plan has at most `MOST_TASKS` that are not taken out. Its text has at most `TASK_CHARS` characters without the space
around it, and one at least, as a step of a session's plan; it may have several lines. One taken out keeps its place and its words, and can be
brought back until the plan is deleted. A text is cleaned as outside text by the caller (`agent.plan.cleaned`), and is held to its bound here.

**Three things are kept apart:**

- `revision` goes up when the task is reworded, given another section, taken out or brought back, once for a change that does several. It does
  not when the task is marked, moved or held. `text_revision` and `section_revision` are those the words and the section were last changed at.
- `state` goes up with each mark, each result, and each time an agent's mark in progress takes the task for another run: once for a change that
  does several. `hold`, Tureen's own as a run is stored, leaves it alone.
- `done`, what the task was done by, is written with the mark done, and with a result: the version of the document, the text of the task's section
  there by its hash, and how much of that text who did it had (`ALL`, `PART`, `NONE`).

**A change** (`change`) names the revision it was made from, and a mark or a result the state too. Where there is a newer one nothing of the
call is kept, and the refusal has the task as it is now. One that asks for what is there already is no conflict, and writes nothing. An agent's mark
in progress with no `revision` is taken on purpose, for a task its run was never shown; a caller that knows the revision the run was last shown passes it.

**A section** is kept by its heading (`plan_sections.Sections.keep`) and looked for in the newest version as the task is read.

**A result** has at most `RESULT_CHARS` characters, and a task has one. It keeps the revision it was written for. It is from `before` once
the task is reworded, given another section, or opened again after it was done; taken out and brought back it is not.

**The hold.** A task is held by the run `run_id` while that run is not finished (`records.OPEN`), which is read from the run and written nowhere:
as the run ends, in whatever way, the task is free. `session_id` is the session that took it last. Both are empty once those are deleted, as are
the marks of who changed what. An agent takes a task by marking it in progress (`change`), Tureen for a run as it is stored (`hold`), and a
session has back what it had in progress with its next run (`hold_again`).

**What a run goes by** of each task it holds is kept as it takes it (`follow`, into `run_plan_tasks`, whose rules are `plan_work_store`'s): its words and its section
at a revision. What the run's own agent changes of a task it keeps moves that on, since that is no news to it.

Callers write on the writer thread, which writes every run's start too."""
from functools import cached_property
import json
import time
from typing import Any, Dict, Iterable, List, NamedTuple, Optional, Tuple

from .engine.records import CANCELED, COMPLETED, FAILED, OPEN, REJECTED
from .plan_sections import FOUND, Section, Sections
from .project_store import PlanFinished, PlanGone, ProjectError, TaskGone, VersionGone
from .session_states import STATE
from .store_common import Repository

# Who changed a task: `COPIED` is a session's step that became one.
AGENT, PERSON, COPIED = 'agent', 'person', 'copied'
PENDING, IN_PROGRESS, DONE = STATUSES = ('pending', 'in_progress', 'done')
# How much of the text of a task's section who did it had.
ALL, PART, NONE = HAD = ('all', 'part', 'none')
# What became of that section since, beside `plan_sections`' `GONE` and `LOST`.
SAME, CHANGED, NEVER = 'same', 'changed', 'never'
# How a run that held a task ended, by its state.
RUN_FAILED, RUN_STOPPED, RUN_FINISHED = 'failed', 'stopped', 'finished'
_ENDED = {FAILED: RUN_FAILED, REJECTED: RUN_FAILED, CANCELED: RUN_STOPPED, COMPLETED: RUN_FINISHED}
MOST_TASKS = 100
# The most changes of one call: every task taken out, and as many made.
MOST_CHANGES = 2 * MOST_TASKS
TASK_CHARS = 500
RESULT_CHARS = 2000
# Version 66. The indexes are on what a session's or a run's deletion empties, and hold only the rows that name one.
MIGRATION = '''
CREATE TABLE project_tasks(
    plan_id TEXT NOT NULL REFERENCES project_plans(id) ON DELETE CASCADE,
    number INTEGER NOT NULL,
    place INTEGER NOT NULL,
    text TEXT NOT NULL,
    section TEXT,
    revision INTEGER NOT NULL DEFAULT 1,
    text_revision INTEGER NOT NULL DEFAULT 1,
    section_revision INTEGER NOT NULL DEFAULT 1,
    status TEXT NOT NULL DEFAULT 'pending' CHECK(status IN ('pending', 'in_progress', 'done')),
    state INTEGER NOT NULL DEFAULT 1,
    state_at REAL NOT NULL,
    state_by TEXT NOT NULL CHECK(state_by IN ('agent', 'person', 'copied')),
    state_session_id TEXT REFERENCES sessions(id) ON DELETE SET NULL,
    state_run_id TEXT REFERENCES runs(id) ON DELETE SET NULL,
    result TEXT,
    result_revision INTEGER,
    result_before INTEGER NOT NULL DEFAULT 0,
    result_at REAL,
    result_by TEXT CHECK(result_by IN ('agent', 'person')),
    result_session_id TEXT REFERENCES sessions(id) ON DELETE SET NULL,
    result_run_id TEXT REFERENCES runs(id) ON DELETE SET NULL,
    done_version INTEGER,
    done_section TEXT,
    done_had TEXT CHECK(done_had IN ('all', 'part', 'none')),
    changed_at REAL NOT NULL,
    changed_by TEXT NOT NULL CHECK(changed_by IN ('agent', 'person', 'copied')),
    changed_session_id TEXT REFERENCES sessions(id) ON DELETE SET NULL,
    changed_run_id TEXT REFERENCES runs(id) ON DELETE SET NULL,
    session_id TEXT REFERENCES sessions(id) ON DELETE SET NULL,
    run_id TEXT REFERENCES runs(id) ON DELETE SET NULL,
    out_at REAL,
    PRIMARY KEY(plan_id, number));
CREATE INDEX project_tasks_state_session ON project_tasks(state_session_id) WHERE state_session_id IS NOT NULL;
CREATE INDEX project_tasks_state_run ON project_tasks(state_run_id) WHERE state_run_id IS NOT NULL;
CREATE INDEX project_tasks_result_session ON project_tasks(result_session_id) WHERE result_session_id IS NOT NULL;
CREATE INDEX project_tasks_result_run ON project_tasks(result_run_id) WHERE result_run_id IS NOT NULL;
CREATE INDEX project_tasks_changed_session ON project_tasks(changed_session_id) WHERE changed_session_id IS NOT NULL;
CREATE INDEX project_tasks_changed_run ON project_tasks(changed_run_id) WHERE changed_run_id IS NOT NULL;
CREATE INDEX project_tasks_session ON project_tasks(session_id) WHERE session_id IS NOT NULL;
CREATE INDEX project_tasks_run ON project_tasks(run_id) WHERE run_id IS NOT NULL;
ALTER TABLE project_plans ADD COLUMN next_task INTEGER NOT NULL DEFAULT 1;
'''
# A plan's tasks, each with the run that holds it, where that is not finished, and the state of the one that took it last.
_COLUMNS = f't.*, r.id AS holder, r.session_id AS holder_session, s.title AS holder_title, {STATE} AS holder_state, k.state AS last_state'
_RUNS = f'LEFT JOIN runs r ON r.id=t.run_id AND r.state IN {OPEN} LEFT JOIN sessions s ON s.id=r.session_id LEFT JOIN runs k ON k.id=t.run_id'
_READ = f'SELECT {_COLUMNS} FROM project_tasks t {_RUNS} WHERE t.plan_id=?'
# Of each plan of the JSON list ?1 the first ?2 tasks that are not done, and how many of those there are (`remaining`): those a run holds, then those in progress that none does, then those still to do.
_NEXT = f'''WITH ranked AS (SELECT t.plan_id, t.number, count(*) OVER (PARTITION BY t.plan_id) AS remaining, row_number() OVER (PARTITION BY t.plan_id
            ORDER BY CASE WHEN h.id IS NOT NULL THEN 0 WHEN t.status='{IN_PROGRESS}' THEN 1 ELSE 2 END, t.place, t.number) AS rank
        FROM json_each(?1) a JOIN project_tasks t ON t.plan_id=a.value LEFT JOIN runs h ON h.id=t.run_id AND h.state IN {OPEN}
        WHERE t.out_at IS NULL AND t.status<>'{DONE}')
    SELECT n.remaining, {_COLUMNS} FROM ranked n JOIN project_tasks t ON t.plan_id=n.plan_id AND t.number=n.number {_RUNS} WHERE n.rank<=?2 ORDER BY n.plan_id, n.rank'''
# Of a run `r`, for `project_store.unfinished`: that it holds a task of the plan `?1`.
HOLDS = 'r.id IN (SELECT run_id FROM project_tasks WHERE plan_id=?1)'


class BadChange(ProjectError):
    """A change no caller that knows the task makes: a number that is not there yet, one left out, a task named twice. In words."""


class TooManyTasks(ProjectError):
    """The plan would have more than `MOST_TASKS` that are not taken out."""


class WordsRefused(ProjectError):
    """A task's `text` or its `result` (`field`) has `size` characters: none, or more than the `most` it may have. `number` is the task's, None for a new one."""

    def __init__(self, field: str, size: int, most: int, number: Optional[int]):
        super().__init__(field, size, most, number)
        self.field, self.size, self.most, self.number = field, size, most, number


class TaskRefused(ProjectError):
    """A change of a `task`, which is as `ProjectTaskDatabase.tasks` gives it, that is not made."""

    def __init__(self, task: dict):
        super().__init__(task['number'])
        self.task = task
        self.was: Optional[dict] = None  # as a send that is refused went by it (`plan_work_store.start`)


class TaskChanged(TaskRefused):
    """It has a newer revision than the one the change was made from."""


class TaskOut(TaskRefused):
    """It is taken out."""


class TaskMarked(TaskRefused):
    """It has a newer state than the one the mark or the result was made from."""


class TaskHeld(TaskRefused):
    """Another run that is not finished holds it: the task's `holder`."""


class TaskDone(TaskRefused):
    """It is done, and nobody is to begin it."""


class Who(NamedTuple):
    """Who makes a change, and when: `AGENT` with its session and run, `PERSON` with neither, `COPIED` with the session."""
    by: str
    session_id: Optional[str]
    run_id: Optional[str]
    at: float

    def under(self, name: str) -> dict:
        """The columns that keep it, `name` before each."""
        return {f'{name}_by': self.by, f'{name}_session_id': self.session_id, f'{name}_run_id': self.run_id, f'{name}_at': self.at}


class Reading(NamedTuple):
    """What `ProjectTaskDatabase.reading` gives: the `tasks` in their places, `out`, those taken out, each as `tasks` gives them but for its
    section, which is looked for in the version read; `places`, the place of each by its number; the `version` read, None for none; and its
    `sections`, taken apart once."""
    tasks: List[dict]
    out: List[dict]
    places: Dict[int, int]
    version: Optional[int]
    sections: Sections


class _Document:
    """A version of a plan's document, the newest without `version`, read and taken apart where a task asks for it: `row` is None for none."""

    def __init__(self, conn, plan_id: str, version: Optional[int] = None):
        self.conn, self.plan_id, self.asked = conn, plan_id, version

    @cached_property
    def row(self) -> Any:
        which, values = ('AND version=?', (self.asked,)) if self.asked is not None else ('ORDER BY version DESC LIMIT 1', ())
        return self.conn.execute(f'SELECT version, text FROM project_plan_versions WHERE plan_id=? {which}', (self.plan_id, *values)).fetchone()

    @property
    def version(self) -> Optional[int]:
        return None if self.row is None else self.row['version']

    @cached_property
    def sections(self) -> Sections:
        return Sections('' if self.row is None else self.row['text'])

    def find(self, kept: Optional[str]) -> Tuple[Optional[str], Optional[Section]]:
        """What became of a section as a task's row keeps it, and where it is; (None, None) for none kept."""
        return (None, None) if kept is None else self.sections.find(json.loads(kept))

    def fingerprint(self, kept: Optional[str]) -> Optional[str]:
        """The hash of that section's text; None where it is not there."""
        section = self.find(kept)[1]
        return None if section is None else self.sections.fingerprint(section)


class _Documents:
    """The versions the changes of one call ask for, so that a long text is taken apart once and not for each task: the newest, and of the
    others the last `KEPT` asked for, since a call may name many."""
    KEPT = 4

    def __init__(self, conn, plan_id: str):
        self.conn, self.plan_id = conn, plan_id
        self.newest = _Document(conn, plan_id)
        self.others: Dict[int, _Document] = {}  # the one asked for last at the end

    def of(self, version: Optional[int]) -> _Document:
        """A version, the newest for None."""
        if version is None or version == self.newest.version:
            return self.newest
        document = self.others.pop(version, None) or _Document(self.conn, self.plan_id, version)
        self.others[version] = document
        if len(self.others) > self.KEPT:
            del self.others[next(iter(self.others))]
        return document


def _who(row, name: str) -> dict:
    return {key: row[f'{name}_{key}'] for key in ('at', 'by', 'session_id', 'run_id')}


def _done(row, document: _Document, found: Optional[str]) -> Optional[dict]:
    """What a task was done by, and what became of its section since, `found` being where that is now."""
    if row['done_had'] is None:
        return None
    became: Optional[str]
    if found is None:
        became = None
    elif row['done_had'] == NONE or row['done_section'] is None:
        became = NEVER
    elif found == FOUND:
        became = SAME if document.fingerprint(row['section']) == row['done_section'] else CHANGED
    else:
        became = found
    return {'version': row['done_version'], 'had': row['done_had'], 'section': became}


def _before(row) -> bool:
    """Whether the result is from before the task was opened again, reworded or given another section."""
    return bool(row['result_before']) or row['result_revision'] < max(row['text_revision'], row['section_revision'])


def _task(row, document: _Document) -> dict:
    found, section = document.find(row['section'])
    return {**{key: row[key] for key in ('number', 'text', 'revision', 'status', 'state', 'session_id', 'out_at')},
            'section': None if found is None else {
                'section': json.loads(row['section']), 'state': found,
                **({'name': section.name, 'tokens': section.tokens} if section is not None else {})},
            'result': None if row['result'] is None else {
                'text': row['result'], 'revision': row['result_revision'],
                'before': _before(row), **_who(row, 'result')},
            'done': _done(row, document, found), 'changed': _who(row, 'changed'), **_held(row)}


def _held(row) -> dict:
    """Who marked a task, the run that holds it, and how the last one ended, as `ProjectTaskDatabase.tasks` says."""
    return {'marked': _who(row, 'state'),
            'holder': None if row['holder'] is None else {
                'run_id': row['holder'], 'session_id': row['holder_session'], 'title': row['holder_title'], 'state': row['holder_state']},
            **({'last': None if row['last_state'] is None else {'run_id': row['run_id'], 'state': _ENDED[row['last_state']]}}
               if row['status'] == IN_PROGRESS and row['holder'] is None else {})}


def _plan(conn, plan_id: str) -> Any:
    row = conn.execute('SELECT id, name, finished_at, next_task FROM project_plans WHERE id=?', (plan_id,)).fetchone()
    if row is None:
        raise PlanGone(plan_id)
    return row


def _row(conn, plan_id: str, number: int) -> Any:
    row = conn.execute(f'{_READ} AND t.number=?', (plan_id, number)).fetchone()
    if row is None:
        raise TaskGone(number)
    return row


def one(conn, plan_id: str, number: int) -> dict:
    """In a caller's transaction: a task as `ProjectTaskDatabase.tasks` gives it, one taken out too. `TaskGone`."""
    return _task(_row(conn, plan_id, number), _Document(conn, plan_id))


def _set(conn, plan_id: str, number: int, columns: dict) -> None:
    conn.execute(f"UPDATE project_tasks SET {', '.join(f'{name}=?' for name in columns)} WHERE plan_id=? AND number=?",
                 (*columns.values(), plan_id, number))


def _fits(field: str, text: str, most: int, number: Optional[int] = None) -> str:
    size = len(text.strip())
    if size > most or not size and field == 'text':
        raise WordsRefused(field, size, most, number)
    return text.strip()


def _order(conn, plan_id: str) -> List[Tuple[int, bool]]:
    """The numbers of a plan's tasks in their places, and whether each is taken out."""
    return [(row[0], bool(row[1])) for row in conn.execute(
        'SELECT number, out_at IS NOT NULL FROM project_tasks WHERE plan_id=? ORDER BY place, number', (plan_id,))]


def _moved(conn, plan_id: str, number: int, after: Optional[int]) -> Optional[List[int]]:
    """The numbers in their places once the task stands right after another, or first with None; None where it does already. One taken out is
    passed over, but may be the one to stand after: it keeps its place."""
    order = _order(conn, plan_id)
    out = {each for each, gone in order if gone and each != number}
    others = [each for each, _gone in order if each != number]
    if after is not None and after not in others:
        raise BadChange(f'after: task {number} cannot stand after itself') if after == number else TaskGone(after)
    at = 0 if after is None else others.index(after) + 1
    made = [*others[:at], number, *others[at:]]
    return None if [each for each in made if each not in out] == [each for each, _gone in order if each not in out] else made


def _end(last: Dict[Optional[int], int], after: Optional[int]) -> Optional[int]:
    """The task the next one put after `after` is to stand after: the last of those that stand after it, and after these, by one call."""
    seen = set()
    while after in last and after not in seen:
        seen.add(after)
        after = last[after]
    return after


def _place(conn, plan_id: str, order: List[int]) -> None:
    conn.executemany('UPDATE project_tasks SET place=?1 WHERE plan_id=?2 AND number=?3 AND place<>?1',
                     [(place, plan_id, number) for place, number in enumerate(order)])


def _add(conn, plan_id: str, text: str, section: Optional[str], status: str, who: Who) -> int:
    """Put a task at the end of the list; its number."""
    number = _plan(conn, plan_id)['next_task']
    conn.execute('UPDATE project_plans SET next_task=? WHERE id=?', (number + 1, plan_id))
    place = conn.execute('SELECT coalesce(max(place), -1) + 1 FROM project_tasks WHERE plan_id=?', (plan_id,)).fetchone()[0]
    columns = {'plan_id': plan_id, 'number': number, 'place': place, 'text': _fits('text', text, TASK_CHARS), 'section': section, 'status': status,
               **who.under('state'), **who.under('changed')}
    conn.execute(f"INSERT INTO project_tasks({', '.join(columns)}) VALUES ({', '.join('?' * len(columns))})", tuple(columns.values()))
    return number


def _check_room(conn, plan_id: str) -> None:
    if conn.execute('SELECT count(*) FROM project_tasks WHERE plan_id=? AND out_at IS NULL', (plan_id,)).fetchone()[0] > MOST_TASKS:
        raise TooManyTasks(plan_id)


def _section(documents: _Documents, named: Optional[dict], old: Optional[str]) -> Optional[str]:
    """What keeps the section `named` (`{version, name}`, a name of that version's list; None for none), and `old` itself where that is the same."""
    if named is None:
        return None
    document = documents.of(named['version'])
    if document.row is None:
        raise VersionGone(named['version'])
    section = document.sections.named(named['name'])
    if section is None:
        raise BadChange(f'section: version {named["version"]} has no section {named["name"]!r}')
    if document.find(old)[1] == section:
        return old  # it may be kept in another form, from before another section was alike
    return json.dumps(document.sections.keep(section), ensure_ascii=False, separators=(',', ':'))


def _changed(conn, plan: Any, documents: _Documents, row: Any, given: dict, who: Who) -> bool:
    """Make one change of one task, but for its place, which is only looked at (`change`); whether it asks for anything that is not there already."""
    plan_id, number, agent = plan['id'], row['number'], who.by == AGENT
    text = _fits('text', given['text'], TASK_CHARS, number) if 'text' in given else row['text']
    result = (_fits('result', given['result'], RESULT_CHARS, number) or None) if 'result' in given else row['result']
    section = _section(documents, given['section'], row['section']) if 'section' in given else row['section']
    status = given.get('status', row['status'])
    reworded, elsewhere = text != row['text'], section != row['section']
    turned = 'out' in given and given['out'] != (row['out_at'] is not None)
    moved = 'after' in given and _moved(conn, plan_id, number, given['after']) is not None
    # An agent that marks a task in progress takes it, also one that is in progress already.
    begun = agent and given.get('status') == IN_PROGRESS
    taken = begun and row['holder'] != who.run_id
    marked = status != row['status']
    # The result there, given again for the task as it is now, or as this change makes it, is a new one.
    told = result != row['result'] or 'result' in given and result is not None and (
        _before(row) or reworded or elsewhere or marked and row['status'] == DONE)
    stated, edited = marked or taken or told, reworded or elsewhere or turned
    if not (stated or edited or moved):
        return False

    def task() -> dict:
        return _task(row, documents.newest)
    if agent and plan['finished_at'] is not None and (edited or moved or row['holder'] != who.run_id):
        raise PlanFinished(plan_id, plan['name'])
    if agent and stated and row['holder'] not in (None, who.run_id):
        raise TaskHeld(task())
    unseen = begun and 'revision' not in given and not (edited or moved or told)
    if not unseen:
        _check_known(given, 'revision', row, TaskChanged, task)
    if row['out_at'] is not None and not turned:
        raise TaskOut(task())
    if unseen and 'state' not in given:
        if row['status'] == DONE:
            raise TaskMarked(task())
    elif stated:
        _check_known(given, 'state', row, TaskMarked, task)

    columns = who.under('changed')
    if edited:
        revision = row['revision'] + 1
        columns.update({'text': text, 'section': section, 'revision': revision, **({'text_revision': revision} if reworded else {}),
                        **({'section_revision': revision} if elsewhere else {})})
        if turned:
            columns['out_at'] = who.at if given['out'] else None
    if stated:
        columns.update({'status': status, 'state': row['state'] + 1, **who.under('state')})
        if row['status'] == DONE and marked:
            columns['result_before'] = 1
        if taken:
            columns.update({'session_id': who.session_id, 'run_id': who.run_id})
        elif marked and status == IN_PROGRESS and row['holder'] is None:
            columns.update({'session_id': None, 'run_id': None})  # the person's own: no session has it back
        elif agent and marked and status == PENDING:
            columns['run_id'] = None  # given back
    if marked and status == DONE or told and result is not None:
        columns.update(_done_by(documents, given, section, who))
    if told:
        columns.update({'result': result, 'result_before': 0, 'result_revision': columns.get('revision', row['revision']), **who.under('result')}
                       if result is not None else {'result': None, 'result_before': 0, 'result_revision': None,
                                                   **dict.fromkeys(who.under('result'))})
    _set(conn, plan_id, number, columns)
    return True


def _check_known(given: dict, name: str, row: Any, newer: type, task: Any) -> None:
    """That a change was made from the task's newest `name`, its revision or its state; `newer`, with the `task`, where it was not."""
    known = given.get(name)
    if known is None or known > row[name]:
        raise BadChange(f'{name}: task {row["number"]} has ' + (f'no {name} {known}' if known is not None else 'one, and the change names none'))
    if known < row[name]:
        raise newer(task())


def _done_by(documents: _Documents, given: dict, section: Optional[str], who: Who) -> dict:
    """The columns that say what a task is done by: the person's is the newest version and all of the section, and an agent's caller says which
    version it was given (`version`, the newest without) and how much it had (`had`)."""
    if who.by == AGENT and given.get('had') not in HAD:
        raise BadChange('had: how much of the section the agent had is not said')
    version = given.get('version') if who.by == AGENT else None
    document = documents.of(version)
    if version is not None and document.row is None:
        raise VersionGone(version)
    return {'done_version': document.version, 'done_section': document.fingerprint(section), 'done_had': given['had'] if who.by == AGENT else ALL}


def follow(conn, plan_id: str, number: int, run_id: str, told: bool = True) -> None:
    """In a caller's transaction: have the run go by a task as it is now, its words, its section and whether it is done; `told`, whether its agent is given
    that with it, or knows it."""
    conn.execute(f'''INSERT INTO run_plan_tasks(run_id, plan_id, number, revision, text, section, done, told_revision, told_done)
        SELECT ?1, plan_id, number, revision, text, section, status='{DONE}', revision, status='{DONE}' FROM project_tasks WHERE plan_id=?2 AND number=?3
        ON CONFLICT(run_id, plan_id, number) DO UPDATE SET revision=excluded.revision, text=excluded.text, section=excluded.section, done=excluded.done
        {', told_revision=excluded.told_revision, told_done=excluded.told_done' if told else ''}''', (run_id, plan_id, number))


def _knows(conn, plan_id: str, row: Any, given: dict, run_id: str) -> bool:
    """Whether an agent's change of the task, as `row` had it before, shows that it knows the task as it was then: it took the task with it, or it was made from the newest revision
    and, where the task was done, from its newest state or by a run that goes by that. One made from an older revision was asked for of words that are no longer there, also where it changed
    nothing and so was not refused."""
    if given.get('status') == IN_PROGRESS and row['holder'] != run_id:
        return True
    return given.get('revision') == row['revision'] and (row['status'] != DONE or given.get('state') == row['state'] or conn.execute(
        'SELECT EXISTS(SELECT 1 FROM run_plan_tasks WHERE run_id=? AND plan_id=? AND number=? AND done=1)', (run_id, plan_id, row['number'])).fetchone()[0] == 1)


def _known(conn, plan_id: str, number: int, run_id: str) -> bool:
    """Whether the run holds the task, or keeps what it goes by of it (a review)."""
    return conn.execute('''SELECT EXISTS(SELECT 1 FROM project_tasks WHERE plan_id=?1 AND number=?2 AND run_id=?3)
        OR EXISTS(SELECT 1 FROM run_plan_tasks WHERE plan_id=?1 AND number=?2 AND run_id=?3)''', (plan_id, number, run_id)).fetchone()[0] == 1


def change(conn, plan_id: str, changes: Iterable[dict], who: Who, told: bool = True) -> Tuple[List[int], bool]:
    """`ProjectTaskDatabase.change`, in a caller's transaction, which is not to be kept where this raises; the numbers of the tasks named and
    made, in the order of `changes`, and whether anything was written. `told` is `follow`'s, of an agent's change."""
    changes = list(changes)
    if len(changes) > MOST_CHANGES:
        raise BadChange(f'changes: {len(changes)} are more than the {MOST_CHANGES} a call may have')
    plan, documents, written = _plan(conn, plan_id), _Documents(conn, plan_id), False
    named: set = set()
    numbers: List[int] = []
    if who.by == AGENT and who.run_id is None:
        raise BadChange('An agent changes a task in a run')
    last: Dict[Optional[int], int] = {}  # by a task, None for the first place, the last this call put after it, so that several stand in the call's order
    for given in changes:
        number = given.get('number')
        if 'after' in given and (number is None or given['after'] != number):
            given = {**given, 'after': _end(last, asked := given['after'])}
        if number is None:
            if who.by == AGENT and plan['finished_at'] is not None:
                raise PlanFinished(plan_id, plan['name'])
            number = _add(conn, plan_id, given['text'], _section(documents, given.get('section'), None), PENDING, who)
            written = True
        elif number in named:
            raise BadChange(f'number: task {number} is named twice')
        else:
            row = _row(conn, plan_id, number)
            written = _changed(conn, plan, documents, row, given, who) or written
            # A task taken by its number alone is gone by as it is now; one held already is known by naming its newest revision (`_knows`).
            if who.by == AGENT and who.run_id is not None and _knows(conn, plan_id, row, given, who.run_id) \
                    and _known(conn, plan_id, number, who.run_id):
                follow(conn, plan_id, number, who.run_id, told)
        named.add(number)
        numbers.append(number)
        if 'after' in given:
            order = _moved(conn, plan_id, number, given['after'])
            if order is not None:
                _place(conn, plan_id, order)
                last.pop(number, None)  # what this call put after it stays where it is as it is moved away itself
            last[asked] = number
    _check_room(conn, plan_id)
    if written:
        conn.execute('UPDATE project_plans SET updated_at=? WHERE id=?', (who.at, plan_id))
    return numbers, written


def may_hold(conn, plan_id: str, number: int, run_id: Optional[str], revision: Optional[int] = None) -> None:
    """In a caller's transaction: that a run may hold a task. `PlanGone`, `PlanFinished`, `TaskGone`, and with the task as it is `TaskHeld` by another run that is not finished,
    `TaskOut`, `TaskChanged` for a newer revision than `revision`, where that is given, and `TaskDone`."""
    plan, row = _plan(conn, plan_id), _row(conn, plan_id, number)
    if plan['finished_at'] is not None:
        raise PlanFinished(plan_id, plan['name'])
    for refused, why in ((row['holder'] not in (None, run_id), TaskHeld), (row['out_at'] is not None, TaskOut),
                         (revision is not None and revision < row['revision'], TaskChanged), (row['status'] == DONE, TaskDone)):
        if refused:
            raise why(_task(row, _Document(conn, plan_id)))


def hold(conn, plan_id: str, number: int, session_id: str, run_id: str, revision: Optional[int] = None) -> None:
    """In a caller's transaction, in which the run's row is there: have the run hold a task, which is otherwise as it was, neither marked nor
    with another state. What `may_hold` refuses: nothing is written."""
    may_hold(conn, plan_id, number, run_id, revision)
    _set(conn, plan_id, number, {'session_id': session_id, 'run_id': run_id})
    follow(conn, plan_id, number, run_id)


def hold_again(conn, plan_id: str, session_id: str, run_id: str) -> List[int]:
    """In a caller's transaction, in which the run's row is there: have the session's new run hold the tasks of the plan the session took last
    and that are still in progress, but none that another run that is not finished holds; their numbers, by their places. None of a finished
    plan, of which an agent takes no task, and none of a plan that is gone."""
    numbers = [row['number'] for row in conn.execute(
        f'''{_READ} AND t.session_id=? AND t.status='{IN_PROGRESS}' AND t.out_at IS NULL AND (r.id IS NULL OR r.id=?)
            AND (SELECT finished_at FROM project_plans WHERE id=t.plan_id) IS NULL ORDER BY t.place, t.number''',
        (plan_id, session_id, run_id)).fetchall()]
    for number in numbers:
        _set(conn, plan_id, number, {'run_id': run_id})
        follow(conn, plan_id, number, run_id)
    return numbers


def copy_steps(conn, plan_id: str, steps: Iterable[Tuple[str, str]], who: Who) -> None:
    """In a caller's transaction: make the steps of a session, each its text and a status of `STATUSES`, the tasks of a new plan, in their order. One
    that is done is done by nothing given. One in progress is the session's, which has it back with its next run. `TooManyTasks`, `WordsRefused`."""
    for text, status in steps:
        number = _add(conn, plan_id, text, None, status, who)
        if status == DONE:
            _set(conn, plan_id, number, {'done_had': NONE})
        elif status == IN_PROGRESS:
            _set(conn, plan_id, number, {'session_id': who.session_id})
    _check_room(conn, plan_id)


def counts(conn, plan_id: str) -> dict:
    """How many tasks of a plan are `done`, and how many there are (`count`), those taken out left out."""
    return dict(conn.execute('SELECT count(*) AS count, coalesce(sum(status=?), 0) AS done FROM project_tasks WHERE plan_id=? AND out_at IS NULL',
                             (DONE, plan_id)).fetchone())


def revisions(conn, plan_id: str) -> Dict[str, int]:
    """The revision of each task that is not taken out, by its number as JSON has one: what an approval keeps."""
    return {str(row[0]): row[1] for row in conn.execute(
        'SELECT number, revision FROM project_tasks WHERE plan_id=? AND out_at IS NULL ORDER BY number', (plan_id,))}


def _changed_since(conn, plan_id: str, approved: Dict[str, int]) -> Dict[str, List[int]]:
    """`ProjectTaskDatabase.changed_since`, in a caller's transaction."""
    found: Dict[str, List[int]] = {'added': [], 'out': [], 'reworded': [], 'elsewhere': []}
    for row in conn.execute('SELECT number, text_revision, section_revision, out_at FROM project_tasks WHERE plan_id=? ORDER BY number', (plan_id,)):
        was = approved.get(str(row['number']))
        if was is None:
            changed = {'added': row['out_at'] is None}
        elif row['out_at'] is not None:
            changed = {'out': True}
        else:
            changed = {'reworded': row['text_revision'] > was, 'elsewhere': row['section_revision'] > was}
        for name in (name for name, is_so in changed.items() if is_so):
            found[name].append(row['number'])
    return found


def since(conn, plan_id: str, approved: Dict[str, int]) -> dict:
    """How many tasks changed since an approval kept `revisions`, of each kind `ProjectTaskDatabase.changed_since` has."""
    return {name: len(numbers) for name, numbers in _changed_since(conn, plan_id, approved).items()}


def left_without(conn, plan_id: str, old: Optional[str], new: str) -> List[dict]:
    """The tasks not taken out whose section the text `old` has, None for none, and `new` has not: each its `number`, its `text`, the `section` as it is
    kept, and the `state` of that now, `GONE` or `LOST`; by their places."""
    rows = [] if old is None else conn.execute('SELECT number, text, section FROM project_tasks WHERE plan_id=? AND section IS NOT NULL '
                                               'AND out_at IS NULL ORDER BY place, number', (plan_id,)).fetchall()
    if old is None or not rows:
        return []
    after = Sections(new)
    left = [{'number': row['number'], 'text': row['text'], 'section': kept, 'state': after.find(kept)[0]}
            for row in rows for kept in (json.loads(row['section']),)]
    left = [each for each in left if each['state'] != FOUND]
    before = Sections(old if left else '')
    return [each for each in left if before.find(each['section'])[0] == FOUND]


class ProjectTaskDatabase(Repository):
    """The table `project_tasks`."""

    def tasks(self, plan_id: str, out: bool = False) -> List[dict]:
        """A plan's tasks in their places, those taken out alone with `out`: each its `number`, `text`, `revision`, `status` and `state`; its `section`, as it is
        kept (`section`), with its `state` in the newest version, and its `name` and `tokens` where it is found, None for none; its `result`, with whose it is, the
        `revision` it was written for and whether it is from `before`, None for none; what it was `done` by, None for nothing: the `version`, how much was `had`, and
        what became of the `section` since: `SAME`, `CHANGED`, `GONE`, `LOST`, `NEVER` for one never given, or None for a task that has none; who `marked` it last,
        which made its state, and who `changed` it last in any way, each `at`, `by`, `session_id` and `run_id`; the `session_id` that took it last; its `holder`, the
        run that is not finished and holds it, None for none: `run_id`, `session_id`, the session's `title`, and its `state` as `session_states` has it; when it
        was taken out (`out_at`); and, of a task in progress with no holder alone, `last`, how the run that held it last ended, `{run_id, state}`, the state one of `RUN_FAILED`,
        `RUN_STOPPED` and `RUN_FINISHED`, None where no run did or that is deleted."""
        return self._read(plan_id, out)[0]

    def both(self, plan_id: str) -> Tuple[List[dict], List[dict]]:
        """The tasks of a plan and those taken out, each as `tasks` gives them, of one reading of the document."""
        tasks, out = self._read(plan_id, False, True)
        return tasks, out

    def next_of(self, plan_ids: Iterable[str], most: int) -> Dict[str, Tuple[List[dict], int]]:
        """Of each of these plans, (`most` of its tasks that are not done at most, how many more there are): those a run holds first, then those in progress that none holds, then those still to do,
        each by its place. Each its `number`, `text`, `status` and `session_id`, and `marked`, `holder` and `last` as `tasks` gives them. No document is read: a task's section is not said."""
        asked = json.dumps(list(plan_ids))
        found: Dict[str, Tuple[List[dict], int]] = {plan_id: ([], 0) for plan_id in json.loads(asked)}
        with self._get_conn() as conn:
            for row in conn.execute(_NEXT, (asked, most)):
                tasks = found[row['plan_id']][0]
                tasks.append({**{key: row[key] for key in ('number', 'text', 'status', 'session_id')}, **_held(row)})
                found[row['plan_id']] = tasks, row['remaining'] - len(tasks)
        return found

    def changed_since(self, plan_id: str, approved: Dict[str, int]) -> Dict[str, List[int]]:
        """Which tasks changed since an approval that kept these revisions, by their numbers: `added`, `out`, taken out, `reworded`, and `elsewhere`, given another section. One added and taken
        out again is none, and one both reworded and given another section is each."""
        with self._get_conn() as conn:
            return _changed_since(conn, plan_id, approved)

    def reading(self, plan_id: str, version: Optional[int] = None) -> Reading:
        """A version of the plan's document, the newest without `version`, taken apart, and every task as it stands beside it, of one state of
        the plan. `PlanGone`; `VersionGone` for a version that is not kept."""
        with self._get_conn() as conn:
            began = not conn.in_transaction
            if began:
                conn.execute('BEGIN')
            _plan(conn, plan_id)
            document = _Document(conn, plan_id, version)
            if version is not None and document.row is None:
                raise VersionGone(version)
            rows = conn.execute(f'{_READ} ORDER BY t.place, t.number', (plan_id,)).fetchall()
            found = Reading([_task(row, document) for row in rows if row['out_at'] is None], [_task(row, document) for row in rows if row['out_at'] is not None],
                            {row['number']: row['place'] for row in rows}, document.version, document.sections)
            if began:
                conn.rollback()
        return found

    def _read(self, plan_id: str, *which: bool) -> List[List[dict]]:
        with self._get_conn() as conn:
            began = not conn.in_transaction
            if began:
                conn.execute('BEGIN')  # one state of the tasks and of the document
            document = _Document(conn, plan_id)
            found = [[_task(row, document) for row in conn.execute(
                f"{_READ} AND t.out_at IS {'NOT ' if out else ''}NULL ORDER BY t.place, t.number", (plan_id,)).fetchall()] for out in which]
            if began:
                conn.rollback()
        return found

    def change(self, plan_id: str, changes: Iterable[dict], by: str = PERSON, session_id: Optional[str] = None, run_id: Optional[str] = None,
               at: Optional[float] = None) -> Tuple[List[dict], bool]:
        """Make one or more changes in one transaction, all of them or none; (the tasks they name and make, in their order, as `tasks` gives them, whether
        anything was written). An agent's are made with its `session_id` and `run_id`. Each change is of one task:

        - without `number` a new one: its `text`, and where given its `section` and its place (`after`), else at the end;
        - of the task `number`, from its `revision`, one or more of `text`, `section`, `after`, `out` (whether it is taken out), and, from its `state` too,
          `status` and `result` ('' for none). A task is named once in a call.

        `section` is `{version, name}`, a section by its name in a version, or None for none; `after` the number of the task it is to stand right after, or None
        for first. Several put after one stand in the order of the call, each after what the call put after the one before it, and a task that is itself moved to another
        place leaves them where they are. A call has at most `MOST_CHANGES`. For a mark done or a result of an agent's, `had` says how much it had of the task's section, and `version` of
        which version, the newest without. An agent may take a task it was never shown, by `number` and `status` alone, but none that is done: that is
        on purpose, and a caller that knows the `revision` the run was last shown passes it.

        `PlanGone`, `TaskGone`, `TaskChanged`, `TaskOut`, `TaskMarked`, `TooManyTasks`, `WordsRefused`, `VersionGone` and `BadChange`; and of an agent's `TaskHeld`, for a
        mark or a result while another run holds the task, and `PlanFinished`, for all but a mark or a result of a task its own run holds."""
        with self._get_conn() as conn:
            conn.execute('BEGIN IMMEDIATE')
            numbers, written = change(conn, plan_id, changes, Who(by, session_id, run_id, time.time() if at is None else at))
            document = _Document(conn, plan_id)
            made = [_task(_row(conn, plan_id, number), document) for number in numbers]
            conn.commit()
        return made, written


__all__ = ['AGENT', 'ALL', 'BadChange', 'CHANGED', 'COPIED', 'DONE', 'HAD', 'HOLDS', 'IN_PROGRESS', 'MIGRATION', 'MOST_CHANGES', 'MOST_TASKS', 'NEVER', 'NONE', 'PART', 'PENDING',
           'PERSON', 'ProjectTaskDatabase', 'RESULT_CHARS', 'SAME', 'STATUSES', 'TASK_CHARS', 'TaskChanged', 'TaskDone', 'TaskGone', 'TaskHeld',
           'TaskMarked', 'TaskOut', 'TaskRefused', 'TooManyTasks', 'Who', 'WordsRefused', 'change', 'copy_steps', 'counts', 'follow', 'hold', 'hold_again',
           'left_without', 'one', 'revisions', 'since']
