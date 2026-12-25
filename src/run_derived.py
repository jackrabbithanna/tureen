"""What a run's log implies for the derived table: its messages, in order, and the earlier ones it replaces.

One pure fold, `Fold`, has the rules. `fold_run` feeds it a whole log, as the rebuild does; the run store feeds it
each event as it is stored and writes the messages that event changed, so the two cannot drift. The run store reads the
log and the session around the run, and writes the result.
"""
from dataclasses import dataclass, field
from typing import Any, Callable, Iterable, Optional

from .artifact_ids import URL_PREFIX, parse_artifact_url
from .engine.events import TUREEN
from .run_words import TOLD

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


@dataclass
class Changed:
    """What one event changed: the messages it added or changed, by position, and the earlier messages it makes not
    current, named by the event that gives the run its first message."""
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


def _as_given(text):
    return text


class Fold:
    """The messages of a run, folded an event at a time, given what was before it in the session.

    `last_position` is the highest position held by a current message of the session's other runs, and
    `replaced` the (position, uid) of the messages the run names as replaced that were current before it.
    A run that writes any message makes those not current, and its messages take their positions in order,
    then the places after the last.

    A start event's text grows until what it opened ends, so the fold keeps what stands for the text (`feed`'s
    `text`: the text itself, or where it is kept) and reads it as the end comes.
    """

    def __init__(self, run_id: str, last_position: int, replaced: list):
        self.run_id = run_id
        self.replaced = tuple(uid for _position, uid in sorted(replaced))
        self.places = [position for position, _uid in sorted(replaced)]  # not taken yet
        self.following = max([last_position, *self.places]) + 1
        self.messages: dict = {}
        self.opened: dict = {}  # text messages started and not ended: messageId -> (start event, its text)
        self.calls: dict = {}   # tool calls started and not ended
        self.subagents: dict = {}
        self._touched: dict = {}

    def derived(self) -> Derived:
        return Derived(self._by_position(self.messages), self.replaced if self.messages else ())

    def waits_for(self, text: Any) -> bool:
        """Whether `text` stands for the text of a message or call still open: nothing has read it yet."""
        return any(text == held for kept in (self.opened, self.calls) for _start, held in kept.values())

    def feed(self, kind: str, event: dict, text: Any = None, read: Callable = _as_given) -> Changed:
        """Take the log's next event, and say what it changed. `text` stands for a start event's text, which `read`
        gives as it is now, called as what the start opened ends."""
        self._touched = {}
        empty = not self.messages
        self._take(kind, event, text, read)
        return Changed(self._by_position(self._touched), self.replaced if empty and self.messages else ())

    @staticmethod
    def _by_position(messages: dict) -> list:
        return sorted(messages.values(), key=lambda message: message.position)

    def _name_of(self, event):
        return event.get('name') or self.subagents.get(event.get('subagentRunId'))

    def _add(self, uid, role, name, content='', **values):
        if self.places:
            position = self.places.pop(0)
        else:
            position, self.following = self.following, self.following + 1
        message = self.messages[uid] = self._touched[uid] = Message(uid, position, role, name, content, **values)
        return message

    def _finish(self, uid, start, content):
        if uid in self.messages:
            # Reopened, or made earlier for a tool call it holds: the text appends.
            if content:
                self.messages[uid].content += content
                self._touched[uid] = self.messages[uid]
        else:
            told = bool(((start.get('metadata') or {}).get(TUREEN) or {}).get(TOLD))
            self._add(uid, start.get('role', 'assistant'), self._name_of(start), content or '', told=told)

    def _take(self, kind, event, text, read):
        messages, opened, calls = self.messages, self.opened, self.calls
        if kind in ('RUN_STARTED', 'RUN_FINISHED'):
            opened.clear()
            calls.clear()
        if kind == 'RUN_STARTED':
            given = (event.get('input') or {}).get('messages') or []
            # A tool message given is restated as TOOL_CALL_RESULT, where it is taken.
            for message in given:
                if isinstance(message, dict) and message.get('role') == 'user' and message.get('id') not in messages:
                    content, artifacts = parts(message.get('content'))
                    self._add(message['id'], 'user', message.get('name'), content, artifacts=artifacts)
        elif kind == 'SUBAGENT_STARTED':
            self.subagents[event['subagentRunId']] = event.get('name')
        elif kind == 'TEXT_MESSAGE_START':
            opened[event['messageId']] = (event, text)
        elif kind == 'TEXT_MESSAGE_END':
            begun = opened.pop(event['messageId'], None)
            if begun is not None:
                self._finish(event['messageId'], begun[0], read(begun[1]))
        elif kind in ('RUN_ERROR', 'SUBAGENT_ERROR'):
            # The error ends what it leaves open; a reply cut off keeps the text written so far.
            for uid, (start, held) in list(opened.items()):
                if kind == 'RUN_ERROR' or start.get('subagentRunId') == event.get('subagentRunId'):
                    del opened[uid]
                    content = read(held)
                    if content:
                        self._finish(uid, start, content)
        elif kind == 'TOOL_CALL_START':
            calls[event['toolCallId']] = (event, text)
        elif kind == 'TOOL_CALL_END':
            begun = calls.pop(event['toolCallId'], None)
            if begun is not None:
                self._call(begun[0], read(begun[1]))
        elif kind == 'TOOL_CALL_RESULT' and event['messageId'] not in messages:
            content, artifacts = parts(event.get('content'))
            self._add(event['messageId'], 'tool', None, content, tool_call_id=event['toolCallId'], artifacts=artifacts,
                      written=isinstance(event.get('content'), list))

    def _call(self, start, arguments):
        messages, opened = self.messages, self.opened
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
            uid = call_uid(self.run_id, start['toolCallId'])
        if uid in messages:
            message = messages[uid]
        else:
            message = self._add(uid, 'assistant', self._name_of(opened[uid][0]) if uid in opened else self._name_of(start))
        message.tool_calls = [*(message.tool_calls or []), call]
        self._touched[uid] = message


def fold_run(run_id: str, events: Iterable, last_position: int, replaced: list, read: Callable = _as_given) -> Fold:
    """The fold of a run's log: `events` are (type, event, text) in sequence order, `text` and `read` as `Fold.feed`'s."""
    fold = Fold(run_id, last_position, replaced)
    for kind, event, text in events:
        fold.feed(kind, event, text, read)
    return fold


def derive_run(run_id: str, request: Any, events: Iterable, last_position: int, replaced: list) -> Derived:
    """The messages a run's log implies, given what was before it in the session (`Fold`). `events` are (type, event,
    content) in sequence order; `content` is a start event's joined text."""
    return fold_run(run_id, events, last_position, replaced).derived()
