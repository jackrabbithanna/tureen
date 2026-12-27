"""What a run's log implies for the derived rows, as `src/run_derived.py` had it before it was made a fold: a frozen
copy from commit 7af3aef, word for word but for the three imports of `src`, never to be mended to follow the source.

The run store's write of each event and its rebuild go through one fold, so a rule changed there changes in both, and
comparing them says nothing of it: this is what `test_run_steps` compares both with. Where a rule is changed on purpose,
the test says what differs; this stays as it is. No tests of its own, no GTK.
"""
from dataclasses import dataclass, field
from typing import Any, Iterable, Optional

from src.artifact_ids import URL_PREFIX, parse_artifact_url
from src.engine.events import TUREEN
from src.run_words import TOLD

# The events after which a run's messages may differ, and those the derivation reads.
DERIVING = frozenset({'RUN_STARTED', 'TEXT_MESSAGE_END', 'TOOL_CALL_END', 'TOOL_CALL_RESULT', 'RUN_ERROR', 'SUBAGENT_ERROR'})
READ = tuple(sorted(DERIVING | {'SUBAGENT_STARTED', 'TEXT_MESSAGE_START', 'TOOL_CALL_START', 'RUN_FINISHED'}))
# Only what the user and the model wrote is searched: their messages, and the text parts of a tool's result given
# as content parts, as an image's answer is. A result given as a string (JSON, an error, "Stopped") is not, nor the
# message that tells an agent a sub-agent ended (`told`, WP-262), which is the run's words and not the user's.
SEARCHED = ('user', 'assistant')


@dataclass
class Message:
    """A row of `messages`, with the artifacts it carries in order."""
    uid: str
    position: int
    role: str
    name: Optional[str]
    content: str = ''
    tool_calls: Optional[list] = None
    tool_call_id: Optional[str] = None
    artifacts: tuple = ()
    # A tool result whose content was parts, whose text the model wrote.
    written: bool = False
    # A `user` message of the run's that tells its agent a sub-agent ended (`run_words.TOLD` on its start, WP-258):
    # a row of the context as any, never searched as the user's words.
    told: bool = False

    @property
    def searched(self):
        return (self.role in SEARCHED and not self.told or self.written) and bool(self.content)


@dataclass
class Derived:
    """A run's messages in the order they arose, and the earlier messages it makes not current."""
    messages: list = field(default_factory=list)
    superseded: tuple = ()


def call_uid(run_id, call_id):
    """The assistant message made for a tool call that names none: a provider's call ids need not be unique."""
    return f'{run_id}/{call_id}'


def parts(content):
    """A message's text and the artifact ids it names, from AG-UI content: a string, or a list of parts."""
    if isinstance(content, str):
        return content, ()
    if not isinstance(content, list):
        return '', ()
    text, artifacts = [], []
    for part in content:
        if not isinstance(part, dict):
            continue
        if part.get('type') == 'text' and isinstance(part.get('text'), str):
            text.append(part['text'])
        source = part.get('source')
        if isinstance(source, dict) and source.get('type') == 'url' and str(source.get('value', '')).startswith(URL_PREFIX):
            try:
                artifacts.append(parse_artifact_url(source['value']))
            except ValueError:
                pass
    # As AG-UI tells a consumer that holds only a string: the text parts, concatenated in order.
    return ''.join(text), tuple(artifacts)


def derive_run(run_id: str, request: Any, events: Iterable, last_position: int, replaced: list) -> Derived:
    """The messages a run's log implies, given what was before it in the session.

    `events` are (type, event, content) in sequence order; `content` is a start event's joined text.
    `last_position` is the highest position held by a current message of the session's other runs, and
    `replaced` the (position, uid) of the messages the run names as replaced that were current before it.
    A run that writes any message makes those not current, and its messages take their positions in order,
    then the places after the last.
    """
    taken = sorted(replaced)
    following = max([last_position, *(position for position, _uid in taken)]) + 1
    messages: dict = {}
    opened: dict = {}  # text messages started and not ended: messageId -> (start event, content)
    calls: dict = {}   # tool calls started and not ended
    subagents: dict = {}

    def name_of(event):
        return event.get('name') or subagents.get(event.get('subagentRunId'))

    def add(uid, role, name, content='', **values):
        nonlocal following
        if taken:
            position = taken.pop(0)[0]
        else:
            position, following = following, following + 1
        messages[uid] = Message(uid, position, role, name, content, **values)
        return messages[uid]

    def finish(uid, start, content):
        if uid in messages:
            # Reopened, or made earlier for a tool call it holds: the text appends.
            messages[uid].content += content or ''
        else:
            told = bool(((start.get('metadata') or {}).get(TUREEN) or {}).get(TOLD))
            add(uid, start.get('role', 'assistant'), name_of(start), content or '', told=told)

    for kind, event, content in events:
        if kind in ('RUN_STARTED', 'RUN_FINISHED'):
            opened.clear()
            calls.clear()
        if kind == 'RUN_STARTED':
            given = (event.get('input') or {}).get('messages') or []
            # A tool message given is restated as TOOL_CALL_RESULT, where it is taken.
            for message in given:
                if isinstance(message, dict) and message.get('role') == 'user' and message.get('id') not in messages:
                    text, artifacts = parts(message.get('content'))
                    add(message['id'], 'user', message.get('name'), text, artifacts=artifacts)
        elif kind == 'SUBAGENT_STARTED':
            subagents[event['subagentRunId']] = event.get('name')
        elif kind == 'TEXT_MESSAGE_START':
            opened[event['messageId']] = (event, content)
        elif kind == 'TEXT_MESSAGE_END':
            start = opened.pop(event['messageId'], None)
            if start is not None:
                finish(event['messageId'], *start)
        elif kind in ('RUN_ERROR', 'SUBAGENT_ERROR'):
            # The error ends what it leaves open; a reply cut off keeps the text written so far.
            for uid, (start, text) in list(opened.items()):
                if kind == 'RUN_ERROR' or start.get('subagentRunId') == event.get('subagentRunId'):
                    del opened[uid]
                    if text:
                        finish(uid, start, text)
        elif kind == 'TOOL_CALL_START':
            calls[event['toolCallId']] = (event, content)
        elif kind == 'TOOL_CALL_END':
            begun = calls.pop(event['toolCallId'], None)
            if begun is None:
                continue
            start, arguments = begun
            call = {'id': start['toolCallId'], 'type': 'function',
                    'function': {'name': start['toolCallName'], 'arguments': arguments or ''}}
            # As AG-UI's own reducer: the parent assistant message, made if it does not exist yet;
            # one of its own when the call names none or names a message that is not the assistant's.
            parent = start.get('parentMessageId')
            holder = messages.get(parent) if parent else None
            open_role = opened[parent][0].get('role', 'assistant') if parent in opened else None
            if parent and (holder.role if holder else open_role or 'assistant') == 'assistant':
                uid = parent
            else:
                uid = call_uid(run_id, start['toolCallId'])
            if uid in messages:
                message = messages[uid]
            else:
                name = name_of(opened[uid][0]) if uid in opened else name_of(start)
                message = add(uid, 'assistant', name)
            message.tool_calls = [*(message.tool_calls or []), call]
        elif kind == 'TOOL_CALL_RESULT' and event['messageId'] not in messages:
            text, artifacts = parts(event.get('content'))
            add(event['messageId'], 'tool', None, text, tool_call_id=event['toolCallId'], artifacts=artifacts,
                written=isinstance(event.get('content'), list))
    ordered = sorted(messages.values(), key=lambda message: message.position)
    return Derived(ordered, tuple(uid for _position, uid in sorted(replaced)) if messages else ())
