"""The state of a session (step 23, WP-435), worked out from its newest run each time it is asked for and kept nowhere, so that
no two places can say two things of it. No widgets, and nothing of the engine.

    its newest run                                          the session (`names.SESSION_STATES`)
    waits for an answer, an approval or a result            waiting
    waits after the person's own pause alone                paused
    at work, an answered one that waits for a worker too    working
    taken and not begun, for as many work as may at once    queued
    failed, or was refused before it began                  failed, until it is read
    completed, whatever ended it                            finished, until it is read
    stopped, or there is none                               none

A pause is the person's own where its interrupt (`events.PAUSED`) has no options; a model conversation whose turn failed asks with
the same reason and the option to retry the turn, and waits.

A run cut off by the daemon's end is a failed one: the next start closes it so (`RunDatabase.close_interrupted`). A compact made
between runs (`records.COMPACT`) counts while it is not finished; once it has ended, the run before it says the state.

**Read** (`sessions.seen_at`): when the session's tab was last in view with its newest run ended. A run that ended later than
that is not read. A session's row says null until then; the upgrade to version 58 set the time of the upgrade in every row
there was, so that each counts as read, but one whose run the start after the upgrade closes: it fails later than that.

A session has one run at most that is not finished, and it is the newest (`runs_one_open`).

The times compared are the wall clock's: where it was set back after `seen_at` was written, a run that ends before that time by it
is taken for read."""
import json
import time
from typing import Any, Dict, Iterable, List, Optional, Sequence

from .engine import names
from .engine.events import PAUSED, TUREEN
from .engine.records import COMPACT, COMPLETED, FAILED, OPEN, REJECTED, SUBMITTED, WAITING, WORKING
from .history import ACTIVITY, ACTIVITY_KINDS, HISTORY, LISTED

MIGRATION = '''
ALTER TABLE sessions ADD COLUMN seen_at REAL;
UPDATE sessions SET seen_at=(julianday('now') - 2440587.5) * 86400.0;
'''
# How many sessions `attention` gives at most.
MOST = 200
# Over a session `s`: its newest run's id, by the index of a session's runs; and over that run `r` beside it: whether it waits
# for nothing but the end of the person's pause, whether what came of it is not read, and the state.
NEWEST = f"""(SELECT n.id FROM runs n WHERE n.session_id=s.id AND (n.kind<>'{COMPACT}' OR n.state IN {OPEN})
    ORDER BY n.ordinal DESC LIMIT 1)"""
_PAUSED = f"""(SELECT json_array_length(e.event, '$.outcome.interrupts')>0 AND NOT EXISTS (
        SELECT 1 FROM json_each(e.event, '$.outcome.interrupts') i WHERE json_extract(i.value, '$.reason') IS NOT '{PAUSED}'
            OR json_extract(i.value, '$.metadata."{TUREEN}".options') IS NOT NULL)
    FROM run_events e WHERE e.session_id=r.session_id AND e.ordinal=r.ordinal AND e.sequence=r.last_sequence)"""
_UNREAD = 'r.finished_at>coalesce(s.seen_at, 0)'
STATE = f"""CASE WHEN r.state IN {WAITING} THEN CASE WHEN {_PAUSED} THEN '{names.SESSION_PAUSED}' ELSE '{names.SESSION_WAITING}' END
    WHEN r.state='{WORKING}' THEN '{names.SESSION_WORKING}' WHEN r.state='{SUBMITTED}' THEN '{names.SESSION_QUEUED}'
    WHEN r.state IN {(FAILED, REJECTED)} AND {_UNREAD} THEN '{names.SESSION_FAILED}'
    WHEN r.state='{COMPLETED}' AND {_UNREAD} THEN '{names.SESSION_FINISHED}' END"""
# Of the activity record's sessions, those whose run waits for a window: an outside client's but where that client asks its own
# user (`records.asks_client`), and a command's that asked for the window (`askWindow`), not one asked on its terminal.
_FOR_WINDOW = """(CASE coalesce(json_extract(r.request, '$.profile'), 'tab')
    WHEN 'mcp' THEN json_extract(r.request, '$.askClient') IS NOT 1
    WHEN 'cli' THEN json_extract(r.request, '$.askWindow') IS 1 ELSE 1 END)"""


def _marks(values: Iterable) -> str:
    return '(' + ','.join('?' for _value in values) + ')'


def states_of(conn, session_ids: Iterable[str]) -> Dict[str, Optional[str]]:
    """The state of each of the sessions there are of these ids, None for none, in one query however many they are."""
    return {row[0]: row[1] for row in conn.execute(
        f'''SELECT s.id, {STATE} FROM json_each(?) w CROSS JOIN sessions s ON s.id=w.value
            LEFT JOIN runs r ON r.id={NEWEST}''', (json.dumps(list(session_ids)),))}


def in_states(states: Iterable[Optional[str]]) -> tuple:
    """A condition over a session `s` that holds where it is in one of `states`, None for in none; and its values."""
    wanted = [state or '' for state in states]
    return f"coalesce((SELECT {STATE} FROM runs r WHERE r.id={NEWEST}), '') IN {_marks(wanted)}", wanted


def with_states(conn, rows: List[dict]) -> List[dict]:
    """These sessions' rows, each given its `state`."""
    states = states_of(conn, [row['id'] for row in rows]) if rows else {}
    for row in rows:
        row['state'] = states.get(row['id'])
    return rows


def ahead_of(conn, session_id: str) -> Optional[int]:
    """How many runs were taken before the session's queued one and have not begun either: they begin before it. None where no
    run of the session is queued. A run at work is not counted, nor one answered that waits for a worker again."""
    found = conn.execute('SELECT created_at, rowid FROM runs WHERE session_id=? AND state=?', (session_id, SUBMITTED)).fetchone()
    if found is None:
        return None
    return conn.execute('SELECT count(*) FROM runs WHERE state=? AND (created_at, rowid)<(?, ?)',
                        (SUBMITTED, *tuple(found))).fetchone()[0]


def project_counts(conn, project_id: Optional[str] = None, kinds: Sequence[str] = LISTED) -> Dict[str, Dict[str, int]]:
    """For each project (or the one named) with a session of the history's that waits or works, how many are `waiting` and how
    many `working`, those queued among them, of these `kinds`: one query of the runs not finished, whatever the projects."""
    counts: Dict[str, Dict[str, int]] = {}
    for found, state in conn.execute(
            f'''SELECT s.project_id, {STATE} FROM runs r JOIN sessions s ON s.id=r.session_id WHERE r.state IN {OPEN}
                AND s.origin=? AND s.kind IN {_marks(kinds)} AND s.project_id IS NOT NULL
                AND (? IS NULL OR s.project_id=?)''',
            (HISTORY, *kinds, project_id, project_id)):
        key = 'waiting' if state == names.SESSION_WAITING else 'working' if state in (names.SESSION_WORKING, names.SESSION_QUEUED) else None
        if key is not None:
            counts.setdefault(found, {'waiting': 0, 'working': 0})[key] += 1
    return counts


def attention(connections, most: int = MOST) -> dict:
    """What asks for a look or is under way, over the whole history: each listed session that waits, failed and is not read,
    works or is queued, whatever its project, and each of the activity record's whose run waits for a window. `sessions`, in
    that order, within each the longest so first (since it waited, failed, or was taken): `id`, `title`, `kind`, `origin`,
    `project_id`, `state` and `task_id`, `most` of them; `more`, whether there are others; and over them all how many are
    `waiting`, `failed` and `working`, the queued among these. One that is paused is not here: a pause is the person's own."""
    order = (names.SESSION_WAITING, names.SESSION_FAILED, names.SESSION_WORKING, names.SESSION_QUEUED)
    columns = f's.id, s.title, s.kind, s.origin, s.project_id, r.id AS task_id, {STATE} AS state'
    listed = f's.origin=? AND s.kind IN {_marks(LISTED)}'
    with connections.connection() as conn:
        conn.execute('BEGIN')
        found = [dict(row) for row in conn.execute(
            f'''SELECT {columns}, CASE WHEN r.state IN {WAITING} THEN r.updated_at ELSE r.created_at END AS since
                FROM runs r JOIN sessions s ON s.id=r.session_id WHERE r.state IN {OPEN}
                AND ({listed} OR r.state IN {WAITING} AND s.origin IN {ACTIVITY}
                     AND s.kind IN {_marks((*LISTED, *ACTIVITY_KINDS))} AND {_FOR_WINDOW})''',
            (HISTORY, *LISTED, *LISTED, *ACTIVITY_KINDS))]
        found = [row for row in found if row['state'] in order]
        failures = f'''FROM runs r JOIN sessions s ON s.id=r.session_id
            WHERE r.state IN {(FAILED, REJECTED)} AND {_UNREAD} AND {listed} AND r.id={NEWEST}'''
        failed = [dict(row) for row in conn.execute(
            f'SELECT {columns}, r.finished_at AS since {failures} ORDER BY since, r.id LIMIT ?', (HISTORY, *LISTED, most + 1))]
        total = len(failed)
        if total > most:  # there may be more than were read
            total = conn.execute(f'SELECT count(*) {failures}', (HISTORY, *LISTED)).fetchone()[0]
    found += failed
    found.sort(key=lambda row: (order.index(row['state']), row['since'], row['task_id']))
    return {'sessions': found[:most], 'more': len(found) > most,
            'waiting': sum(row['state'] == names.SESSION_WAITING for row in found),
            'failed': total, 'working': sum(row['state'] in (names.SESSION_WORKING, names.SESSION_QUEUED) for row in found)}


def see(connections, session_id: str, at: Optional[float] = None) -> bool:
    """The session's tab is in view: what came of its newest run is read. Returns whether it was not until now; else nothing is
    written, as for a session whose run is not finished. On the writer thread."""
    with connections.connection() as conn:
        conn.execute('BEGIN IMMEDIATE')
        if states_of(conn, [session_id]).get(session_id) not in names.UNREAD_STATES:
            conn.rollback()
            return False
        # Never before the run's end, whatever the clock did since.
        conn.execute('UPDATE sessions SET seen_at=max(?, (SELECT max(finished_at) FROM runs WHERE session_id=sessions.id)) '
                     'WHERE id=?', (time.time() if at is None else at, session_id))
        conn.commit()
    return True


def unread(connections, session_id: str) -> bool:
    """Whether the session's newest run ended and that is not read."""
    with connections.connection() as conn:
        return states_of(conn, [session_id]).get(session_id) in names.UNREAD_STATES


__all__: Any = ['MIGRATION', 'MOST', 'ahead_of', 'attention', 'in_states', 'project_counts', 'see', 'states_of', 'unread', 'with_states']
