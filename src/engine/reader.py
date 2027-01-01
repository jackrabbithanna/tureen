"""The reader: a run's events turned into what a view draws, with no widgets. One for live and for replay.

A `RunReader` folds one run's events, as `feed(sequence, event)`, into a tree of plain `Item`s (the run, its
stretches, and in them messages, reasoning, tool calls, steps, subagents with their own items, interrupts,
activities) and reports each change it makes, addressed to one item, so a list view applies it in place.
A subscription's items and the store's rows go through thin adapters into the same `feed`: the checks and
the code are the same whether the run is live or read back.

The rules are AG-UI's for a reader. An event type Tureen does not emit is dropped and a field the schema
does not describe is ignored, each with one warning; a known field with a bad value, or an event that breaks
the order of a stream, is fatal, and the reader takes nothing more. It never invents an ending: a stream that
stops inside a stretch is truncated. The writer's own tightenings (`ordering.py`) are not checked again.

`SessionReader` holds a session's runs in order, filled backwards a page at a time. `Follower` follows one run
on an `Engine`: the stored events, then the subscription, joining again when it is dropped.
"""
import json
import logging
import threading
from typing import Any, Callable, Iterable, NamedTuple, Optional

from .. import called
from ..artifact_ids import URL_PREFIX
from . import events as ev
from . import records as rec
from . import schema
from .errors import EngineError
from .feed import ERROR, FINISHED, LOST, SLOW, STOPPED, UNCLOSED, UNSUBSCRIBED, MainLoopReader, key_of

log = logging.getLogger(__name__)

# Item kinds.
RUN, STRETCH, MESSAGE, REASONING, TOOL_CALL = 'run', 'stretch', 'message', 'reasoning', 'tool_call'
STEP, SUBAGENT, INTERRUPT, ACTIVITY, CUSTOM, SESSION = 'step', 'subagent', 'interrupt', 'activity', 'custom', 'session'
# The state of a run, and of each stretch: as its last event leaves it.
NEW, WORKING, FINISHED_STATE, PENDING, WAITING, CANCELLED, FAILED = (
    'new', 'working', 'finished', 'pending', 'waiting', 'cancelled', 'failed')
# A run refused before it started: it has no stretch, and its task's status says why.
REJECTED = 'rejected'
# A run's item state for a task that ended with no stretch to say so: refused, or closed before it began.
_ENDED_EMPTY = {rec.REJECTED: REJECTED, rec.FAILED: FAILED, rec.CANCELED: CANCELLED}
# A tool call's state.
CALL_OPEN, CALL_ENDED, CALL_PENDING, CALL_APPROVAL, CALL_ANSWERED = 'open', 'ended', 'pending', 'approval', 'answered'
# A subagent's state; one only seen on events, never announced, is `unannounced`.
ACTIVE, DONE, SUSPENDED, UNANNOUNCED = 'active', 'finished', 'suspended', 'unannounced'
# An interrupt's state: open, or as its resume entry says.
OPEN = 'open'
# The type of the activity of a session's plan document (`run_words.PLAN_DOCUMENT`): one item for all the versions a run writes, whose field `replaces` keeps, beside the content of
# the last, which version one of them took the place of though the agent had not been given it whole (WP-477).
_PLAN_DOCUMENT = 'planDocument'
# How many different warnings one reader logs before it says no more.
WARNINGS = 32

_NONE, _ACTIVE, _FINISHED, _FAILED = 'none', 'active', 'finished', 'failed'
# The family of each streamed event, the field its pieces go to, and whether it starts, adds or ends.
_STREAMED = {ev.TEXT_MESSAGE_START: ('message', 'start'), ev.TEXT_MESSAGE_CONTENT: ('message', 'piece'),
             ev.TEXT_MESSAGE_END: ('message', 'end'), ev.REASONING_MESSAGE_START: ('reasoning', 'start'),
             ev.REASONING_MESSAGE_CONTENT: ('reasoning', 'piece'), ev.REASONING_MESSAGE_END: ('reasoning', 'end'),
             ev.TOOL_CALL_START: ('call', 'start'), ev.TOOL_CALL_ARGS: ('call', 'piece'),
             ev.TOOL_CALL_END: ('call', 'end')}
_FIELD = {'message': 'text', 'reasoning': 'text', 'call': 'arguments'}
_NAMES = {'message': 'text message', 'reasoning': 'reasoning message', 'call': 'tool call', 'span': 'reasoning'}


class Item:
    """One thing a view draws: a stable `id`, its `kind`, plain `fields`, and the items inside it in order.

    Field values are never changed in place, only replaced, so a snapshot shares them safely."""
    __slots__ = ('id', 'kind', 'fields', 'children')

    def __init__(self, item_id: str, kind: str, fields: dict):
        self.id, self.kind, self.fields = item_id, kind, fields
        self.children: list = []

    def plain(self) -> dict:
        """The item and everything inside it as plain values: what is compared, and what an `Added` carries."""
        return {'id': self.id, 'kind': self.kind, 'fields': dict(self.fields),
                'children': [child.plain() for child in self.children]}

    def __repr__(self):
        return f'Item({self.id!r}, {self.kind!r}, {len(self.children)} inside)'


# What changed, addressed to items. Applied in order to an empty tree they give the reader's tree.

class Added(NamedTuple):
    parent: Optional[str]  # None: the top of the tree
    place: int             # its index among the parent's items
    item: dict             # the item as `Item.plain` gives it


class Changed(NamedTuple):
    id: str
    fields: dict           # the new values of the fields that changed


class Removed(NamedTuple):
    parent: Optional[str]
    place: int
    id: str


def apply_changes(tree: list, changes: Iterable) -> list:
    """Apply changes to a list of plain items, as a view does to its model; returns the list."""
    found: dict = {}

    def index(item):
        found[item['id']] = item
        for child in item['children']:
            index(child)
    for item in tree:
        index(item)
    for change in changes:
        if isinstance(change, Added):
            item = json.loads(json.dumps(change.item))
            (tree if change.parent is None else found[change.parent]['children']).insert(change.place, item)
            index(item)
        elif isinstance(change, Changed):
            found[change.id]['fields'].update(change.fields)
        else:
            siblings = tree if change.parent is None else found[change.parent]['children']
            gone = siblings.pop(change.place)
            assert gone['id'] == change.id, (gone['id'], change.id)
    return tree


# The checks, made from AG-UI's schema: each event type's fields, and a quick test for each simple one.

class _Rule(NamedTuple):
    definition: str
    known: frozenset
    required: tuple
    tests: Optional[dict]  # None: a field needs the schema's own validator


def _test(prop: dict, defs: dict) -> Optional[Callable[[Any], bool]]:
    prop = {key: value for key, value in prop.items() if key not in ('description', 'default', '$anchor')}
    if set(prop) == {'$ref'}:
        return _test(defs[prop['$ref'].rsplit('/', 1)[-1]], defs)
    if set(prop) == {'const'}:
        const = prop['const']
        return lambda value: type(value) is type(const) and value == const
    kind = prop.get('type')
    if kind == 'string' and set(prop) <= {'type', 'enum'}:
        members = frozenset(prop.get('enum', ()))
        return (lambda value: isinstance(value, str) and value in members) if members else (
            lambda value: isinstance(value, str))
    if kind == 'boolean' and set(prop) == {'type'}:
        return lambda value: isinstance(value, bool)
    if kind == 'object' and set(prop) <= {'type', 'additionalProperties'} and prop.get('additionalProperties', True) is True:
        return lambda value: isinstance(value, dict)
    if kind == 'integer' and set(prop) <= {'type', 'minimum', 'maximum'}:
        low, high = prop.get('minimum', float('-inf')), prop.get('maximum', float('inf'))
        return lambda value: (not isinstance(value, bool) and isinstance(value, (int, float))
                              and float(value).is_integer() and low <= value <= high)
    if prop == {'not': {'type': 'null'}}:
        return lambda value: value is not None
    if not prop:
        return lambda value: True
    return None


def _rules() -> dict:
    defs = schema.schema()['$defs']
    rules = {}
    for kind, name in schema.event_definitions().items():
        if kind not in ev.EMITTED:
            continue
        definition = defs[name]
        props: dict = {}
        for part in definition.get('allOf', ()):
            props.update(defs[part['$ref'].rsplit('/', 1)[-1]].get('properties', {}))
        props.update(definition.get('properties', {}))
        props.pop('type', None)
        tests = {field: _test(prop, defs) for field, prop in props.items()}
        simple = all(test is not None for test in tests.values())
        rules[kind] = _Rule(name, frozenset(props) | {'type'},
                            tuple(field for field in definition.get('required', ()) if field != 'type'),
                            tests if simple else None)
    return rules


def _outcomes(name: str) -> frozenset:
    defs = schema.schema()['$defs']
    return frozenset(defs[member['$ref'].rsplit('/', 1)[-1]]['properties']['type']['const']
                     for member in defs[name]['oneOf'])


RULES = _rules()
# The outcomes AG-UI describes; another is stripped from its optional place, as an unknown field is.
OUTCOMES = {ev.RUN_FINISHED: _outcomes('RunFinishedOutcome'), ev.SUBAGENT_FINISHED: _outcomes('SubagentFinishedOutcome')}


class Fatal(Exception):
    """An event a reader may not take: a known field with a bad value, or a stream out of order."""


def _is_number(value):
    return isinstance(value, int) and not isinstance(value, bool) and value >= 1


def _text_of(content) -> str:
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        return ''.join(part.get('text', '') for part in content if isinstance(part, dict) and part.get('type') == 'text')
    return ''


def _artifacts_in(content) -> list:
    """The artifact ids that content parts name by `tureen:artifact/<id>`, in order."""
    found = []
    if isinstance(content, list):
        for part in content:
            source = part.get('source') if isinstance(part, dict) else None
            value = source.get('value') if isinstance(source, dict) else None
            if isinstance(value, str) and value.startswith(URL_PREFIX) and value[len(URL_PREFIX):] not in found:
                found.append(value[len(URL_PREFIX):])
    return found


def _pointer(path: str) -> list:
    if path == '':
        return []
    if not path.startswith('/'):
        raise ValueError(f'Not a JSON pointer: {path!r}')
    return [step.replace('~1', '/').replace('~0', '~') for step in path[1:].split('/')]


def _walk(document, steps):
    for step in steps:
        document = document[int(step)] if isinstance(document, list) else document[step]
    return document


def _patched(document, patch: list):
    """`document` with a JSON Patch (RFC 6902) applied to a copy; raises when an operation cannot be applied."""
    document = json.loads(json.dumps(document))
    for op in patch:
        steps = _pointer(op['path'])

        def put(value, steps=steps, replace=False):
            nonlocal document
            if not steps:
                document = value
                return
            parent, last = _walk(document, steps[:-1]), steps[-1]
            if isinstance(parent, list):
                if replace:
                    parent[int(last)] = value
                else:
                    parent.insert(len(parent) if last == '-' else int(last), value)
            else:
                if replace and last not in parent:
                    raise KeyError(last)
                parent[last] = value

        def take(steps):
            parent, last = _walk(document, steps[:-1]), steps[-1]
            return parent.pop(int(last)) if isinstance(parent, list) else parent.pop(last)
        kind = op['op']
        if kind == 'add':
            put(json.loads(json.dumps(op['value'])))
        elif kind == 'replace':
            put(json.loads(json.dumps(op['value'])), replace=True)
        elif kind == 'remove':
            take(steps)
        elif kind in ('move', 'copy'):
            source = _pointer(op['from'])
            value = take(source) if kind == 'move' else json.loads(json.dumps(_walk(document, source)))
            put(value)
        elif kind == 'test':
            if _walk(document, steps) != op['value']:
                raise ValueError(f"test failed at {op['path']}")
        else:
            raise ValueError(f'Not a JSON Patch operation: {kind!r}')
    return document


def find_all(item: dict, kind: Optional[str] = None, **fields) -> list:
    """The items under a plain item (`Item.plain()`, a tree), itself included, depth first, that are of `kind` and
    hold each of `fields` with that value."""
    found = []
    if (kind is None or item.get('kind') == kind) and all(item.get('fields', {}).get(key, ...) == value
                                                            for key, value in fields.items()):
        found.append(item)
    for child in item.get('children', []):
        found += find_all(child, kind, **fields)
    return found


def find(item: Optional[dict], kind: Optional[str] = None, **fields) -> Optional[dict]:
    """The first item `find_all` gives, or None; None under no item."""
    if item is None:
        return None
    found = find_all(item, kind, **fields)
    return found[0] if found else None


def _said_code(message: Any) -> Optional[str]:
    """Why a task's status message says it ended, for a client: the code under Tureen's key in its metadata (a
    rejection for a model not allowed says `refused`), or None."""
    ours = ((message.get('metadata') or {}) if isinstance(message, dict) else {}).get(rec.EXT)
    code = ours.get('code') if isinstance(ours, dict) else None
    return code if isinstance(code, str) else None


def _said_text(message: Any) -> Optional[str]:
    """The text of an A2A status message, or None."""
    if not isinstance(message, dict):
        return None
    text = ''.join(part.get('text', '') for part in message.get('parts', []) if isinstance(part, dict))
    return text or None


class RunReader:
    """One run's events as a tree of items, live or replayed alike.

    `feed(sequence, event)` takes one envelope's event (`sequence` None for a passing event, or for a bare
    stream with no numbers) and returns the changes it made; `observer`, when given, is called with them too.
    The first changes are the run's own item being added, unless `announce` is False (a session adds it).
    A repeated or older number is ignored, with the pieces after it; a gap is noted in `gap` and nothing more
    is taken until `rejoin`. `fault` says why a fatal event stopped the reader. `taken`, when set, is called with
    `(sequence, event)` for each event the reader takes, the event as it came, before it is folded: what a command
    prints (`cli.runner`), in order, each once.
    """

    def __init__(self, task_id: Optional[str] = None, observer: Optional[Callable[[list], Any]] = None,
                 announce: bool = True):
        self.task_id = task_id
        self.scope = task_id or ''
        self.observer = observer
        self.root = Item(f'run:{self.scope}', RUN, {
            'taskId': task_id, 'threadId': None, 'state': NEW, 'request': None, 'outcome': None, 'usage': None,
            'figures': None, 'error': None, 'code': None, 'artifacts': [], 'truncated': False, 'taskState': None,
            'statusMessage': None, 'statusCode': None, 'fault': None})
        self.items: dict = {self.root.id: self.root}
        self.last = 0            # the last sequence taken
        self.gap: Optional[tuple] = None  # (last taken, the number that came instead of the next)
        self.fault: Optional[str] = None
        self.repeats = 0
        self.warnings: list = []
        self._warned: set = set()
        self._skipping = False   # after a number already taken: its pieces are not taken either
        self._phase = _NONE
        self._stretch: Optional[Item] = None
        self._stretches = 0
        self._open: dict = {}    # (family, key) -> [item, length of its text when it (re)opened, owner]
        self._calls: dict = {}   # toolCallId -> item, across the run
        self._through: set = set()  # the ids of the open calls written as `call_tool`'s (`called`)
        self._streamed: dict = {}  # (family, key) -> item, across the run: a closed message may open again
        self._asked: dict = {}   # interruptId -> item, of the stretch before
        self._changes: list = [Added(None, 0, self.root.plain())] if announce else []
        self.taken: Optional[Callable[[Optional[int], dict], Any]] = None
        self._new_stretch()

    # Feeding.

    def feed(self, sequence: Optional[int], event: Any) -> list:
        """Take one event; returns the changes it made, in order."""
        if self.fault is None and self.gap is None:
            try:
                self._take(sequence, event)
            except Fatal as fault:
                self._fatal(str(fault))
        return self._flush()

    def feed_item(self, item: Any) -> list:
        """Take an item `subscribe_events` delivers: an envelope's params."""
        if self.fault is not None:
            return self._flush()
        try:
            envelope = ev.parse_envelope(item)
        except ev.MalformedEnvelope as fault:
            self._fatal(str(fault))
            return self._flush()
        if self.task_id is not None and envelope.task_id != self.task_id:
            self._fatal(f'An event of run {envelope.task_id} came to the reader of run {self.task_id}')
            return self._flush()
        return self.feed(envelope.sequence, envelope.event)

    def feed_rows(self, rows: Iterable[dict]) -> list:
        """Take stored rows, as `read_events` and `read_session` give them: each event, then a start's text as
        the one piece `replay_after` would send in its place."""
        changes = []
        for row in rows:
            event = row['event']
            changes += self.feed(row['sequence'], event)
            content = row.get('content')
            if content and isinstance(event, dict) and event.get('type') in ev.CONTENT:
                kind, key = ev.CONTENT[event['type']]
                piece = {'type': kind, key: event.get(key), 'delta': content}
                if 'subagentRunId' in event:
                    piece['subagentRunId'] = event['subagentRunId']
                changes += self.feed(None, piece)
        return changes

    def holds_open(self) -> bool:
        """Whether anything it took is still open: a message, reasoning or call whose text may have grown, and
        may have ended, since it was read."""
        return bool(self._open)

    def rejoin(self) -> int:
        """Before subscribing again: drop the text of everything still open, as it stands since it opened, and
        forget a gap. Returns the last sequence taken, for `lastSeenSequence`. The changes are in `take`."""
        for (family, _key), (item, base, _owner) in self._open.items():
            if family in _FIELD and len(item.fields[_FIELD[family]]) != base:
                self._set(item, **{_FIELD[family]: item.fields[_FIELD[family]][:base]})
        self.gap = None
        self._skipping = False
        return self.last

    def truncate(self, task_state: Optional[str] = None) -> list:
        """The stream stopped. Inside a stretch, the run is shown truncated, with what `GetTask` says of it;
        nothing open is closed. After a stretch's end, nothing changes."""
        if self._phase == _ACTIVE and self._stretch is not None:
            self._set(self._stretch, truncated=True)
            self._set(self.root, truncated=True, taskState=task_state)
        return self._flush()

    def resume(self) -> list:
        """Followed again after `truncate` (a connection lost, then made again): no longer shown cut off. What it
        read stays; the follower takes it on from its last sequence."""
        if self.root.fields.get('truncated'):
            if self._stretch is not None and self._stretch.fields.get('truncated'):
                self._set(self._stretch, truncated=False)
            self._set(self.root, truncated=False, taskState=None)
        return self._flush()

    def know_task(self, state: Optional[str], request: Optional[dict] = None, status_message: Any = None) -> list:
        """What the task says of the run, which its events may not: its A2A `state` (`taskState`), the text of
        its status message (`statusMessage`) and the code its metadata gives (`statusCode`), and `request` where no
        `RUN_STARTED` gave one. A task that ended with no stretch begun (refused, or closed before its first event)
        is drawn as that ending, with the status message as its error; it is never `new` once the task is
        terminal."""
        text = _said_text(status_message)
        root = self.root
        self._set(root, taskState=state, statusMessage=text, statusCode=_said_code(status_message))
        if request is not None and root.fields['request'] is None:
            self._set(root, request=request)
        ended = _ENDED_EMPTY.get(state) if state is not None else None
        if ended is not None and root.fields['state'] == NEW:
            fields = {'state': ended, **({'error': text} if text and root.fields['error'] is None else {})}
            self._set(root, **fields)
            if self._stretch is not None and self._stretch.id in self.items and self._stretch.fields.get('runId') is None:
                self._set(self._stretch, state=ended, **({'error': text} if text else {}))
        return self._flush()

    def fail(self, reason: str) -> list:
        """Stop taking events, saying why: what a view draws as failed."""
        if self.fault is None:
            self._fatal(reason)
        return self._flush()

    def take(self) -> list:
        """The changes made outside `feed` (by `rejoin`, or the run's item being added) not yet returned."""
        return self._flush()

    def tree(self) -> dict:
        """The whole item tree as plain values: what two readers of one run must agree on."""
        return self.root.plain()

    def item(self, item_id: str) -> Optional[Item]:
        return self.items.get(item_id)

    @property
    def stretch_open(self) -> bool:
        return self._phase == _ACTIVE

    # The checks.

    def _take(self, sequence, event):
        if sequence is not None:
            if not _is_number(sequence):
                raise Fatal(f'sequence {sequence!r} is not a whole number from 1')
            if sequence <= self.last:
                self.repeats += 1
                self._skipping = True
                return
            if sequence != self.last + 1:
                self.gap = (self.last, sequence)
                log.warning('Run %s: event %s came after %s; the events between are missing', self.scope, sequence,
                            self.last)
                return
        elif self._skipping:
            return
        checked = self._check(event, sequence)
        if sequence is not None:
            self.last, self._skipping = sequence, False
        if checked is not None:
            if self.taken is not None:
                self.taken(sequence, event)
            self._apply(checked)

    def _warn(self, key, message):
        if key in self._warned:
            return
        if len(self._warned) == WARNINGS:
            self._warned.add(key)
            log.warning('Run %s: more of what the reader does not know; no more is said', self.scope)
            return
        if len(self._warned) > WARNINGS:
            return
        self._warned.add(key)
        self.warnings.append(message)
        log.warning('Run %s: %s', self.scope, message)

    def _check(self, event, sequence):
        """The event as the reader takes it, unknown fields left out; None when it is dropped."""
        if not isinstance(event, dict) or not isinstance(event.get('type'), str):
            raise Fatal('An event is a JSON object with a type')
        kind = event['type']
        rule = RULES.get(kind)
        if rule is None:
            self._warn(('type', kind), f'An event of type {kind} is dropped: Tureen does not emit it')
            return None
        if kind in ev.PASSING and sequence is not None:
            raise Fatal(f'A passing {kind} has no sequence')
        unknown = [field for field in event if field not in rule.known]
        outcome = event.get('outcome')
        stray = (kind in OUTCOMES and isinstance(outcome, dict) and isinstance(outcome.get('type'), str)
                 and outcome['type'] not in OUTCOMES[kind])
        if unknown or stray:
            event = {field: value for field, value in event.items() if field not in unknown}
            for field in unknown:
                self._warn(('field', kind, field), f'{kind} has a field /{field} the reader does not know; it is ignored')
            if stray:
                del event['outcome']
                other = outcome['type'] if isinstance(outcome, dict) else None
                self._warn(('outcome', kind, other),
                           f'{kind} has an /outcome of type {other!r} the reader does not know; it is ignored')
        for field in rule.required:
            if field not in event:
                raise Fatal(f'{kind} has no {field}')
        if rule.tests is not None:
            for field, value in event.items():
                if field != 'type' and not rule.tests[field](value):
                    raise Fatal(f'{kind} at {field}: {json.dumps(value)[:80]} is not allowed there')
        else:
            try:
                schema.validate(event, rule.definition)
            except schema.SchemaViolation as fault:
                raise Fatal(str(fault)) from None
        return event

    def _fatal(self, reason):
        self.fault = reason
        log.warning('Run %s: the reader stops: %s', self.scope, reason)
        self._set(self.root, fault=reason)

    # The fold.

    def _flush(self):
        changes, self._changes = self._changes, []
        if changes and self.observer is not None:
            self.observer(changes)
        return changes

    def _set(self, item, **fields):
        changed = {key: value for key, value in fields.items() if item.fields.get(key, ...) != value}
        if changed:
            item.fields.update(changed)
            self._changes.append(Changed(item.id, changed))

    def _add(self, parent, item):
        parent.children.append(item)
        self.items[item.id] = item
        self._changes.append(Added(parent.id, len(parent.children) - 1, item.plain()))
        return item

    def _id(self, *parts):
        return f'{self.scope}/' + ':'.join(str(part) for part in parts)

    def _new_stretch(self):
        self._steps: dict = {}       # owner -> the open steps, innermost last
        self._subagents: dict = {}   # subagentRunId -> item, in this stretch
        self._active: set = set()    # subagents announced and not ended
        self._counts: dict = {}      # occurrences, for the ids of what carries no id of its own

    def _count(self, *key):
        self._counts[key] = self._counts.get(key, 0) + 1
        return self._counts[key]

    def _run_id(self):
        return self._stretch.fields['runId'] if self._stretch is not None else ''

    def _container(self, owner):
        steps = self._steps.get(owner)
        if steps:
            return steps[-1]
        if owner is None:
            return self._stretch
        return self._subagent(owner)

    def _subagent(self, owner):
        found = self._subagents.get(owner)
        if found is None:  # attributed with no SUBAGENT_STARTED: AG-UI allows it
            found = self._subagents[owner] = self._add(self._container(None), Item(
                self._id(SUBAGENT, self._run_id(), owner), SUBAGENT, _subagent_fields(owner, None, UNANNOUNCED)))
        return found

    def _artifacts(self, ids):
        new = [found for found in ids if found not in self.root.fields['artifacts']]
        if new:
            self._set(self.root, artifacts=self.root.fields['artifacts'] + new)

    def _state(self, state, **fields):
        self._set(self._stretch, state=state, **fields)
        self._set(self.root, state=state, **{**fields, **self._spent()})

    def _spent(self) -> dict:
        """The run's `usage` and `figures`: each stretch's closing event says what that stretch used, so the run's
        are theirs added up (the figures the last stretch's that has any, its cost the stretches' costs added)."""
        stretches = [child.fields for child in self.root.children if child.kind == STRETCH]
        usage = ev.add_usage(*(fields.get('usage') for fields in stretches))
        given = [fields['figures'] for fields in stretches if fields.get('figures')]
        figures = dict(given[-1]) if given else None
        if figures is not None:
            cost = ev.add_costs(*(one.get('cost') for one in given))
            if cost is not None:
                figures['cost'] = cost
            else:
                figures.pop('cost', None)
        return {'usage': usage, 'figures': figures}

    def _apply(self, event):
        kind = event['type']
        if kind == ev.RUN_STARTED:
            self._started(event)
            return
        if kind == ev.RUN_ERROR:
            self._error(event)
            return
        if self._phase == _NONE:
            raise Fatal(f'The first event must be RUN_STARTED or RUN_ERROR, not {kind}')
        if self._phase == _FINISHED:
            raise Fatal(f"{kind}: the run has already finished with 'RUN_FINISHED'; only RUN_STARTED or RUN_ERROR "
                        'may follow')
        if self._phase == _FAILED:
            raise Fatal(f"{kind}: the run has already failed with 'RUN_ERROR'; only RUN_STARTED may follow")
        owner = event.get('subagentRunId')
        if kind in _STREAMED:
            self._streamed_event(kind, event, owner)
        elif kind in (ev.REASONING_START, ev.REASONING_END):
            self._span(kind, event, owner)
        elif kind == ev.RUN_FINISHED:
            self._finished(event)
        elif kind == ev.TOOL_CALL_RESULT:
            self._result(event)
        elif kind in (ev.STEP_STARTED, ev.STEP_FINISHED):
            self._step(kind, event, owner)
        elif kind == ev.SUBAGENT_STARTED:
            self._subagent_started(event)
        elif kind in (ev.SUBAGENT_FINISHED, ev.SUBAGENT_ERROR):
            self._subagent_ended(kind, event)
        elif kind in (ev.ACTIVITY_SNAPSHOT, ev.ACTIVITY_DELTA):
            self._activity(kind, event, owner)
        elif kind == ev.REASONING_ENCRYPTED_VALUE:
            target = (self._calls.get(event['entityId']) if event['subtype'] == 'tool-call' else
                      self._streamed.get(('reasoning', event['entityId']))
                      or self._streamed.get(('message', event['entityId'])))
            if target is not None:  # one naming nothing known may be dropped (AG-UI)
                self._set(target, encrypted=True)
        elif kind == ev.CUSTOM:
            number = self._count(CUSTOM)
            self._add(self._container(owner), Item(self._id(CUSTOM, self._run_id(), number), CUSTOM,
                                                   {'name': event['name'], 'value': event['value'], 'owner': owner}))

    # The run and its stretches.

    def _started(self, event):
        if self._phase == _ACTIVE:
            raise Fatal("Cannot send 'RUN_STARTED' while a run is still active")
        given = event.get('input') or {}
        task_id, request = ev.read_forwarded(given)
        self._phase = _ACTIVE
        self._stretches += 1
        self._new_stretch()
        resume = given.get('resume') or []
        stretch = Item(self._id(STRETCH, event['runId']), STRETCH, {
            'runId': event['runId'], 'threadId': event['threadId'], 'parentRunId': event.get('parentRunId'),
            'protocolVersion': event.get('protocolVersion'), 'taskId': task_id, 'request': request,
            'given': given.get('messages', []), 'tools': given.get('tools'), 'resume': resume,
            'state': WORKING, 'outcome': None, 'usage': None, 'figures': None, 'result': None, 'error': None,
            'code': None, 'truncated': False})
        self._stretch = self._add(self.root, stretch)
        # The run's usage and figures are what its stretches used, added up: a new stretch adds nothing yet.
        self._set(self.root, threadId=event['threadId'], state=WORKING, outcome=None, error=None, code=None,
                  **self._spent())
        if self.root.fields['request'] is None and request is not None:
            self._set(self.root, request=request)
        for entry in resume:
            asked = self._asked.get(entry.get('interruptId'))
            if asked is None:
                continue
            self._set(asked, state=entry.get('status'), payload=entry.get('payload'), answeredIn=event['runId'])
            call = self._calls.get(asked.fields['toolCallId'])
            if call is not None and call.fields['state'] == CALL_APPROVAL:
                self._set(call, state=CALL_ENDED)
        self._asked = {}
        for message in given.get('messages', []):
            if message.get('role') != 'user' or ('message', message.get('id')) in self._streamed:
                continue
            content = message.get('content')
            item = Item(self._id(MESSAGE, message['id']), MESSAGE, _message_fields(
                'user', message.get('name'), None, text=_text_of(content), parts=content if isinstance(content, list)
                else None, artifacts=_artifacts_in(content), open_=False))
            self._streamed[('message', message['id'])] = self._add(stretch, item)
            self._artifacts(item.fields['artifacts'])

    def _close_everything(self):
        for (family, _key), (item, _base, _owner) in list(self._open.items()):
            if family == 'call':
                self._set(item, state=CALL_ENDED)
            else:
                self._set(item, open=False)
        self._open.clear()
        for steps in self._steps.values():
            for step in steps:
                self._set(step, open=False)
        self._steps.clear()
        for subagent in self._active:
            self._set(self._subagents[subagent], state=FAILED)
        self._active.clear()

    def _error(self, event):
        if self._phase == _FAILED:
            raise Fatal("RUN_ERROR: the run has already failed with 'RUN_ERROR'; only RUN_STARTED may follow")
        if self._phase == _NONE or self._stretch is None:  # the stretch could not start
            self._stretches += 1
            self._stretch = self._add(self.root, Item(self._id(STRETCH, f'#{self._stretches}'), STRETCH, {
                'runId': None, 'threadId': None, 'parentRunId': None, 'protocolVersion': None, 'taskId': None,
                'request': None, 'given': [], 'tools': None, 'resume': [], 'state': WORKING, 'outcome': None,
                'usage': None, 'figures': None, 'result': None, 'error': None, 'code': None, 'truncated': False}))
        self._close_everything()
        self._phase = _FAILED
        fields = {'error': event['message'], 'code': event.get('code')}
        if event.get('usage'):
            fields['usage'] = event['usage']
        # What it cost before it failed, as a finish says it.
        figures = ((event.get('metadata') or {}).get(ev.TUREEN)) or None
        if figures:
            fields['figures'] = figures
        self._state(FAILED, **fields)

    def _finished(self, event):
        if self._open:
            family, key = next(iter(self._open))
            raise Fatal(f"Cannot send 'RUN_FINISHED' while {_NAMES[family]} {key} is still active")
        steps = [step for open_steps in self._steps.values() for step in open_steps]
        if steps:
            raise Fatal(f"Cannot send 'RUN_FINISHED' while step {steps[0].fields['name']} is still active")
        if self._active:
            raise Fatal(f"Cannot send 'RUN_FINISHED' while subagent {sorted(self._active)[0]} is still active")
        outcome = event.get('outcome') or {'type': 'success'}
        state = FINISHED_STATE
        if outcome['type'] == 'success' and outcome.get('pendingToolCallIds'):
            state = PENDING
            for call_id in outcome['pendingToolCallIds']:
                if call_id in self._calls:
                    self._set(self._calls[call_id], state=CALL_PENDING)
        elif outcome['type'] == 'interrupt':
            state = WAITING
            run_id = event['runId']
            for asked in outcome['interrupts']:
                ours = (asked.get('metadata') or {}).get(ev.TUREEN) or {}
                item = self._add(self._stretch, Item(self._id(INTERRUPT, run_id, asked['id']), INTERRUPT, {
                    'interruptId': asked['id'], 'reason': asked['reason'], 'message': asked.get('message'),
                    'toolCallId': asked.get('toolCallId'), 'responseSchema': asked.get('responseSchema'),
                    'expiresAt': asked.get('expiresAt'), 'options': ours.get('options'), 'risk': ours.get('risk'),
                    'owner': asked.get('subagentRunId'), 'state': OPEN, 'payload': None, 'answeredIn': None,
                    # Tureen's metadata whole: the facts of the call asked about, or a limit and its calls.
                    'metadata': dict(ours) or None}))
                self._asked[asked['id']] = item
                call = self._calls.get(asked.get('toolCallId'))
                if call is not None:
                    self._set(call, state=CALL_APPROVAL, interrupt=item.id)
        elif outcome['type'] == 'cancelled':
            state = CANCELLED
        figures = ((event.get('metadata') or {}).get(ev.TUREEN)) or None
        self._phase = _FINISHED
        self._set(self._stretch, result=event.get('result'))
        self._state(state, outcome=outcome, usage=event.get('usage'), figures=figures)

    # What is written in pieces.

    def _streamed_event(self, kind, event, owner):
        family, step = _STREAMED[kind]
        key = key_of(event)
        entry = self._open.get((family, key))
        if step != 'start':
            if entry is None and step == 'piece' and self.last:
                # In a numbered stream a piece of nothing open means its start was missed: a gap.
                self.gap = (self.last, None)
                log.warning('Run %s: a piece of %s came after %s, with no start; events are missing', self.scope,
                            key, self.last)
                return
            if entry is None:
                raise Fatal(f"No active {_NAMES[family]} found with ID '{key}'")
            if owner is not None and owner != entry[2]:
                raise Fatal(f'{kind} for {key} names subagent {owner}, which does not match its start\'s '
                            f'{entry[2]}')
            item = entry[0]
            if step == 'piece':
                if event['delta']:
                    field = _FIELD[family]
                    self._set(item, **{field: item.fields[field] + event['delta']})
                probabilities = _logprobs(event) if family == 'message' else None
                if probabilities:
                    self._set(item, logprobs=[*(item.fields.get('logprobs') or []), *probabilities])
                return
            del self._open[(family, key)]
            if family == 'call':
                if key in self._through:  # a call through `call_tool`: from here, the tool it calls and what that is given
                    self._through.discard(key)
                    name, arguments = called.called(called.CALL, item.fields['arguments'])
                    if name != called.CALL:
                        self._set(item, name=name, arguments=arguments)
                self._set(item, state=CALL_ENDED)
            elif family == 'message':
                self._set(item, open=False, metadata=_merged(item.fields['metadata'], event.get('metadata')))
                # The end's whole list takes the place of the pieces': one that joined late has it too.
                if _logprobs(event) is not None:
                    self._set(item, logprobs=_logprobs(event))
            else:
                self._set(item, open=(('span', key) in self._open))
            return
        if entry is not None:
            raise Fatal(f'{kind} for {key}, which is already active')
        item = self._streamed.get((family, key))
        if item is None and family == 'reasoning':
            item = self._streamed.get(('span', key))
        if item is not None:
            if owner != item.fields['owner']:
                raise Fatal(f'{kind} for {key} names subagent {owner}, which does not match its start\'s '
                            f'{item.fields["owner"]}')
            if family == 'call':
                if item.fields['state'] == CALL_ANSWERED:
                    raise Fatal(f'TOOL_CALL_START for {key}, which already has its result')
                self._set(item, state=CALL_OPEN)
            else:
                self._set(item, open=True)
                if family == 'message':
                    self._set(item, metadata=_merged(item.fields['metadata'], event.get('metadata')))
        elif family == 'message':
            item = self._add(self._container(owner), Item(self._id(MESSAGE, key), MESSAGE, _message_fields(
                event.get('role', 'assistant'), event.get('name'), owner, metadata=event.get('metadata'))))
        elif family == 'reasoning':
            item = self._add(self._container(owner), Item(self._id(REASONING, key), REASONING,
                                                          {'text': '', 'open': True, 'owner': owner, 'encrypted': False}))
        else:
            ours = (event.get('metadata') or {}).get(ev.TUREEN) or {}
            item = self._add(self._container(owner), Item(self._id(TOOL_CALL, key), TOOL_CALL, {
                'name': called.of_start(event), 'arguments': '', 'parent': event.get('parentMessageId'),
                'owner': owner, 'origin': ours.get('origin'), 'state': CALL_OPEN, 'result': None, 'resultId': None,
                'ending': None, 'artifacts': [], 'interrupt': None, 'metadata': event.get('metadata'),
                'encrypted': False}))
            self._calls[key] = item
            if event['toolCallName'] == called.CALL:
                self._through.add(key)
        self._streamed[(family, key)] = item
        self._open[(family, key)] = [item, len(item.fields[_FIELD[family]]), owner]

    def _span(self, kind, event, owner):
        key = event['messageId']
        if kind == ev.REASONING_START:
            if ('span', key) in self._open:
                raise Fatal(f'REASONING_START for {key}, which is already active')
            item = self._streamed.get(('span', key)) or self._streamed.get(('reasoning', key))
            if item is None:
                item = self._add(self._container(owner), Item(self._id(REASONING, key), REASONING,
                                                              {'text': '', 'open': True, 'owner': owner, 'encrypted': False}))
            self._set(item, open=True)
            self._streamed[('span', key)] = item
            self._open[('span', key)] = [item, 0, owner]
            return
        entry = self._open.pop(('span', key), None)
        if entry is None:
            raise Fatal(f"No active reasoning found with ID '{key}'")
        if owner is not None and owner != entry[2]:
            raise Fatal(f'REASONING_END for {key} names subagent {owner}, which does not match its start\'s {entry[2]}')
        self._set(entry[0], open=('reasoning', key) in self._open)

    def _result(self, event):
        call = self._calls.get(event['toolCallId'])
        if call is None:
            raise Fatal(f"A TOOL_CALL_RESULT for call '{event['toolCallId']}', which was never started")
        found = _artifacts_in(event['content'])
        # How the call ended (`ev.ENDINGS`), as the result says; None for a result that does not say (one a user
        # typed, or one written before results said).
        ending = ((event.get('metadata') or {}).get(ev.TUREEN) or {}).get('ending')
        # The result's metadata is the call's, as an end's is its message's.
        self._set(call, state=CALL_ANSWERED, result=event['content'], resultId=event['messageId'], artifacts=found,
                  ending=ending if ending in ev.ENDINGS else None,
                  metadata=_merged(call.fields['metadata'], event.get('metadata')))
        self._artifacts(found)

    # Steps, subagents, activities.

    def _step(self, kind, event, owner):
        name = event['stepName']
        steps = self._steps.setdefault(owner, [])
        if kind == ev.STEP_STARTED:
            if any(step.fields['name'] == name for step in steps):
                raise Fatal(f'STEP_STARTED for step {name}, which is already active')
            number = self._count(STEP, owner, name)
            step = self._add(self._container(owner), Item(self._id(STEP, self._run_id(), owner or '', name, number),
                                                          STEP, {'name': name, 'open': True, 'owner': owner}))
            steps.append(step)
            return
        for index in range(len(steps) - 1, -1, -1):
            if steps[index].fields['name'] == name:
                self._set(steps.pop(index), open=False)
                return
        raise Fatal(f"STEP_FINISHED for step '{name}' that was not started")

    def _subagent_started(self, event):
        subagent, parent = event['subagentRunId'], event.get('parentSubagentRunId')
        found = self._subagents.get(subagent)
        if subagent in self._active:
            raise Fatal(f'SUBAGENT_STARTED for subagent {subagent}, which was announced already')
        if parent is not None and parent not in self._subagents:
            raise Fatal(f'SUBAGENT_STARTED for subagent {subagent} names parent {parent}, which was not announced')
        fields = _subagent_fields(subagent, parent, ACTIVE, event.get('name'), event.get('parentToolCallId'),
                                  event.get('parentMessageId'), event.get('metadata'))
        # Under the call that started it, where the reader holds that call (in this stretch or an earlier one: a
        # sub-agent announced again in each stretch it works in, WP-257); else where its parent's items go. One that
        # ended in this stretch and is announced again to go on (WP-258) is a further item, as in a later stretch.
        call = self._calls.get(event.get('parentToolCallId'))
        number = self._count(SUBAGENT, subagent)
        if found is None or found.fields['state'] != UNANNOUNCED:
            self._subagents[subagent] = self._add(call if call is not None else self._container(parent), Item(
                self._id(SUBAGENT, self._run_id(), subagent, *([number] if number > 1 else [])), SUBAGENT, fields))
        else:
            self._set(found, **fields)
        self._active.add(subagent)

    def _subagent_ended(self, kind, event):
        subagent = event['subagentRunId']
        if subagent not in self._active:
            raise Fatal(f'{kind} for subagent {subagent}, which is not active')
        self._active.discard(subagent)
        item = self._subagents[subagent]
        if kind == ev.SUBAGENT_ERROR:
            self._set(item, state=FAILED, error=event['message'], code=event.get('code'))
            return
        outcome = event.get('outcome') or {'type': 'success'}
        self._set(item, state=SUSPENDED if outcome['type'] == 'suspended' else DONE, outcome=outcome,
                  result=event.get('result'), metadata=_merged(item.fields['metadata'], event.get('metadata')))

    def _activity(self, kind, event, owner):
        key = event['messageId']
        item = self.items.get(self._id(ACTIVITY, key))
        if kind == ev.ACTIVITY_SNAPSHOT:
            content = event['content']
            replaces = content.get('replaces') if event['activityType'] == _PLAN_DOCUMENT and isinstance(content, dict) else None
            more = {'replaces': replaces} if replaces is not None else {}
            if item is None:
                self._add(self._container(owner), Item(self._id(ACTIVITY, key), ACTIVITY, {
                    'activityType': event['activityType'], 'content': content, 'owner': owner, **more}))
            elif event.get('replace', True):
                self._set(item, activityType=event['activityType'], content=content, **more)
            return
        if item is None:
            self._warn(('activity', key), f'ACTIVITY_DELTA for activity {key}, which was never made; it is skipped')
            return
        try:
            content = _patched(item.fields['content'], event['patch'])
        except (KeyError, IndexError, ValueError, TypeError) as fault:
            self._warn(('patch', key), f'ACTIVITY_DELTA for activity {key} cannot be applied ({fault}); it is skipped')
            return
        self._set(item, content=content)


def _logprobs(event) -> Optional[list]:
    """The log probabilities a message's piece or end carries under Tureen's key, or None."""
    found = ((event.get('metadata') or {}).get(ev.TUREEN) or {}).get('logprobs')
    return list(found) if isinstance(found, list) else None


def _merged(old, new):
    """An item's metadata with a later event's: by key, and Tureen's block by its own keys, so that a result's
    figures do not replace what its start said."""
    if not new:
        return old
    merged = {**(old or {}), **new}
    if isinstance((old or {}).get(ev.TUREEN), dict) and isinstance(new.get(ev.TUREEN), dict):
        merged[ev.TUREEN] = {**old[ev.TUREEN], **new[ev.TUREEN]}
    return merged


def _message_fields(role, name, owner, text='', parts=None, artifacts=(), open_=True, metadata=None):
    return {'role': role, 'name': name, 'text': text, 'parts': parts, 'open': open_, 'owner': owner,
            'metadata': metadata, 'artifacts': list(artifacts), 'encrypted': False}


def _subagent_fields(subagent, parent, state, name=None, tool_call=None, message=None, metadata=None):
    return {'subagentRunId': subagent, 'name': name, 'parent': parent, 'parentToolCallId': tool_call,
            'parentMessageId': message, 'state': state, 'outcome': None, 'result': None, 'error': None,
            'code': None, 'metadata': metadata}


def _message_uids(reader: 'RunReader') -> list:
    """The ids of the messages a run's reader holds: its user's and its replies, a subagent's too."""
    marker = f'/{MESSAGE}:'
    return [item.id.rpartition(marker)[2] for item in reader.items.values() if item.kind == MESSAGE]


def replaced_runs(readers: Iterable['RunReader']) -> dict:
    """Which runs of a session were replaced, and by which: {task id: the task id of the run that replaced it
    directly}, from `readers`, the session's runs' readers in their order. A run missing from it is current.

    The store's rule (`RunStore._replaced`), read from what the log holds: a run that names messages in its request's
    `supersedes` (`records.supersedes`) and that began, so that it holds a message of its own, replaces the earlier run
    that holds any of them, unless an earlier such run had replaced that message already. Nothing is deleted: a
    replaced run is still read whole, and its messages are no longer sent to a model. A run replaced twice names the
    run that replaced it first; that one names the next."""
    owner: dict = {}  # a message id -> the run that holds it, while it is current
    found: dict = {}
    for reader in readers:
        uids = _message_uids(reader)
        named = rec.supersedes(reader.root.fields.get('request')) if uids else []
        for uid in named:
            task_id = owner.pop(uid, None)
            if task_id is not None and task_id != reader.task_id:
                found.setdefault(task_id, reader.task_id)
        for uid in uids:
            owner.setdefault(uid, reader.task_id)
    return found


def earlier_runs(replaced: dict, task_id: str, order: Iterable[str]) -> list:
    """The runs `task_id` stands in place of, directly or through runs that stood in place of others, newest first
    in the session's `order` (its task ids, oldest first); `replaced` as `replaced_runs` gives it."""
    standing = {task_id}
    changed = True
    while changed:
        changed = False
        for replaced_id, by in replaced.items():
            if by in standing and replaced_id not in standing:
                standing.add(replaced_id)
                changed = True
    standing.discard(task_id)
    return [each for each in reversed(list(order)) if each in standing]


class SessionReader:
    """A session's runs in order, each a `RunReader`, under one item: what a timeline of the session draws.

    Filled backwards: `add_page` puts a page of older runs, as `read_session` gives them, before the runs held,
    each read whole and added as one item. `add_run` puts a new run at the end, to be fed (or followed) live.
    A run's own changes come from its reader; every id is unique in the session, so they apply to one tree.
    `replaced()` says which runs another run took the place of (`replaced_runs`), and `earlier(task_id)` the runs
    a current one stands in place of.
    """

    def __init__(self, session_id: str):
        self.session_id = session_id
        self.root = Item(f'session:{session_id}', SESSION, {'sessionId': session_id, 'before': None,
                                                             'complete': False})
        self.runs: dict = {}
        self._announced = False
        self._replaced: Optional[tuple] = None  # (what it was read from, `replaced_runs`)

    def ordered(self) -> list:
        """The readers of the runs held, in the session's order."""
        return [self.runs[child.fields['taskId']] for child in self.root.children
                if child.fields.get('taskId') in self.runs]

    def replaced(self) -> dict:
        """`replaced_runs` of the runs held, read again only once a run is added or one begins."""
        readers = self.ordered()
        key = tuple((reader.task_id, bool(reader.root.children)) for reader in readers)
        if self._replaced is None or self._replaced[0] != key:
            self._replaced = (key, replaced_runs(readers))
        return self._replaced[1]

    def replaced_by(self, task_id: str) -> Optional[str]:
        """The run that took the place of `task_id`, or None for a current run."""
        return self.replaced().get(task_id)

    def earlier(self, task_id: str) -> list:
        """The runs a run stands in place of (`earlier_runs`), newest first."""
        replaced = self.replaced()
        if task_id not in replaced.values():
            return []
        return earlier_runs(replaced, task_id, [reader.task_id for reader in self.ordered()])

    def _announce(self) -> list:
        # The session's own item, as it is before the first change to it.
        if self._announced:
            return []
        self._announced = True
        return [Added(None, 0, self.root.plain())]

    def add_page(self, runs: list, before: Optional[int]) -> list:
        """Older runs, oldest first, with the cursor for the page before them (None: this is the first)."""
        return self.add_folded(self.fold([run for run in runs if run['id'] not in self.runs]), before)

    @staticmethod
    def fold(runs: list) -> list:
        """Each run of a page, as `read_session` gives it, read whole into a `RunReader`, with what its row says
        of the task (`RunReader.know_task`).

        It touches no session, so a worker thread may fold a page that `add_folded` then puts in place."""
        readers = []
        for run in runs:
            reader = RunReader(run['id'], announce=False)
            reader.feed_rows(run.get('events', []))
            if reader.stretch_open and run.get('state') in rec.TERMINAL:
                reader.truncate(run['state'])  # its log stops inside a stretch and nothing will end it
            if 'state' in run:
                reader.know_task(run['state'], run.get('request'), run.get('status_message'))
            reader.take()
            readers.append(reader)
        return readers

    def add_folded(self, readers: list, before: Optional[int]) -> list:
        """`add_page` for runs `fold` has read already; a run the session holds is left out."""
        changes = self._announce()
        readers = [reader for reader in readers if reader.task_id not in self.runs]
        for index, reader in enumerate(readers):
            self.runs[reader.task_id] = reader
            self.root.children.insert(index, reader.root)
            changes.append(Added(self.root.id, index, reader.root.plain()))
        fields = {'before': before, 'complete': before is None}
        changed = {key: value for key, value in fields.items() if self.root.fields[key] != value}
        if changed:
            self.root.fields.update(changed)
            changes.append(Changed(self.root.id, changed))
        return changes

    def add_run(self, task_id: str, observer: Optional[Callable[[list], Any]] = None):
        """A new run at the end of the session: (its reader, the changes that add it)."""
        changes = self._announce()
        if task_id in self.runs:
            return self.runs[task_id], changes
        reader = RunReader(task_id, observer, announce=False)
        self.runs[task_id] = reader
        self.root.children.append(reader.root)
        return reader, changes + [Added(self.root.id, len(self.root.children) - 1, reader.root.plain())]

    def run(self, task_id: str) -> Optional[RunReader]:
        return self.runs.get(task_id)

    def tree(self) -> dict:
        return self.root.plain()


class Follower:
    """Follows one run on an `Engine`, or an `EngineClient`, into a `RunReader`: its stored events, then the
    subscription after the last of them. Dropped as `slow`, or after a gap, it joins again from the last number
    by itself. It ends `finished`; `truncated` when the engine stopped or could not close the run, or a client's
    connection was lost (`lost`); `failed` on a fatal event
    or when its own function raised; `closed` after `close`.

    With `main_loop` (a `GLib.MainContext`, or True for the default one) the reader is fed on that main loop,
    through `MainLoopReader`; otherwise on the subscription's own thread. It starts no thread of its own.
    `ended` is called once with the state it ended in.
    """
    FOLLOWING, FINISHED, TRUNCATED, FAILED, CLOSED = 'following', 'finished', 'truncated', 'failed', 'closed'

    def __init__(self, engine, task_id: str, reader: Optional[RunReader] = None,
                 observer: Optional[Callable[[list], Any]] = None, ended: Optional[Callable[[str], Any]] = None,
                 main_loop: Any = None):
        self.engine, self.task_id = engine, task_id
        self.reader = reader if reader is not None else RunReader(task_id, observer)
        if reader is not None and observer is not None:
            reader.observer = observer
        self._ended_callback = ended
        self._main_loop = main_loop
        self._lock = threading.RLock()
        self.state = self.FOLLOWING
        self.subscription: Optional[int] = None
        self.joins = 0
        self._rejoining = False
        self._done = threading.Event()

    def start(self) -> 'Follower':
        """Read the stored log and fold it, then subscribe after its last number; a reader that holds something
        still open subscribes at once, the subscription sending that text whole and the log after it.

        The log is read and folded on the caller's thread, with `main_loop` too: a run of 20,000 stored
        events took 0.36 s (Raspberry Pi, 2026-11-28), during which that main loop draws nothing. After this
        returns, with `main_loop` the reader is only fed on that main loop. What the task says of the run is
        read then, and again when the follower ends (`RunReader.know_task`): `GetTask` is two indexed reads, the
        run's row and its changes, 0.19 ms for a run of 19 changes on that machine, so it is read where it is
        needed, on the main loop too.
        """
        with self._lock:
            # A reader given something still open (a page read mid-message) joins through the subscription
            # alone: the stored rows after it would close what it holds with no more of its text, which the
            # subscription sends first, whole.
            if not self.reader.holds_open():
                self.reader.feed_rows(self.engine.read_events({'taskId': self.task_id, 'after': self.reader.last}))
            if self.reader.fault is not None:
                self._end(self.FAILED)
                return self
            self._know()
            self._subscribe()
        return self

    def _know(self, truncate=False):
        """Tell the reader what the task says, cutting it off there first with `truncate`."""
        try:
            status = self.engine.get_task({'id': self.task_id})['status']
        except Exception:
            status = None
        if truncate:
            self.reader.truncate(status['state'] if status else None)
        if status is not None:
            self.reader.know_task(status['state'], None, status.get('message'))

    def wait(self, timeout: Optional[float] = None) -> str:
        """Wait for the follower to end; returns its state (`following` if it has not)."""
        self._done.wait(timeout)
        return self.state

    def close(self):
        """Stop following: the subscription ends, and nothing more is fed."""
        with self._lock:
            if self.state == self.FOLLOWING:
                self._end(self.CLOSED)
            self._leave()

    def _subscribe(self):
        after = self.reader.rejoin()
        self.reader.take()  # the changes of the drop went to the observer; a caller of `feed` reads the tree
        params = {'taskId': self.task_id, **({'lastSeenSequence': after} if after else {})}
        deliver, closed = self._deliver, self._closed
        if self._main_loop is not None:
            context = None if self._main_loop is True else self._main_loop
            bridge = MainLoopReader(deliver, closed, context)
            deliver, closed = bridge.deliver, bridge.closed
        self.subscription = self.engine.subscribe_events(params, deliver, closed)
        self.joins += 1

    def _deliver(self, item):
        with self._lock:
            if self.state != self.FOLLOWING or item.get('requestId') != self.subscription:
                return
            self.reader.feed_item(item)
            if self.reader.fault is not None:
                self._end(self.FAILED)
                self._leave()
            elif self.reader.gap is not None and not self._rejoining:
                self._rejoining = True
                self.engine.unsubscribe(self.subscription)

    def _closed(self, record):
        with self._lock:
            if self.state != self.FOLLOWING or record.get('requestId') != self.subscription:
                return
            reason = record['reason']
            if reason == SLOW or (reason == UNSUBSCRIBED and self._rejoining):
                self._rejoining = False
                try:
                    self._subscribe()
                except EngineError:
                    self._truncate()
            elif reason == FINISHED:
                self._know()
                self._end(self.FINISHED)
            elif reason in (STOPPED, UNCLOSED, LOST):
                self._truncate()
            elif reason == ERROR:
                self.reader.fail('The reader of the run failed')
                self._end(self.FAILED)
            else:
                self._know()
                self._end(self.CLOSED)

    def _truncate(self):
        self._know(truncate=True)
        self._end(self.TRUNCATED)

    def _leave(self):
        if self.subscription is not None:
            subscription, self.subscription = self.subscription, None
            self.engine.unsubscribe(subscription)

    def _end(self, state):
        self.state = state
        self._done.set()
        if self._ended_callback is not None:
            self._ended_callback(state)
