"""Noticing an agent's run that is stuck (conductor.md, "Agent loop": the four rules of OpenHands' stuck detector),
read from the run's log alone, so that what is seen holds across stretches and a restart. No widgets.

What is looked at are the run's moves since the last message from the user (its task, or one sent to it while it
worked), the last `WINDOW` of them: each reply of the model that did not fail, and each call a reply made, with its
result. A request that failed is the host's doing, not the model's: it is no move, and does not break a run of
them. A call is its tool's name and its arguments as the model gave them; two results are the same when their
content is, and a result is an error when its call did not end `ok`. A recipe's check (WP-231), the call Tureen makes
after an answer, is no move of the model's: its answer is, as a reply that called something (its check), so that
answers given back by a failing check are not taken for a monologue, nor the check's runs for a repeated call. The
searches a model's host made (`hosted`, WP-254) and the run's permit for them (`permit`) are no moves either: they
are not the model's calls, and each would look like the same call. Nor is a wait that came back with nothing it waited
for (`wait_agent` whose seconds passed, its result marked `waiting` in its facts, `tools.types.only_waited`, WP-257):
waiting again is no repeated move; a wait that gave an ending is a call as any. A message telling the agent that a
sub-agent ended (`subagents.TOLD`, WP-258) is the run's words, not the user's: it begins nothing again. The moves are
one agent's (`agent.owner`): its owner's, the run's first agent's unless another is named.

- `repeated_call`: the last four calls are one call, with one result.
- `repeated_error`: the same, the result an error. At the third the model is warned (`warning_due`): the request
  after it is sent `WARNING`, after the third call's result, and its reply's end is marked `warned` with the third
  call's id, so the log says it was given; it is not given for that call again, but stays in its place, after that
  result, in every later request that sends it (`loop.told`). A fourth stops the run.
- `monologue`: the last three moves are replies that called nothing.
- `alternating`: the last six calls are two calls taking turns, A, B, A, B, A, B, each with one result.
"""
from gettext import gettext as _
import json
from typing import Optional

from .. import called
from ..engine import events as ev
from ..tools.types import only_waited
from . import owner as owners
from .subagents import TOLD

# How many of the run's latest moves are looked at.
WINDOW = 20
# The rules, by the names a run's closing gives them (`stuck`).
REPEATED_CALL, REPEATED_ERROR, MONOLOGUE, ALTERNATING = 'repeated_call', 'repeated_error', 'monologue', 'alternating'
RULES = (REPEATED_CALL, REPEATED_ERROR, MONOLOGUE, ALTERNATING)
# The mark on a reply's end that says the warning was sent with its request.
WARNED = 'warned'
# What a model reads after the third same error running, from the next request on, after that error's result.
# Words a model reads: English.
WARNING = ('Your last three tool calls were the same call, with the same arguments, and each failed the same way. '
           'Do not make that call again: change its arguments, use another tool, or answer. If it fails a fourth '
           'time, the run stops.')
_REPLY, _CALL = 'reply', 'call'
_FAILED = 'failed'  # a reply's end that failed (`chat_run.FAILED`)


def note(rule: str) -> str:
    """What a person reads of a run stopped by `rule` (the closing's `note`)."""
    return {REPEATED_CALL: _('Stopped: the same tool call gave the same result four times running.'),
            REPEATED_ERROR: _('Stopped: the same tool call failed the same way four times running.'),
            MONOLOGUE: _('Stopped: three replies in a row called no tool and gave no answer.'),
            ALTERNATING: _('Stopped: two tool calls took turns six times, with the same results.')}[rule]


def _ours(event: dict) -> dict:
    return (event.get('metadata') or {}).get(ev.TUREEN) or {}


def _canonical(value) -> str:
    """A call's arguments, or a result's content, as text two equal ones share: JSON with its keys sorted, a string
    that holds JSON read first."""
    if isinstance(value, str):
        try:
            value = json.loads(value)
        except (TypeError, ValueError, RecursionError):
            return value
    try:
        return json.dumps(value, sort_keys=True, ensure_ascii=False)
    except (TypeError, ValueError, RecursionError):
        return repr(value)


def _call_of(event: dict) -> tuple:
    """A call as the model made it, from its start: (its tool's name, its arguments); one through `call_tool` as the call
    it makes (`called`)."""
    made = _ours(event).get('call')
    function = made.get('function') if isinstance(made, dict) else None
    if not isinstance(function, dict):
        return event.get('toolCallName'), ''
    name, arguments = called.called(function.get('name', event.get('toolCallName')), function.get('arguments'))
    return name, _canonical(arguments)


def _read(history, owner=None) -> tuple:
    """(the moves of the agent `owner` since its last message from the user, the ids of the calls a warning was sent
    for). A wait whose result is marked `waiting` (`only_waited`) is passed over, as a search the host made is."""
    moves: list = []
    replies: dict = {}
    users, starts, warned = set(), {}, set()
    for _sequence, event in history:
        if not owners.mine(event, owner):
            continue
        kind = event['type']
        if kind == ev.TEXT_MESSAGE_START and event.get('role') == 'user':
            users.add(event['messageId'])
            if TOLD not in _ours(event):
                moves, replies = [], {}
        elif kind == ev.TEXT_MESSAGE_END and event['messageId'] not in users:
            ours = _ours(event)
            if ours.get('status') == _FAILED:
                continue
            if ours.get(WARNED):
                warned.add(ours[WARNED])
            replies[event['messageId']] = {'move': _REPLY, 'called': False}
            moves.append(replies[event['messageId']])
        elif kind == ev.TOOL_CALL_START and _ours(event).get('origin') != ev.ENGINE:
            if _ours(event).get('hosted') is True or _ours(event).get('permit') is True:
                continue  # a search the model's host made, or the run's permit for it (WP-254): no call of the model's
            if event.get('parentMessageId') in replies:
                replies[event['parentMessageId']]['called'] = True
            if _ours(event).get('check') is True:
                continue  # a recipe's check, Tureen's call after an answer (WP-231): the model's move is the answer
            starts[event['toolCallId']] = _call_of(event)
        elif kind == ev.TOOL_CALL_RESULT and event['toolCallId'] in starts:
            if only_waited(_ours(event)):
                del starts[event['toolCallId']]  # a wait that came back with nothing: no move (WP-257)
                continue
            moves.append({'move': _CALL, 'id': event['toolCallId'], 'call': starts[event['toolCallId']],
                          'result': _canonical(event.get('content')),
                          'error': _ours(event).get('ending') != ev.ENDED_OK})
    return moves[-WINDOW:], warned


def _same(one: dict, other: dict) -> bool:
    return (one['call'], one['result'], one['error']) == (other['call'], other['result'], other['error'])


def _calls(moves) -> list:
    return [move for move in moves if move['move'] == _CALL]


def stuck(history, owner=None) -> Optional[str]:
    """The rule the run's log `history` (`RunContext.history()`) shows the agent `owner` stuck by, or None."""
    moves, _warned = _read(history, owner)
    calls = _calls(moves)
    last = calls[-4:]
    if len(last) == 4 and all(_same(move, last[0]) for move in last):
        return REPEATED_ERROR if last[0]['error'] else REPEATED_CALL
    silent = 0
    for move in reversed(moves):
        if move['move'] != _REPLY or move['called']:
            break
        silent += 1
    if silent >= 3:
        return MONOLOGUE
    six = calls[-6:]
    if len(six) == 6 and not _same(six[0], six[1]) and all(_same(move, six[index % 2]) for index, move in enumerate(six)):
        return ALTERNATING
    return None


def warning_due(history, owner=None) -> Optional[str]:
    """The id of the third of three calls running that are one call failing the same way, when no reply that did not
    fail was sent the warning for it; else None. The next request is sent `WARNING` after the call's result, and its
    reply marked with it; every later request that sends the call keeps it there. Of the agent `owner`'s moves."""
    moves, warned = _read(history, owner)
    calls = _calls(moves)
    last = calls[-3:]
    if len(last) < 3 or not last[0]['error'] or not all(_same(move, last[0]) for move in last):
        return None
    if len(calls) > 3 and _same(calls[-4], last[0]):
        return None  # a fourth: the run is stuck, not warned
    return None if last[-1]['id'] in warned else last[-1]['id']


__all__ = ['ALTERNATING', 'MONOLOGUE', 'REPEATED_CALL', 'REPEATED_ERROR', 'RULES', 'WARNED', 'WARNING', 'WINDOW', 'note',
           'stuck', 'warning_due']
