"""What instructions an agent's run sends (step 23, WP-444): the parts a system prompt is joined of (`Prompt`), and what of
them was sent, kept beside the run (`InstructionsDatabase`). No widgets, and nothing of the engine.

A prompt is made of its parts and of nothing else, each a kind of `KINDS`, in that order, and its text. The words of a part are
those a model reads, whoever wrote them.

Kept: a row for each prompt that differs from the one the same agent of the run was sent before it, or is sent to another model or
host, numbered from 1 in its run, with since when it was sent, to which model, and whether the run was planning. `owner` is the sub-agent whose prompt it is, NULL
for the run's first agent: a sub-agent works in its parent's run. Nothing of a prompt is cut, and the rows go with their run.
A prompt whose write failed was sent all the same (`agent.loop.AgentKind._kept`): it is not there, and the run's log says so
(`events.INSTRUCTIONS_NOT_KEPT`, WP-448; `failed`). The next that is kept after it has a row of its own, whatever was kept before.
Callers write on the writer thread."""
import json
import time
from typing import Any, Iterable, List, Optional, Tuple

from .store_common import Repository

RULES, SUBAGENTS, ROLES, FOLDER, AGENTS_FILE, OWN, PROJECT, NOTES, COLLECTIONS, PLANS, SKILLS, SERVERS, PLANNING, AGENT = KINDS = (
    'rules', 'subagents', 'roles', 'folder', 'agentsFile', 'own', 'project', 'notes', 'collections', 'plans', 'skills', 'servers',
    'planning', 'agent')
# Whether the run was planning as a prompt was first sent.
PHASES = PLANNED, WORKED = ('planning', 'working')
# The kinds of a run that sends such a prompt: an agent's and a prompt recipe's. A compact between runs asks with words of its
# own, and keeps none.
RUN_KINDS = ('agent', 'recipe')
# The most prompts of a session told of beside the one that is given.
MOST_EARLIER = 50
MIGRATION = '''
CREATE TABLE run_instructions(
    run_id TEXT NOT NULL REFERENCES runs(id) ON DELETE CASCADE,
    number INTEGER NOT NULL,
    owner TEXT,
    at REAL NOT NULL,
    phase TEXT NOT NULL,
    host_id TEXT,
    host TEXT,
    model TEXT NOT NULL,
    parts TEXT NOT NULL,
    PRIMARY KEY(run_id, number));
'''


class Prompt(str):
    """A system prompt and the `parts` it was joined of, (kind, text) in order: a plain text to whoever sends it."""
    parts: Tuple[tuple, ...] = ()

    @classmethod
    def of(cls, parts: Iterable[tuple]) -> 'Prompt':
        parts = tuple((kind, str(text)) for kind, text in parts)
        made = cls('\n\n'.join(text for _kind, text in parts))
        made.parts = parts
        return made


def _failed(conn, run_id: str, owner: Optional[str]) -> Any:
    """The newest event of a run's log that says a prompt of the agent `owner` could not be kept, with when it was written; None
    for none."""
    from .engine import events as ev  # a window loads this module at its start, and needs no event for it
    return conn.execute('''SELECT e.at, json_extract(e.event, '$.value') AS value FROM runs r
        JOIN run_events e ON e.session_id=r.session_id AND e.ordinal=r.ordinal
        WHERE r.id=? AND e.type=? AND json_extract(e.event, '$.name')=? AND json_extract(e.event, '$.subagentRunId') IS ?
        ORDER BY e.sequence DESC LIMIT 1''', (run_id, ev.CUSTOM, ev.INSTRUCTIONS_NOT_KEPT, owner)).fetchone()


class InstructionsDatabase(Repository):
    def keep(self, run_id: str, owner: Optional[str], parts: Iterable[tuple], phase: str, host_id: Optional[str],
             host: Optional[str], model: str, at: Optional[float] = None) -> int:
        """The number of the prompt of `parts` in its run, kept now unless the last of the same agent there is the same, sent to the
        same model of the same host, with none after it that could not be kept."""
        text = json.dumps([list(part) for part in parts], ensure_ascii=False)
        with self._get_conn() as conn:
            conn.execute('BEGIN IMMEDIATE')
            last = conn.execute('''SELECT number, at, parts, host_id, model FROM run_instructions WHERE run_id=? AND owner IS ?
                ORDER BY number DESC LIMIT 1''', (run_id, owner)).fetchone()
            if last is not None and (last['parts'], last['host_id'], last['model']) == (text, host_id, model):
                failed = _failed(conn, run_id, owner)
                if failed is None or failed['at'] < last['at']:
                    return last['number']
            number = conn.execute('SELECT coalesce(max(number), 0) + 1 FROM run_instructions WHERE run_id=?', (run_id,)).fetchone()[0]
            conn.execute('''INSERT INTO run_instructions(run_id, number, owner, at, phase, host_id, host, model, parts)
                VALUES(?, ?, ?, ?, ?, ?, ?, ?, ?)''',
                         (run_id, number, owner, time.time() if at is None else at, phase, host_id, host, model, text))
            conn.commit()
        return number

    def asked(self, session_id: str) -> Optional[str]:
        """The session's newest run that asked its model with such a prompt, kept or not; None for none."""
        with self._get_conn() as conn:
            row = conn.execute(f'''SELECT r.id FROM runs r WHERE r.session_id=? AND r.kind IN ({', '.join('?' * len(RUN_KINDS))})
                AND (EXISTS(SELECT 1 FROM run_instructions i WHERE i.run_id=r.id)
                     OR EXISTS(SELECT 1 FROM run_events e WHERE e.session_id=r.session_id AND e.ordinal=r.ordinal
                               AND e.type='STEP_STARTED'))
                ORDER BY r.ordinal DESC LIMIT 1''', (session_id, *RUN_KINDS)).fetchone()
        return None if row is None else row[0]

    def failed(self, run_id: str, since: Optional[float] = None) -> Optional[dict]:
        """The last prompt of a run's first agent that could not be kept, with when it was sent (`at`), the `turn`, the `phase`, the
        `model` and the `hostName`; None for none, and where one kept at `since` is later."""
        with self._get_conn() as conn:
            row = _failed(conn, run_id, None)
        return None if row is None or (since is not None and row['at'] < since) else {**json.loads(row['value']), 'at': row['at']}

    def plan_note(self, run_id: str) -> Optional[dict]:
        """The newest note of its project's plan that a run was given (the value of its `events.PROJECT_NOTE`, WP-467); None for none."""
        from .engine import events as ev
        with self._get_conn() as conn:
            row = conn.execute('''SELECT json_extract(e.event, '$.value') AS value FROM runs r JOIN run_events e ON e.session_id=r.session_id AND e.ordinal=r.ordinal
                WHERE r.id=? AND e.type=? AND json_extract(e.event, '$.name')=? AND json_extract(e.event, '$.value.planId') IS NOT NULL
                ORDER BY e.sequence DESC LIMIT 1''', (run_id, ev.CUSTOM, ev.PROJECT_NOTE)).fetchone()
        return None if row is None else json.loads(row['value'])

    def listed(self, session_id: str, limit: int) -> List[dict]:
        """The newest `limit` prompts of the first agents of a session's runs, without their parts, newest first."""
        with self._get_conn() as conn:
            rows = conn.execute('''SELECT i.run_id, i.number, i.at, i.phase, i.host, i.model FROM runs r
                JOIN run_instructions i ON i.run_id=r.id WHERE r.session_id=? AND i.owner IS NULL
                ORDER BY r.ordinal DESC, i.number DESC LIMIT ?''', (session_id, limit)).fetchall()
        return [dict(row) for row in rows]

    def get(self, session_id: str, run_id: str, number: int) -> Optional[dict]:
        """One of them with its parts; None for none, for another session's and for a sub-agent's."""
        with self._get_conn() as conn:
            row: Any = conn.execute('''SELECT i.run_id, i.number, i.at, i.phase, i.host, i.model, i.parts FROM run_instructions i
                JOIN runs r ON r.id=i.run_id WHERE r.session_id=? AND i.run_id=? AND i.number=? AND i.owner IS NULL''',
                               (session_id, run_id, number)).fetchone()
        return None if row is None else dict(row, parts=[tuple(part) for part in json.loads(row['parts'])])


__all__ = ['AGENT', 'AGENTS_FILE', 'COLLECTIONS', 'FOLDER', 'InstructionsDatabase', 'KINDS', 'MIGRATION', 'MOST_EARLIER', 'NOTES',
           'OWN', 'PHASES', 'PLANNED', 'PLANNING', 'PLANS', 'PROJECT', 'Prompt', 'ROLES', 'RULES', 'RUN_KINDS', 'SERVERS', 'SKILLS', 'SUBAGENTS',
           'WORKED']
