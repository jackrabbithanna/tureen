"""The words for a stored run as a person reads it, the same from a terminal (`tureen history`) and in the window's
Activity window: when it was, how a run ended or where it stands, how a call ended, and what a run cost. No widgets
and no engine: each reads what it is given (a record's or a row's time, the reader's fields of a run or a call, a
run the reader folded), and `read_runs` pages a session's runs through the read it is handed. A command loads this
module, so it loads nothing of the reader or the window's until a function asks.

**The agents of a run** (step 10, WP-262), as every view says them: `agents` reads a reader's run (its items, or the
plain tree `tree()` gives) for the sub-agents the model started (`spawn_agent`, `agent.subagents`), each once however
many times it was announced again, with its name, its recipe's name, its state (`agent_state`, said by
`agent_state_words`), its turns and its items; `agents_words` says how many there are and how many work; `told` finds
the message that told the run's first agent that one ended, the run's words and not the person's (`told_words`).

**An agent's plan** (WP-265, `agent.plan`): `plan_of` finds the plan of one agent among a run's items, the activity of
the type `plan` that stands in place of each before it, and the plan is said the same everywhere: a step's mark
(`plan_mark`: `[x]` done, `[>]` in progress, `[ ]` pending) and its text, a line each (`plan_lines`; in Markdown, a list
item each, `plan_markdown`), how many are done
(`plan_done_words`), and a status in words (`plan_status_words`), for a reader of the screen. A run that ended with
its first agent's plan not finished (`plan_at_end`, WP-286) says so in the same words everywhere
(`plan_ended_words`).

**A run's models** (WP-289): where a run plans first with a model bound to the role planner, its log says the model of
each stretch that is not the run's record's (`stretch_model`); every view says each reply under its own model
(`model_at`, `first_model`), the note where the orchestrator's takes over (`took_over_words`), and the card's line
where the two differ (`planned_by_words`).

**A file that is not what its agent last saw** (step 23, WP-440): `stale_words` says to a person why a call wrote nothing, from
its result's facts, and `stale_session` whose session it was where that is known. The session's title is looked up by who draws
the step, as it is then, and is stored nowhere: what the model reads never names it."""
from gettext import gettext as _, ngettext
import locale
import re
import time
from datetime import datetime
from decimal import Decimal
from typing import Any, Callable, NamedTuple, Optional

# How many runs one read of a session asks for (`sessions/read`).
PAGE = 20
# The key under Tureen's metadata of a sub-agent's `SUBAGENT_STARTED` that holds its record, and of the start of the
# message that tells the run's first agent a sub-agent ended (`agent.subagents.KEY`, `TOLD`): named here so that a
# view loads nothing of the loop's.
AGENT_KEY, TOLD = 'agent', 'agentEnded'
# A sub-agent's state as a person reads it (`agent_state`): working, waiting for an answer (it asked, and the run
# waits), waiting (at rest while the run waits or is paused), ended, failed, stopped, closed (by its parent).
WORKING, ASKING, WAITING, ENDED, FAILED, STOPPED, CLOSED = (
    'working', 'asking', 'waiting', 'ended', 'failed', 'stopped', 'closed')
# The codes of a sub-agent's `SUBAGENT_ERROR` for one stopped and one its parent closed.
_CANCELLED, _CLOSED = 'cancelled', 'closed'
# The type of the activity that holds an agent's plan, and a step's status there (`agent.plan.TYPE`, `STATUSES`),
# named here so that a view loads nothing of the loop's; each status's mark, as every view writes it.
PLAN = 'plan'
# The type of the activity a written version of the session's plan document leaves (`agent.plan_document.TYPE`, WP-330).
PLAN_DOCUMENT = 'planDocument'
# The type of the one a version of a session's named diagram leaves (`agent.draw_diagram.TYPE`, WP-401).
NAMED_DIAGRAM = 'namedDiagram'
# The types of the two an agent's change of a project's plan leaves, one of each a plan: of its document, and of its tasks (`tools.project_plan_changes`, WP-466).
PROJECT_PLAN, PROJECT_TASKS = 'projectPlanDocument', 'projectPlanTasks'
# And of the one a version of a project's named diagram leaves, one of each a diagram (`tools.project_diagram`, WP-468).
PROJECT_DIAGRAM = 'projectDiagram'
# What such a version says it is `from` where Tureen kept a planning run's answer as one (WP-331).
PLAN_FROM_ANSWER = 'answer'
# How a note gives a plan that is not given whole, as too long for one result or for the model's context (`agent.own_note`, WP-477): its beginning and the list of its sections, or a line that these stand above (`PLAN_PARTS`), or
# none of it.
PLAN_PART, PLAN_PART_LINE, PLAN_LEFT_OUT = 'part', 'partLine', 'none'
PLAN_PARTS = (PLAN_PART, PLAN_PART_LINE)
# The kind of a compact between runs (`engine.records.COMPACT`), and the reason of a summary the person asked for
# (`agent.summary.ASKED`), WP-337, and of one Autocompact made (`agent.summary.AUTO`), WP-339.
COMPACT, ASKED, AUTO = 'compact', 'asked', 'auto'
# The most characters of its title, and the line that is a heading of it (`plan_title`).
TITLE_CHARS = 120
_HEADING = re.compile(r' {0,3}#{1,6}[ \t]')
PENDING, IN_PROGRESS, COMPLETED = 'pending', 'in_progress', 'completed'
_MARKS = {COMPLETED: '[x]', IN_PROGRESS: '[>]', PENDING: '[ ]'}
# Why a stretch's model is written (`events.STRETCH_MODEL`, WP-289): the planner's, as the run plans first; the
# orchestrator's, taking over at the plan's approval; and any later change (a role bound to another model while the
# run goes on), which has no note.
BY_PLANNER, AT_APPROVAL, CHANGED = 'planning', 'approved', 'changed'


# Why a `write` or an `export_diagram` wrote nothing (`tools.types.STALE`, `tools.os_write.AGENT` and the others, WP-440), named
# here so that a view loads nothing of the tools'.
STALE = 'stale'
STALE_WHY = ('agent', 'session', 'changed', 'deleted', 'made')


def when(value) -> str:
    """A time in the local zone, to the minute: a record's (RFC 3339) or a row's (seconds since the epoch)."""
    try:
        seconds = float(value) if isinstance(value, (int, float)) else \
            datetime.fromisoformat(str(value).replace('Z', '+00:00')).timestamp()
    except (TypeError, ValueError):
        return ''
    return time.strftime('%Y-%m-%d %H:%M', time.localtime(seconds))


def state_words(fields: dict) -> str:
    """How a run ended, or where it stands, in words: from the reader's fields of the run. A run that completed says
    what its closing's figures (`figures`, Tureen's metadata of its last closing) say ended it, as a command's exit
    status reads them: a question nobody answered, a limit nobody raised, a loop stopped as stuck, a full context."""
    from .engine import names
    state, code = fields.get('state'), fields.get('code') or fields.get('statusCode')
    if state == 'finished':
        given = fields.get('figures')
        figures: dict = given if isinstance(given, dict) else {}
        if figures.get('unanswered'):
            return _('stopped: a question was not answered')
        if figures.get('limit'):
            return _('stopped at a limit')
        if figures.get('stuck'):
            return _('stopped: stuck in a loop')
        if figures.get('contextFull'):
            return _('stopped: its context was full')
        return _('completed')
    if state == 'cancelled':
        return _('cancelled')
    if state == 'rejected':
        return _('refused before it started')
    if state == 'failed':
        if code in (names.REFUSED, names.NOBODY, names.REJECTED, names.UNANSWERED):
            return _('refused')
        if code == names.LIMIT:
            return _('stopped at a limit')
        return _('failed')
    if state == 'waiting':
        return _('waiting for an answer')
    if state == 'pending':
        return _('waiting for the results of its tool calls')
    return _('under way')


def session_state_words(state: Optional[str]) -> str:
    """A session's state (`names.SESSION_STATES`) in words; empty for none."""
    from .engine import names
    return {names.SESSION_WAITING: _('Waiting for you'), names.SESSION_PAUSED: _('Paused'), names.SESSION_WORKING: _('Working'),
            names.SESSION_QUEUED: _('Queued'), names.SESSION_FAILED: _('Failed'),
            names.SESSION_FINISHED: _('Finished')}.get(state or '', '')


def session_state_tip(state: Optional[str]) -> str:
    """The same as a tooltip has it: of the two that last until the session is looked at, that it was not yet."""
    from .engine import names
    return {names.SESSION_FAILED: _('Failed, not read yet'),
            names.SESSION_FINISHED: _('Finished, not read yet')}.get(state or '') or session_state_words(state)


def ending_words(fields: dict) -> str:
    """How a call ended, in words: from the reader's fields of the call."""
    from .engine import events as ev
    ending = fields.get('ending')
    words = {ev.ENDED_OK: _('done'), ev.ENDED_ERROR: _('failed'), ev.ENDED_REFUSED: _('refused'),
             ev.ENDED_INVALID: _('no longer fits the tool'), ev.ENDED_CANCELLED: _('cancelled')}
    if ending in words:
        return words[ending]
    state = fields.get('state')
    if state == 'answered':
        return _('done')
    if state == 'approval':
        return _('waiting for an answer')
    if state == 'pending':
        return _('waiting for its result')
    return _('no result')


def read_runs(read: Callable[[dict], dict], session_id: str) -> list:
    """Every run of the session, oldest first, as `sessions/read` gives them, read `PAGE` at a time from the end by
    `read(params)`."""
    runs: list = []
    before = None
    while True:
        params: dict = {'contextId': session_id, 'limit': PAGE}
        if before is not None:
            params['before'] = before
        page = read(params)
        runs[:0] = page.get('runs') or []
        before = page.get('before')
        if before is None or not page.get('runs'):
            return runs


def ours(fields: dict) -> dict:
    """What an item's metadata holds under Tureen's key."""
    from .engine import events as ev
    return (fields.get('metadata') or {}).get(ev.TUREEN) or {}


def walk(node):
    """Every item under a reader's `node`, in order, a step's own items after it."""
    for child in node.children:
        yield child
        yield from walk(child)


def instructions_number(reader) -> Any:
    """The number of the instructions the run's first agent was sent last, as its newest reply that has ended says it
    (`agent.loop.INSTRUCTIONS`); where the log says after it that a request's could not be kept
    (`events.INSTRUCTIONS_NOT_KEPT`, WP-448), the id of the last such item, a text; None for neither."""
    from .engine import events as ev
    from .engine import reader as rd

    def replies(node):
        for child in node.children:
            if child.kind != rd.SUBAGENT:  # its own, of the same run
                yield child
                yield from replies(child)
    found = [ours(item.fields).get('instructions') if item.kind == rd.MESSAGE else item.id for item in replies(reader.root)
             if item.kind == rd.MESSAGE or item.kind == rd.CUSTOM and item.fields.get('name') == ev.INSTRUCTIONS_NOT_KEPT]
    return next((number for number in reversed(found) if number is not None), None)


def _cost(given: dict):
    cost = given.get('cost')
    found = cost.get('amount') if isinstance(cost, dict) else None
    return found if isinstance(found, (int, float)) and not isinstance(found, bool) else None


def spending(reader):
    """What a run has spent as its log says: (the cost known, in US dollars, or None; whether some is not known).
    A compact between runs says it on its closing, where it wrote no summary too, and so is counted once.
    A reply's cost is on its end, a tool's on its result, a summary's of earlier work on its record; a reply a host
    answered, a call that asked a model, or a summary, with no cost is spending not known."""
    from .engine import events as ev
    from .engine import reader as rd
    known, unknown = None, False
    if is_compact(reader.root.fields):
        spent = _cost(reader.root.fields.get('figures') or {})
        return spent, spent is None and (bool(reader.root.fields.get('usage')) or any(
            asked_for(item.fields) for item in walk(reader.root)))
    for item in walk(reader.root):
        given = ours(item.fields)
        if item.kind == rd.MESSAGE and item.fields.get('role') == 'assistant':
            asked = bool(given.get('metrics'))
        elif item.kind == rd.TOOL_CALL:
            asked = isinstance(given.get('host'), str)
        elif item.kind == rd.CUSTOM and item.fields.get('name') == ev.SUMMARY and isinstance(item.fields.get('value'),
                                                                                             dict):
            given, asked = item.fields['value'], True
        else:
            continue
        cost = _cost(given)
        if cost is not None:
            known = (known or 0) + cost
        elif asked:
            unknown = True
    return known, unknown


def is_compact(fields: dict) -> bool:
    """Whether a run, by its fields as the reader gives them, is a compact between an agent's session's runs (the kind
    `compact`, WP-336): no run of the agent's, so a view passes over it where it says how the last run went."""
    return (fields.get('request') or {}).get('kind') == COMPACT


def asked_for(fields: dict) -> bool:
    """Whether a custom event, by its fields as the reader gives them, is the summary of a compact the person asked
    for."""
    from .engine import events as ev
    value = fields.get('value')
    return fields.get('name') == ev.SUMMARY and isinstance(value, dict) and value.get('reason') == ASKED


def rebuilt_words(value: dict) -> list:
    """That a summary (its record `value`) was rebuilt from the full history (WP-343), and in how many requests, a line; nothing
    for any other."""
    count = value.get('rebuilt')
    return [ngettext('It was rebuilt from the full history, in {0} request to the model.',
                     'It was rebuilt from the full history, in {0} requests to the model.', count).format(count)] \
        if type(count) is int else []


def summary_words(value: Any) -> str:
    """What a summary of an agent's earlier work (a custom event named `events.SUMMARY`) says of itself: how much was
    compacted, by estimate, with the next request's size before and after for one the person asked for or Autocompact
    made, whether it was rebuilt (`rebuilt_words`), who wrote it (`writer_words`), whether the summary was cut off at its length, and what of the agent's plan had no room beside it
    (WP-477)."""
    tokens = value.get('tokens') if isinstance(value, dict) else None
    tokens = tokens if isinstance(tokens, dict) else {}
    taken, made, before, after = (found if type(found) is int else None for found in (
        tokens.get('summarised'), tokens.get('summary'), tokens.get('before'), tokens.get('after')))
    if taken is None or made is None:
        said = _('Earlier work was compacted to fit the model’s context.')
    elif value.get('reason') == ASKED and before is not None and after is not None:
        said = _('Earlier work was compacted, as you asked: about {0} tokens became about {1}. The next request holds '
                 'about {2}, where it held {3}.').format(taken, made, after, before)
    elif value.get('reason') == AUTO and before is not None and after is not None:
        said = _('Earlier work was compacted before the model’s context was full: about {0} tokens became about {1}. The '
                 'next request holds about {2}, where it held {3}.').format(taken, made, after, before)
    else:
        said = _('Earlier work was compacted to fit the model’s context: about {0} tokens became about {1}.').format(
            taken, made)
    if isinstance(value, dict):
        said += ''.join('\n' + line for line in (*rebuilt_words(value), *writer_words(value)))
    if isinstance(value, dict) and value.get('truncated') is True:
        said += '\n' + _('The summary was cut off at its length limit.')
    if isinstance(value, dict):
        said += ''.join('\n' + line for line in _short_plan(value.get('document'), value.get('planLeft') is not None))
    return said


def trimmed_words(fields: dict) -> Optional[str]:
    """What a run's trimming of old tool results (`events.TRIMMED`, `agent.trimming`, WP-341) says to a person, from the
    item's or the event's fields: how many, what they took and take now, and the next request's size after and before;
    None for any other event."""
    from .engine import events as ev
    value = fields.get('value')
    if fields.get('name') != ev.TRIMMED or not isinstance(value, dict):
        return None
    tokens, count = value.get('tokens') or {}, len(value.get('results') or ())
    return ngettext('{0} old tool result was trimmed to make room: about {1} tokens became about {2}. The next request '
                    'holds about {3}, where it held {4}.',
                    '{0} old tool results were trimmed to make room: about {1} tokens became about {2}. The next '
                    'request holds about {3}, where it held {4}.', count).format(
        count, tokens.get('results'), tokens.get('lines'), tokens.get('after'), tokens.get('before'))


def model_words(target: dict) -> str:
    """A model and its host in words, from a target as a record keeps it, each on one line."""
    from .hidden_text import visible_line
    model = visible_line(target.get('model'))
    return _('{0} on {1}').format(model, visible_line(target['hostName'])) if target.get('hostName') else model


def writer_words(value: dict) -> list:
    """Who wrote a summary (its record `value`), a line each: nothing where the session's own model did, as it is unless the
    settings name another (WP-340); the model they name, and that the older part was shortened to its context where it was;
    or that the model named could not, and why, and the session's own did."""
    from .hidden_text import visible_line
    writer, instead = value.get('writer'), value.get('insteadOf')
    if isinstance(writer, dict):
        return [_('The summary was written by {0}.').format(model_words(writer)),
                *([_('The older part was shortened to fit that model’s context.')] if value.get('fitted') else [])]
    if isinstance(instead, dict):
        return [_('{0} could not write the summary, so the session’s own model wrote it: {1}').format(
            model_words(instead), visible_line(instead.get('error')))]
    return []


def summary_of(root: Any) -> Optional[dict]:
    """The record of the last summary in a run (`root`, its item as the reader has it), or None."""
    from .engine import events as ev
    found = None
    for item in walk(root):
        value = item.fields.get('value')
        if item.fields.get('name') == ev.SUMMARY and isinstance(value, dict):
            found = value
    return found


def undone_by(root: Any) -> Optional[str]:
    """The run of the compact a run undid (`events.COMPACT_UNDONE`, WP-342), from its item as the reader has it, or as the
    plain tree gives it; None for any run but a compact's undo."""
    from .engine import events as ev
    if not is_compact(_parts(root)[1]):
        return None
    for item in _all(root):
        fields = _parts(item)[1]
        if fields.get('name') == ev.COMPACT_UNDONE:
            return (fields.get('value') or {}).get('taskId')
    return None


def undone(roots: Any) -> dict:
    """{the id of each compact undone among a session's runs: the id of the run that undid it}, from the runs' items or
    plain trees."""
    found = {}
    for root in roots:
        gone = undone_by(root)
        if gone is not None:
            found[gone] = _parts(root)[1].get('taskId')
    return found


def undoable(roots: Any) -> Optional[str]:
    """The id of the compact between runs that can be undone now, from the items of a session's runs, oldest first: the
    latest that wrote a summary and was not undone, while nothing but compacts came after it, as the engine has it
    (`agent.compact_run.CompactKind.undoable`); None for none, and while a compact works."""
    roots = list(roots)
    gone = undone(roots)
    for root in reversed(roots):
        fields = root.fields
        if not is_compact(fields) or fields.get('state') in (None, 'new', 'working'):
            return None
        if fields.get('taskId') not in gone and fields.get('state') == 'finished' and summary_of(root) is not None:
            return fields.get('taskId')
    return None


def undone_words() -> str:
    """What is said beside a compact that was undone."""
    return _('This compact was undone: the model is sent the earlier work again.')


def compact_size_words(figures: dict) -> str:
    """What a session's next request would hold, by `sessions/compact`'s figures, and its share of the model's context
    where that is known. These and the words after them are said before a compact is made, by the window's dialog and by
    `tureen history compact`."""
    used, limit = figures.get('tokens') or 0, figures.get('limit')
    if limit:
        return _('The next request would hold about {0} tokens, {1}% of the model’s context.').format(
            f'{used:,}', round(100 * used / limit))
    return _('The next request would hold about {0} tokens.').format(f'{used:,}')


def compact_nothing_words(chat: bool) -> str:
    """That a chat, or an agent's session, has too little to compact."""
    return (_('There is too little in the earlier messages to compact.') if chat else
            _('There is too little earlier work to compact.'))


def compact_waits_words() -> str:
    return _('A run is under way: the compact is made before its next request.')


def compact_files_words() -> str:
    return _('Pictures, PDFs and attached texts in the older part are no longer sent to the model.')


def compact_writer_words(writer: dict) -> str:
    """Which other model than the session's own is to write the summary."""
    return _('{0} writes the summary: the conversation is sent to that model’s host.').format(model_words(writer))


def compact_requests_words(count: int) -> str:
    """About how many requests to the model a rebuild takes."""
    return ngettext('This takes about {0} request to the model.', 'This takes about {0} requests to the model.',
                    count).format(f'{count:,}')


def compact_unasked_words(refused: bool = False) -> str:
    """Why it is not said how many: the host of the model that writes has changed. `refused`, for a command, which cannot say yes."""
    if refused:
        return _('The host of the model that writes the summary is not what it was. Nothing is asked of it, and the compact is refused here, so it is '
                 'not known how many requests it takes.')
    return _('The host of the model that writes the summary is not what it was. Nothing is asked of it until you say yes, so it is not known how many '
             'requests this takes.')


def marker_words(value: dict) -> str:
    """What the marker of a chat's summary (its record) says above the first turn still sent word for word."""
    tokens = value.get('tokens') or {}
    said = _('The model is sent this summary in place of the messages above: about {0} tokens became about {1}.').format(
        f"{tokens.get('summarised') or 0:,}", f"{tokens.get('summary') or 0:,}")
    if value.get('reason') == AUTO:
        said += '\n' + _('It was made by Autocompact, before the model’s context was full.')
    said += ''.join('\n' + line for line in (*rebuilt_words(value), *writer_words(value)))
    return said + '\n' + _('The summary was cut off at its length limit.') if value.get('truncated') is True else said


def cost_words(known, unknown: bool) -> str:
    """What runs cost, in words: the amount known, in US dollars, and whether some of it is not known."""
    from .model_summary import amount
    if known is None:
        return _('cost not known') if unknown else _('no cost')
    spent = amount(Decimal(str(known)))
    # Translators: what a run cost, in US dollars.
    return _('${0}, and some cost not known').format(spent) if unknown else _('${0}').format(spent)


def spending_words(figures: dict) -> str:
    """What a project's runs cost for a time, of the figures `projects/overview` gives for it: what is known, in US dollars
    and never rounded above a cent; how many runs have a part that is not; and on a line of its own how many were on a ChatGPT plan, which has no price.
    What a run on a plan cost is not nothing: with no other run, that line alone is said."""
    from .model_summary import amount
    unknown, on_plan = figures['unknown'], figures['onPlan']
    lines = []
    if unknown and not figures['known']:
        lines.append(ngettext('Not known: its {n} run gave no cost', 'Not known: its {n} runs gave no cost', unknown).format(n=unknown))
    elif figures['known'] or not on_plan:
        known = Decimal(str(figures['cost']))
        said = amount(known, digits=max(4, known.adjusted() + 3)) if known else '0'
        cost = _('${0}').format(said if '.' in said else said + '.00')
        # Translators: {cost} is an amount, "$1.23".
        lines.append(ngettext('{cost}, and {n} run whose cost is not known', '{cost}, and {n} runs whose cost is not known',
                              unknown).format(cost=cost, n=unknown) if unknown else cost)
    if on_plan:
        lines.append(ngettext('{n} run on a ChatGPT plan, which has no price', '{n} runs on a ChatGPT plan, which have no price',
                              on_plan).format(n=on_plan))
    return '\n'.join(lines)


def _parts(node) -> tuple:
    """(kind, fields, children) of a reader's item, or of an item of the plain tree `RunReader.tree()` gives."""
    if isinstance(node, dict):
        return node['kind'], node['fields'], node['children']
    return node.kind, node.fields, node.children


def _all(node):
    """Every item under `node`, plain or not, in order."""
    for child in _parts(node)[2]:
        yield child
        yield from _all(child)


def told(fields: dict) -> Optional[str]:
    """The id of the sub-agent a message tells the run's first agent has ended (WP-258), from the message's fields as
    the reader gives them; None for any other message."""
    if fields.get('role') != 'user' or fields.get('owner'):
        return None
    found = ours(fields).get(TOLD)
    return found if isinstance(found, str) and found else None


def told_words(name: Any) -> str:
    """What such a message is to a person: the run's note that a sub-agent ended and the agent was told."""
    return _('{0} ended and the agent was told.').format(name or '')


def agent_record(fields: dict) -> Optional[dict]:
    """The record a sub-agent the model started keeps on its start (`AGENT_KEY`: its name, number, target, tools, a
    recipe's id and name), from its item's fields; None for another sub-agent (an outside server's start, a server's
    question put to nobody, a comparison's column)."""
    found = ours(fields).get(AGENT_KEY)
    return found if isinstance(found, dict) else None


def agent_state(fields: dict) -> str:
    """A sub-agent's state from its last item's fields: working while announced and not ended; waiting for an answer
    where its stretch ended with its question, waiting where it ended at rest; ended; failed, stopped or closed by
    its end's code."""
    state = fields.get('state')
    if state == 'suspended':
        return ASKING if ((fields.get('outcome') or {}).get('interruptIds')) else WAITING
    if state == 'finished':
        return ENDED
    if state == 'failed':
        code = fields.get('code')
        return STOPPED if code == _CANCELLED else CLOSED if code == _CLOSED else FAILED
    return WORKING


def agent_state_words(state: str) -> str:
    """A sub-agent's state in words. One closed by its parent is said as stopped: to a person it is the same."""
    return {WORKING: _('Working'), ASKING: _('Waiting for an answer'), WAITING: _('Waiting'), ENDED: _('Ended'),
            FAILED: _('Failed'), STOPPED: _('Stopped'), CLOSED: _('Stopped')}.get(state, state)


def turns_words(turns: int) -> str:
    return ngettext('{0} turn', '{0} turns', turns).format(turns)


def turns_of(items) -> int:
    """How many turns the sub-agent whose items are `items` made: the last turn's number among its steps."""
    found = 0
    for item in items:
        for node in (item, *_all(item)):
            kind, fields, _children = _parts(node)
            head, _space, number = str(fields.get('name') or '').partition(' ') if kind == 'step' else ('', '', '')
            if head == 'turn' and number.isdigit():
                found = max(found, int(number))
    return found


class Agent(NamedTuple):
    """A sub-agent of a run: its id, name and recipe's name ('' for none), its state (`agent_state`), its turns, its
    target (host and model) as its record keeps it, its items, the first where it was first announced, the words
    of its failure ('' for none): its state and its failure are its last item's; and its thinking as its record keeps it
    (`records.is_thinking`), None in a record from before it was kept."""
    id: str
    name: str
    recipe: str
    state: str
    turns: int
    target: dict
    items: list
    error: str = ''
    thinking: Any = None


# A run's states while it may still go on (`engine.reader`'s): new, working, waiting for an answer or paused.
_LIVE = ('new', 'working', 'pending', 'waiting')
# A task's states once it has ended (`engine.records.TERMINAL`).
_TASK_ENDED = ('TASK_STATE_COMPLETED', 'TASK_STATE_FAILED', 'TASK_STATE_CANCELED', 'TASK_STATE_REJECTED')


def _run_live(fields: dict) -> bool:
    """Whether the run whose fields are `fields` may go on: by its last stretch's state and by its task's (a run
    waiting for an answer and then cancelled has no stretch that says so); a part of one, with no state of its own,
    may."""
    return fields.get('state', 'working') in _LIVE and fields.get('taskState') not in _TASK_ENDED


def agents(run) -> list:
    """The sub-agents the model started in a run (its reader's root item, or the plain tree), in the order they were
    first announced, each once: a sub-agent announced again (a later stretch, more sent to it) is the same agent
    going on, its state its last item's. Under a run that has ended (stopped, failed, finished, cut off), one left
    working or waiting is stopped: it goes on no more."""
    found: dict = {}
    live = _run_live(_parts(run)[1])
    for node in _all(run):
        kind, fields, _children = _parts(node)
        record = agent_record(fields) if kind == 'subagent' else None
        if record is None or not isinstance(fields.get('subagentRunId'), str):
            continue
        found.setdefault(fields['subagentRunId'], []).append(node)
    made = []
    for agent_id, items in found.items():
        first, last = _parts(items[0])[1], _parts(items[-1])[1]
        record = agent_record(last) or agent_record(first) or {}
        given, aimed = record.get('recipe'), record.get('target')
        recipe: dict = given if isinstance(given, dict) else {}
        target: dict = aimed if isinstance(aimed, dict) else {}
        state = agent_state(last)
        if not live and state in (WORKING, ASKING, WAITING):
            state = STOPPED
        made.append(Agent(agent_id, str(last.get('name') or record.get('name') or agent_id),
                          str(recipe.get('name') or ''), state, turns_of(items), target, items,
                          str(last.get('error') or ''), record.get('thinking')))
    return made


def agent_names(run) -> dict:
    """{a sub-agent's id: its name} for the sub-agents of a run (`agents`)."""
    return {agent.id: agent.name for agent in agents(run)}


def agents_words(found: list) -> str:
    """How many sub-agents a run has and how many work, as the head of a run says it; '' for none."""
    if not found:
        return ''
    working = sum(1 for agent in found if agent.state == WORKING)
    return ngettext('{0} sub-agent, {1} working', '{0} sub-agents, {1} working', len(found)).format(
        len(found), working)


def plan_of(items, owner: Optional[str] = None, cleared: bool = False) -> Optional[dict]:
    """The plan of the agent `owner` (None, the run's first) among `items` and all under them (a reader's items, or
    the plain tree's), as it stands: the content of its activity of the type `PLAN`, `{steps, explanation?, callId}`;
    None for none. With `cleared`, a plan a call with no steps cleared is its content too, its steps empty, so that
    one cleared is told from none written."""
    found = None
    for item in items:
        for node in (item, *_all(item)):
            kind, fields, _children = _parts(node)
            if kind == 'activity' and fields.get('activityType') == PLAN and (fields.get('owner') or None) == owner \
                    and (cleared and isinstance(fields.get('content'), dict) or plan_steps(fields.get('content'))):
                found = fields['content']
    return found


def plan_steps(content: Any) -> list:
    """A plan's steps, each `(text, status)`, those that read as one."""
    steps = content.get('steps') if isinstance(content, dict) else None
    return [(step['step'], step['status']) for step in steps or () if isinstance(step, dict)
            and isinstance(step.get('step'), str) and step.get('status') in _MARKS] if isinstance(steps, list) else []


def plan_mark(status: str) -> str:
    return _MARKS.get(status, _MARKS[PENDING])


def plan_line(text: str, status: str) -> str:
    """A step as one line: its mark and its text, on one line."""
    return f'{plan_mark(status)} {" ".join(text.split())}'


def plan_lines(content: Any) -> list:
    """A plan, a line a step (`plan_line`)."""
    return [plan_line(text, status) for text, status in plan_steps(content)]


def plan_markdown(lines: str) -> str:
    """A plan as an export writes it in Markdown, and Copy Plan copies it (WP-287): a list, each line of `lines` (a
    plan's `plan_lines` joined by line breaks, as an export's message holds them) an item."""
    return '\n'.join('- ' + line for line in lines.splitlines())


def plan_done_words(content: Any) -> str:
    """How many of a plan's steps are done, of how many."""
    steps = plan_steps(content)
    # Translators: how many steps of an agent's plan are done, of how many.
    return _('{0} of {1} done').format(sum(1 for _text, status in steps if status == COMPLETED), len(steps))


def plan_status_words(status: str) -> str:
    """A step's status in words, as a reader of the screen says its mark."""
    return {COMPLETED: _('Done'), IN_PROGRESS: _('In progress')}.get(status, _('Pending'))


def plan_written_words(fields: dict) -> Optional[str]:
    """What a person reads of a version of the plan document written in a run (WP-330), from the activity's fields; None
    for any other."""
    content = fields.get('content')
    if fields.get('activityType') != PLAN_DOCUMENT or not isinstance(content, dict):
        return None
    if content.get('size') == 0:
        # Translators: a line in an agent's run: the agent cleared the session's plan document.
        return _('Plan document cleared')
    if content.get('from') == PLAN_FROM_ANSWER:
        # Translators: a line in an agent's run whose answer was kept as the plan document; {0} is the version's number,
        # {1} the document's title.
        words = _('Plan kept from the answer, version {0}: {1}')
    else:
        # Translators: a line in an agent's run; {0} is the version's number, {1} the plan document's title.
        words = _('Plan written, version {0}: {1}')
    return words.format(content.get('version'), content.get('title') or '')


def plan_unread_words(fields: dict) -> str:
    """What a person reads under that line (`plan_written_words`) where the version took the place of one the agent had not been given whole, or cleared it (WP-477), from the activity's
    fields: by its content, or by what the run's reader keeps of a version before it (`replaces`), since a run has one line for all it wrote; '' for none."""
    content = fields.get('content')
    if fields.get('activityType') != PLAN_DOCUMENT or not isinstance(content, dict):
        return ''
    version = content.get('replaces')
    if type(version) is int and content.get('size') == 0:
        # Translators: under "Plan document cleared"; {0} is the number of the version that was the plan document until then.
        return _('It took away version {0}, which the agent had not read whole.').format(version)
    version = version if type(version) is int else fields.get('replaces')
    if type(version) is not int:
        return ''
    # Translators: under the line of a version of the plan document written in an agent's run; {0} is an older version's number.
    return _('A new plan took the place of version {0}, which the agent had not read whole.').format(version)


def plan_short_words(fields: dict) -> Optional[str]:
    """What a person reads where the note of the session's plan that an agent was given (`events.PLAN_GIVEN`) had not the whole of it, as too long for one result or for the model's context (WP-477), from the item's or the event's
    fields: of the plan document, and of the steps; None for any other, and for a note that had."""
    from .engine import events as ev
    value = fields.get('value')
    if fields.get('name') != ev.PLAN_GIVEN or not isinstance(value, dict):
        return None
    return ' '.join(_short_plan(value.get('document'), value.get('stepsSent') == PLAN_LEFT_OUT)) or None


def _short_plan(document: Any, no_steps: bool) -> list:
    """The same of a plan document as a note or a summary's record has it, and of the steps, where these were left out (`no_steps`)."""
    sent = document.get('sent') if isinstance(document, dict) else None
    said = []
    if sent in PLAN_PARTS:
        # Translators: a line in an agent's run, as it begins or is compacted; the plan is the session's plan document.
        said.append(_('The plan is too long to be given to this model whole. The agent was given a part of it.'))
    elif sent == PLAN_LEFT_OUT:
        # Translators: a line in an agent's run, as it begins or is compacted; the plan is the session's plan document.
        said.append(_('The plan did not fit this model’s context. The agent was given none of it.'))
    if no_steps:
        # Translators: a line in an agent's run, as it begins or is compacted; the steps are those of the agent's plan.
        said.append(_('The steps of the plan did not fit this model’s context. The agent was given none of them.'))
    return said


def plan_replaces_words(version: Any) -> str:
    """What a person reads with the plan's question where the answer it asks about takes the place of a version of the plan document that the agent had not been given whole (WP-477); '' for
    none."""
    if type(version) is not int:
        return ''
    # Translators: under "Approve the plan?"; the plan asked about is new, and {0} is the number of the version there is now.
    return _('This takes the place of version {0}, of which the agent saw a part.').format(version)


def diagram_written_words(fields: dict) -> Optional[str]:
    """What a person reads of a version of a named diagram drawn in a run (WP-401), from the activity's fields; None for any
    other."""
    content = fields.get('content')
    if fields.get('activityType') != NAMED_DIAGRAM or not isinstance(content, dict):
        return None
    if content.get('size') == 0:
        # Translators: a line in an agent's run: the agent removed a diagram of the session's; {0} is its title.
        return _('Diagram removed: {0}').format(content.get('title') or '')
    # Translators: a line in an agent's run; {0} is the version's number, {1} the diagram's title.
    return _('Diagram drawn, version {0}: {1}').format(content.get('version'), content.get('title') or '')


def diagram_version_written(fields: dict) -> Optional[tuple]:
    """(The name, the number) of the version of a named diagram an activity's fields say was drawn; None for any other, and for
    one that removed the diagram."""
    content = fields.get('content')
    if fields.get('activityType') != NAMED_DIAGRAM or not isinstance(content, dict) or content.get('size') == 0:
        return None
    name, version = content.get('name'), content.get('version')
    return (name, version) if isinstance(name, str) and type(version) is int else None


def _heading_words(line: str) -> str:
    """The words of a heading's line, without the marks before them and after."""
    words = line.strip().lstrip('#').strip()
    bare = words.rstrip('#')
    return words if bare and not bare[-1].isspace() else bare


def plan_version_written(fields: dict) -> Optional[int]:
    """The number of the version of the plan document an activity's fields say was written, whose text can be read; None for
    any other, and for one that cleared the document."""
    content = fields.get('content')
    if fields.get('activityType') != PLAN_DOCUMENT or not isinstance(content, dict) or content.get('size') == 0:
        return None
    version = content.get('version')
    return version if type(version) is int else None


def plan_title(text: str) -> str:
    """A plan document's title: its first heading that says something, else its first line that does, on one line, at most
    `TITLE_CHARS` characters."""
    lines = text.splitlines()
    headings = (_heading_words(line) for line in lines if _HEADING.match(line))
    said = next((line for line in (*headings, *lines) if line.strip()), '')
    said = ' '.join(said.split())
    return said if len(said) <= TITLE_CHARS else said[:TITLE_CHARS - 1].rstrip() + '…'


def plan_version_words(row: dict, approval: Optional[dict] = None) -> str:
    """The line a command prints over a version of a session's plan document (`row`, as `sessions/planDocument` gives one):
    its number and what it is; and, where the person's approval (`approval`, as `sessions/plan` gives it) names a version,
    when this one was approved, or which other. One that cleared the document says that alone of itself."""
    approved, date = (approval or {}).get('version'), when((approval or {}).get('at'))
    # Translators: over the text of a session's plan document in a terminal; {0} is the version's number. What the version
    # is follows after a comma, as in "Plan document, version 3, approved on 2026-12-25 10:30".
    said = [_('Plan document, version {0}').format(row['version'])]
    if not row.get('size'):
        said.append(_('cleared'))
    elif approved == row['version']:
        # Translators: of a version of a plan document; {0} is a date and time.
        said.append(_('approved on {0}').format(date))
    if row.get('superseded'):
        said.append(_('from a replaced turn'))
    words = ', '.join(said)
    if row.get('size') and approved is not None and approved != row['version']:
        # Translators: after "Plan document, version 3": the person approved another version; {0} is its number, {1} a
        # date and time.
        words += ' ' + _('(version {0} was approved on {1})').format(approved, date)
    return words


def write_plan_title() -> str:
    """The title of the tool that writes the plan document (`write_plan`), which no list of tools gives."""
    return _('Write a Plan')


def draw_diagram_title() -> str:
    """The title of the tool that draws a diagram under a name (`draw_diagram`), which no list of tools gives."""
    return _('Draw a Diagram')


def read_plans_title() -> str:
    """The title of the tool that reads a project's plans (`project_plans`), which the list of tools gives for a default or a session alone."""
    return _('Read Project Plans')


def plan_change_titles() -> dict:
    """The titles of the two that change them and of the one that draws the project's diagrams, by their names, which no list of tools gives."""
    return {'write_project_plan': _('Write Project Plan'), 'update_project_tasks': _('Update Project Tasks'), 'draw_project_diagram': _('Draw Project Diagram')}


def plan_change_question(title: str, name: str, what: str) -> str:
    """What the approval of a change of a project's plan asks, `name` the plan's on one line: `what` is `new`, `document` or `tasks`."""
    # Translators: questions; {0} is the title of a tool, {1} the name of a plan of a project.
    words = {'new': _('Allow {0} to make the project plan “{1}”?'), 'tasks': _('Allow {0} to change the tasks of the project plan “{1}”?')}
    return words.get(what, _('Allow {0} to change the document of the project plan “{1}”?')).format(title, name)


def diagram_change_question(title: str, name: str, what: str) -> str:
    """What the approval of a drawing of a project's diagram `name` asks (WP-468): `what` is `new`, `changed` or `removed`."""
    # Translators: questions; {0} is the title of a tool, {1} the name of a diagram of a project, such as request-flow.
    words = {'new': _('Allow {0} to draw a new diagram of the project, “{1}”?'), 'removed': _('Allow {0} to remove the diagram “{1}” of the project?')}
    return words.get(what, _('Allow {0} to change the diagram “{1}” of the project?')).format(title, name)


def project_plan_words(fields: dict) -> Optional[str]:
    """What a person reads of an agent's change of a project's plan (WP-466), or of a diagram of it (WP-468), in a run, from the activity's fields; None for any other."""
    content, kind = fields.get('content'), fields.get('activityType')
    if kind not in (PROJECT_PLAN, PROJECT_TASKS, PROJECT_DIAGRAM) or not isinstance(content, dict):
        return None
    if kind == PROJECT_DIAGRAM:
        if content.get('size') == 0:
            # Translators: a line in an agent's run: the agent removed a diagram of its project; {0} is its title.
            return _('Project diagram removed: {0}').format(content.get('title') or '')
        # Translators: a line in an agent's run; {0} is the version's number, {1} the title of a diagram of its project.
        return _('Project diagram drawn, version {0}: {1}').format(content.get('version'), content.get('title') or '')
    name = content.get('name') or ''
    if kind == PROJECT_TASKS:
        done = content.get('done') if isinstance(content.get('done'), int) else 0
        # Translators: a line in an agent's run; {0} is the name of a project's plan, {1} how many of its tasks are done.
        return _('Tasks of “{0}”: {1} done').format(name, done)
    if content.get('version') is None:
        # Translators: a line in an agent's run: it made a plan of the project that has no document yet; {0} is its name.
        return _('Project plan “{0}” made').format(name)
    if content.get('size') == 0:
        return _('Project plan “{0}” cleared, version {1}').format(name, content['version'])
    return _('Project plan “{0}”, version {1}').format(name, content['version'])


def project_plan_written(fields: dict) -> Optional[tuple]:
    """(The id, the number of the version, None for one with no document yet, and where its tasks were changed) of the project's plan that an activity's fields say was written, cleared or given other
    tasks; None for any other."""
    content = fields.get('content')
    if fields.get('activityType') not in (PROJECT_PLAN, PROJECT_TASKS) or not isinstance(content, dict):
        return None
    plan, version = content.get('plan'), content.get('version') if fields['activityType'] == PROJECT_PLAN else None
    return (plan, version) if isinstance(plan, str) and (version is None or type(version) is int) else None


def project_diagram_written(fields: dict) -> Optional[tuple]:
    """(The id, the name, the number of the version) of a project's diagram that an activity's fields say was drawn; None for any other, and for one that removed it."""
    content = fields.get('content')
    if fields.get('activityType') != PROJECT_DIAGRAM or not isinstance(content, dict) or content.get('size') == 0:
        return None
    found = content.get('diagram'), content.get('name'), content.get('version')
    return found if isinstance(found[0], str) and isinstance(found[1], str) and type(found[2]) is int else None


def plan_change_lines(facts: Any) -> list:
    """The lines of a question about the document of a project's plan (`tools.project_plan_changes`, WP-466) that stand before its text or its diff, of its facts
    (`planChange`); none for any other question. The window's card and a terminal both show them."""
    change = facts.get('planChange') if isinstance(facts, dict) else None
    if not isinstance(change, dict):
        return []
    if change.get('hidden'):
        return [_('The document is too long to show the change line by line: it has {0} lines now, and would have {1}.').format(change.get('was'), change.get('lines'))]
    if not change.get('new'):
        return []
    if not change.get('text'):
        return [_('A new plan, with no document yet.')]
    lines = [_('A new plan.')]
    if change.get('headings'):
        lines += [_('Its headings:'), *change['headings']]
        more = change.get('moreHeadings') or 0
        if more:
            lines.append(ngettext('{0} more heading', '{0} more headings', more).format(more))
        lines.append(_('It begins:'))
    return lines


def diagram_change_lines(facts: Any) -> list:
    """The lines of a question about a project's diagram (WP-468) that stand before its source or its diff, of its facts (`diagramChange`): that the person removed it, where it would be drawn again, its title, and the plans that show it, what was
    approved with it marked; none for any other question. The window's card and a terminal both show them."""
    change = facts.get('diagramChange') if isinstance(facts, dict) else None
    if not isinstance(change, dict):
        return []
    lines = []
    if 'removedIn' in change:
        # Translators: a line of the question whether an agent may draw a diagram again that the person took out; {0} is the number of a version.
        lines.append(_('You removed this diagram in version {0}.').format(change['removedIn']))
    lines.append(_('Title: {0}').format(change.get('title') or ''))
    if 'was' in change:
        lines.append(_('Title before: {0}').format(change['was']))
    for plan in change.get('plans') or ():
        # Translators: lines of a question about a diagram; {0} is the name of a plan of the project, {1} the number of a version of the diagram.
        lines.append(_('Shown in the plan “{0}”.').format(plan.get('name')) if plan.get('approved') is None else
                     _('Shown in the plan “{0}”, which was approved with version {1} of it.').format(plan.get('name'), plan['approved']))
    more = change.get('morePlans') or 0
    if more:
        # Translators: after the plans that show a diagram.
        lines.append(ngettext('Shown in {0} more plan.', 'Shown in {0} more plans.', more).format(more))
    if change.get('hidden'):
        lines.append(_('The diagram is too long to show the change line by line: it has {0} lines now, and would have {1}.').format(change.get('old'), change.get('lines')))
    return lines


def plan_task_lines(facts: Any) -> list:
    """The lines of a question about the tasks of a project's plan (WP-466), one for each thing that would change, of its facts (`planTasks`); none for any other
    question. The window's card and a terminal both show them."""
    changes = facts.get('planTasks') if isinstance(facts, dict) else None
    if not isinstance(changes, list):
        return []
    lines: list = []
    for change in changes:
        number, was, after = change.get('number'), change.get('was') or '', change.get('after')
        if number is None:
            lines.append((_('New task: {words}') if 'after' not in change else _('New task, in the first place: {words}') if after is None else
                          _('New task, after task {after}: {words}')).format(words=change.get('text') or '', after=after))
            if 'section' in change:
                lines.append(_('Section of the new task: {section}').format(section=change['section']))
            continue
        # Translators: lines of a question about the tasks of a project's plan; {number} is a task's number and {words} its words.
        said = {'text': _('Task {number} now: {words}'), 'out': _('Task {number} is taken out: {words}') if change.get('out') else
                _('Task {number} is brought back: {words}'),
                'after': _('Task {number} is moved to the first place: {words}') if after is None else _('Task {number} is moved after task {after}: {words}'),
                'section': _('Task {number} gets the section “{section}”: {words}'),
                'status': {'done': _('Task {number} is marked done: {words}'), IN_PROGRESS: _('Task {number} is marked in progress: {words}')}.get(
                    change.get('status'), _('Task {number} is marked to do: {words}'))}
        for key, words in said.items():
            if key in change:
                lines.append(words.format(number=number, words=was, after=after, section=change.get('section')))
                if key == 'text':
                    lines.append(_('Its new words: {words}').format(words=change['text']))
        if 'result' in change:
            lines.append(_('Result of task {number}: {words}').format(number=number, words=change['result']))
    more = facts.get('moreTasks') or 0
    if more:
        lines.append(ngettext('{0} more change is not shown.', '{0} more changes are not shown.', more).format(more))
    return lines


def plans_listing() -> dict:
    """That tool as a chat in a project lists it for a switch, in a person's words. It has no `inputSchema`, so the estimate of the chat's context leaves its definition
    out (`OptionsPanel.tool_definitions`)."""
    return {'name': 'project_plans', 'title': read_plans_title(), 'description': _('The model can read the plans of this project.')}


def plan_at_end(run) -> Optional[dict]:
    """The plan of a run's first agent as it stands at the run's end (WP-286), from the run (its reader's root item,
    or the plain tree): the newest it wrote in the run, else the session's plan the run was given as it began
    (`tureen:planGiven`, WP-282), as an activity's content `{steps, explanation?}`; None for none, one cleared, or a
    run that has not ended (or was refused before it started)."""
    from .engine import events as ev
    fields = _parts(run)[1]
    if _run_live(fields) or fields.get('state') == 'rejected':
        return None
    items = _parts(run)[2]
    found = plan_of(items, cleared=True)
    if found is None:
        for node in _all(run):
            kind, given, _children = _parts(node)
            value = given.get('value')
            if kind == 'custom' and given.get('name') == ev.PLAN_GIVEN and not given.get('owner') \
                    and isinstance(value, dict) and isinstance(value.get('plan'), dict):
                found = {'steps': value['plan'].get('plan')}
                break
    return found if plan_steps(found) else None


def plan_ended_words(run) -> str:
    """What a person reads at the end of a run whose first agent's plan (`plan_at_end`) has a step not completed
    (WP-286, point 23), the same in the timeline, on the Plan panel, from `tureen run` and `tureen history show`; ''
    for a run that has not ended, has no plan, or finished it."""
    steps = plan_steps(plan_at_end(run))
    done = sum(1 for _text, status in steps if status == COMPLETED)
    if done == len(steps):
        return ''
    # Translators: at the end of an agent's run whose plan has steps left: how many steps are done, of how many.
    return ngettext('Ended with {done} of {count} step done.', 'Ended with {done} of {count} steps done.',
                    len(steps)).format(done=done, count=len(steps))


def stretch_model(fields: dict) -> Optional[dict]:
    """The model a stretch of a run's first agent was asked of from there on (`tureen:stretchModel`, WP-289), from an
    item's fields as the reader gives them or an event's: `{hostId, hostName?, model, why}`; None for any other item,
    or a sub-agent's."""
    from .engine import events as ev
    value = fields.get('value')
    if fields.get('name') != ev.STRETCH_MODEL or fields.get('owner') or fields.get('subagentRunId') \
            or not isinstance(value, dict):
        return None
    return value if isinstance(value.get('hostId'), str) and isinstance(value.get('model'), str) else None


def model_at(run, item_id: str) -> Optional[dict]:
    """The model a reply of a run's first agent (its item id `item_id`) was made by where the log says a stretch's
    model before it (`stretch_model`), from the run (its reader's root item, or the plain tree); None for a reply
    before any, or in a run with none: the run's record's."""
    current = None
    for node in _all(run):
        kind, fields, _children = _parts(node)
        if (node['id'] if isinstance(node, dict) else node.id) == item_id:
            return current
        if kind == 'custom' and stretch_model(fields) is not None:
            current = stretch_model(fields)
    return None


def first_model(run) -> Optional[dict]:
    """The model a run's first agent was first asked of where it was not the run's record's (`stretch_model`, written
    before its first request): the planner's, as the run planned first; None where the run has none before any of
    its replies."""
    for node in _all(run):
        kind, fields, _children = _parts(node)
        if kind == 'custom' and stretch_model(fields) is not None:
            return stretch_model(fields)
        if kind == 'message' and fields.get('role') == 'assistant' and not fields.get('owner'):
            return None
    return None


def refusal_of(run, node, found: Optional[list] = None):
    """The refusal as too long (`too_long.Refusal`, WP-324) of a reply of the run whose item is `node`, with the host
    and the model that reply was asked of: what its end says; for one written before it did, a sub-agent's its
    record's (`found`, the run's `agents`, where they are read already), the first agent's the log's where it says
    one (`model_at`), else the run's request's; None for a reply that did not end so."""
    from . import too_long
    kind, fields, _children = _parts(node)
    if kind != 'message' or fields.get('role') != 'assistant' or too_long.refusal(ours(fields)) is None:
        return None
    owner = fields.get('owner')
    target = (_parts(run)[1].get('request') or {}).get('target')
    if owner:
        target = next((agent.target for agent in (agents(run) if found is None else found) if agent.id == owner), None)
    else:
        target = model_at(run, node['id'] if isinstance(node, dict) else node.id) or target
    return too_long.refusal(ours(fields), target)


def last_refusal(run):
    """The refusal as too long (`refusal_of`) of the last reply of a run's first agent; None where that reply did not end
    so."""
    last = None
    for node in _all(run):
        kind, fields, _children = _parts(node)
        if kind == 'message' and fields.get('role') == 'assistant' and not fields.get('owner'):
            last = node
    return refusal_of(run, last) if last is not None else None


def took_over_words(fields: dict) -> Optional[str]:
    """What a person reads where the orchestrator's model takes over at a plan's approval (WP-289), in the timeline,
    from `tureen run` and `tureen history show`, from the item's or the event's fields; None for any other."""
    value = stretch_model(fields)
    if value is None or value.get('why') != AT_APPROVAL:
        return None
    # Translators: a note in an agent's run where the plan was approved and the model bound to the role orchestrator
    # goes on from the model bound to the role planner; {0} is the model's name.
    return _('The plan was approved. {0} goes on from here.').format(value['model'])


def planned_by_words(models: Any) -> str:
    """What the card that asks to approve a plan says where the planner's model and the orchestrator's differ
    (WP-289), from the question's `models` (`{planner, orchestrator}`, each `{hostId, model}`); '' where it has none."""
    if not isinstance(models, dict):
        return ''
    planner, orchestrator = models.get('planner'), models.get('orchestrator')
    if not (isinstance(planner, dict) and isinstance(orchestrator, dict) and isinstance(planner.get('model'), str)
            and isinstance(orchestrator.get('model'), str)):
        return ''
    # Translators: on the card that asks to approve a plan; {0} is the model bound to the role planner, {1} the
    # model that does the work once the plan is approved.
    return _('Planned by {0}. {1} does the work.').format(planner['model'], orchestrator['model'])


# The agent's questions to the person (`agent.ask_user.KEY`, WP-290), named here so that a view loads nothing of the
# loop's.
ASK_KEY = 'askUser'


# The skill the agent wrote, on the approval that asks whether it is installed (`agent.create_skill.KEY`, WP-312), and the box
# for its scripts.
CREATE_SKILL_KEY = 'createSkill'
SCRIPTS_BOX = 'scripts'


def create_skill_title() -> str:
    """The title of the tool that writes a skill (`create_skill`), which no list of tools gives."""
    return _('Create a Skill')


def host_search_title() -> str:
    """The title of the search a model's host runs (`tools.host_search`)."""
    return _('Web search by the host')


def search_gone_by_words(metadata: Any) -> Optional[str]:
    """What a chat's turn says under the host's search where it went by the answer an earlier turn was given
    (`Executor.permit`), from its result's metadata under Tureen's key; None where the turn asked, or had no need to."""
    if not isinstance(metadata, dict) or not metadata.get('goneBy'):
        return None
    if not str(metadata.get('answer')).startswith('reject'):
        return _('Allowed earlier in this chat, so it was not asked again.')
    return _('Not allowed earlier in this chat, so it was not asked again. Switch the search off and on to be asked.')


def written_skill(metadata: Any) -> Optional[dict]:
    """What an approval's metadata under Tureen's key keeps of the skill an agent wrote; None for another question."""
    found = metadata.get(CREATE_SKILL_KEY) if isinstance(metadata, dict) else None
    return found if isinstance(found, dict) else None


def boxes_of(metadata: Any) -> list:
    """The boxes an approval carries, each `{id, label, detail}` (WP-312); [] for one with none."""
    given = metadata.get('boxes') if isinstance(metadata, dict) else None
    return [box for box in given or () if isinstance(box, dict) and isinstance(box.get('id'), str)] \
        if isinstance(given, list) else []


def asked_questions(metadata: Any) -> Optional[list]:
    """The agent's questions a question's metadata under Tureen's key keeps (`ask_user`, WP-290), each `{question,
    options: [{label, description}], recommended?}`; None for another question."""
    found = metadata.get(ASK_KEY) if isinstance(metadata, dict) else None
    listed = found.get('questions') if isinstance(found, dict) else None
    return [each for each in listed if isinstance(each, dict)] if isinstance(listed, list) else None


def answer_lines(questions: list, payload: Any) -> list:
    """Each of the agent's questions with its answer (`{answers: [{label} or {words}]}`), a line each, as the card and
    `tureen history show` say them: the option picked, or the person's own words said to be theirs; [] where the
    payload holds no answers."""
    given = payload.get('answers') if isinstance(payload, dict) else None
    if not isinstance(given, list):
        return []
    made = []
    for asked, answer in zip(questions, given):
        answer = answer if isinstance(answer, dict) else {}
        text = str(asked.get('question') or '')
        if isinstance(answer.get('words'), str):
            # Translators: an answer to a question the agent asked, written by the person in words of their own.
            made.append(_('{question} — in your words: {answer}').format(question=text, answer=answer['words']))
        elif isinstance(answer.get('label'), str):
            # Translators: an answer to a question the agent asked: the option the person picked.
            made.append(_('{question} — {answer}').format(question=text, answer=answer['label']))
    return made


def saved_from_words(origin: dict) -> str:
    """What an agent saved a document from, or asks to (the columns of its `origin`, `knowledge.agent_source`)."""
    from . import knowledge  # asked for here: a command that prints no origin does not load the library's rules
    found = knowledge.agent_source(origin)
    if found == knowledge.OWN_WORDS:
        return _('written by the agent')
    if found == knowledge.FROM_RESULT:
        return _('a result of this run')
    if found == knowledge.FROM_FILE:
        return str(origin['path'])
    if found == knowledge.FROM_SERVER:
        return _('{address}, from the MCP server {server}').format(address=origin['address'], server=origin['server'])
    if found == knowledge.FROM_DOCUMENT and origin.get('title'):
        return _('the document “{title}” of the library').format(title=origin['title'])
    if found == knowledge.FROM_SKILL:
        from .artifact_ids import parse_skill_file_url
        skill, path = parse_skill_file_url(origin['address']) or ('', '')
        # Translators: where an agent saved a document from: {path} is a file's path, {skill} the name of the skill it is in.
        return _('the file {path} of the skill “{skill}”').format(path=path, skill=skill)
    return str(origin['address'])


def _file_size(size: int) -> str:
    if size < 1024:
        return _('{0} bytes').format(size)
    if size < 1024 * 1024:
        return _('{0} KiB').format(f'{size / 1024:.1f}')
    return _('{0} MiB').format(f'{size / 1024 / 1024:.1f}')


def grouped(number: int) -> str:
    """A whole number with its digits grouped as the locale has them; with commas where it groups none, as in a program
    that set none."""
    return format(number, 'n') if locale.localeconv()['thousands_sep'] else f'{number:,}'


def put_in(facts: Any) -> list:
    """What was put into a call's text for its handles (`putIn`, WP-451), of the facts of its question or of its result's
    metadata: (the line that says it, the URL of the artifact the text came from) for each, the last with None where there
    are more than are kept; none for a call with nothing put in, or of an older log."""
    given = facts.get('putIn') if isinstance(facts, dict) else None
    made: list = []
    for entry in given if isinstance(given, list) else ():
        if not isinstance(entry, dict) or not isinstance(entry.get('handle'), str) or type(entry.get('characters')) is not int:
            continue
        name = entry['handle'] + (entry['path'] if isinstance(entry.get('path'), str) else '')
        size = ngettext('{0} character', '{0} characters', entry['characters']).format(grouped(entry['characters']))
        count = entry.get('count')
        # Translators: {0} names a stored text (text#3) that is put into what a tool is given, {1} is "7,744 characters".
        line = (_('Puts in {0} ({1})').format(name, size) if type(count) is not int or count < 2 else
                ngettext('Puts in {0} ({1}), {2} time', 'Puts in {0} ({1}), {2} times', count).format(name, size, count))
        url = entry.get('artifactUrl')
        made.append((line, url if isinstance(url, str) else None))
    more = facts.get('putInMore') if isinstance(facts, dict) else None
    if made and type(more) is int and more > 0:
        made.append((ngettext('Puts in {0} more text', 'Puts in {0} more texts', more).format(grouped(more)), None))
    return made


def adding_lines(facts: Any) -> list:
    """The lines of a question about a call that keeps something in the library (`tools.collections`, WP-370), of its facts
    (`adds`): what, how large, where it came from, and the embedding model with its host, which nobody types; none for any
    other question. The window's card and a terminal both show them."""
    adds = facts.get('adds') if isinstance(facts, dict) else None
    if not isinstance(adds, dict):
        return []
    lines = [_('Collection: {0}').format(adds.get('collection') or '')]
    if adds.get('title') is not None:
        lines.append(_('Title: {0}').format(adds['title']))
    if isinstance(adds.get('characters'), int):
        lines.append(_('Size: {0}').format(
            ngettext('{0} character', '{0} characters', adds['characters']).format(adds['characters'])))
    elif isinstance(adds.get('bytes'), int):
        size = _('Size: {0}').format(_file_size(adds['bytes']))
        if isinstance(adds.get('pages'), int):
            size += ', ' + ngettext('{0} page', '{0} pages', adds['pages']).format(adds['pages'])
        lines.append(size)
    if isinstance(adds.get('origin'), dict):
        lines.append(_('Source: {0}').format(saved_from_words(adds['origin'])))
    lines.append(_('Embedding model: {0} on {1}').format(adds.get('model') or '', adds.get('host') or ''))
    return lines


def note_lines(facts: Any) -> list:
    """The lines of a question about a note an agent keeps, changes or forgets (`tools.memory`, WP-374), of its facts
    (`note`): who a note is for, and its words, whole, with the old ones of a note there is; none for any other question.
    The window's card and a terminal both show them."""
    note = facts.get('note') if isinstance(facts, dict) else None
    if not isinstance(note, dict):
        return []
    folder, project = note.get('folder'), note.get('project')
    lines = [_('For the project {project}').format(project=project) if project is not None else
             _('For this folder: {folder}').format(folder=folder) if folder else _('For every folder')]
    if note.get('was') is None:
        lines.append(_('Note: {words}').format(words=note.get('words') or ''))
    elif note.get('words') is None:
        lines.append(_('Note #{number}: {words}').format(number=note.get('id'), words=note['was']))
    else:
        lines += [_('Note #{number} now: {words}').format(number=note.get('id'), words=note['was']),
                  _('Its new words: {words}').format(words=note['words'])]
    return lines


def notes_read(value: Any) -> list:
    """The notes of earlier sessions a run was sent, from the value its log keeps of them (`events.NOTES`), each `{id, day,
    here, words}`, of a project's its name (`project`), and of a further folder's `folder`."""
    found = value.get('notes') if isinstance(value, dict) else None
    return [note for note in found if isinstance(note, dict) and isinstance(note.get('words'), str)] \
        if isinstance(found, list) else []


# Where a note a run was sent belongs: the run's own folder, the project it began in, a further folder, everywhere.
HERE, OF_PROJECT, OF_FOLDER, EVERYWHERE = 'here', 'project', 'folder', 'everywhere'


def notes_by_place(notes: list) -> list:
    """The notes a run was sent (`notes_read`) by where they belong, each `(place, name, notes)`, in the order they are sent: those
    of its own folder (`HERE`), those of its project (`OF_PROJECT`), by its name, those of each further folder (`OF_FOLDER`), by its
    path, in the order they came, and those for every folder (`EVERYWHERE`). `name` is None for the first and the last."""
    places: dict = {}
    for note in notes:
        folder, project = note.get('folder'), note.get('project')
        place = ((HERE, None) if note.get('here') is True else (OF_PROJECT, project) if isinstance(project, str) else
                 (OF_FOLDER, folder) if isinstance(folder, str) else (EVERYWHERE, None))
        places.setdefault(place, []).append(note)
    order = (HERE, OF_PROJECT, OF_FOLDER, EVERYWHERE)
    return [(*place, places[place]) for place in sorted(places, key=lambda place: order.index(place[0]))]


def project_title(name: str, archived: bool) -> str:
    """What heads a project's notes, which no folder's path and no Everywhere reads as, whatever the project's name."""
    from .hidden_text import visible_line
    name = visible_line(name)
    return _('Project: {project}').format(project=_('{project} (archived)').format(project=name) if archived else name)


def notes_read_words(count: int) -> str:
    """What the head of a run that was sent notes says (WP-375)."""
    return ngettext('Read {0} note', 'Read {0} notes', count).format(count)


def note_origin_words(note: dict) -> str:
    """Who wrote a note as it stands and when, from its record (`notes/list`), for the Memory page and the command."""
    if note.get('author') == 'person':
        who = _('By you')
    else:
        # Translators: who wrote a note; {name} is a saved agent's name.
        who = _('By the agent {name}').format(name=note['agent']) if note.get('agent') else _('By an agent')
    made, changed = note.get('made'), note.get('changed')
    # Translators: when a note's words were last changed; {day} is a date.
    return ' · '.join([who, when(made)[:10], *([_('changed {day}').format(day=when(changed)[:10])] if changed != made else [])])


def origin_words(origin: Any) -> str:
    """Where a document of the library came from (its `origin`, `origin_store`), as every place that shows a document or a
    passage of it says it: one that an outside MCP server gave, or that an agent saved; '' for any other. A server's or a
    model's words may be in it, which the caller draws as plain text."""
    if not isinstance(origin, dict) or origin.get('kind') not in ('server', 'agent'):
        return ''
    if origin['kind'] == 'agent':
        source = saved_from_words(origin)
        if origin.get('agent'):
            # Translators: where a document of the library came from; {agent} is an agent's name, {source} a web address, a
            # file, or words such as "written by the agent".
            return _('Saved by the agent {agent}: {source}').format(agent=origin['agent'], source=source)
        return _('Saved by an agent: {source}').format(source=source)
    return _('From the MCP server {server}: {address}').format(server=origin.get('server') or '',
                                                               address=origin.get('address') or '')


def _stale(facts) -> dict:
    found = facts.get(STALE) if isinstance(facts, dict) else None
    return found if isinstance(found, dict) and found.get('why') in STALE_WHY else {}


def stale_session(facts) -> Optional[str]:
    """The session another agent of which is known to have changed or made the file a call would have replaced; None for none."""
    found = _stale(facts).get('contextId')
    return found if isinstance(found, str) and found else None


def stale_words(facts, title: Optional[str] = None) -> Optional[str]:
    """Why a call wrote nothing, for a person, where the file is not what its agent last saw; None for any other call. `title`
    is that of `stale_session` as it is now, made visible by the caller; None where it is not known, or gone."""
    why = _stale(facts).get('why')
    if why is None:
        return None
    if why == 'session':
        return (_('“{session}” changed the file since this agent read it. Nothing was written.').format(session=title) if title
                else _('Another session changed the file since this agent read it. Nothing was written.'))
    if why == 'made':
        if title:
            return _('“{session}” made a file here since this agent looked. Nothing was written.').format(session=title)
        return (_('Another session made a file here since this agent looked. Nothing was written.') if stale_session(facts)
                else _('A file was made here since this agent looked. Nothing was written.'))
    return {'agent': _('Another agent of this run changed the file since this agent read it. Nothing was written.'),
            'changed': _('The file changed since this agent read it, and Tureen does not know who changed it. Nothing was '
                         'written.'),
            'deleted': _('The file was deleted since this agent read it. Nothing was written.')}[why]
