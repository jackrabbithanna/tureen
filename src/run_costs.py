"""What each run cost, kept on its row as it ends (step 23, WP-441), so that what a project spent is one statement over `runs`
(`project_store.spending`) and no log is read for it.

`runs.usage` does not hold it: it has the tokens a host reported, by model, never what they cost nor that nobody said. So a
run's row has three figures from the change that ends it, all null while it is unfinished:

    cost            the US dollars known of it, 0 for a run that asked no model; null where nothing of it is known
    cost_unknown    1 where a model was asked and what that cost is not known, else 0
    on_plan         1 where a model of a ChatGPT plan was asked, which has no price, else 0

They are worked out from that run's own events, a few types of them and of each a few members (`_FOUND`), as `run_words.spending`
says a run's cost from its whole log: a reply's cost is on its end, a tool's on its result, a summary's on its record, and a
compact's, a decision's and an image's on what closes the run. A reply, a tool that asked a model or a summary with no cost is a cost not
known, or one on a plan where its model is of a ChatGPT host; so is a request the run was ended in the middle of. A sub-agent's
are in its run's log, and so in its run's cost.

Every cost is in US dollars: nothing in Tureen reads another currency (`engine.events.cost`). One in another would be a cost not
known here, as `events.add_costs` leaves out what is not in the first.

The upgrade to version 61 works out the runs that had ended by then, by the same function, in its transaction: once."""
import json
from typing import Any, Dict, Optional

from .engine import events as ev
from .engine.records import COMPACT, TERMINAL

PLAN = 'chatgpt'  # the provider of a host that is a ChatGPT plan
# The kinds that ask one model, by a call of their own, and say what it cost as they close.
CLOSING = ('decision', 'image')
# `runs_of_project` holds the figures too: a run's request is long and comes before them in its row.
COLUMNS = '''
ALTER TABLE runs ADD COLUMN cost REAL;
ALTER TABLE runs ADD COLUMN cost_unknown INTEGER;
ALTER TABLE runs ADD COLUMN on_plan INTEGER;
DROP INDEX runs_of_project;
CREATE INDEX runs_of_project ON runs(project_id, created_at DESC, cost, cost_unknown, on_plan);
'''
_OURS = f'$.metadata."{ev.TUREEN}"'
_TYPES = (ev.TEXT_MESSAGE_END, ev.TOOL_CALL_START, ev.TOOL_CALL_RESULT, ev.SUBAGENT_STARTED, ev.CUSTOM, ev.RUN_FINISHED, ev.RUN_ERROR)
_FOUND = f"""SELECT type, stretch_id, json_extract(event, '$.subagentRunId') AS owner, json_extract(event, '$.name') AS name,
        json_extract(event, '{_OURS}.cost') AS cost, json_extract(event, '{_OURS}.metrics') AS metrics,
        json_extract(event, '{_OURS}.host') AS host, json_extract(event, '{_OURS}.usage') AS usage,
        json_extract(event, '{_OURS}.asked') AS asked, json_extract(event, '{_OURS}.agent.target') AS target,
        json_type(event, '{_OURS}') AS ours, json_extract(event, '$.code') AS code,
        json_extract(event, '$.toolCallId') AS call, json_extract(event, '$.parentToolCallId') AS parent,
        CASE WHEN type='{ev.CUSTOM}' AND json_extract(event, '$.name') IN ('{ev.SUMMARY}', '{ev.STRETCH_MODEL}')
            THEN json_extract(event, '$.value') END AS value
    FROM run_events WHERE session_id=? AND ordinal=? AND type IN {_TYPES} ORDER BY sequence"""


def _read(text: Any) -> Any:
    try:
        return json.loads(text) if isinstance(text, str) else None
    except ValueError:
        return None


def _dollars(cost: Any) -> Optional[float]:
    amount = cost.get('amount') if isinstance(cost, dict) else None
    if not isinstance(amount, (int, float)) or isinstance(amount, bool) or cost.get('currency', 'USD') != 'USD':
        return None
    return amount


def _of_plan(usage: Any) -> bool:
    entries = usage if isinstance(usage, list) else [usage]  # a tool's result has one entry, a summary's record a list
    return any(isinstance(entry, dict) and entry.get('provider') == PLAN for entry in entries)


def _asked(record: Any) -> Any:
    """The model a run's request names, as `{hostId, model}`: its own, or its recipe's orchestrator; None for neither."""
    record = record if isinstance(record, dict) else {}
    document = record.get('document')
    roles = document.get('roles') if isinstance(document, dict) else None
    led = roles.get('orchestrator') if isinstance(roles, dict) else None
    return record.get('target') or (led if isinstance(led, dict) and led.get('hostId') else None)


class providers(dict):
    """The provider of a host by its id, read by the key as each is first asked for and kept: a run asks few hosts, and no
    statement of a run's end reads a whole table."""

    def __init__(self, conn) -> None:
        super().__init__()
        self._conn = conn

    def get(self, host_id: Any, default: Any = None) -> Any:
        if host_id not in self:
            row = self._conn.execute('SELECT provider FROM hosts WHERE id=?', (host_id,)).fetchone()
            self[host_id] = row[0] if row is not None else None
        found = self[host_id]
        return default if found is None else found


def worked_out(conn, run_id: str, hosts: Optional[Dict[str, Any]] = None) -> tuple:
    """(the dollars known or None, whether some cost is not known, whether some of it was on a ChatGPT plan) of a run that has
    ended, from its events and its `usage`."""
    session_id, ordinal, kind, request, usage = conn.execute(
        'SELECT session_id, ordinal, kind, request, usage FROM runs WHERE id=?', (run_id,)).fetchone()
    hosts = providers(conn) if hosts is None else hosts
    used, record = _read(usage), _read(request)
    known: Optional[float] = None
    unknown = plan = began = summed = False
    # The model each agent of the run is asked by, as `{hostId, model}`: None for the run's own.
    models: Dict[Optional[str], Any] = {None: _asked(record)}

    def on_plan(target: Any) -> bool:
        if not isinstance(target, dict):  # a recipe that leaves its model to the roles: on a plan where nothing else was used
            return bool(used) and all(_of_plan(entry) for entry in used)
        provider = hosts.get(str(target.get('hostId')))
        if provider is None:  # the host was removed: what the run used says whose model it was
            return _of_plan([entry for entry in used or () if isinstance(entry, dict) and entry.get('model') == target.get('model')])
        return provider == PLAN

    def costless(of_plan: bool) -> None:
        nonlocal unknown, plan
        plan, unknown = plan or of_plan, unknown or not of_plan

    last: Dict[str, Any] = {}
    starts = set()  # the calls that started a sub-agent
    for row in conn.execute(_FOUND, (session_id, ordinal)):
        found = dict(zip(('type', 'stretch', 'owner', 'name', 'cost', 'metrics', 'host', 'usage', 'asked', 'target', 'ours', 'code',
                          'call', 'parent', 'value'), row))
        what, cost = found['type'], _dollars(_read(found['cost']))
        if what == ev.CUSTOM:
            value = _read(found['value'])
            if not isinstance(value, dict):
                continue
            if found['name'] == ev.STRETCH_MODEL:
                models[found['owner']] = value
                continue
            summed = summed or value.get('reason') == 'asked'
            if kind == COMPACT:
                continue  # what closes a compact says it all
            cost = _dollars(value.get('cost'))
            if cost is None:
                costless(_of_plan(value.get('usage')))
        elif what == ev.SUBAGENT_STARTED:
            models[found['owner']] = _read(found['target'])
            if found['target'] is not None:
                starts.add(found['parent'])
        elif what == ev.TOOL_CALL_START:
            began = True
        elif what == ev.TEXT_MESSAGE_END:
            if cost is None and _read(found['metrics']):
                costless(on_plan(models.get(found['owner'])))
        elif what == ev.TOOL_CALL_RESULT:
            # The call that starts a sub-agent asked no model: the host on its result is the sub-agent's, whose replies are in the log.
            if cost is None and isinstance(found['host'], str) and found['call'] not in starts:
                costless(hosts.get(found['host']) == PLAN or _of_plan(_read(found['usage'])))
        else:
            last = found
            if kind != COMPACT and kind not in CLOSING:
                cost = None  # the same again, added up
        if cost is not None:
            known = (known or 0.0) + cost
    if known is None and (kind == COMPACT and (used or summed) or kind in CLOSING and began):
        costless(on_plan(models[None]) or _of_plan(used))
    if last.get('asked') == 1 or (last.get('code') == 'interrupted' and last['ours'] is None and kind != 'tool' and conn.execute(
            'SELECT 1 FROM run_events WHERE session_id=? AND ordinal=? AND type=? AND stretch_id=?',
            (session_id, ordinal, ev.RUN_STARTED, last['stretch'])).fetchone()):
        costless(on_plan(models[None]))  # ended while a host was asked, or cut off as it worked, nobody knows where
    if known is None and not unknown and not plan:
        known = 0.0  # no model was asked
    return known, unknown, plan


def keep(conn, run_id: str, hosts: Optional[Dict[str, Any]] = None) -> None:
    """Write a run's figures on its row, in the transaction that ends it."""
    known, unknown, plan = worked_out(conn, run_id, hosts)
    conn.execute('UPDATE runs SET cost=?, cost_unknown=?, on_plan=? WHERE id=?', (known, int(unknown), int(plan), run_id))


def migrate(conn, progress=None) -> None:
    """Version 61: the figures, and those of each run that has ended."""
    for statement in COLUMNS.split(';'):
        if statement.strip():
            conn.execute(statement)
    hosts = providers(conn)
    for (run_id,) in conn.execute(f'SELECT id FROM runs WHERE state IN {TERMINAL}').fetchall():
        keep(conn, run_id, hosts)
