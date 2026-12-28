"""What a run came to, by names and numbers alone (`runs/outline`, step 20, WP-402): which tools its first agent and each of
its sub-agents used and how often, how many of those calls failed, and how each agent ended. Counted here, in the daemon, so
that no window reads every event of a long run; what a view says of a run's sub-agents and its end is asked of the same
reader and the same words (`engine.reader`, `run_words`).

Only the events that say so are read (`KINDS`), a result's text left out (`RunStore.outline_events`), and nothing the run
was told, did or answered is in what this gives: no task, no argument, no result, no path, no words of a fault."""
from typing import Any, Dict, List, Optional

from ..run_words import CLOSED, ENDED, FAILED, STOPPED, agents, ours, walk
from . import events as ev
from . import reader as rd
from . import records as rec

KINDS = (ev.RUN_STARTED, ev.RUN_FINISHED, ev.RUN_ERROR, ev.SUBAGENT_STARTED, ev.SUBAGENT_FINISHED, ev.SUBAGENT_ERROR,
         ev.TOOL_CALL_START, ev.TOOL_CALL_END, ev.TOOL_CALL_RESULT)
# What a closing's figures say ended a run or a sub-agent before its work was done (`run_words.state_words`).
FIGURES = ('unanswered', 'limit', 'stuck', 'contextFull')
# How a call that failed ended; one refused or cancelled did not run, or not to its end.
FAILURES = (ev.ENDED_ERROR, ev.ENDED_INVALID)
_LIVE = (rd.NEW, rd.WORKING, rd.WAITING, rd.PENDING)


def _ending(state: str, code: Any = None, figures: Any = None) -> dict:
    """How an agent ended as `run_words.state_words` reads it: its state, and the code or the figures that say why."""
    given = figures if isinstance(figures, dict) else {}
    return {'state': state, **({'code': code} if isinstance(code, str) and code else {}),
            'figures': {name: True for name in FIGURES if given.get(name)}}


def _run_ending(run: dict, root: rd.Item) -> dict:
    fields = root.fields
    state = fields['state']
    if run['state'] in rec.TERMINAL and state in _LIVE:  # its log stops where the run was cut off, or stopped as it waited
        state = rd.CANCELLED if run['state'] == rec.CANCELED else rd.FAILED
    return _ending(state, fields.get('code') or fields.get('statusCode'), fields.get('figures'))


def outline(run: dict, events: List[dict]) -> dict:
    """The outline of a run, from its row and its events of `KINDS`, in order."""
    reader = rd.RunReader(run['id'], announce=False)
    for number, event in enumerate(events, 1):
        reader.feed(number, event)
    if reader.stretch_open and run['state'] in rec.TERMINAL:
        reader.truncate(run['state'])
    reader.know_task(run['state'], run['request'], run['status_message'])
    items = list(walk(reader.root))
    started = {item.fields['subagentRunId']: item for item in reversed(items) if item.kind == rd.SUBAGENT}
    found = agents(reader.root)
    known = {agent.id for agent in found}

    def above(agent_id: str) -> tuple:
        """Whose call started a sub-agent, and that call's tool."""
        fields = started[agent_id].fields
        call = reader.item(f"{run['id']}/{rd.TOOL_CALL}:{fields.get('parentToolCallId')}")
        return (fields.get('parent') or (call.fields.get('owner') if call is not None else None),
                call.fields.get('name') if call is not None else None)

    def agent_of(owner: Optional[str]) -> Optional[str]:
        """The agent whose work is `owner`'s: an outside server's start for a call is that of the agent that made it."""
        for _step in range(len(started) + 1):
            if owner is None or owner in known:
                return owner
            owner = above(owner)[0] if owner in started else None
        return None

    used: Dict[Optional[str], Dict[str, dict]] = {}
    for item in items:
        if item.kind != rd.TOOL_CALL:
            continue
        name = item.fields['name']
        tool = used.setdefault(agent_of(item.fields.get('owner')), {}).setdefault(name, {'name': name, 'count': 0,
                                                                                         'failed': 0})
        tool['count'] += 1
        tool['failed'] += item.fields.get('ending') in FAILURES
    made = []
    for agent in found:
        last = agent.items[-1].fields
        state = {ENDED: rd.FINISHED_STATE, FAILED: rd.FAILED, STOPPED: rd.CANCELLED, CLOSED: rd.CANCELLED}.get(
            agent.state, rd.WORKING)
        parent, by = above(agent.id)
        parent = agent_of(parent)
        made.append({'id': agent.id, 'name': agent.name, 'ending': _ending(state, last.get('code'), ours(last)),
                     'tools': list(used.get(agent.id, {}).values()), **({'recipe': agent.recipe} if agent.recipe else {}),
                     **({'parent': parent} if parent is not None else {}), **({'by': by} if by else {})})
    return {'ended': run['state'] in rec.TERMINAL, 'ending': _run_ending(run, reader.root),
            'tools': list(used.get(None, {}).values()), 'agents': made}
