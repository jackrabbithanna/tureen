"""The executor: the one way a tool call is run. Every kind that runs tools hands it a model reply's calls.

`Executor.run_calls(context, tools, calls)` takes the calls of one reply in a run and gives a `Settled` for each,
in the order of the calls. It works in two steps, each read from the run's log and from nothing kept between
stretches, so that a later stretch can settle calls an earlier one wrote:

1. `write_calls` writes each call into the log as the model made it (TOOL_CALL_START, _ARGS, _END), malformed
   calls included, as the chat writes a call it leaves to the user: under a new id of the log's own, unique in the
   session, with the model's call as it came (its own id among it) under Tureen's key as `call`. Models give ids
   such as `call_0` again in every turn; a context is built from the model's call kept there.
2. `settle` checks each call's name and arguments, gets its risk, gathers the facts and runs the policy check on
   each in order before any tool starts, runs the allowed ones (up to `limits.parallel_tool_calls` at once, each on
   a thread of its own with its own cancel, which a stop of the run sets off), and writes TOOL_CALL_RESULT for each
   in the order of the calls.

What a result is in the log: its `content` is the text the model reads (the tool's summary, then its structured
result as compact JSON; or the words of a refusal or an error). Its `metadata`, under Tureen's key, says how the
call ended (`ending`, one of `events.ENDINGS`; `code` for a refusal or a fault) and carries what the tool gave
beside it: `allowedBy`, `risk`, `site`, `artifact`, `structured`, small `content` parts with no bytes, `host`,
`model`, `cost`, `elapsedSeconds`.

No one is asked yet: a verdict of `Ask` or `Limit` is a refusal (`_not_asked`), and WP-64 replaces exactly that.
Words a model reads are English and not translated.

Decided, and not to change here: every call of a reply is checked before any tool starts, so a rule changed while
a reply's calls run bites from the next reply; the spend handed to the check is what tools' results reported (the
run's own model cost is added by the kind that knows it); `risk()` runs on the kind's thread with no cancel, so a
tool keeps it quick.
"""
import json
import logging
import math
import threading
import time
from dataclasses import dataclass, field
from typing import Any, Iterable, Optional

from gi.repository import Gio

from ..engine import events as ev
from . import policy
from .registry import ToolSet
from .types import Risk, ToolContext, ToolResult, as_risk

log = logging.getLogger(__name__)

# Whether a profile has somebody to approve a call today: a window for `tab` and `agent`; nobody yet for a command
# (`cli`) or an outside MCP client (`mcp`).
APPROVERS = {'tab': True, 'agent': True, 'cli': False, 'mcp': False}

PARALLEL = 'limits.parallel_tool_calls'
# Content parts, and the structured result, are kept in a result's metadata when each comes to no more than this,
# as JSON; the text the model reads always carries the structured result.
CONTENT_BYTES = 16 * 1024
# How long the calls still running are waited for once they are told to stop (the run stopped, or a write was
# refused); a tool that takes no notice by then is given up on and its thread left to end by itself.
STOP_WAIT_SECONDS = 3.0
# The `code` of a result that is not the policy's own refusal.
NEEDS_APPROVAL = 'approval'  # the policy would ask, and this package does not
OVER_LIMIT = 'limit'  # the policy says a limit is reached
NO_RISK = 'risk'  # the tool could not say the call's risk
MALFORMED = 'malformed'  # the call is not a call: no name, or arguments that are not an object
UNKNOWN = 'unknown'  # no tool of that name in the set
ARGUMENTS = 'arguments'  # the arguments do not fit the tool's schema
RAISED = 'raised'  # the tool raised
NOT_A_RESULT = 'not_a_result'  # the tool returned something that is not a ToolResult


@dataclass
class Written:
    """A call as the log holds it: its id in the log, its name ('' when the model gave none), its arguments as text,
    and the model's own id for it (None when it gave none), which a provider is answered with."""
    call_id: str
    name: str
    arguments: str
    model_id: Optional[str] = None


@dataclass
class Settled:
    """How one call ended. `content` is what the model reads; `metadata` is what the result's metadata holds under
    Tureen's key; `result` is the tool's own, when it ran and returned one; `message_id` the result's id in the log.
    `call_id` is the call's id in the log; `model_id` the model's own id for it, None when it gave none."""
    call_id: str
    name: str
    ending: str
    content: str
    metadata: dict = field(default_factory=dict)
    result: Optional[ToolResult] = None
    message_id: str = ''
    model_id: Optional[str] = None

    @property
    def code(self) -> Optional[str]:
        return self.metadata.get('code')


@dataclass
class _Call:
    """One call while it is settled."""
    written: Written
    tool: Any = None
    arguments: Optional[dict] = None
    risk: Optional[Risk] = None
    allowed_by: Optional[str] = None
    settled: Optional[Settled] = None
    cancel: Any = None
    thread: Optional[threading.Thread] = None
    outcome: Any = None  # what the tool's thread gave: (result or exception, seconds)


def _text(arguments: Any) -> str:
    """A call's arguments as the log keeps them. None or '' (a tool with no parameters, as some servers send it) is
    the empty object."""
    if arguments is None or arguments == '':
        return '{}'
    if isinstance(arguments, str):
        return arguments
    try:
        return json.dumps(arguments, ensure_ascii=False, allow_nan=False)
    except (TypeError, ValueError, RecursionError):
        return ''


def _parsed(text: str) -> Any:
    try:
        return json.loads(text)
    except (TypeError, ValueError, RecursionError):
        return text


def _ours(event: dict) -> dict:
    return (event.get('metadata') or {}).get(ev.TUREEN) or {}


def _compact(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, allow_nan=False, separators=(',', ':'))


def _has_bytes(value: Any) -> bool:
    """Whether a content part carries bytes: `data`, `blob`, or a `data:` URL anywhere inside it."""
    if isinstance(value, dict):
        return 'data' in value or 'blob' in value or any(_has_bytes(inner) for inner in value.values())
    if isinstance(value, list):
        return any(_has_bytes(inner) for inner in value)
    return isinstance(value, str) and value[:5].lower() == 'data:'


def _small_parts(parts: Any) -> Optional[list]:
    """The content parts a result's metadata keeps: those with no bytes (an image is an artifact), when small."""
    if not isinstance(parts, list):
        return None
    kept = [part for part in parts if isinstance(part, dict) and not _has_bytes(part)]
    try:
        text = _compact(kept)
    except (TypeError, ValueError, RecursionError):
        return None
    return kept if kept and len(text.encode('utf-8')) <= CONTENT_BYTES else None


def _number(value: Any) -> bool:
    return (isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(value)
            and value >= 0)


def _ill_typed(result: ToolResult) -> Optional[str]:
    """What is wrong with a result whose fields the event's schema or the store's JSON would refuse; None when
    nothing is."""
    if not isinstance(result.summary, str):
        return 'summary'
    if result.error is not None and not isinstance(result.error, str):
        return 'error'
    for key in ('artifact',):
        if getattr(result, key) is not None and not isinstance(getattr(result, key), str):
            return key
    for key in ('host', 'model'):
        if not isinstance(getattr(result, key), str):
            return key
    content = result.content
    if not isinstance(content, list) or not all(isinstance(part, dict) for part in content):
        return 'content'
    if any(part.get('type') == 'text' and not isinstance(part.get('text'), str) for part in content):
        return 'content'
    if result.structured is not None and not isinstance(result.structured, dict):
        return 'structured'
    try:
        _compact([content, result.structured])
    except (TypeError, ValueError, RecursionError):
        return 'content' if result.structured is None else 'structured'
    if result.cost is not None and not _number(result.cost):
        return 'cost'
    if not _number(result.elapsed_seconds):
        return 'elapsed_seconds'
    return None


def _model_call(call: Any) -> Optional[dict]:
    """The model's call as the start event keeps it under Tureen's key (`call`), as the chat keeps a call: when it
    is an object JSON can hold."""
    if not isinstance(call, dict):
        return None
    try:
        return json.loads(_compact(call))
    except (TypeError, ValueError, RecursionError):
        return None


class Executor:
    """Made once from the application's parts: `settings` (a `SettingsDatabase`), `rules` (a `RuleDatabase`),
    `runs` (the `RunDatabase`, for the session's settings and the run's log as stored) and the app's `services`,
    handed to each tool. Holds no run's state."""

    def __init__(self, settings, rules, runs, services=None):
        self.settings, self.rules, self.runs, self.services = settings, rules, runs, services

    def run_calls(self, context, tools: ToolSet, calls: Iterable[Any], parent: Optional[str] = None) -> list:
        """Write the calls of one model reply and settle them: a `Settled` for each, in their order. `calls` are in
        the wire shape, `{'id'?, 'function': {'name', 'arguments'}}`; `parent` is the reply's message id. Raises
        `Stopped` when the run is stopped meanwhile: the engine then gives each call left open its result."""
        return self.settle(context, tools, self.write_calls(context, calls, parent))

    # Writing the calls.

    def write_calls(self, context, calls: Iterable[Any], parent: Optional[str] = None) -> list:
        """Write each call into the run's log, in order; the `Written` calls. Each gets a new id of the log's own,
        whatever id the model gave, and keeps the model's call under Tureen's key as `call` (the chat's way). A
        call with no name is written with the name ''."""
        written = []
        for call in calls:
            function = call.get('function') if isinstance(call, dict) else None
            name = function.get('name') if isinstance(function, dict) else None
            name = name if isinstance(name, str) else ''
            text = _text(function.get('arguments') if isinstance(function, dict) else None)
            given = call.get('id') if isinstance(call, dict) else None
            model_id = given if isinstance(given, str) and given else None
            kept = _model_call(call)
            call_id = context.tool_call(name, text, parent=parent,
                                        metadata=ev.tureen_metadata(call=kept) if kept is not None else None)
            written.append(Written(call_id, name, text, model_id))
        return written

    def open_calls(self, context) -> list:
        """The model's calls in the run's log that are closed (their TOOL_CALL_END is stored) and have no result yet,
        in order, as `Written`, the model's own id read back from the start's `call`: what a later stretch settles.
        Calls the engine made itself are not among them. Calls a stretch left to the user (`Pending`, the chat's
        playground) are: a caller must leave those out (WP-64 decides how)."""
        starts, ended, answered = {}, set(), set()
        for row in self._rows(context):
            event = row['event']
            ours = _ours(event)
            if row['type'] == ev.TOOL_CALL_START and ours.get('origin') != ev.ENGINE:
                given = (ours.get('call') or {}).get('id') if isinstance(ours.get('call'), dict) else None
                starts[event['toolCallId']] = Written(event['toolCallId'], event['toolCallName'],
                                                      row['content'] or '',
                                                      given if isinstance(given, str) and given else None)
            elif row['type'] == ev.TOOL_CALL_END:
                ended.add(event['toolCallId'])
            elif row['type'] == ev.TOOL_CALL_RESULT:
                answered.add(event['toolCallId'])
        return [call for call_id, call in starts.items() if call_id in ended and call_id not in answered]

    # Settling them.

    def settle(self, context, tools: ToolSet, written: Iterable[Written]) -> list:
        """Check, decide, run and answer calls already in the log; a `Settled` for each, in order."""
        calls = [_Call(one) for one in written]
        made, spent = self._so_far(context)
        session = self._session(context)
        tool_context = ToolContext(profile=context.profile, session_id=context.context_id, run_id=context.task_id,
                                   settings=dict(context.settings), services=self.services)
        used: list = []
        # Checks first, one call at a time and in order, before any tool starts.
        for call in calls:
            self._check(call, tools, tool_context)
            if call.settled is not None:
                continue
            verdict = policy.check(self._facts(context, call, session, made, spent))
            if isinstance(verdict, policy.Allow):
                call.allowed_by = verdict.by
                used.extend(verdict.rule_ids)
                made += 1
            elif isinstance(verdict, policy.Refuse):
                used.extend(verdict.rule_ids)
                call.settled = self._ended(call, ev.ENDED_REFUSED, verdict.reason, code=verdict.code)
            else:
                call.settled = self._not_asked(call, verdict)
        if used:
            ids = list(dict.fromkeys(used))
            try:
                context.store(lambda: self.rules.mark_used(ids))
            except Exception:
                # Only when a rule was last used is lost; the calls are settled all the same.
                log.warning('The rules %s could not be marked used', ids, exc_info=True)
        self._run(context, calls, tool_context)
        return [call.settled for call in calls]

    def _check(self, call: _Call, tools: ToolSet, tool_context: ToolContext):
        """The call's tool, arguments and risk; or its ending, settled, when they cannot be had."""
        written = call.written
        checked = tools.check_call({'function': {'name': written.name, 'arguments': _parsed(written.arguments)}})
        if checked.tool is None or checked.arguments is None or checked.error is not None:
            if checked.tool is not None:
                code = ARGUMENTS
            elif written.name.strip() and written.name not in tools and isinstance(_parsed(written.arguments), dict):
                code = UNKNOWN
            else:
                code = MALFORMED
            call.settled = self._ended(call, ev.ENDED_INVALID, checked.error or 'The tool call is malformed.',
                                       code=code)
            return
        call.tool, call.arguments = checked.tool, checked.arguments
        try:
            call.risk = as_risk(checked.tool.risk(checked.arguments, tool_context))
        except Exception as exc:
            call.settled = self._ended(call, ev.ENDED_ERROR, f'The tool {written.name} could not say what this '
                                                             f'call may do: {exc}', code=NO_RISK)

    def _facts(self, context, call: _Call, session: Optional[dict], made: int, spent: Optional[float]):
        risk = call.risk
        assert risk is not None and call.tool is not None and call.arguments is not None
        allowed = None
        if risk.host_id is not None:
            layer = context.request.get('allowedModels')
            allowed = self.settings.is_allowed(context.profile, risk.host_id, risk.model, session=session,
                                               request={'allowedModels': layer} if layer is not None else None)
        rules = self.rules.matching(context.profile, tool=call.tool.name, host_id=risk.host_id, model=risk.model,
                                    site=risk.site)
        return policy.Call(call.tool, risk, call.arguments, context.kind, context.profile, context.settings,
                           host_id=risk.host_id, model=risk.model, model_allowed=allowed, rules=rules,
                           tool_calls=made, spent=spent, can_ask=APPROVERS.get(context.profile, False))

    def _not_asked(self, call: _Call, verdict) -> Settled:
        """A verdict this package does not ask about, as a refusal the model reads. WP-64 asks instead."""
        name = call.written.name
        if isinstance(verdict, policy.Limit):
            what = ('its limit of tool calls' if verdict.key == policy.MAX_TOOL_CALLS
                    else 'its cost budget')
            return self._ended(call, ev.ENDED_REFUSED, f'The run has reached {what}, so {name} was not run.',
                               code=OVER_LIMIT, limit=verdict.key)
        return self._ended(call, ev.ENDED_REFUSED, f'The call to {name} needs the user\'s approval, which was not '
                                                   'given, so it was not run.', code=NEEDS_APPROVAL)

    def _ended(self, call: _Call, ending: str, words: str, result: Optional[ToolResult] = None, **fields) -> Settled:
        ours: dict = {'ending': ending, **fields}
        if call.allowed_by is not None:
            ours['allowedBy'] = call.allowed_by
        if call.risk is not None:
            ours['risk'] = call.risk.risk_class
            if call.risk.site is not None:
                ours['site'] = call.risk.site
        return Settled(call.written.call_id, call.written.name, ending, words, ours, result,
                       model_id=call.written.model_id)

    # Running the allowed ones, and answering every call in order.

    def _run(self, context, calls: list, tool_context: ToolContext):
        waiting = [call for call in calls if call.settled is None]
        at_once = context.settings.get(PARALLEL)
        at_once = at_once if isinstance(at_once, int) and not isinstance(at_once, bool) and at_once >= 1 else \
            policy.DEFAULTS[PARALLEL].default
        done = threading.Condition()
        running: list = []
        answered = 0

        def woken():
            with done:
                done.notify_all()
        context.on_cancel(woken)  # a stop wakes the wait below, though no tool has ended
        try:
            while True:
                with done:
                    for call in [call for call in running if call.outcome is not None]:
                        running.remove(call)
                        if call.thread is not None:
                            call.thread.join()
                        call.settled = self._from_tool(call)
                # Each result as soon as those before it have theirs: the log keeps the order of the calls.
                while answered < len(calls) and calls[answered].settled is not None:
                    self._answer(context, calls[answered])
                    answered += 1
                if answered == len(calls):
                    return
                context.check()
                with done:
                    while waiting and len(running) < at_once:
                        context.check()  # no tool starts once the run is stopped
                        call = waiting.pop(0)
                        self._start(context, call, tool_context, done)
                        running.append(call)
                    if running and all(call.outcome is None for call in running) and not context.stopping:
                        done.wait()
        finally:
            self._give_up(running, done)

    @staticmethod
    def _give_up(running: list, done: threading.Condition):
        """After a stop or a refused write: tell every call still running to stop, wait for them no longer than
        `STOP_WAIT_SECONDS`, and leave a tool that takes no notice to end by itself."""
        if not running:
            return
        for call in running:
            call.cancel.cancel()
        with done:
            done.wait_for(lambda: all(call.outcome is not None for call in running), STOP_WAIT_SECONDS)
            for call in running:
                if call.outcome is None:
                    log.warning('The tool %s took no notice of its stop; its thread %s is left to end by itself',
                                call.written.name, call.thread.name if call.thread is not None else None)
                elif call.thread is not None:
                    call.thread.join()

    def _start(self, context, call: _Call, tool_context: ToolContext, done: threading.Condition):
        call.cancel = Gio.Cancellable()
        context.on_cancel(call.cancel)  # a stop of the run cancels it at once

        def work():
            began = time.monotonic()
            try:
                outcome: Any = call.tool.run(call.arguments, tool_context, call.cancel)
            except BaseException as exc:
                log.warning('The tool %s raised', call.written.name, exc_info=True)
                outcome = exc
            with done:
                call.outcome = (outcome, time.monotonic() - began)
                done.notify_all()
        thread = threading.Thread(target=work, name=f'TureenTool {call.written.name}', daemon=True)
        try:
            thread.start()
        except Exception as exc:  # no thread to be had: the call failed, and nothing is left to join
            log.warning('The tool %s could not be started', call.written.name, exc_info=True)
            call.outcome = (exc, 0.0)
            return
        call.thread = thread

    def _from_tool(self, call: _Call) -> Settled:
        """What a tool's run gave, as the call's ending."""
        outcome, seconds = call.outcome
        name = call.written.name
        if isinstance(outcome, BaseException):
            return self._ended(call, ev.ENDED_ERROR, f'The tool {name} failed: {str(outcome) or type(outcome).__name__}',
                               code=RAISED, elapsedSeconds=seconds)
        if not isinstance(outcome, ToolResult):
            return self._ended(call, ev.ENDED_ERROR, f'The tool {name} did not return a result.', code=NOT_A_RESULT,
                               elapsedSeconds=seconds)
        wrong = _ill_typed(outcome)
        if wrong is not None:
            return self._ended(call, ev.ENDED_ERROR, f'The tool {name} returned a result whose {wrong} is not '
                                                     'what a result holds.', code=NOT_A_RESULT, elapsedSeconds=seconds)
        if not outcome.elapsed_seconds:
            outcome.elapsed_seconds = seconds
        figures: dict = {'elapsedSeconds': outcome.elapsed_seconds}
        for key, value in (('artifact', outcome.artifact), ('host', outcome.host), ('model', outcome.model)):
            if value:
                figures[key] = value
        if outcome.cost is not None:
            figures['cost'] = ev.cost(outcome.cost)
        parts = _small_parts(outcome.content)
        if parts is not None:
            figures['content'] = parts
        if outcome.error is not None:
            ending = ev.ENDED_CANCELLED if call.cancel.is_cancelled() else ev.ENDED_ERROR
            return self._ended(call, ending, str(outcome.error), outcome, **figures)
        words = outcome.summary or ''
        if outcome.structured is not None:
            structured = _compact(outcome.structured)
            if len(structured.encode('utf-8')) <= CONTENT_BYTES:
                figures['structured'] = outcome.structured
            words = f'{words}\n{structured}' if words else structured
        elif not words:
            words = ''.join(part.get('text', '') for part in parts or () if part.get('type') == 'text')
        ending = ev.ENDED_CANCELLED if call.cancel.is_cancelled() else ev.ENDED_OK
        return self._ended(call, ending, words, outcome, **figures)

    def _answer(self, context, call: _Call):
        settled = call.settled
        assert settled is not None
        settled.message_id = context.tool_result(settled.call_id, settled.content,
                                                 metadata=ev.tureen_metadata(**settled.metadata))

    # What the run's log says.

    def _rows(self, context) -> list:
        return self.runs.read_events(context.task_id)

    def _so_far(self, context) -> tuple:
        """What the run did before: how many of the model's calls the policy let run, and what the results cost in
        all (None when none said). A call counts when its result says what allowed it (`allowedBy`); calls the
        engine made itself (`origin: engine`), refused ones, unfit ones and ones not yet settled do not."""
        model_calls, made, costs = set(), 0, []
        for row in self._rows(context):
            event = row['event']
            if row['type'] == ev.TOOL_CALL_START and _ours(event).get('origin') != ev.ENGINE:
                model_calls.add(event['toolCallId'])
            elif row['type'] == ev.TOOL_CALL_RESULT:
                ours = _ours(event)
                if event['toolCallId'] in model_calls and ours.get('allowedBy'):
                    made += 1
                cost = ours.get('cost')
                if isinstance(cost, dict) and _number(cost.get('amount')):
                    costs.append(cost['amount'])
        return made, (sum(costs) if costs else None)

    def _session(self, context) -> Optional[dict]:
        row = self.runs.get_session(context.context_id)
        return row['settings'] if row else None


__all__ = ['APPROVERS', 'Executor', 'Settled', 'Written']
