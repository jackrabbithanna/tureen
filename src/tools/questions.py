"""A question an outside MCP server asks while Tureen's call of one of its tools runs (step 6, WP-159): MCP's form
elicitation, the first form's `elicitation/create` request and the second form's `input_required` result, as the
call (`tools.mcp.OutsideTools`) holds it and the executor puts it to somebody (engine-protocol, "A server's question").

**What is taken** (`accepted`): the specification's restricted schema alone: an object of top-level properties, each
a string (`format` email, uri, date or date-time, `minLength`, `maxLength`), a number or an integer (`minimum`,
`maximum`), a boolean, a single-select enum of strings (`enum` with `enumNames`, or `oneOf` of `const` and `title`),
or the multi-select enum (an array of such strings, `minItems`, `maxItems`), each with `title`, `description` and
`default`; `required` naming some of them; `additionalProperties` false alone. Anything else (nesting, another
array, `$ref`, a keyword that changes what fits, an integer field with a bound or a default that is not whole, a
minimum above its maximum) is declined, saying why. The schema taken holds `additionalProperties: false`, so that an
answer with a field the form does not have never reaches the server (`misfit`), nor a value of another kind (a
number that is not finite included). **The server's words** (`words`) are
its message with control characters, bidirectional marks and zero-width characters removed, at most `WORDS_MOST`
characters: a frontend shows them as outside text.

**What is sent** (`sent`): `accept` always with `content` (`{}` when nothing is filled in), `decline` and `cancel`
never with any (`response_schema` holds it so). A whole value of a number or an integer field (`2.0`) is sent as an
integer: the
specification's `ElicitResult` types a value as TypeScript's `number` (schema.ts), which its JSON Schema narrows to
`integer` only because it is generated with `--defaultNumberType integer`; a fraction is sent as it is.

**A `Question`** is one question, held: the call that asked waits on it (`wait`) on the connection's thread while the
run waits for an answer, which comes from the executor (`answer`), in this stretch (declined, or the agent's model) or
in a later one (a person's, through the run's interrupt). `follow(cancel)` waits for what the call does next: its
result, or another question; `halt()` stops the call. While the run waits between stretches the question is kept
here (`hold`, `take`), by its run and call, in this process alone, for as long as the run waits: the engine's expiry
takes it up (declined), and a run cancelled, deleted or ended otherwise lets go of all of its questions (`release`:
each answered `cancel`, its call stopped). Only against a leak does a question wait no longer than `SAFETY_SECONDS`:
it is then declined and let go, and that is remembered (`let_go`), so that the answer that comes after says so
rather than a restart. A daemon that stops ends the call with its server, and after a restart there is nothing to
take nor anything remembered, so the call ends saying so (`LOST`)."""
import math
import re
import threading
from typing import Any, Callable, Optional

import jsonschema

ELICIT = 'elicitation/create'
ACCEPT, DECLINE, CANCEL = 'accept', 'decline', 'cancel'
ACTIONS = (ACCEPT, DECLINE, CANCEL)
# The interrupt's mark (`asker`) and its member of Tureen's metadata: what a frontend reads the question by.
ASKER = 'server'
KEY = 'elicitation'
# How a question that never became an interrupt was answered, on its record (a subagent of the run, `KEY`): by the
# agent's model, or by Tureen, declining it.
BY_MODEL, BY_TUREEN = 'model', 'tureen'
# The most of a server's words a question keeps, in characters; the most fields of a form.
WORDS_MOST = 4000
FIELDS_MOST = 50
FORMATS = ('email', 'uri', 'date', 'date-time')
# What a field of each kind may hold, beside its `type`; the annotations every field may have.
NOTED = {'title', 'description', 'default'}
KEYWORDS = {'string': {'format', 'minLength', 'maxLength', 'enum', 'enumNames', 'oneOf'},
            'number': {'minimum', 'maximum'}, 'integer': {'minimum', 'maximum'}, 'boolean': set(),
            'array': {'items', 'minItems', 'maxItems'}}
TOP = {'type', 'properties', 'required', '$schema', 'title', 'description', 'additionalProperties'}
# The longest a question waits for its answer, past the run's own wait: only against a leak (see the module).
SAFETY_SECONDS = 86400.0
# The most questions let go by that bound that are remembered.
LET_GO_MOST = 1000
_UNSAFE = re.compile('[\x00-\x08\x0b-\x1f\x7f-\x9f\u061c\u200b-\u200f\u2028-\u202e\u2060\u2066-\u2069'
                     '\ufeff\ud800-\udfff]')


def words(message: Any) -> str:
    """A server's words as a question keeps them (see the module)."""
    text = _UNSAFE.sub('', message.replace('\r\n', '\n')) if isinstance(message, str) else ''
    return text if len(text) <= WORDS_MOST else text[:WORDS_MOST - 1] + '…'


def _strings(value: Any) -> bool:
    return isinstance(value, list) and all(isinstance(each, str) for each in value)


def _count(value: Any) -> bool:
    return isinstance(value, int) and not isinstance(value, bool) and value >= 0


def _number(value: Any) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(value)


def _whole(value: Any) -> bool:
    return isinstance(value, int) and not isinstance(value, bool)


def _titled(value: Any) -> bool:
    return isinstance(value, list) and bool(value) and all(
        isinstance(each, dict) and set(each) <= {'const', 'title'} and isinstance(each.get('const'), str)
        and isinstance(each.get('title', ''), str) for each in value)


def _field(name: str, field: Any) -> Optional[str]:
    """Why a field is not one the specification allows; None when it is."""
    if not isinstance(field, dict):
        return f'the field {name} is not an object'
    kind = field.get('type')
    if kind not in KEYWORDS:
        return f'the field {name} is of a kind a form does not hold'
    left = set(field) - NOTED - KEYWORDS[kind] - {'type'}
    if left:
        return f'the field {name} has {", ".join(sorted(left))}, which a form does not hold'
    if any(key in field and not isinstance(field[key], str) for key in ('title', 'description')):
        return f'the field {name} has a title or a description that is not text'
    if kind == 'string':
        if 'format' in field and field['format'] not in FORMATS:
            return f'the field {name} has a format a form does not hold'
        if any(key in field and not _count(field[key]) for key in ('minLength', 'maxLength')):
            return f'the field {name} has a length that is not a count'
        if 'enum' in field and (not _strings(field['enum']) or not field['enum']):
            return f'the field {name} has choices that are not text'
        if 'enumNames' in field and ('enum' not in field or not _strings(field['enumNames'])
                                     or len(field['enumNames']) != len(field['enum'])):
            return f'the field {name} names its choices wrongly'
        if 'oneOf' in field and ('enum' in field or not _titled(field['oneOf'])):
            return f'the field {name} has choices that are not text'
        if 'default' in field and not isinstance(field['default'], str):
            return f'the field {name} has a default that is not text'
    elif kind in ('number', 'integer'):
        if any(key in field and not _number(field[key]) for key in ('minimum', 'maximum', 'default')):
            return f'the field {name} has a bound or a default that is not a number'
        if kind == 'integer' and any(key in field and not _whole(field[key])
                                     for key in ('minimum', 'maximum', 'default')):
            return f'the field {name} holds whole numbers and has a bound or a default that is not one'
        if 'minimum' in field and 'maximum' in field and field['minimum'] > field['maximum']:
            return f'the field {name} has a minimum above its maximum'
    elif kind == 'boolean':
        if 'default' in field and not isinstance(field['default'], bool):
            return f'the field {name} has a default that is neither true nor false'
    else:
        items = field.get('items')
        plain = (isinstance(items, dict) and set(items) == {'type', 'enum'} and items['type'] == 'string'
                 and _strings(items['enum']) and bool(items['enum']))
        titled = isinstance(items, dict) and set(items) == {'anyOf'} and _titled(items['anyOf'])
        if not (plain or titled):
            return f'the field {name} is a list of something other than choices of text'
        if any(key in field and not _count(field[key]) for key in ('minItems', 'maxItems')):
            return f'the field {name} has a count that is not a count'
        if 'default' in field and not _strings(field['default']):
            return f'the field {name} has a default that is not a list of text'
    return None


def accepted(schema: Any) -> tuple:
    """(the requested schema as Tureen takes it, None), or (None, why it is not taken, in English): see the module."""
    if not isinstance(schema, dict) or schema.get('type') != 'object' or not isinstance(schema.get('properties'),
                                                                                         dict):
        return None, 'the form is not an object of fields'
    left = set(schema) - TOP
    if left:
        return None, f'the form has {", ".join(sorted(left))}, which a form does not hold'
    if schema.get('additionalProperties', False) is not False:
        return None, 'the form allows fields it does not name'
    properties = schema['properties']
    if len(properties) > FIELDS_MOST:
        return None, f'the form has more than {FIELDS_MOST} fields'
    for name, field in properties.items():
        why = _field(name, field)
        if why is not None:
            return None, why
    required = schema.get('required', [])
    if not _strings(required) or any(name not in properties for name in required):
        return None, 'the form requires a field it does not have'
    taken = {key: value for key, value in schema.items() if key != '$schema'}
    taken['additionalProperties'] = False
    return taken, None


def response_schema(requested: dict) -> dict:
    """The interrupt's `responseSchema`: an action; with `accept` the content the requested schema describes, which
    it must carry, and with `decline` and `cancel` none."""
    return {'type': 'object', 'required': ['action'], 'additionalProperties': False,
            'properties': {'action': {'enum': list(ACTIONS)}, 'content': requested},
            'if': {'properties': {'action': {'const': ACCEPT}}},
            'then': {'required': ['content']},
            'else': {'not': {'required': ['content']}}}


def misfit(content: Any, requested: dict) -> Optional[str]:
    """Why `content` does not fit the requested schema, in English; None when it does: beside the schema, a number
    or an integer field's value is finite."""
    if not isinstance(content, dict):
        return 'the answer is not an object of fields'
    error = next(jsonschema.Draft202012Validator(requested).iter_errors(content), None)
    if error is not None:
        return error.message
    for name, value in content.items():
        kind = ((requested.get('properties') or {}).get(name) or {}).get('type')
        if kind in ('integer', 'number') and not _number(value):
            return f'{value!r} is not a finite number'
    return None


def sent(content: dict, requested: dict) -> dict:
    """Content as the server is sent it (see the module): a number or an integer field's whole value as an
    integer."""
    made = dict(content)
    for name, value in content.items():
        kind = ((requested.get('properties') or {}).get(name) or {}).get('type')
        if kind in ('integer', 'number') and isinstance(value, float) and value.is_integer():
            made[name] = int(value)
    return made


def fields(question: 'Question') -> dict:
    """What an interrupt and a record keep of a question (`KEY`): the server's id and name, the tool's own name, its
    words and the requested schema as taken (None when it was not)."""
    return {'serverId': question.server_id, 'server': question.server, 'tool': question.tool,
            'words': question.words, 'requestedSchema': question.schema}


def bound(wait: float) -> float:
    """The longest a question waits, given its run's wait: against a leak alone (see the module)."""
    return wait + SAFETY_SECONDS


class Question:
    """One question of a server's, held while the call that asked waits on it (see the module). `model_answers`: the
    server's switch for a model's answer, as its row said when it asked."""

    def __init__(self, server_id: str, server: str, tool: str, params: Any, model_answers: bool = False):
        params = params if isinstance(params, dict) else {}
        self.server_id, self.server, self.tool = server_id, server, tool
        self.model_answers = model_answers
        self.words = words(params.get('message'))
        self.schema, self.unfit = accepted(params.get('requestedSchema'))
        self.follow: Callable[[Any], Any] = lambda cancel: None  # set by the call that asked
        self.halt: Callable[[], None] = lambda: None  # stops the call that asked; set by it
        self.key: Optional[tuple] = None  # (task id, call id) while it is held
        self._given = threading.Event()
        self._result: Optional[dict] = None
        self._lock = threading.Lock()

    def answer(self, action: str, content: Optional[dict] = None):
        """Answer the question, once: `accept` with `content` (`{}` for none), else `decline` or `cancel` with
        none."""
        with self._lock:
            if self._given.is_set():
                return
            self._result = {'action': action, 'content': sent(content or {}, self.schema or {})} \
                if action == ACCEPT else {'action': action}
            self._given.set()

    @property
    def answered(self) -> bool:
        return self._given.is_set()

    def wait(self, seconds: float) -> dict:
        """The answer (an `ElicitResult`), once given; past `seconds` with none (the safety bound: see the module)
        declined, and let go."""
        if not self._given.wait(max(0.0, seconds)):
            self.answer(DECLINE)
            let_go(self, f'its server\'s question waited longer than Tureen keeps one ({round(seconds)} seconds), '
                         'so it was declined')
        assert self._result is not None
        return self._result


_held: dict = {}  # (task id, call id) -> Question
_let_go: dict = {}  # (task id, call id) -> why its question was let go before it was answered, in English
_lock = threading.Lock()


def hold(task_id: str, call_id: str, question: Question):
    """Keep a question while its run waits for an answer."""
    with _lock:
        question.key = (task_id, call_id)
        _held[question.key] = question


def take(task_id: str, call_id: str) -> Optional[Question]:
    """The question run `task_id`'s call `call_id` waits on, let go; None when none is held (`forgotten` says why)."""
    with _lock:
        found = _held.pop((task_id, call_id), None)
        if found is not None:
            found.key = None
        return found


def forgotten(task_id: str, call_id: str) -> Optional[str]:
    """Why this process let go of the question of run `task_id`'s call `call_id` before its answer came, in
    English; None when it never held it (a restart since)."""
    with _lock:
        return _let_go.pop((task_id, call_id), None)


def let_go(question: Question, why: str):
    """Let go of a held question before its answer came, remembering why."""
    with _lock:
        key = question.key
        if key is None or _held.get(key) is not question:
            return
        del _held[key]
        question.key = None
        _let_go[key] = why
        while len(_let_go) > LET_GO_MOST:
            del _let_go[next(iter(_let_go))]


def release(task_id: str) -> int:
    """Let go of every question run `task_id` holds, the run being cancelled, deleted or ended: each answered
    `cancel` and its call stopped. How many there were."""
    with _lock:
        keys = [key for key in _held if key[0] == task_id]
        found = [_held.pop(key) for key in keys]
        for key in [key for key in _let_go if key[0] == task_id]:
            del _let_go[key]
    for question in found:
        question.key = None
        question.answer(CANCEL)
        question.halt()
    return len(found)


__all__ = ['ACCEPT', 'ACTIONS', 'ASKER', 'BY_MODEL', 'BY_TUREEN', 'CANCEL', 'DECLINE', 'ELICIT', 'KEY', 'Question',
           'accepted', 'bound', 'fields', 'forgotten', 'hold', 'let_go', 'misfit', 'release', 'response_schema', 'sent', 'take',
           'words']
