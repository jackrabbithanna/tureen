"""AG-UI events as Tureen emits them: plain dicts in AG-UI's field names, each checked against the schema when built.

Also the shapes that travel inside events (messages, content parts, interrupts, resume entries, token usage),
the request echoed on `RUN_STARTED.input`, Tureen's own figures, and the envelope an event is sent in.
An absent field is left out, never written as null.
"""
from typing import Any, Iterable, NamedTuple, Optional

from ..project_models import unsaid
from .schema import InvalidEvent, SchemaViolation, validate, validate_event

PROTOCOL_VERSION = '1.0'
# Tureen's key in AG-UI `metadata` and `forwardedProps`: the app id.
TUREEN = 'io.github.jackrabbithanna.Tureen'
# Under it: what an event says of a task of a project's plan (`engine.plan_work`), which a program an agent started is not given.
PLAN_TASK = 'planTask'

RUN_STARTED, RUN_FINISHED, RUN_ERROR = 'RUN_STARTED', 'RUN_FINISHED', 'RUN_ERROR'
STEP_STARTED, STEP_FINISHED = 'STEP_STARTED', 'STEP_FINISHED'
TEXT_MESSAGE_START, TEXT_MESSAGE_CONTENT, TEXT_MESSAGE_END = 'TEXT_MESSAGE_START', 'TEXT_MESSAGE_CONTENT', 'TEXT_MESSAGE_END'
REASONING_START, REASONING_END = 'REASONING_START', 'REASONING_END'
REASONING_MESSAGE_START, REASONING_MESSAGE_CONTENT = 'REASONING_MESSAGE_START', 'REASONING_MESSAGE_CONTENT'
REASONING_MESSAGE_END, REASONING_ENCRYPTED_VALUE = 'REASONING_MESSAGE_END', 'REASONING_ENCRYPTED_VALUE'
TOOL_CALL_START, TOOL_CALL_ARGS, TOOL_CALL_END = 'TOOL_CALL_START', 'TOOL_CALL_ARGS', 'TOOL_CALL_END'
TOOL_CALL_RESULT = 'TOOL_CALL_RESULT'
SUBAGENT_STARTED, SUBAGENT_FINISHED, SUBAGENT_ERROR = 'SUBAGENT_STARTED', 'SUBAGENT_FINISHED', 'SUBAGENT_ERROR'
SUBAGENT_EVENTS = frozenset({SUBAGENT_STARTED, SUBAGENT_FINISHED, SUBAGENT_ERROR})
ACTIVITY_SNAPSHOT, ACTIVITY_DELTA, CUSTOM = 'ACTIVITY_SNAPSHOT', 'ACTIVITY_DELTA', 'CUSTOM'

# Every type Tureen writes. Never the _CHUNK forms, STATE_*, RAW or MESSAGES_SNAPSHOT.
EMITTED = frozenset({
    RUN_STARTED, RUN_FINISHED, RUN_ERROR, STEP_STARTED, STEP_FINISHED,
    TEXT_MESSAGE_START, TEXT_MESSAGE_CONTENT, TEXT_MESSAGE_END,
    REASONING_START, REASONING_MESSAGE_START, REASONING_MESSAGE_CONTENT, REASONING_MESSAGE_END, REASONING_END,
    REASONING_ENCRYPTED_VALUE, TOOL_CALL_START, TOOL_CALL_ARGS, TOOL_CALL_END, TOOL_CALL_RESULT,
    SUBAGENT_STARTED, SUBAGENT_FINISHED, SUBAGENT_ERROR, ACTIVITY_SNAPSHOT, ACTIVITY_DELTA, CUSTOM})
# Pieces of something being written: sent, never stored one by one, and so without a `sequence`.
PASSING = frozenset({TEXT_MESSAGE_CONTENT, TOOL_CALL_ARGS, REASONING_MESSAGE_CONTENT})
# The start events whose pieces replay as one passing event: (its type, the key that names it).
CONTENT = {TEXT_MESSAGE_START: (TEXT_MESSAGE_CONTENT, 'messageId'),
           REASONING_MESSAGE_START: (REASONING_MESSAGE_CONTENT, 'messageId'),
           TOOL_CALL_START: (TOOL_CALL_ARGS, 'toolCallId')}
# The end event of each of them, which carries the same key.
ENDS = {TEXT_MESSAGE_END: TEXT_MESSAGE_START, REASONING_MESSAGE_END: REASONING_MESSAGE_START,
        TOOL_CALL_END: TOOL_CALL_START}

# Interrupt reasons, outcome kinds, resume statuses, and ACP's four kinds of permission option.
APPROVAL, QUESTION, LIMIT, PAUSED = 'tureen:approval', 'tureen:question', 'tureen:limit', 'tureen:paused'
# An outside MCP server's question while Tureen's call of its tool runs (step 6, WP-159): `tools.questions`.
ELICITATION = 'tureen:elicitation'
# The name of the `CUSTOM` event that records a summary of an agent's earlier work (`agent.summary`): its `value` holds
# the summary's text and what the model no longer sees. A custom event's name begins with `TUREEN`.
SUMMARY = TUREEN + ':summary'
# The name of the `CUSTOM` event that says what came of a compact the person asked for that wrote no summary (step 15,
# WP-337), or of one a run was to make by itself (Autocompact, WP-339, marked `auto`): its `value` holds the `state`
# (`COMPACT_NOTHING`, too little to win; `COMPACT_FAILED`; `COMPACT_LEFT`, the run ended, stopped or waits before its next
# request; `COMPACT_FIXED`, what every request holds alone reaches the share Autocompact works at) and the words a person
# reads (`text`). Never a message to the model.
COMPACT = TUREEN + ':compact'
COMPACT_NOTHING, COMPACT_FAILED, COMPACT_LEFT, COMPACT_FIXED = 'nothing', 'failed', 'left', 'fixed'
# The name of the `CUSTOM` event by which an agent's run keeps which old tool results it sends no more, to make room before
# a summary would be made (`agent.trimming`, step 15, WP-341): its `value` holds each call trimmed with the words every
# later request sends in its place, and the figures. No `text`, which would make it a summary to a reader of the log.
TRIMMED = TUREEN + ':trimmed'
# The name of the `CUSTOM` event by which a compact made between runs is undone (step 15, WP-342): the one event of a run
# of the kind `compact` of its own, its `value` the undone compact's run (`taskId`) and the `sequence` of its summary's
# event there, which no request is built from any more. No `text`, as above.
COMPACT_UNDONE = TUREEN + ':compactUndone'
# The name of the `CUSTOM` event by which an agent's run suggests the other edit format for its model, once a run, after
# edits that did not match (`agent.blocks`, step 7, WP-181): its `value` names the model, its host, the form the run
# uses and the one suggested, and holds the words a person reads (`text`).
EDIT_FORMAT = TUREEN + ':editFormat'
# The name of the `CUSTOM` event by which a run with the OS tools warns, once, as it starts, that the repository of its
# working folder has uncommitted changes (C10, step 7, WP-182): its `value` names the `folder` and holds the words a
# person reads (`text`). It never goes to the model.
UNCOMMITTED = TUREEN + ':uncommitted'
# The name of the `CUSTOM` event by which an agent's run keeps, once, before its first request, the project's
# instructions file it reads (`agent.instructions`, step 10, WP-264): its `value` names the `folder` and the `file`,
# its size as read (`bytes`), whether it was `cut`, the `content` every request of the run sends in its system prompt,
# and the words a person reads (`text`). The run's own, never a message to the model; no view shows its `content`.
INSTRUCTIONS = TUREEN + ':instructions'
# The name of the `CUSTOM` event by which an agent's run keeps, once, before its first request, the person's own
# instructions for every agent (`agent.own_instructions`, step 17, WP-373): its `value` holds the `content` every request
# of the run sends in its system prompt. The run's own, never a message to the model; no view shows it.
OWN_INSTRUCTIONS = TUREEN + ':ownInstructions'
# The name of the `CUSTOM` event by which an agent's run keeps, once, before its first request, the notes of earlier
# sessions it is sent (`agent.notes`, step 17, WP-374): its `value` holds the `folder` whose notes were read (None: none),
# the `notes`, each `{id, day, here, words}`, `here` false for one for every folder, a further folder's with its `folder` and one
# of the project the run began in with the project's name (`project`), which every request of the run sends in
# its system prompt, how many they are (`count`), how many `more` there were, whether the run has `recall`, and the
# `project` it began in, `{id, name}`, where it began in one. Not written
# where there is no note. The run's own, never a message to the model; a run's head says how many it read.
NOTES = TUREEN + ':notes'
# The name of the `CUSTOM` event by which an agent's run and a chat's turn keep, once, before their first request, how many
# tools of outside MCP servers are switched off in them (`tools.switched_off`, step 24, WP-456): its `value` holds the
# `servers` with any, each `{serverId, server, on, off, waiting}`, numbers alone, which the run's system prompt says in
# words. Not written where there are none. The run's own, never a message to the model; no view shows it.
TOOLS_OFF = TUREEN + ':toolsOff'
# The name of the `CUSTOM` event by which an agent's run keeps, once, before its first request, the list of the skills
# it is offered (`agent.skill_list`, step 13, WP-298): its `value` names the list's `form`, holds the `content` every
# request of the run sends in its system prompt, how many skills are offered (`count`) and how many more were not
# (`left`), each offered skill (`skills`), and the words a person reads (`text`); `project` too where its project's skills
# were read (WP-302), how many are offered and what of them was left out. Never a message to the model; a view shows its
# words alone.
SKILLS = TUREEN + ':skills'
# The name of the `CUSTOM` event by which an agent's run keeps the skills Tureen itself loaded for it before a request
# (`agent.skill_tools.give`, step 13, WP-300), one event for the skills given together: its `value` holds the words every
# request of the run sends after the person's message (`content`), the names of the skills given whole (`given`), those
# not given, each with why (`left`), and how many more were not (`more`), and the words a person reads (`text`). A view
# shows its words alone.
SKILLS_GIVEN = TUREEN + ':skillsGiven'
# The name of the `CUSTOM` event by which an agent's run keeps, once, before its first request is sent, the session's plan of
# an earlier run it is given (`agent.plan.given`, step 12, WP-282): its `value` holds the plan as written (`plan`), the
# run it was written in (`taskId`), how many steps are completed of how many (`done`, `count`) and the words every
# request of the run sends after the person's message (`content`), and what they give of the steps and of the document, a list of what `tools.types.PLAN_GIVEN` says of each
# (`agent.own_plan`, WP-477; a log of before has none). Its `document` says how it gives that where it is not whole (`sent`, `agent.own_note`) and what a line that it stands above rests on
# (`restsOn`); `stepsSent`, that the steps had no room. A person reads a line only where not all was given (`run_words.plan_short_words`). In a log of before WP-467 those words may end with, or be, that the task
# of a project's plan its session is for is done, which `PLAN_TASK` in the value says too.
PLAN_GIVEN = TUREEN + ':planGiven'
# The name of the `CUSTOM` event by which an agent's run keeps, once, before its first request, the note of the project's plan it
# works on (`agent.project_note`, `agent.loop.AgentKind._give_note`, step 25, WP-467), and a second one after a summary of its work: its `value` holds the exact
# words that each request sends after the person's message (`content`), of that run and of the session's later ones on that plan, as long as it stands
# (`agent.summary.project_notes`); the plan (`planId`, `projectId`, `number`, `version`) and what the run is for (`purpose`, `task`);
# how the document was to be sent and was (`sent`, `sentAs`); whether the note is `whole`, or has only what the session had not, and what it then goes by
# (`restsOn`: earlier `notes` by their runs' ids, and `reads` by their calls'); whether it is in `short`; its `rows`, the `sections` it has by their text, those
# it names (`named`) and what it `left` out; of the sections for every agent the names of those `given` and `named` and how many `more` are neither (`everyAgent`); the hash of the task's section as it was (`taskSection`), given or only named; its `tokens` and the figures of the
# `room` it was made for; and what it gave, as `tools.types.PLAN_GIVEN` says it. Or, with Project Plans off, the one sentence that a task is done, which is no note of a plan (`doneAlone`, its number). No view shows it.
PROJECT_NOTE = TUREEN + ':projectNote'
# The name of the `CUSTOM` event by which an agent's run keeps that the earlier notes of the plan it works on are sent no more, for the room they took (WP-467),
# written before the request is built again without them and a new note is made: its `value` names the plan (`planId`, `projectId`), the runs whose `notes`
# those were and the `tokens` they took. Every later request leaves out the same. No view shows it.
PROJECT_NOTES_LEFT = TUREEN + ':projectNotesLeft'
# The name of the `CUSTOM` event by which an agent's run keeps that it was told of a change of the plan it works on, as it worked (`agent.project_news`, WP-467), written before the
# first request that says so: its `value` names the plan (`planId`, `projectId`, `number`) and the `version` of its document then; the `tasks` it is of, each its `number`, `revision`,
# `state`, whether it is `done` and `out`, the hash of its `words`, its section as it is `kept` and the hash of that `section`'s text; that of the section of the note's task (`taskSection`); its `tokens`; what it gave, as
# `tools.types.PLAN_GIVEN` says it; and the exact words (`content`), which each later request sends after the last message that was older, as long as the run's note stands. No view shows it.
PROJECT_NEWS = TUREEN + ':projectNews'
# The name of the `CUSTOM` event by which an agent's run keeps the person's answer to its plan's question (`agent.plan_first`,
# step 12, WP-285): its `value` names the answer that ended planning (`messageId`), what was answered (`choice`:
# `approved` or `sentBack`) and the words every later request sends after that answer (`content`; none where the
# person's own words were sent as their message); and, where that answer was kept as the plan document, what it gives of it, as `tools.types.PLAN_GIVEN` says it
# (`agent.own_plan`, WP-477). No view shows it.
PLAN_ANSWERED = TUREEN + ':planAnswered'
# A run that plans first (`agent.plan_first`, step 12, WP-285): written once by the agent's loop before the run's first
# request where the run begins by planning, and nowhere else; from then on the run plans until its log holds the
# approval (PLAN_ANSWERED approved). Its `value` says whether the run's request itself switched Plan first on
# (`again`, `tureen run --plan-first`). No view shows it.
PLANNING_BEGUN = TUREEN + ':planningBegun'
# The model of an agent's run's stretch where it is not the one the run had (`agent.loop`, step 12, WP-289): written by
# the run's first agent before the stretch's first request, at the start of a stretch whose model is the one bound to
# the role planner, as the run plans first, and where the orchestrator's model takes over again at the plan's approval.
# Its `value` names the host (`hostId`, and `hostName` as it was then called), the `model`, and `why`: `planning` or
# `approved`. Each reply of the run's first agent after it is that model's, a reader's word for which model a reply was;
# the timeline, `tureen run` and `tureen history show` say a note at an `approved` one.
STRETCH_MODEL = TUREEN + ':stretchModel'
# The name of the `CUSTOM` event by which an agent's run says that the instructions of a request it is about to send could
# not be kept beside it (`agent.loop.AgentKind._kept`, step 23, WP-448), once for each such request: its `value` holds the
# `turn` they are sent for, whether the run was planning (`phase`, of `run_instructions.PHASES`), the `model` and, as it was
# called, its host (`hostName`). No view shows it but What Is Sent, and a sub-agent's none.
INSTRUCTIONS_NOT_KEPT = TUREEN + ':instructionsNotKept'
RESOLVED, CANCELLED = 'resolved', 'cancelled'
ALLOW_ONCE, ALLOW_ALWAYS, REJECT_ONCE, REJECT_ALWAYS = 'allow_once', 'allow_always', 'reject_once', 'reject_always'
OPTION_KINDS = (ALLOW_ONCE, ALLOW_ALWAYS, REJECT_ONCE, REJECT_ALWAYS)
MEDIA_KINDS = ('image', 'audio', 'video', 'document')
# The mark on a tool call the engine made and the model did not ask for, such as a knowledge search.
ENGINE = 'engine'
# How a tool call ended, as its result's `metadata` says under `TUREEN` in `ending`: the tool ran and answered, or
# failed; the policy refused it; the call itself was unfit (no such tool, malformed, arguments that do not fit); or
# it was stopped.
ENDED_OK, ENDED_ERROR, ENDED_REFUSED, ENDED_INVALID, ENDED_CANCELLED = 'ok', 'error', 'refused', 'invalid', 'cancelled'
ENDINGS = (ENDED_OK, ENDED_ERROR, ENDED_REFUSED, ENDED_INVALID, ENDED_CANCELLED)


def _clean(fields):
    return {key: value for key, value in fields.items() if value is not None}


def _event(kind, metadata=None, **fields):
    event = {'type': kind, **_clean(fields)}
    if metadata is not None:
        event['metadata'] = metadata
    return validate_event(event)


def tureen_metadata(**values) -> dict:
    """`metadata` holding Tureen's own values under its key, absent ones left out."""
    return {TUREEN: _clean(values)}


# The run and its steps.

def run_started(thread_id: str, run_id: str, input: dict, protocol_version=PROTOCOL_VERSION) -> dict:
    """A stretch opens, always with the protocol version and the request it was given."""
    return _event(RUN_STARTED, threadId=thread_id, runId=run_id, protocolVersion=protocol_version, input=input)


def run_finished(thread_id: str, run_id: str, outcome: dict, usage: Optional[list] = None, result: Any = None,
                 metadata: Optional[dict] = None) -> dict:
    """A stretch closes without failing. `outcome` is always given; `usage` only when a provider reported any."""
    return _event(RUN_FINISHED, metadata, threadId=thread_id, runId=run_id, result=result, outcome=outcome,
                  usage=usage or None)


def run_error(message: str, code: Optional[str] = None, usage: Optional[list] = None, metadata=None) -> dict:
    """A stretch fails, or could not start. It ends everything still open."""
    return _event(RUN_ERROR, metadata, message=message, code=code, usage=usage or None)


def step_started(step_name: str, subagent_run_id=None, metadata=None) -> dict:
    return _event(STEP_STARTED, metadata, stepName=step_name, subagentRunId=subagent_run_id)


def step_finished(step_name: str, subagent_run_id=None, metadata=None) -> dict:
    return _event(STEP_FINISHED, metadata, stepName=step_name, subagentRunId=subagent_run_id)


def success(pending_tool_call_ids: Optional[Iterable[str]] = None) -> dict:
    """The outcome of a stretch that completed; `pending_tool_call_ids` are the calls left for the user to answer."""
    pending = list(pending_tool_call_ids or ())
    return {'type': 'success', 'pendingToolCallIds': pending} if pending else {'type': 'success'}


def interrupted(interrupts: Iterable[dict]) -> dict:
    """The outcome of a stretch that ended to ask: one interrupt or more."""
    return {'type': 'interrupt', 'interrupts': list(interrupts)}


def cancelled() -> dict:
    """The outcome of a stretch the user stopped."""
    return {'type': 'cancelled'}


# Text and reasoning.

def text_message_start(message_id: str, role='assistant', name=None, subagent_run_id=None, metadata=None) -> dict:
    """A model's reply opens; with the role `user`, a message sent to the working run, where the engine took it."""
    return _event(TEXT_MESSAGE_START, metadata, messageId=message_id, role=role, name=name, subagentRunId=subagent_run_id)


def text_message_content(message_id: str, delta: str, subagent_run_id=None, metadata=None) -> dict:
    """A piece of a message. Its `metadata` is the piece's own (its tokens' log probabilities, under `TUREEN`):
    sent with it, and never stored, as the piece is not; the message's end carries the whole."""
    return _event(TEXT_MESSAGE_CONTENT, metadata, messageId=message_id, delta=delta, subagentRunId=subagent_run_id)


def text_message_end(message_id: str, subagent_run_id=None, metadata=None) -> dict:
    """The message closes. Its log probabilities and the host's timings go in `metadata`, under `TUREEN`."""
    return _event(TEXT_MESSAGE_END, metadata, messageId=message_id, subagentRunId=subagent_run_id)


def reasoning_start(message_id: str, subagent_run_id=None) -> dict:
    return _event(REASONING_START, messageId=message_id, subagentRunId=subagent_run_id)


def reasoning_message_start(message_id: str, subagent_run_id=None) -> dict:
    return _event(REASONING_MESSAGE_START, messageId=message_id, role='reasoning', subagentRunId=subagent_run_id)


def reasoning_message_content(message_id: str, delta: str, subagent_run_id=None) -> dict:
    return _event(REASONING_MESSAGE_CONTENT, messageId=message_id, delta=delta, subagentRunId=subagent_run_id)


def reasoning_message_end(message_id: str, subagent_run_id=None) -> dict:
    return _event(REASONING_MESSAGE_END, messageId=message_id, subagentRunId=subagent_run_id)


def reasoning_end(message_id: str, subagent_run_id=None) -> dict:
    return _event(REASONING_END, messageId=message_id, subagentRunId=subagent_run_id)


def reasoning_encrypted_value(subtype: str, entity_id: str, encrypted_value: str, subagent_run_id=None,
                              metadata=None) -> dict:
    """Provider material kept and returned unread. `subtype` is `message` or `tool-call`. What Tureen keeps of who
    made it goes in `metadata`, under `TUREEN` (`carried_metadata`)."""
    return _event(REASONING_ENCRYPTED_VALUE, metadata, subtype=subtype, entityId=entity_id,
                  encryptedValue=encrypted_value, subagentRunId=subagent_run_id)


def carried_metadata(provider: str, host_id: Optional[str], model: str, value_type=None, call=None, registration=None) -> dict:
    """Tureen's metadata on a part a provider wants back (`REASONING_ENCRYPTED_VALUE`): the host type (`provider`),
    host and model that made it, the provider's own name for the kind of part (`encryptedValueType`, the field AG-UI's
    next draft gives the event itself), and the model's own id of the call it goes with, where it goes with one."""
    return tureen_metadata(provider=provider, hostId=host_id, model=model, encryptedValueType=value_type, call=call,
                           registration=registration)


# Tool calls.

def tool_call_start(tool_call_id: str, tool_call_name: str, parent_message_id=None, subagent_run_id=None,
                    origin=None, metadata=None) -> dict:
    """A tool call opens. `origin` ENGINE marks a call the engine made itself, under `TUREEN` in `metadata`."""
    if origin is not None:
        metadata = {**(metadata or {}), TUREEN: {**(metadata or {}).get(TUREEN, {}), 'origin': origin}}
    return _event(TOOL_CALL_START, metadata, toolCallId=tool_call_id, toolCallName=tool_call_name,
                  parentMessageId=parent_message_id, subagentRunId=subagent_run_id)


def tool_call_args(tool_call_id: str, delta: str, subagent_run_id=None) -> dict:
    return _event(TOOL_CALL_ARGS, toolCallId=tool_call_id, delta=delta, subagentRunId=subagent_run_id)


def tool_call_end(tool_call_id: str, subagent_run_id=None) -> dict:
    return _event(TOOL_CALL_END, toolCallId=tool_call_id, subagentRunId=subagent_run_id)


def tool_call_result(message_id: str, tool_call_id: str, content, subagent_run_id=None, metadata=None) -> dict:
    """A tool's result, whoever supplied it: text, or a list of content parts."""
    return _event(TOOL_CALL_RESULT, metadata, messageId=message_id, toolCallId=tool_call_id, content=content,
                  subagentRunId=subagent_run_id)


def content_piece(start_type: str, key: str, delta: str, subagent_run_id=None, metadata=None) -> dict:
    """The passing event that carries a piece of what a start event of `start_type` opened, named by `key`;
    `metadata` goes on a message's piece only."""
    kind, _field = CONTENT[start_type]
    if kind == TOOL_CALL_ARGS:
        return tool_call_args(key, delta, subagent_run_id)
    if kind == REASONING_MESSAGE_CONTENT:
        return reasoning_message_content(key, delta, subagent_run_id)
    return text_message_content(key, delta, subagent_run_id, metadata)


# Subagents: each model of a comparison, each sub-recipe.

def subagent_started(subagent_run_id: str, name: str, parent_subagent_run_id=None, parent_tool_call_id=None,
                     parent_message_id=None, metadata=None) -> dict:
    return _event(SUBAGENT_STARTED, metadata, subagentRunId=subagent_run_id, name=name,
                  parentSubagentRunId=parent_subagent_run_id, parentToolCallId=parent_tool_call_id,
                  parentMessageId=parent_message_id)


def subagent_finished(subagent_run_id: str, outcome: Optional[dict] = None, result: Any = None, metadata=None) -> dict:
    return _event(SUBAGENT_FINISHED, metadata, subagentRunId=subagent_run_id, result=result,
                  outcome=outcome or {'type': 'success'})


def subagent_suspended(interrupt_ids: Optional[Iterable[str]] = None) -> dict:
    """A subagent's outcome when it waits for an answer."""
    ids = list(interrupt_ids or ())
    return {'type': 'suspended', 'interruptIds': ids} if ids else {'type': 'suspended'}


def subagent_error(subagent_run_id: str, message: str, code=None, metadata=None) -> dict:
    """One subagent failed; the run goes on."""
    return _event(SUBAGENT_ERROR, metadata, subagentRunId=subagent_run_id, message=message, code=code)


# Structured progress, and the last resort.

def activity_snapshot(message_id: str, activity_type: str, content: dict, replace=None, subagent_run_id=None) -> dict:
    return _event(ACTIVITY_SNAPSHOT, messageId=message_id, activityType=activity_type, content=content,
                  replace=replace, subagentRunId=subagent_run_id)


def activity_delta(message_id: str, activity_type: str, patch: list, subagent_run_id=None) -> dict:
    return _event(ACTIVITY_DELTA, messageId=message_id, activityType=activity_type, patch=patch,
                  subagentRunId=subagent_run_id)


def custom(name: str, value: Any, subagent_run_id=None) -> dict:
    """Only where nothing else fits. The name begins with `TUREEN`."""
    if not isinstance(name, str) or not name.startswith(TUREEN):
        raise InvalidEvent(f'CUSTOM at name: {name!r} does not begin with {TUREEN}', ('name',), 'CustomEvent')
    return _event(CUSTOM, name=name, value=value, subagentRunId=subagent_run_id)


# Messages and content parts, as they appear in events and in RUN_STARTED.input.

def text_part(text: str) -> dict:
    return validate({'type': 'text', 'text': text}, 'TextPart')


def media_part(kind: str, url: str, mime_type: Optional[str] = None, metadata=None) -> dict:
    """An image, audio, video or document part by URL; stored bytes are a `tureen:artifact/<id>` URL."""
    if kind not in MEDIA_KINDS:
        raise SchemaViolation(f'ContentPart at type: {kind!r} is not one of {MEDIA_KINDS}', ('type',), 'ContentPart')
    part = {'type': kind, 'source': _clean({'type': 'url', 'value': url, 'mimeType': mime_type})}
    if metadata is not None:
        part['metadata'] = metadata
    return validate(part, 'ContentPart')


def user_message(message_id: str, content, name=None, metadata=None) -> dict:
    """A user's message: a string, or a list of content parts."""
    return validate(_clean({'id': message_id, 'role': 'user', 'content': content, 'name': name, 'metadata': metadata}),
                    'UserMessage')


def tool_message(message_id: str, tool_call_id: str, content, error=None) -> dict:
    """A tool's result given to a stretch: what a user types for a call they answer by hand."""
    return validate(_clean({'id': message_id, 'role': 'tool', 'content': content, 'toolCallId': tool_call_id,
                            'error': error}), 'ToolMessage')


def tool(name: str, description: str, parameters: Any = None) -> dict:
    """A tool as offered to a model: AG-UI's `Tool`."""
    return validate(_clean({'name': name, 'description': description, 'parameters': parameters}), 'Tool')


# The request, echoed on the first event of every stretch.

def forwarded_props(task_id: str, request: dict) -> dict:
    """`forwardedProps`: under `TUREEN`, the run's id and its request record, without the hosts it was sent for (`project_models.unsaid`)."""
    return {TUREEN: {'taskId': task_id, 'request': unsaid(request)}}


def read_forwarded(input: Any):
    """The (task id, request record) a `RUN_STARTED.input` carries; (None, None) when it carries none."""
    props = input.get('forwardedProps') if isinstance(input, dict) else None
    ours = props.get(TUREEN) if isinstance(props, dict) else None
    if not isinstance(ours, dict):
        return None, None
    return ours.get('taskId'), ours.get('request')


def run_input(thread_id: str, run_id: str, task_id: str, request: dict, messages: Iterable[dict] = (),
              tools: Optional[list] = None, resume: Optional[list] = None, context: Optional[list] = None) -> dict:
    """`RUN_STARTED.input`: what this stretch was given (not the whole conversation), the tools offered,
    on a resumed run its resume entries, and the request record."""
    return validate(_clean({'threadId': thread_id, 'runId': run_id, 'messages': list(messages), 'tools': tools or None,
                            'context': context or None, 'forwardedProps': forwarded_props(task_id, request),
                            'resume': resume or None}), 'RunAgentInput')


# Approvals and questions.

def permission_option(option_id: str, name: str, kind: str) -> dict:
    """One answer a person may give: ACP's option. `name` is shown, translated."""
    if kind not in OPTION_KINDS:
        raise ValueError(f'Not a kind of permission option: {kind!r}')
    return {'optionId': option_id, 'name': name, 'kind': kind}


def approval_schema(options: Iterable[dict], boxes: Iterable[dict] = ()) -> dict:
    """The `responseSchema` of an approval: one of the options, with an optional message to the model; and, for one that
    carries `boxes` (each `{id, label, detail}`, beside the options in its metadata), the ids of those `ticked`."""
    made: dict = {'type': 'object', 'required': ['optionId'],
                  'properties': {'optionId': {'enum': [option['optionId'] for option in options]},
                                 'message': {'type': 'string'}}}
    ids = [box['id'] for box in boxes]
    if ids:
        made['properties']['ticked'] = {'type': 'array', 'uniqueItems': True, 'items': {'enum': ids}}
    return made


def ticks_unasked(item: dict, payload: Any) -> bool:
    """Whether an answer to the approval `item` says boxes are ticked where it has none."""
    return (item.get('reason') == APPROVAL and isinstance(payload, dict) and 'ticked' in payload
            and 'ticked' not in ((item.get('responseSchema') or {}).get('properties') or {}))


def interrupt(interrupt_id: str, reason: str, message=None, tool_call_id=None, response_schema=None,
              expires_at=None, options=None, risk=None, subagent_run_id=None, metadata=None) -> dict:
    """AG-UI's `Interrupt`. The options and the call's risk class go in `metadata` under `TUREEN`, beside the
    members of `metadata` (what a later stretch needs to take the answer up, such as the facts of the call asked
    about); absent ones are left out. `risk` and `options` are the interrupt's own: members of `metadata` by those
    names are refused (ValueError)."""
    if metadata and ({'risk', 'options'} & set(metadata)):
        raise ValueError('The metadata of an interrupt may not name risk or options')
    ours = _clean({**(metadata or {}), 'risk': risk, 'options': list(options) if options is not None else None})
    return validate(_clean({'id': interrupt_id, 'reason': reason, 'message': message, 'toolCallId': tool_call_id,
                            'responseSchema': response_schema, 'expiresAt': expires_at,
                            'subagentRunId': subagent_run_id, 'metadata': {TUREEN: ours} if ours else None}),
                    'Interrupt')


def resume_entry(interrupt_id: str, status=RESOLVED, payload: Any = None, metadata=None) -> dict:
    """An answer to one interrupt; `cancelled` abandons it, which is not answering no."""
    return validate(_clean({'interruptId': interrupt_id, 'status': status, 'payload': payload, 'metadata': metadata}),
                    'ResumeEntry')


def uncovered(entries: Iterable[dict], interrupts: Iterable[dict]):
    """The ids of the interrupts the entries leave unanswered, and the ids the entries name that were not asked."""
    asked = [item['id'] for item in interrupts]
    named = [entry['interruptId'] for entry in entries]
    return [i for i in asked if i not in named], [i for i in named if i not in asked]


def plan_task(item: dict) -> Any:
    """What an interrupt, an answer or an ending holds under `PLAN_TASK`; None for nothing."""
    return ((item.get('metadata') or {}).get(TUREEN) or {}).get(PLAN_TASK)


def asks_to_begin(item: dict) -> bool:
    """Whether an interrupt is the question of a run whose task changed while it waited in the queue (`engine.plan_work`)."""
    found = plan_task(item)
    return isinstance(found, dict) and found.get('begins') is True


# Tureen's own figures.

def token_usage(provider: str, model: str, input_tokens=None, output_tokens=None, total_tokens=None,
                reasoning_tokens=None, cached_input_tokens=None, cache_write_input_tokens=None) -> dict:
    """One entry of `usage`, in AG-UI's accounting: a count not reported is absent, never zero.

    The total is input plus output, computed when both are known and no total is given.
    """
    if total_tokens is None and input_tokens is not None and output_tokens is not None:
        total_tokens = input_tokens + output_tokens
    usage = validate(_clean({'provider': provider, 'model': model, 'inputTokens': input_tokens,
                             'outputTokens': output_tokens, 'totalTokens': total_tokens,
                             'reasoningTokens': reasoning_tokens, 'cachedInputTokens': cached_input_tokens,
                             'cacheWriteInputTokens': cache_write_input_tokens}), 'TokenUsage')
    for part, whole in (('cachedInputTokens', 'inputTokens'), ('cacheWriteInputTokens', 'inputTokens'),
                        ('reasoningTokens', 'outputTokens')):
        if part in usage and whole in usage and usage[part] > usage[whole]:
            raise SchemaViolation(f'TokenUsage at {part}: a part is larger than its total {whole}', (part,), 'TokenUsage')
    return usage


_COUNTS = ('inputTokens', 'outputTokens', 'totalTokens', 'reasoningTokens', 'cachedInputTokens',
           'cacheWriteInputTokens')


def add_usage(*usages) -> Optional[list]:
    """Lists of token usages added up, for each provider and model in the order first seen: what several
    stretches of one run used. A count is summed where it is reported, and left out where no list reports it;
    None (or an empty list) adds nothing, and None comes back when nothing is reported."""
    totals: dict = {}
    for usage in usages:
        for entry in usage or ():
            found = totals.setdefault((entry['provider'], entry['model']), {})
            for name in _COUNTS:
                if entry.get(name) is not None:
                    found[name] = found.get(name, 0) + entry[name]
    return [{'provider': provider, 'model': model, **counts} for (provider, model), counts in totals.items()] or None


def add_costs(*costs) -> Optional[dict]:
    """Costs (`cost()`) added up; None when none is given. Costs in more than one currency are not added: the
    first currency's are, and the rest are left out."""
    given = [one for one in costs if one]
    if not given:
        return None
    currency = given[0].get('currency', 'USD')
    return cost(sum(one['amount'] for one in given if one.get('currency', 'USD') == currency), currency)


def cost(amount: float, currency='USD') -> dict:
    """Money a host reported for a run, with its currency."""
    if isinstance(amount, bool) or not isinstance(amount, (int, float)) or amount < 0:
        raise ValueError(f'Not a cost: {amount!r}')
    return {'amount': amount, 'currency': currency}


def figures(first_token_seconds=None, elapsed_seconds=None, done_reason=None, cost=None) -> dict:
    """`RUN_FINISHED.metadata` with what Tureen has beyond token counts, under `TUREEN`."""
    return tureen_metadata(firstTokenSeconds=first_token_seconds, elapsedSeconds=elapsed_seconds,
                           doneReason=done_reason, cost=cost)


# The envelope: how an event is sent to a subscriber.

EVENT_NOTICE = 'notifications/event'
ENVELOPE_FIELDS = frozenset({'requestId', 'taskId', 'sequence', 'event'})


class MalformedEnvelope(ValueError):
    """An envelope that is not as the protocol gives it."""


class Envelope(NamedTuple):
    request_id: Any
    task_id: str
    sequence: Optional[int]
    event: dict


def _is_sequence(value):
    return isinstance(value, int) and not isinstance(value, bool) and value >= 1


def envelope(request_id, task_id: str, event: dict, sequence: Optional[int] = None) -> dict:
    """The params of a `notifications/event`: a stored event with its `sequence`, a passing one without."""
    made = {'requestId': request_id, 'taskId': task_id, 'event': event}
    if sequence is not None:
        made['sequence'] = sequence
    parse_envelope(made)
    return made


def parse_envelope(params: Any) -> Envelope:
    """Read an envelope, refusing a malformed one. The event inside is not checked: a reader is tolerant of it."""
    if not isinstance(params, dict):
        raise MalformedEnvelope('An envelope is a JSON object')
    unknown = set(params) - ENVELOPE_FIELDS
    if unknown:
        raise MalformedEnvelope(f'An envelope has no field {sorted(unknown)[0]!r}')
    request_id, task_id, event = params.get('requestId'), params.get('taskId'), params.get('event')
    if isinstance(request_id, bool) or not isinstance(request_id, (int, str)):
        raise MalformedEnvelope('requestId must be the number or string of the events/subscribe request')
    if not isinstance(task_id, str) or not task_id:
        raise MalformedEnvelope('taskId must name the run')
    if not isinstance(event, dict) or not isinstance(event.get('type'), str):
        raise MalformedEnvelope('event must be an AG-UI event')
    sequence = params.get('sequence')
    if event['type'] in PASSING:
        if 'sequence' in params:
            raise MalformedEnvelope(f"A passing {event['type']} has no sequence")
    elif not _is_sequence(sequence):
        raise MalformedEnvelope(f"A stored {event['type']} needs a sequence, a whole number from 1")
    return Envelope(request_id, task_id, sequence, event)
