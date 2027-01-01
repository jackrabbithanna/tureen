"""What a run on a project's plan is for, and the tasks it goes by, through its life (step 25, WP-465): kept as it is stored, looked at as it begins and
as the person answers what it asks. No widgets, and nothing of the engine's inside. Which plan a session works on and what for is
`project_store`'s (`Work`), and the hold on a task `project_task_store`'s.

**A run keeps** the plan, the purpose and the task its session had as it was stored (`runs.plan_id`, `plan_purpose`, `plan_task`), and for a review whether it may change
files (`plan_may_change`), whatever becomes of the session; a
compact keeps the plan alone. Of each task it holds, and of the one it reviews, it keeps what it goes by (`run_plan_tasks`): the words, the section and whether it was
done, at a `revision`. `told_revision` and `told_done` are those its agent was last given, which a person's yes leaves as they are: where they are behind, the agent is still to
be told.

**A task is news to a run** (`news`) where it was reworded or given another section, marked done or taken out since what the run goes by, by anybody but the run's
own agent. One moved, held or marked in progress is none, nor one with a higher revision and the same words and section: reworded and put back as it was, or taken out and brought back.

**As a run is stored** (`start`), one that is to do a task holds it, or is not stored: the refusal is `project_task_store.hold`'s, `was` in it being the words
the send went by where they are known. A review holds nothing, and is refused only where its task was taken out. A run for anything but a review has back what its session had
in progress.

**A later message in a session whose task is done** is let through where a run of the session began to work on that task (`run_plan_tasks.began`), whoever marked it
done: that run is for the plan as a whole and holds nothing, neither the task nor what else its session had in progress. What the next run of a session is for, or why it would be
refused, is one rule, `_next`, which a tab asks too (`next_of`). Such a run keeps the task as it is, done, with `told_done`
behind until its agent is told (`done_task`, `done_task_told`). The session stays for the task.

**As a run's agent is given** a task of the run's as it is now, by a tool's result, by a refusal or as news (`watched`, `agent.project_news`), the run goes by that
(`PlanWorkDatabase.given`): once the agent has answered the request that held it, so that a call it made before it knew is still asked about.

**As a run begins** (`PlanWorkDatabase.begin`), its own task is looked at once more, and marked in progress in the same transaction where it begins, which is kept too.

**As an answer lets a call change something** (`agree`), each of its tasks is looked at in the transaction that stores the answer: news the person was not shown
refuses it (`TaskNews`), and else the run goes by the tasks as they are now. A form that an outside server puts to the person in the middle of its call is taken as it is: the call
has begun, by a yes that was looked at, and accepting the form is no Allow.

Callers write on the writer thread, which writes every run's start too."""
import json
import time
from typing import Any, Iterable, Iterator, List, NamedTuple, Optional, Tuple

from .engine.events import CUSTOM, PROJECT_NOTE, TOOL_CALL_RESULT, TUREEN
from .engine.records import OPEN
from .project_store import AUTOMATIC, DO_TASK, ON_PLAN, REVIEW, SECTIONS, WHOLE, PlanFinished, ProjectError, Work, reviewed, work_of
from .project_task_store import AGENT, DONE, IN_PROGRESS, TaskDone, TaskOut, TaskRefused, Who, change, follow, hold, hold_again, may_hold, one
from .store_common import Repository
from .tools.plan_looks import of_diagram
from .tools.types import PLAN_GIVEN

# Version 67. A draft's `plan_task_was` is `{text, section}` as JSON, the words of the revision it was opened at.
_PURPOSE = """plan_purpose TEXT NOT NULL DEFAULT 'plan' CHECK(plan_purpose IN ('plan', 'task', 'review'))"""
MIGRATION = f'''
ALTER TABLE sessions ADD COLUMN {_PURPOSE};
ALTER TABLE sessions ADD COLUMN plan_task INTEGER;
ALTER TABLE drafts ADD COLUMN {_PURPOSE};
ALTER TABLE drafts ADD COLUMN plan_task INTEGER;
ALTER TABLE drafts ADD COLUMN plan_task_revision INTEGER;
ALTER TABLE drafts ADD COLUMN plan_task_was TEXT;
ALTER TABLE runs ADD COLUMN {_PURPOSE};
ALTER TABLE runs ADD COLUMN plan_task INTEGER;
CREATE TABLE run_plan_tasks(
    run_id TEXT NOT NULL REFERENCES runs(id) ON DELETE CASCADE,
    plan_id TEXT NOT NULL,
    number INTEGER NOT NULL,
    revision INTEGER NOT NULL,
    text TEXT NOT NULL,
    section TEXT,
    done INTEGER NOT NULL,
    told_revision INTEGER NOT NULL,
    told_done INTEGER NOT NULL,
    PRIMARY KEY(run_id, plan_id, number),
    FOREIGN KEY(plan_id, number) REFERENCES project_tasks(plan_id, number) ON DELETE CASCADE) WITHOUT ROWID;
CREATE INDEX run_plan_tasks_of_task ON run_plan_tasks(plan_id, number);
'''
# Version 68: whether the run began to work on the task, which it was to do; of the runs there are that is not known, and none counts as having.
BEGAN_MIGRATION = 'ALTER TABLE run_plan_tasks ADD COLUMN began INTEGER NOT NULL DEFAULT 0;'
# Version 69: whether the person lets a review change files (May Change Files), which nothing there is was asked about. It says something of a review alone (`project_store.Work`).
MAY_CHANGE_MIGRATION = '\n'.join(f'ALTER TABLE {table} ADD COLUMN plan_may_change INTEGER NOT NULL DEFAULT 0 CHECK(plan_may_change IN (0, 1));'
                                 for table in ('sessions', 'drafts', 'runs'))
# Version 70: how the plan a run works on is sent to its agent (**Is Sent**), as its session had it when the run was stored; of the runs there are, as when nobody chose.
SENT_MIGRATION = f"ALTER TABLE runs ADD COLUMN plan_sent TEXT NOT NULL DEFAULT '{AUTOMATIC}' CHECK(plan_sent IN ('{AUTOMATIC}', '{WHOLE}', '{SECTIONS}'));"
# Of the run ?1: each task it holds, and the one it reviews, as it is now and as the run goes by it.
_BOTH = f'''SELECT k.plan_id, k.number, k.revision AS was_revision, k.text AS was_text, k.section AS was_section, k.done AS was_done,
        k.told_revision, k.told_done,
        t.revision, t.text, t.section, t.status='{DONE}' AS done, t.out_at IS NOT NULL AS out, t.state, t.run_id IS k.run_id AS held
    FROM run_plan_tasks k JOIN project_tasks t ON t.plan_id=k.plan_id AND t.number=k.number JOIN runs r ON r.id=k.run_id
    WHERE k.run_id=?1 AND (t.run_id=k.run_id OR r.plan_purpose='{REVIEW}' AND r.plan_id=k.plan_id AND r.plan_task=k.number)
    ORDER BY t.place, t.number'''
# What a result of the tool that reads plans says it gave (`tools.project_plans`), in the log. The text is looked at before it is taken apart, so that
# a run's many other results cost no more than their reading.
_GIVEN = f'$.metadata."{TUREEN}".facts.{PLAN_GIVEN}'
# What the note of a plan says it gave, which its run was given as it began (`events.PROJECT_NOTE`).
_NOTED = f'$.value.{PLAN_GIVEN}'
_IN_USE = '\n    UNION '.join(f'''SELECT DISTINCT json_extract(e.event, '{given}.version')
    FROM runs r JOIN run_events e ON e.session_id=r.session_id AND e.ordinal=r.ordinal
    WHERE r.state IN {OPEN} AND r.project_id=(SELECT project_id FROM project_plans WHERE id=?1) AND e.type='{kind}'
        AND instr(e.event, '"{PLAN_GIVEN}"') AND json_extract(e.event, '{given}.plan')=?1 AND json_extract(e.event, '{given}.version') IS NOT NULL'''
                         for kind, given in ((TOOL_CALL_RESULT, _GIVEN), (CUSTOM, _NOTED)))
# The same of a named diagram of a project (WP-468), by the name its versions are given under (`tools.plan_looks.of_diagram`), ?1, and its id, ?2. A note gives none.
_DIAGRAM_IN_USE = f'''SELECT DISTINCT json_extract(e.event, '{_GIVEN}.version')
    FROM runs r JOIN run_events e ON e.session_id=r.session_id AND e.ordinal=r.ordinal
    WHERE r.state IN {OPEN} AND r.project_id=(SELECT project_id FROM project_diagrams WHERE id=?2) AND e.type='{TOOL_CALL_RESULT}'
        AND instr(e.event, '"{PLAN_GIVEN}"') AND json_extract(e.event, '{_GIVEN}.plan')=?1 AND json_extract(e.event, '{_GIVEN}.version') IS NOT NULL'''
# What becomes of a run as it begins: it begins, it asks first, or it ends, its task being done, taken out or of a finished plan.
BEGINS, ASKS, ENDED_DONE, ENDED_OUT, ENDED_FINISHED = 'begins', 'asks', 'done', 'out', 'finished'


class TaskNews(ProjectError):
    """An answer lets a call change something, and the run's tasks changed since: `tasks`, as `news` gives them."""

    def __init__(self, tasks: List[dict]):
        super().__init__([task['number'] for task in tasks])
        self.tasks = tasks


class Begun(NamedTuple):
    """What the look at a run that is to begin found: `outcome`, one of the above; its `task` as `news` gives one, None where nothing of it is to be said;
    and the `plan_id` of a task that was marked in progress now, None for none."""
    outcome: str
    task: Optional[dict] = None
    plan_id: Optional[str] = None


class Next(NamedTuple):
    """What a session's next run is for: its `work`; why that run would be `refused`, None where it would be made; whether the task the session works on is `done` and was this
    session's, so that the run is for the plan as a whole; and that `task`, as `project_task_store.one` gives it, None for none (`next_of` alone says it)."""
    work: Work
    refused: Optional[ProjectError] = None
    done: bool = False
    task: Optional[dict] = None


def _section(kept: Optional[str]) -> Optional[str]:
    """A section as a person reads which it is: its heading's words behind those above; None for none."""
    if kept is None:
        return None
    found = json.loads(kept)
    return ' > '.join([*found['above'], found['words']])


def _heading(kept: Optional[str]) -> Optional[dict]:
    return None if kept is None else json.loads(kept)


def _reworded(row: Any) -> bool:
    return row['revision'] > row['was_revision'] and (row['text'], row['section']) != (row['was_text'], row['was_section'])


def _is_news(row: Any) -> bool:
    return bool(row['out'] and row['revision'] > row['was_revision'] or row['done'] and not row['was_done'] or _reworded(row))


def _news(row: Any) -> dict:
    return {**{key: row[key] for key in ('plan_id', 'number', 'revision')}, 'done': bool(row['done']), 'out': bool(row['out']), 'reworded': _reworded(row),
            'was': {'revision': row['was_revision'], 'text': row['was_text'], 'section': _section(row['was_section'])},
            'now': {'revision': row['revision'], 'text': row['text'], 'section': _section(row['section'])}}


def news(conn, run_id: str) -> List[dict]:
    """What the run is to be asked about of its tasks, by their places: each its `plan_id`, `number` and `revision`, whether it is `done`, taken `out` and `reworded`, and
    the words and the section it `was` gone by and has `now`, each with its `revision`."""
    return [_news(row) for row in conn.execute(_BOTH, (run_id,)).fetchall() if _is_news(row)]


def seen(task: dict) -> tuple:
    """What a person's yes to a task as `news` gives one is for."""
    return task['plan_id'], task['number'], task['revision'], task['done'], task['out']


def agree(conn, run_id: str, agreed: Iterable[tuple], told: bool = False) -> None:
    """In the transaction that stores an answer: `TaskNews` where there is news of the run's tasks that is not among what was `agreed` to (`seen`); else the run goes by
    each as it is now. `told`, whether the run's first agent is given that with the answer."""
    found, agreed = news(conn, run_id), set(agreed)
    if any(seen(task) not in agreed for task in found):
        raise TaskNews(found)
    for row in conn.execute(_BOTH, (run_id,)).fetchall():
        if row['revision'] > row['was_revision'] or row['done'] != row['was_done']:
            follow(conn, row['plan_id'], row['number'], run_id, told and any(task['number'] == row['number'] for task in found))


def _behind(conn, run_id: str, looks: Any) -> List[tuple]:
    return [(row['plan_id'], row['number']) for row in conn.execute(_BOTH, (run_id,)).fetchall()
            if (row['revision'], row['done'], row['revision'], row['done']) != (row['was_revision'], row['was_done'], row['told_revision'], row['told_done'])
            and looks.words(row['plan_id'], row['number'], row['revision']) and looks.state(row['plan_id'], row['number']) == row['state']]


def _sent_by(conn, run_id: str, session_id: str, plan_id: str, number: int, revision: Optional[int], was: Optional[str]) -> tuple:
    """(the revision a send goes by, None where that is not known; its (text, section), None where they are not). The caller's `revision` with the words `was`, as a draft keeps
    them, or else what the session's last run that kept the task went by."""
    last = conn.execute('''SELECT k.revision, k.text, k.section FROM runs r JOIN run_plan_tasks k ON k.run_id=r.id AND k.plan_id=?2 AND k.number=?3
        WHERE r.session_id=?1 AND r.id<>?4 ORDER BY r.ordinal DESC LIMIT 1''', (session_id, plan_id, number, run_id)).fetchone()
    if revision is None:
        return (None, None) if last is None else (last['revision'], (last['text'], last['section']))
    if was is not None:
        kept = json.loads(was)
        return revision, (kept['text'], kept['section'])
    return revision, (last['text'], last['section']) if last is not None and last['revision'] == revision else None


def _began(conn, session_id: str, plan_id: str, number: int) -> bool:
    """Whether a run of the session began to work on the task."""
    return conn.execute('''SELECT EXISTS(SELECT 1 FROM runs r JOIN run_plan_tasks k ON k.run_id=r.id
        WHERE r.session_id=? AND k.plan_id=? AND k.number=? AND k.began=1)''', (session_id, plan_id, number)).fetchone()[0] == 1


def _next(conn, session_id: Optional[str], plan_id: str, work: Work, run_id: Optional[str], revision: Optional[int] = None, task: Optional[dict] = None) -> Next:
    """`Next` of a run of the session that is to be stored, `run_id` where its row is there; `revision`, what the task it is to do was sent for as, None for as it is now; `task`, the one it
    works on where that was read already, which takes the plan's document apart."""
    if work.task is None:
        return Next(work)
    if work.purpose == REVIEW:
        task = task or one(conn, plan_id, work.task)
        return Next(work, TaskOut(task) if task['out_at'] is not None else None)
    try:
        may_hold(conn, plan_id, work.task, run_id, revision)
    except (PlanFinished, TaskRefused) as exc:
        if isinstance(exc, TaskDone) and session_id is not None and _began(conn, session_id, plan_id, work.task):
            return Next(Work(), done=True)
        return Next(work, exc)
    return Next(work)


def next_of(conn, row: Any) -> Optional[Next]:
    """What the next run of a session is for, by its `row`, were it stored now and sent for with the task as it is; None for a session on no plan. Its columns go on naming a task that
    is done. A run of the session's own that is not finished yet, and holds the task, is no reason against it: the next comes after that."""
    if row['plan_id'] is None:
        return None
    work = work_of(row)
    task = one(conn, row['plan_id'], work.task) if work.task is not None else None
    holder = task['holder'] if task is not None else None
    return _next(conn, row['id'], row['plan_id'], work, holder['run_id'] if holder is not None and holder['session_id'] == row['id'] else None, task=task)._replace(task=task)


def start(conn, run_id: str, session_id: str, revision: Optional[int] = None, was: Optional[str] = None) -> None:
    """In the transaction that stores a run, once its row is there: have it hold the task it is to do, sent for as it was at `revision`, whose words are `was` (`_sent_by`), and what
    its session had in progress; or keep the one it reviews. Where its task is done and a run of the session began to work on it, the run is made one for the plan that holds nothing (`_next`). Nothing for a run on no plan. What that refuses, `was` in it, `{text, section}`, None where not known: the
    transaction is not to be kept."""
    run = conn.execute('SELECT plan_id, plan_purpose, plan_task, plan_may_change FROM runs WHERE id=?', (run_id,)).fetchone()
    plan_id, work = run['plan_id'], work_of(run)
    if plan_id is None:
        return
    known, words = None, None
    if work.purpose == DO_TASK and work.task is not None:
        known, words = _sent_by(conn, run_id, session_id, plan_id, work.task, revision, was)
        row = conn.execute('SELECT revision, text, section FROM project_tasks WHERE plan_id=? AND number=?', (plan_id, work.task)).fetchone()
        if row is not None and words == (row['text'], row['section']):
            known = row['revision']  # taken out and brought back since, or as it was again
    found = _next(conn, session_id, plan_id, work, run_id, known)
    if found.refused is not None:
        if isinstance(found.refused, TaskRefused):
            found.refused.was = None if words is None else {'revision': known, 'text': words[0], 'section': _section(words[1])}
        raise found.refused
    if work.task is not None and found.done:
        conn.execute('UPDATE runs SET plan_purpose=?, plan_task=NULL, plan_may_change=0 WHERE id=?', (ON_PLAN, run_id))
        follow(conn, plan_id, work.task, run_id)
        conn.execute('UPDATE run_plan_tasks SET told_done=0 WHERE run_id=? AND plan_id=? AND number=?', (run_id, plan_id, work.task))
        return
    if work.purpose == REVIEW and work.task is not None:
        follow(conn, plan_id, work.task, run_id)
        return
    if work.purpose == DO_TASK and work.task is not None:
        hold(conn, plan_id, work.task, session_id, run_id, known)
    hold_again(conn, plan_id, session_id, run_id)


def words_at(conn, plan_id: str, number: int, revision: int) -> Optional[str]:
    """The words and the section of a task as a draft keeps them, where `revision` is its newest; else None."""
    row = conn.execute('SELECT text, section FROM project_tasks WHERE plan_id=? AND number=? AND revision=?', (plan_id, number, revision)).fetchone()
    return None if row is None else json.dumps(dict(row), ensure_ascii=False)


class PlanWorkDatabase(Repository):
    """The table `run_plan_tasks`, and what a run is for."""

    def begin(self, run_id: str, agreed: Optional[int] = None, at: Optional[float] = None) -> Begun:
        """Look at the task a run is for as it begins, and where it does, mark one it is to do in progress, both in one transaction. `agreed` is the revision the person said yes to as
        this look's question was answered. A run on the plan as a whole begins, and so does one on no plan."""
        with self._get_conn() as conn:
            conn.execute('BEGIN IMMEDIATE')
            run = conn.execute(f'''SELECT r.session_id, r.plan_id, r.plan_purpose, r.plan_task, r.plan_may_change, p.finished_at FROM runs r JOIN project_plans p ON p.id=r.plan_id
                WHERE r.id=? AND r.state IN {OPEN}''', (run_id,)).fetchone()
            if run is None:
                return Begun(BEGINS)  # on no plan, or stopped since
            work, marked = work_of(run), None
            rows = conn.execute(_BOTH, (run_id,)).fetchall()
            own = next((row for row in rows if (row['plan_id'], row['number']) == (run['plan_id'], work.task)), None)
            if own is not None:
                does = work.purpose == DO_TASK
                for ends, why in ((own['out'], ENDED_OUT), (does and own['done'], ENDED_DONE), (does and run['finished_at'] is not None, ENDED_FINISHED)):
                    if ends:
                        return Begun(why, _news(own))
                if _reworded(own) and own['revision'] != agreed:
                    return Begun(ASKS, _news(own))
                if does:
                    _numbers, written = change(conn, run['plan_id'], [{'number': work.task, 'revision': own['revision'], 'state': own['state'], 'status': IN_PROGRESS}],
                                               Who(AGENT, run['session_id'], run_id, time.time() if at is None else at), told=False)
                    marked = run['plan_id'] if written else None
            for row in rows:
                follow(conn, row['plan_id'], row['number'], run_id, told=False)
            if own is not None and work.purpose == DO_TASK:
                conn.execute('UPDATE run_plan_tasks SET began=1 WHERE run_id=? AND plan_id=? AND number=?', (run_id, run['plan_id'], work.task))
            conn.commit()
        return Begun(BEGINS, plan_id=marked)

    def behind(self, run_id: str, looks: Any) -> List[tuple]:
        """(the plan's id, the number) of each task the run holds or reviews that its agent was given as it is now, all of its words at the newest revision and the newest state (`looks`,
        `tools.plan_looks.PlanLooks`), while the run goes by it as it was."""
        with self._get_conn() as conn:
            return _behind(conn, run_id, looks)

    def given(self, run_id: str, looks: Any) -> None:
        """Have the run go by those tasks as they are now, each still as it was given."""
        with self._get_conn() as conn:
            conn.execute('BEGIN IMMEDIATE')
            for plan_id, number in _behind(conn, run_id, looks):
                follow(conn, plan_id, number, run_id)
            conn.commit()

    def news(self, run_id: str) -> List[dict]:
        """`news`, read by itself."""
        with self._get_conn() as conn:
            return news(conn, run_id)

    def watched(self, run_id: str) -> Tuple[List[dict], Optional[int]]:
        """What an agent at work may be told news of (`agent.project_news`): each task of the run's own plan that it holds or reviews, by their places, its `number`, `revision`, `state`,
        `text`, `section` as it is kept, `done` and `out` as they are now, `told_revision` and `told_done`, what the agent was last told, and `was`, the words and the section of that
        revision, None where they are not known; and the newest version of that plan's document, None for none. No text of a document is read."""
        with self._get_conn() as conn:
            plan_id = conn.execute('SELECT plan_id FROM runs WHERE id=?', (run_id,)).fetchone()[0]
            rows = conn.execute(_BOTH, (run_id,)).fetchall()
            newest = conn.execute('SELECT max(version) FROM project_plan_versions WHERE plan_id=?', (plan_id,)).fetchone()[0]
        return [{**{key: row[key] for key in ('number', 'revision', 'state', 'text', 'told_revision')}, 'section': _heading(row['section']),
                 **{key: bool(row[key]) for key in ('done', 'out', 'told_done')},
                 'was': (row['was_text'], _heading(row['was_section'])) if row['was_revision'] == row['told_revision'] else None}
                for row in rows if row['plan_id'] == plan_id], newest

    def kept(self, run_id: str) -> List[dict]:
        """What the run goes by of each task it holds or reviews, by their numbers: its `plan_id`, `number`, `revision`, `text`, `section` as a person reads it, `done`, and `told_revision`
        and `told_done`, which are behind where its agent is still to be told."""
        with self._get_conn() as conn:
            return [{**dict(row), 'section': _section(row['section']), 'done': bool(row['done']), 'told_done': bool(row['told_done'])} for row in conn.execute(
                '''SELECT plan_id, number, revision, text, section, done, told_revision, told_done FROM run_plan_tasks WHERE run_id=? ORDER BY plan_id, number''', (run_id,))]

    def done_task(self, run_id: str) -> Optional[dict]:
        """The task a run for the plan was sent for though it is done (`start`), where its agent is still to be told and it is done yet: its `number`, and the `plan`'s number
        and `name`; None for none."""
        with self._get_conn() as conn:
            row = conn.execute(f'''SELECT k.number, p.number AS plan, p.name FROM run_plan_tasks k JOIN runs r ON r.id=k.run_id AND r.plan_id=k.plan_id
                JOIN project_tasks t ON t.plan_id=k.plan_id AND t.number=k.number JOIN project_plans p ON p.id=k.plan_id
                WHERE k.run_id=? AND r.plan_purpose='{ON_PLAN}' AND k.done=1 AND k.told_done=0 AND t.status='{DONE}' AND t.run_id IS NOT k.run_id''', (run_id,)).fetchone()
        return None if row is None else dict(row)

    def done_task_told(self, run_id: str, number: int) -> None:
        """Keep that the run's agent was told that the task `number`, as `done_task` gave it, is done."""
        with self._get_conn() as conn:
            conn.execute('UPDATE run_plan_tasks SET told_done=1 WHERE run_id=? AND number=? AND done=1 AND plan_id=(SELECT plan_id FROM runs WHERE id=run_id)', (run_id, number))
            conn.commit()

    def of_run(self, run_id: str) -> Optional[dict]:
        """The plan a run works on (`plan_id`) with its `project_id`, and what it is for (`purpose`, `task`, `may_change`), and how it
        is sent to its agent (`sent`), all by its own row as it was stored; None for a run on none."""
        with self._get_conn() as conn:
            row = conn.execute('''SELECT r.plan_id, r.plan_purpose, r.plan_task, r.plan_may_change, r.plan_sent, p.project_id FROM runs r JOIN project_plans p ON p.id=r.plan_id
                WHERE r.id=?''', (run_id,)).fetchone()
        return None if row is None else {'plan_id': row['plan_id'], 'project_id': row['project_id'], 'sent': row['plan_sent'], **work_of(row)._asdict()}

    def review(self, run_id: str) -> Optional[Work]:
        """What a run reviews, by its own row as it was stored, whatever its session says by now; None for a run that reviews no task."""
        with self._get_conn() as conn:
            row = conn.execute('SELECT plan_id, plan_purpose, plan_task, plan_may_change FROM runs WHERE id=?', (run_id,)).fetchone()
        return None if row is None else reviewed(row)

    def in_use(self, plan_id: str) -> Iterator[int]:
        """The versions of a plan's document that runs which are not finished have read of it or were given as they began, one that waits for the person among them: what whoever writes
        a version names as `keep` (`project_plan_store.write`). Read from those runs' logs as it is gone through, so in the write's own transaction, and
        only where the write would remove a version."""
        with self._get_conn() as conn:
            found = [row[0] for row in conn.execute(_IN_USE, (plan_id,))]
        yield from found

    def diagram_in_use(self, diagram_id: str) -> Iterator[int]:
        """The same of the versions of a project's named diagram, for `project_diagram_store`'s `write` and `remove`: those runs which are not finished have read or written."""
        with self._get_conn() as conn:
            found = [row[0] for row in conn.execute(_DIAGRAM_IN_USE, (of_diagram(diagram_id), diagram_id))]
        yield from found

    def was_given(self, session_id: str, plan_id: str) -> bool:
        """Whether a run of the session was given a note of the plan (`events.PROJECT_NOTE`). The text is looked at before it is taken apart, as in `in_use`."""
        with self._get_conn() as conn:
            return conn.execute('''SELECT 1 FROM run_events WHERE session_id=? AND type=? AND instr(event, ?) AND json_extract(event, '$.name')=?
                AND json_extract(event, '$.value.planId')=? LIMIT 1''', (session_id, CUSTOM, plan_id, PROJECT_NOTE, plan_id)).fetchone() is not None

    def held(self, run_id: str) -> List[tuple]:
        """(the project's id, the plan's) of each plan of which the run took a task last, whether it is finished or not."""
        with self._get_conn() as conn:
            return [tuple(row) for row in conn.execute('''SELECT DISTINCT p.project_id, p.id FROM project_tasks t JOIN project_plans p ON p.id=t.plan_id
                WHERE t.run_id=?''', (run_id,))]


__all__ = ['ASKS', 'BEGAN_MIGRATION', 'BEGINS', 'Begun', 'ENDED_DONE', 'ENDED_FINISHED', 'ENDED_OUT', 'MAY_CHANGE_MIGRATION', 'MIGRATION', 'Next', 'PlanWorkDatabase', 'SENT_MIGRATION', 'TaskNews', 'agree', 'news', 'next_of', 'seen',
           'start', 'words_at']
