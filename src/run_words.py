"""The words for a stored run as a person reads it, the same from a terminal (`tureen history`) and in the window's
Activity window: when it was, how a run ended or where it stands, how a call ended, and what a run cost. No widgets
and no engine: each reads what it is given (a record's or a row's time, the reader's fields of a run or a call, a
run the reader folded), and `read_runs` pages a session's runs through the read it is handed. A command loads this
module, so it loads nothing of the reader or the window's until a function asks."""
from gettext import gettext as _
import time
from datetime import datetime
from decimal import Decimal
from typing import Callable

# How many runs one read of a session asks for (`sessions/read`).
PAGE = 20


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


def _cost(given: dict):
    cost = given.get('cost')
    found = cost.get('amount') if isinstance(cost, dict) else None
    return found if isinstance(found, (int, float)) and not isinstance(found, bool) else None


def spending(reader):
    """What a run has spent as its log says: (the cost known, in US dollars, or None; whether some is not known).
    A reply's cost is on its end, a tool's on its result, a summary's of earlier work on its record; a reply a host
    answered, a call that asked a model, or a summary, with no cost is spending not known."""
    from .engine import events as ev
    from .engine import reader as rd
    known, unknown = None, False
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


def cost_words(known, unknown: bool) -> str:
    """What runs cost, in words: the amount known, in US dollars, and whether some of it is not known."""
    from .model_summary import amount
    if known is None:
        return _('cost not known') if unknown else _('no cost')
    spent = amount(Decimal(str(known)))
    # Translators: what a run cost, in US dollars.
    return _('${0}, and some cost not known').format(spent) if unknown else _('${0}').format(spent)
