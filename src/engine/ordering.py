"""The rules for the daemon as writer: what may follow what in one run's events, across its stretches.

AG-UI's rules for a stream (a stream opens with RUN_STARTED or RUN_ERROR; what a stretch opens it closes
before RUN_FINISHED; ids and owners agree), and Tureen's tightenings of them, each marked. One `StreamOrder`
follows one run; `check` refuses an event that breaks a rule before it is stored, and changes nothing then.
"""
from typing import Iterable, Optional

from . import events as ev
from .schema import validate_event

NONE, ACTIVE, FINISHED, FAILED = 'none', 'active', 'finished', 'failed'
_SPAN = {ev.REASONING_START: 'start', ev.REASONING_END: 'end'}
_MESSAGE = {ev.TEXT_MESSAGE_START: 'start', ev.TEXT_MESSAGE_CONTENT: 'piece', ev.TEXT_MESSAGE_END: 'end'}
_REASONING = {ev.REASONING_MESSAGE_START: 'start', ev.REASONING_MESSAGE_CONTENT: 'piece', ev.REASONING_MESSAGE_END: 'end'}
_CALL = {ev.TOOL_CALL_START: 'start', ev.TOOL_CALL_ARGS: 'piece', ev.TOOL_CALL_END: 'end'}


class OrderViolation(ValueError):
    """An event that may not come where it was written."""


class StreamOrder:
    """One run's stream as written so far, and the check of the next event against it.

    `run_ids` are stretch ids the session has already used; `message_ids` are message ids it holds.
    """

    def __init__(self, thread_id: Optional[str] = None, run_ids: Iterable[str] = (), message_ids: Iterable[str] = ()):
        self.thread_id = thread_id
        self.state = NONE
        self.run_id: Optional[str] = None
        self.used_runs = set(run_ids)
        self.messages = set(message_ids)  # Tureen: a message id is used once in a session
        self.calls: dict = {}             # toolCallId -> 'open', 'ended' or 'answered', across stretches
        self.call_owners: dict = {}       # toolCallId -> the owner that started it (None, the run's), across stretches
        self.interrupts: Optional[list] = None  # the interrupts the last stretch ended with, still to be answered
        self._new_stretch()

    def _new_stretch(self):
        self.open: dict = {'message': {}, 'reasoning': {}, 'span': {}, 'call': {}}  # id -> owner
        self.made: dict = {'message': {}, 'call': {}}  # what opened each id in this stretch, for a reopening to agree with
        self.steps: set = set()      # (owner, stepName)
        self.active: set = set()     # subagents announced and not ended
        self.announced: set = set()  # every subagent announced in this stretch
        self.parents: dict = {}      # each subagent announced with a parent: its parent
        self.attributed: set = set()  # subagent ids seen on events before any announcement
        self.started_calls: list = []
        self.given_tool_messages: dict = {}  # tool messages in the input, by toolCallId

    def descendants(self, subagent) -> set:
        """Every subagent of this stretch that descends from `subagent`, by `parentSubagentRunId`."""
        found: set = set()
        for child in self.parents:
            parent = self.parents[child]
            while parent is not None and parent != subagent:
                parent = self.parents.get(parent)
            if parent == subagent:
                found.add(child)
        return found

    def check(self, event: dict) -> dict:
        """Refuse `event` unless it may come next; take it into account and return it if it may."""
        validate_event(event)
        kind = event['type']
        if kind not in ev.EMITTED:
            raise OrderViolation(f'Tureen does not emit {kind}')
        if self.state == NONE and kind not in (ev.RUN_STARTED, ev.RUN_ERROR):
            raise OrderViolation(f'A stream begins with RUN_STARTED or RUN_ERROR, not {kind}')
        if self.state == FAILED and kind != ev.RUN_STARTED:
            raise OrderViolation(f'{kind} after RUN_ERROR; only RUN_STARTED may follow it')
        if self.state == FINISHED and kind not in (ev.RUN_STARTED, ev.RUN_ERROR):
            raise OrderViolation(f'{kind} after RUN_FINISHED; only RUN_STARTED or RUN_ERROR may follow it')
        if kind == ev.RUN_STARTED:
            self._started(event)
        elif kind == ev.RUN_FINISHED:
            self._finished(event)
        elif kind == ev.RUN_ERROR:
            self.state, self.interrupts = FAILED, None
            for call, state in self.calls.items():
                if state == 'open':
                    self.calls[call] = 'ended'  # RUN_ERROR ends it; Tureen's restart rule gives it a result
        else:
            self._inside(kind, event)
        return event

    def check_all(self, events: Iterable[dict]):
        for event in events:
            self.check(event)
        return self

    # The run.

    def _started(self, event):
        if self.state == ACTIVE:
            raise OrderViolation('RUN_STARTED while a stretch is open')
        run_id, thread_id, given = event['runId'], event['threadId'], event.get('input')
        if self.thread_id is not None and thread_id != self.thread_id:
            raise OrderViolation(f'RUN_STARTED for thread {thread_id}, in a run of thread {self.thread_id}')
        if run_id in self.used_runs:
            raise OrderViolation(f'runId {run_id} is used twice in the session')
        # Tureen: always with the protocol version and the request echoed.
        if 'protocolVersion' not in event or given is None:
            raise OrderViolation('RUN_STARTED without protocolVersion and input')
        if (given['threadId'], given['runId']) != (thread_id, run_id):
            raise OrderViolation('RUN_STARTED.input names another thread or run')
        if ev.read_forwarded(given)[1] is None:
            raise OrderViolation(f'RUN_STARTED.input has no request record under forwardedProps.{ev.TUREEN}')
        entries = given.get('resume', [])
        if self.interrupts is not None:
            missing, unknown = ev.uncovered(entries, self.interrupts)
            if missing or unknown:
                raise OrderViolation(f'The resume entries leave {missing} unanswered and name {unknown}, which were not asked')
        elif entries:
            raise OrderViolation('Resume entries on a stretch that continues no interrupt')
        given_ids = [message['id'] for message in given['messages'] if message.get('role') in ('user', 'tool')]
        repeated = [uid for uid in given_ids if uid in self.messages or given_ids.count(uid) > 1]
        if repeated:
            raise OrderViolation(f'Message id {repeated[0]} is used twice')
        self.thread_id, self.run_id, self.state, self.interrupts = thread_id, run_id, ACTIVE, None
        self.used_runs.add(run_id)
        self._new_stretch()
        self.messages.update(given_ids)
        self.given_tool_messages = {message['toolCallId']: message['id'] for message in given['messages']
                                    if message.get('role') == 'tool'}

    def _finished(self, event):
        if (event['threadId'], event['runId']) != (self.thread_id, self.run_id):
            raise OrderViolation('RUN_FINISHED names another thread or run than its RUN_STARTED')
        for family, open_ids in self.open.items():
            if open_ids:
                raise OrderViolation(f'RUN_FINISHED with {family} {sorted(open_ids)[0]} still open')
        if self.steps:
            raise OrderViolation(f'RUN_FINISHED with step {sorted(self.steps)[0][1]} still open')
        if self.active:
            raise OrderViolation(f'RUN_FINISHED with subagent {sorted(self.active)[0]} still active')
        outcome = event.get('outcome')
        if outcome is None:  # Tureen: never left to its default
            raise OrderViolation('RUN_FINISHED without an outcome')
        unanswered = [call for call in self.started_calls if self.calls[call] != 'answered']
        if outcome['type'] == 'success' and outcome.get('pendingToolCallIds', []) != unanswered:
            # AG-UI: the list holds exactly the calls the stretch started and did not answer. Tureen: given whenever
            # there are any, so an absent list means none.
            raise OrderViolation(f'pendingToolCallIds must be {unanswered}')
        if outcome['type'] == 'interrupt':
            ids = [item['id'] for item in outcome['interrupts']]
            if len(set(ids)) != len(ids):
                raise OrderViolation('Two interrupts with one id')
            for item in outcome['interrupts']:
                call = item.get('toolCallId')
                if call is not None and self.calls.get(call) != 'ended':
                    raise OrderViolation(f'An interrupt concerns call {call}, which is not a closed call with no result')
            self.interrupts = outcome['interrupts']
        self.state = FINISHED

    # Inside a stretch.

    def _new_message(self, message_id):
        if message_id in self.messages:
            raise OrderViolation(f'Message id {message_id} is used twice')
        self.messages.add(message_id)

    def _inside(self, kind, event):
        owner = event.get('subagentRunId')
        if kind in _MESSAGE:
            self._streamed('message', _MESSAGE[kind], event['messageId'], owner, event,
                           ('role', 'name') if kind == ev.TEXT_MESSAGE_START else ())
        elif kind in _REASONING:
            self._streamed('reasoning', _REASONING[kind], event['messageId'], owner, event, ())
        elif kind in _SPAN:
            self._streamed('span', _SPAN[kind], event['messageId'], owner, event, ())
        elif kind in _CALL:
            self._call(_CALL[kind], event, owner)
        elif kind == ev.TOOL_CALL_RESULT:
            self._result(event)
        elif kind in (ev.STEP_STARTED, ev.STEP_FINISHED):
            step = (owner, event['stepName'])
            if kind == ev.STEP_STARTED and step in self.steps:
                raise OrderViolation(f"Step {event['stepName']} is already open")
            if kind == ev.STEP_FINISHED and step not in self.steps:
                raise OrderViolation(f"Step {event['stepName']} was not opened by the same owner")
            (self.steps.add if kind == ev.STEP_STARTED else self.steps.discard)(step)
        elif kind == ev.SUBAGENT_STARTED:
            subagent, parent = event['subagentRunId'], event.get('parentSubagentRunId')
            # Tureen: one announced that has ended in this stretch may be announced again under its id, to go on
            # (an agent's sub-agent sent more to do, WP-258); one still active may not.
            if subagent in self.active or subagent in self.attributed:
                raise OrderViolation(f'Subagent {subagent} is announced twice while active, or after events '
                                     'attributed to it')
            if parent is not None and parent not in self.announced:
                raise OrderViolation(f'Subagent {subagent} names parent {parent}, which was not announced')
            if subagent in self.announced and self.parents.get(subagent) != parent:
                raise OrderViolation(f'Subagent {subagent} is announced again with another parent')
            self.announced.add(subagent)
            self.active.add(subagent)
            if parent is not None:
                self.parents[subagent] = parent
        elif kind in (ev.SUBAGENT_FINISHED, ev.SUBAGENT_ERROR):
            if event['subagentRunId'] not in self.active:
                raise OrderViolation(f"{kind} for subagent {event['subagentRunId']}, which is not active")
            self.active.discard(event['subagentRunId'])
        elif kind == ev.CUSTOM and not event['name'].startswith(ev.TUREEN):
            raise OrderViolation(f'A CUSTOM event name begins with {ev.TUREEN}')
        if owner is not None and owner not in self.announced and kind not in ev.SUBAGENT_EVENTS:
            self.attributed.add(owner)

    def _streamed(self, family, step, key, owner, event, fixed):
        open_ids = self.open[family]
        if step == 'start':
            if key in open_ids:
                raise OrderViolation(f"{event['type']} for {key}, which is open")
            values = (owner, *(event.get(name, 'assistant' if name == 'role' else None) for name in fixed))
            if family == 'message':
                made = self.made['message']
                if key in made and made[key] != values:
                    raise OrderViolation(f'Message {key} is reopened with another owner, role or name')
                if key not in made:
                    self._new_message(key)
                made[key] = values
            open_ids[key] = owner
            return
        if key not in open_ids:
            raise OrderViolation(f"{event['type']} for {key}, which is not open")
        if owner is not None and open_ids[key] != owner:
            raise OrderViolation(f"{event['type']} for {key} is attributed to another owner than its start")
        if step == 'end':
            del open_ids[key]

    def _call(self, step, event, owner):
        call = event['toolCallId']
        if step == 'start':
            if call in self.open['call']:
                raise OrderViolation(f'TOOL_CALL_START for {call}, which is open')
            parent = event.get('parentMessageId')
            parent_owner = self.made['message'].get(parent, (owner,))[0] if parent else owner
            if parent_owner != owner:
                raise OrderViolation(f'Call {call} is attributed to another owner than message {parent}')
            values = (owner, event['toolCallName'], parent)
            if call in self.made['call'] and self.made['call'][call] != values:
                raise OrderViolation(f'Call {call} is reopened with another name, parent or owner')
            if self.calls.get(call) == 'answered':
                raise OrderViolation(f'Call {call} already has its result')
            if call not in self.made['call'] and call in self.calls:
                raise OrderViolation(f'Call id {call} is used twice in the run')
            self.made['call'][call] = values
            self.call_owners[call] = owner
            if call not in self.started_calls:
                self.started_calls.append(call)
        self._streamed('call', step, call, owner, event, ())
        if step in ('start', 'end'):
            self.calls[call] = 'open' if step == 'start' else 'ended'

    def _result(self, event):
        call, message_id = event['toolCallId'], event['messageId']
        # Tureen: a result follows its call's end, and a call has one result, whoever supplied it.
        if self.calls.get(call) != 'ended':
            state = self.calls.get(call, 'never started')
            raise OrderViolation(f'A result for call {call}, which is {state}')
        # A tool message given to the stretch is restated under its own id.
        if self.given_tool_messages.get(call) != message_id:
            self._new_message(message_id)
        self.calls[call] = 'answered'
