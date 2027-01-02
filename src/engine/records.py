"""The outside view as plain records: A2A's task, status, messages, parts and artifacts, the items of its
stream, what a client sends, and Tureen's request record; and the conversion of parts, A2A in, AG-UI out.

Every record is a plain dict in its wire form: ProtoJSON of A2A's proto (lowerCamelCase names, enum values by
name, 64-bit numbers and generations as strings, bytes as base64, times as RFC 3339), built by the functions here
and checked by `check`. The same dict is what the store keeps, what crosses the socket and what the first event
echoes, so no second shape can drift from it; what needs checking is checked by a table of the proto's fields.
"""
import base64
import binascii
import json
import re
from datetime import datetime, timezone
from typing import Any, Callable, Iterable, NamedTuple, Optional, Sequence

from .. import project_models, project_words
from ..settings_descriptors import LAYERS, PROFILES
from ..settings_policy import SKIPPABLE
from ..skill_choice import reads as reads_skills
from ..skill_choice import reads_memory
from ..skill_choice import reads_loads
from . import events as ev
from .schema import SchemaViolation, validate

# Tureen's extension: the key of its data in A2A `metadata`.
EXT = 'https://github.com/jackrabbithanna/tureen/protocol/engine/v1'

SUBMITTED, WORKING, COMPLETED, FAILED = 'TASK_STATE_SUBMITTED', 'TASK_STATE_WORKING', 'TASK_STATE_COMPLETED', 'TASK_STATE_FAILED'
CANCELED, INPUT_REQUIRED, REJECTED = 'TASK_STATE_CANCELED', 'TASK_STATE_INPUT_REQUIRED', 'TASK_STATE_REJECTED'
AUTH_REQUIRED = 'TASK_STATE_AUTH_REQUIRED'
WAITING = (INPUT_REQUIRED, AUTH_REQUIRED)
OPEN = (SUBMITTED, WORKING, *WAITING)
TERMINAL = (COMPLETED, FAILED, CANCELED, REJECTED)
STATES = OPEN + TERMINAL
ROLE_USER, ROLE_AGENT = 'ROLE_USER', 'ROLE_AGENT'
ROLES = (ROLE_USER, ROLE_AGENT)

# The media types of a `data` part that answers a waiting run.
RESUME = 'application/vnd.tureen.resume+json'
TOOL_RESULTS = 'application/vnd.tureen.tool-results+json'
ANSWERS = {RESUME: 'ResumeEntry', TOOL_RESULTS: 'ToolMessage'}

INT64 = range(-2 ** 63, 2 ** 63)
INT32 = range(-2 ** 31, 2 ** 31)
TIME = re.compile(r'\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d(\.\d{1,9})?(Z|[+-]\d\d:\d\d)')


class InvalidRecord(ValueError):
    """A record that is not as A2A's proto, or this protocol, gives it. `path` is where the fault is."""

    def __init__(self, message, path=()):
        super().__init__(message)
        self.path = tuple(path)


class InvalidRequest(InvalidRecord):
    """A request record the daemon cannot accept: refused with InvalidParamsError, and no task is made."""


# Values in ProtoJSON.

def int64(value: int) -> str:
    """A 64-bit number as ProtoJSON writes it: a string."""
    if isinstance(value, bool) or not isinstance(value, int) or value not in INT64:
        raise InvalidRecord(f'Not a 64-bit number: {value!r}')
    return str(value)


def read_int64(value) -> int:
    """A 64-bit number as ProtoJSON reads it: a string of digits, or a JSON number."""
    if isinstance(value, str) and re.fullmatch(r'-?\d+', value):
        number = int(value)
    elif isinstance(value, int) and not isinstance(value, bool):
        number = value
    else:
        raise InvalidRecord(f'Not a 64-bit number: {value!r}')
    if number not in INT64:
        raise InvalidRecord(f'Not a 64-bit number: {value!r}')
    return number


def timestamp(at: float) -> str:
    """A time in seconds since the epoch, as a `google.protobuf.Timestamp` is written: UTC, milliseconds, Z."""
    return datetime.fromtimestamp(at, timezone.utc).isoformat(timespec='milliseconds').replace('+00:00', 'Z')


def _bytes_ok(value):
    if not isinstance(value, str):
        return False
    try:
        padded = value + '=' * (-len(value) % 4)
        base64.b64decode(padded.replace('-', '+').replace('_', '/'), validate=True)
        return True
    except (binascii.Error, ValueError):
        return False


def _json_value(value):
    if value is None or isinstance(value, (str, bool)):
        return True
    if isinstance(value, (int, float)):
        return value == value and value not in (float('inf'), float('-inf'))
    if isinstance(value, list):
        return all(_json_value(item) for item in value)
    if isinstance(value, dict):
        return all(isinstance(key, str) and _json_value(item) for key, item in value.items())
    return False


SCALARS: dict = {
    'string': lambda v: isinstance(v, str),
    'bool': lambda v: isinstance(v, bool),
    'int32': lambda v: isinstance(v, int) and not isinstance(v, bool) and v in INT32,
    'int64': lambda v: (isinstance(v, str) and re.fullmatch(r'-?\d+', v) is not None and int(v) in INT64)
    or (isinstance(v, int) and not isinstance(v, bool) and v in INT64),
    'bytes': _bytes_ok,
    'timestamp': lambda v: isinstance(v, str) and TIME.fullmatch(v) is not None,
    'object': lambda v: isinstance(v, dict) and _json_value(v),
    'value': _json_value,
    'TaskState': lambda v: v in STATES,
    'Role': lambda v: v in ROLES,
}

# A2A's messages, from `a2a.proto` (1.1): each field's type, the required fields, the oneofs of which exactly one
# is set. A list type is repeated; `minimum` is the fewest items a repeated required field takes.
RECORDS: dict = {
    'Part': ({'text': 'string', 'raw': 'bytes', 'url': 'string', 'data': 'value', 'metadata': 'object',
              'filename': 'string', 'mediaType': 'string'}, (), (('text', 'raw', 'url', 'data'),)),
    'Message': ({'messageId': 'string', 'contextId': 'string', 'taskId': 'string', 'role': 'Role', 'parts': ['Part'],
                 'metadata': 'object', 'extensions': ['string'], 'referenceTaskIds': ['string']},
                ('messageId', 'role', 'parts'), ()),
    'TaskStatus': ({'state': 'TaskState', 'message': 'Message', 'timestamp': 'timestamp'}, ('state',), ()),
    'Artifact': ({'artifactId': 'string', 'name': 'string', 'description': 'string', 'parts': ['Part'],
                  'metadata': 'object', 'extensions': ['string'], 'startGeneration': 'int64', 'endGeneration': 'int64',
                  'role': 'Role', 'updatedAt': 'timestamp'}, ('artifactId', 'parts'), ()),
    'TimelineEntry': ({'message': 'Message', 'status': 'TaskStatus', 'generation': 'int64', 'timestamp': 'timestamp'},
                      (), (('message', 'status'),)),
    'Task': ({'id': 'string', 'contextId': 'string', 'status': 'TaskStatus', 'artifacts': ['Artifact'],
              'history': ['Message'], 'timeline': ['TimelineEntry'], 'metadata': 'object', 'generation': 'int64',
              'updatedAt': 'timestamp', 'createdAt': 'timestamp'}, ('id', 'status'), ()),
    'TaskStatusUpdateEvent': ({'taskId': 'string', 'contextId': 'string', 'status': 'TaskStatus', 'metadata': 'object',
                               'generation': 'int64', 'timestamp': 'timestamp'}, ('taskId', 'contextId', 'status'), ()),
    'TaskArtifactUpdateEvent': ({'taskId': 'string', 'contextId': 'string', 'artifact': 'Artifact', 'append': 'bool',
                                 'lastChunk': 'bool', 'metadata': 'object', 'generation': 'int64'},
                                ('taskId', 'contextId', 'artifact'), ()),
    'TaskMessageUpdateEvent': ({'taskId': 'string', 'contextId': 'string', 'message': 'Message', 'metadata': 'object',
                                'generation': 'int64', 'timestamp': 'timestamp'}, ('taskId', 'contextId', 'message'), ()),
    # A2A's stream error is never an item here: a refusal goes to its caller alone.
    'StreamResponse': ({'task': 'Task', 'message': 'Message', 'statusUpdate': 'TaskStatusUpdateEvent',
                        'artifactUpdate': 'TaskArtifactUpdateEvent', 'messageUpdate': 'TaskMessageUpdateEvent'},
                       (), (('task', 'message', 'statusUpdate', 'artifactUpdate', 'messageUpdate'),)),
    # Push notifications and artifacts sent by a client are not supported, so their fields are refused.
    'SendMessageConfiguration': ({'acceptedOutputModes': ['string'], 'historyLength': 'int32', 'timelineLength': 'int32',
                                  'returnImmediately': 'bool', 'ifGenerationMatch': 'int64'}, (), ()),
    'SendMessageRequest': ({'message': 'Message', 'configuration': 'SendMessageConfiguration', 'metadata': 'object'},
                           ('message',), ()),
    # The operations' other requests and results, as the socket carries them.
    'SendMessageResponse': ({'task': 'Task', 'message': 'Message'}, (), (('task', 'message'),)),
    'GetTaskRequest': ({'tenant': 'string', 'id': 'string', 'historyLength': 'int32', 'timelineLength': 'int32',
                        'currentGeneration': 'int64'}, ('id',), ()),
    'ListTasksRequest': ({'tenant': 'string', 'contextId': 'string', 'status': 'TaskState', 'pageSize': 'int32',
                          'pageToken': 'string', 'historyLength': 'int32', 'timelineLength': 'int32',
                          'statusTimestampAfter': 'timestamp', 'includeArtifacts': 'bool'}, (), ()),
    'ListTasksResponse': ({'tasks': ['Task'], 'nextPageToken': 'string', 'pageSize': 'int32', 'totalSize': 'int32'},
                          ('tasks', 'nextPageToken', 'pageSize', 'totalSize'), ()),
    'CancelTaskRequest': ({'tenant': 'string', 'id': 'string', 'metadata': 'object'}, ('id',), ()),
    'SubscribeToTaskRequest': ({'tenant': 'string', 'id': 'string', 'lastSeenGeneration': 'int64'}, ('id',), ()),
    # The Agent Card, which `initialize` returns.
    'AgentInterface': ({'url': 'string', 'protocolBinding': 'string', 'tenant': 'string', 'protocolVersion': 'string'},
                       ('url', 'protocolBinding', 'protocolVersion'), ()),
    'AgentProvider': ({'url': 'string', 'organization': 'string'}, ('url', 'organization'), ()),
    'AgentExtension': ({'uri': 'string', 'description': 'string', 'required': 'bool', 'params': 'object'}, (), ()),
    'AgentCapabilities': ({'streaming': 'bool', 'pushNotifications': 'bool', 'extensions': ['AgentExtension'],
                           'extendedAgentCard': 'bool', 'userArtifacts': 'bool'}, (), ()),
    'AgentSkill': ({'id': 'string', 'name': 'string', 'description': 'string', 'tags': ['string'],
                    'examples': ['string'], 'inputModes': ['string'], 'outputModes': ['string'],
                    'securityRequirements': ['object']}, ('id', 'name', 'description', 'tags'), ()),
    'AgentCard': ({'name': 'string', 'description': 'string', 'supportedInterfaces': ['AgentInterface'],
                   'provider': 'AgentProvider', 'version': 'string', 'documentationUrl': 'string',
                   'capabilities': 'AgentCapabilities', 'securitySchemes': 'object',
                   'securityRequirements': ['object'], 'defaultInputModes': ['string'],
                   'defaultOutputModes': ['string'], 'skills': ['AgentSkill'], 'signatures': ['object'],
                   'iconUrl': 'string'},
                  ('name', 'description', 'supportedInterfaces', 'version', 'capabilities', 'defaultInputModes',
                   'defaultOutputModes', 'skills'), ()),
}
# Repeated fields the proto marks required: at least one item.
NON_EMPTY = {('Message', 'parts'), ('Artifact', 'parts')}
# The items that carry the task's generation after them, and those that carry the time of the change too.
GENERATION_ITEMS = ('task', 'statusUpdate', 'artifactUpdate', 'messageUpdate')
TIMED_ITEMS = ('statusUpdate', 'messageUpdate')


def _where(path):
    return '/'.join(str(step) for step in path) or '(top)'


def _check_type(kind, value, path):
    if isinstance(kind, list):
        if not isinstance(value, list):
            raise InvalidRecord(f'{_where(path)}: a list is expected', path)
        for index, item in enumerate(value):
            _check_type(kind[0], item, (*path, index))
    elif kind in RECORDS:
        check(kind, value, path)
    elif not SCALARS[kind](value):
        raise InvalidRecord(f'{_where(path)}: {value!r} is not a {kind}', path)


def check(name: str, value: Any, path=()) -> Any:
    """Check a record against A2A's message `name`; return it, or raise InvalidRecord with the path of the fault.

    Unknown fields and nulls are refused: Tureen writes neither, and leaves a field at its default out.
    """
    fields, required, oneofs = RECORDS[name]
    if not isinstance(value, dict):
        raise InvalidRecord(f'{_where(path)}: a {name} is a JSON object', path)
    for key, item in value.items():
        if key not in fields:
            raise InvalidRecord(f'{_where((*path, key))}: a {name} has no field {key!r}', (*path, key))
        if item is None:
            raise InvalidRecord(f'{_where((*path, key))}: null is not written; leave the field out', (*path, key))
        _check_type(fields[key], item, (*path, key))
        if (name, key) in NON_EMPTY and not item:
            raise InvalidRecord(f'{_where((*path, key))}: at least one is required', (*path, key))
    for key in required:
        if key not in value:
            raise InvalidRecord(f'{_where((*path, key))}: a {name} requires {key!r}', (*path, key))
    for group in oneofs:
        given = [key for key in group if key in value]
        if len(given) != 1:
            raise InvalidRecord(f'{_where(path)}: a {name} has exactly one of {", ".join(group)}', path)
    return value


def to_json(name: str, record: Any) -> str:
    """A checked record as JSON text."""
    return json.dumps(check(name, record), ensure_ascii=False, separators=(',', ':'))


def from_json(name: str, text: str) -> Any:
    """A record read from JSON text and checked."""
    try:
        value = json.loads(text)
    except ValueError as error:
        raise InvalidRecord(f'Not JSON: {error}') from None
    return check(name, value)


def _clean(fields):
    return {key: value for key, value in fields.items() if value is not None and value != [] and value is not False}


# Parts, messages, artifacts and the task.

def text_part(text: str, media_type=None, metadata=None) -> dict:
    return check('Part', _clean({'text': text, 'mediaType': media_type, 'metadata': metadata}))


def raw_part(data: bytes, media_type: Optional[str] = None, filename=None) -> dict:
    """Bytes in the part itself. Only a small attachment is sent so; the daemon stores it as an artifact on arrival."""
    return check('Part', _clean({'raw': base64.b64encode(data).decode('ascii'), 'mediaType': media_type,
                                 'filename': filename}))


def url_part(url: str, media_type=None, filename=None, served: Optional[dict] = None) -> dict:
    """A part by URL; stored bytes are `tureen:artifact/<id>`. `served`, of a text an outside MCP server gave
    (`attached_text`): its `server`, its `address` and its `size`, under `EXT`."""
    return check('Part', _clean({'url': url, 'mediaType': media_type, 'filename': filename,
                                 'metadata': {EXT: served} if served else None}))


def data_part(data: Any, media_type=None) -> dict:
    """Any JSON: a decision's answers, or an answer to a waiting run."""
    if not _json_value(data):
        raise InvalidRecord('A data part holds JSON')
    part = {'data': data}
    if media_type is not None:
        part['mediaType'] = media_type
    return check('Part', part)


def part_kind(part: dict) -> str:
    """Which of `text`, `raw`, `url` and `data` a part is."""
    return next(key for key in ('text', 'raw', 'url', 'data') if key in part)


def message(message_id: str, role: str, parts: Iterable[dict], context_id=None, task_id=None,
            reference_task_ids=None, metadata=None, extensions=None) -> dict:
    return check('Message', _clean({'messageId': message_id, 'contextId': context_id, 'taskId': task_id, 'role': role,
                                    'parts': list(parts), 'metadata': metadata, 'extensions': extensions,
                                    'referenceTaskIds': reference_task_ids}))


def status(state: str, message: Optional[dict] = None) -> dict:
    """A task's status; `message` says, for a person, why it waits or failed."""
    return check('TaskStatus', _clean({'state': state, 'message': message}))


def artifact(artifact_id: str, parts: Iterable[dict], name=None, description=None, metadata=None) -> dict:
    """A result of the run. Tureen's handles (`text#1`, `image#3`) are the `name`; the id is opaque."""
    return check('Artifact', _clean({'artifactId': artifact_id, 'name': name, 'description': description,
                                     'parts': list(parts), 'metadata': metadata}))


def task(task_id: str, context_id: str, status: dict, generation: int, artifacts=None, created_at=None,
         updated_at=None, metadata=None) -> dict:
    """The whole task, as `GetTask` returns it and as A2A's stream opens."""
    return check('Task', _clean({'id': task_id, 'contextId': context_id, 'status': status, 'generation': int64(generation),
                                 'artifacts': list(artifacts or ()), 'createdAt': created_at, 'updatedAt': updated_at,
                                 'metadata': metadata}))


# The items of A2A's stream, each a `StreamResponse`. The run store writes the generation into the one it keeps.

def _generation(value):
    return None if value is None else int64(value)


def task_item(whole: dict) -> dict:
    return check('StreamResponse', {'task': whole})


def status_update(task_id: str, context_id: str, status: dict, generation=None, timestamp=None, metadata=None) -> dict:
    return check('StreamResponse', {'statusUpdate': _clean({
        'taskId': task_id, 'contextId': context_id, 'status': status, 'metadata': metadata,
        'generation': _generation(generation), 'timestamp': timestamp})})


def artifact_update(task_id: str, context_id: str, artifact: dict, generation=None, append=False, last_chunk=False,
                    metadata=None) -> dict:
    return check('StreamResponse', {'artifactUpdate': _clean({
        'taskId': task_id, 'contextId': context_id, 'artifact': artifact, 'append': append, 'lastChunk': last_chunk,
        'metadata': metadata, 'generation': _generation(generation)})})


def message_update(task_id: str, context_id: str, message: dict, generation=None, timestamp=None, metadata=None) -> dict:
    """A message a client sent, taken by the run."""
    return check('StreamResponse', {'messageUpdate': _clean({
        'taskId': task_id, 'contextId': context_id, 'message': message, 'metadata': metadata,
        'generation': _generation(generation), 'timestamp': timestamp})})


def stamp(item: Any, generation: int, at: float) -> Any:
    """A stream item with the generation it brings the task to, and, for a status or message update, the time
    of the change when it has none. Anything that is not one of the items is returned as it is."""
    if not isinstance(item, dict) or len(item) != 1:
        return item
    (key, body), = item.items()
    if key not in GENERATION_ITEMS or not isinstance(body, dict):
        return item
    body = {**body, 'generation': int64(generation)}
    if key in TIMED_ITEMS:
        body.setdefault('timestamp', timestamp(at))
    return {key: body}


def item_generation(item: dict) -> Optional[int]:
    """The generation a stream item carries, None for one that carries none."""
    (key, body), = check('StreamResponse', item).items()
    return read_int64(body['generation']) if 'generation' in body else None


# What a client sends: start, steer and answer are all `SendMessage`.

# In the metadata of a message, a window's alone: of one that starts a run in a session that is to do a task of a project's plan, or to review one, the task's revision as the tab
# shows it; of an answer, what the person chose once a task the run works on had changed (`engine.plan_work`): `{run, tasks}`, `run` whether the calls run all the same,
# and `tasks` each task as they were shown it, `TASK_SEEN` of what `ProjectTaskChangedError` holds; of one that starts a run, the ids of the person's comments on a plan that
# its text was made of (`project_comment_store.carry`), `MOST_CARRIED` at most.
TASK_REVISION, TASKS_AGREED, CARRIED, MOST_CARRIED = 'planTaskRevision', 'tasksAgreed', 'planComments', 200
TASK_SEEN = ('planId', 'number', 'revision', 'done', 'out')
# In the settings of an agent's draft, which its tab alone writes and reads (`drafts.DraftController`): the ids of the comments on a plan that its message was made of, which the send names (`CARRIED`) until a run
# was made; and whether the tab was there to review a task. Both tell of a plan (`calls._unplanned`).
DRAFT_CARRIES, DRAFT_REVIEWS = 'planCommentsCarried', 'planReviewed'


class Sent(NamedTuple):
    """A `SendMessage` read: `use` is `start`, `steer` or `answer`; `request` the record a start carries; `draft`
    the (id, revision) of the draft a start was written in, which its run consumes."""
    use: str
    message: dict
    request: Optional[dict]
    if_generation_match: Optional[int]
    answers: dict
    draft: Optional[tuple] = None
    session_settings: Optional[dict] = None
    project_id: Optional[str] = None
    chosen: tuple = ()  # the run's models that are the person's own choice, as they chose each (`project_models.CHOSEN`)
    agreed: tuple = ()  # the models the person said yes to (`project_models.AGREED`), of a start or an answer
    named: bool = False  # the person named the run's model in the command they typed (`project_models.NAMED`)
    task_revision: Optional[int] = None  # the revision of its session's task a start was written for (`TASK_REVISION`)
    tasks: Optional[dict] = None  # what the person chose of the tasks that changed, of an answer (`TASKS_AGREED`)
    carried: tuple = ()  # the ids of the comments on a plan that a start carries (`CARRIED`)


def draft_metadata(draft_id: str, revision: int) -> dict:
    """A message's `metadata` naming the draft it was written in: kept out of the request record, which the log
    echoes, and dropped from the message the run stores."""
    return {EXT: {'draft': {'id': draft_id, 'revision': revision}}}


def start_metadata(draft: Optional[tuple] = None, session_settings: Optional[dict] = None,
                   project_id: Optional[str] = None, task_revision: Optional[int] = None, carried: Sequence[int] = ()) -> Optional[dict]:
    """A starting message's `metadata`: the (id, revision) of the `draft` it was written in, and of the session it makes the
    settings (`sessionSettings`, as `sessions/update` takes a session's `settings`) and the project (`projectId`), and the revision of its session's task it was
    written for (`TASK_REVISION`), as its tab showed it, and the comments on a plan that are `carried` by it (`CARRIED`); None
    for none of them. They are kept out of the request record and dropped from the message the run stores."""
    ours: dict = {}
    if draft is not None:
        ours['draft'] = {'id': draft[0], 'revision': draft[1]}
    if session_settings is not None:
        ours['sessionSettings'] = session_settings
    if project_id is not None:
        ours['projectId'] = project_id
    if task_revision is not None:
        ours[TASK_REVISION] = task_revision
    if carried:
        ours[CARRIED] = list(carried)
    return {EXT: ours} if ours else None


def read_session_settings(message: dict) -> Optional[dict]:
    """The settings a starting message gives the session it makes (`sessionSettings` in its metadata), or None;
    refused when not an object. What they hold is the settings store's to check."""
    named = ((message.get('metadata') or {}).get(EXT) or {})
    if not isinstance(named, dict) or 'sessionSettings' not in named:
        return None
    if not isinstance(named['sessionSettings'], dict):
        raise InvalidRequest(f'message/metadata/{EXT}/sessionSettings: a session\'s settings are an object',
                             ('message', 'metadata', EXT, 'sessionSettings'))
    return named['sessionSettings']


def read_session_project(message: dict) -> Optional[str]:
    """The id of the project a starting message puts the session it makes in (`projectId` in its metadata), or None; refused
    when not text. Whether there is such a project is the engine's to look."""
    named = ((message.get('metadata') or {}).get(EXT) or {})
    if not isinstance(named, dict) or 'projectId' not in named:
        return None
    if not isinstance(named['projectId'], str) or not named['projectId']:
        raise InvalidRequest(f'message/metadata/{EXT}/projectId: a project is named by its id',
                             ('message', 'metadata', EXT, 'projectId'))
    return named['projectId']


def read_models(message: dict) -> tuple:
    """(the models a starting message says the person chose; those it says they agreed to; whether it says they named its model in a
    command), of its metadata (`project_models`); refused when malformed."""
    named = ((message.get('metadata') or {}).get(EXT) or {})
    if not isinstance(named, dict):
        return (), (), False
    chosen = project_models.chosen_all(named.get(project_models.CHOSEN))
    if chosen is None or project_models.CHOSEN in named and not chosen:
        raise InvalidRequest(f'message/metadata/{EXT}/{project_models.CHOSEN}: a model, with what its host was as it was chosen, or a list',
                             ('message', 'metadata', EXT, project_models.CHOSEN))
    if project_models.AGREED in named and not project_models.agreed_reads(named[project_models.AGREED]):
        raise InvalidRequest(f'message/metadata/{EXT}/{project_models.AGREED}: a list of what was asked, each with '
                             f'{", ".join(project_models.AGREED_FIELDS)}', ('message', 'metadata', EXT, project_models.AGREED))
    if project_models.NAMED in named and named[project_models.NAMED] is not True:
        raise InvalidRequest(f'message/metadata/{EXT}/{project_models.NAMED}: true, or left out',
                             ('message', 'metadata', EXT, project_models.NAMED))
    return chosen, tuple(named.get(project_models.AGREED) or ()), project_models.NAMED in named


def _whole(value: Any) -> bool:
    return type(value) is int and value > 0


def read_task_revision(message: dict) -> Optional[int]:
    """The revision of its session's task a starting message was written for (`TASK_REVISION`), or None; refused when malformed."""
    named = ((message.get('metadata') or {}).get(EXT) or {})
    if not isinstance(named, dict) or TASK_REVISION not in named:
        return None
    if not _whole(named[TASK_REVISION]):
        raise InvalidRequest(f'message/metadata/{EXT}/{TASK_REVISION}: a whole number from 1', ('message', 'metadata', EXT, TASK_REVISION))
    return named[TASK_REVISION]


def read_carried(message: dict) -> tuple:
    """The ids of the comments on a plan that a starting message carries (`CARRIED`); none where it says none, and refused when malformed."""
    named = ((message.get('metadata') or {}).get(EXT) or {})
    if not isinstance(named, dict) or CARRIED not in named:
        return ()
    found = named[CARRIED]
    if not isinstance(found, list) or not 0 < len(found) <= MOST_CARRIED or not all(_whole(each) for each in found):
        raise InvalidRequest(f'message/metadata/{EXT}/{CARRIED}: a list of the ids of comments', ('message', 'metadata', EXT, CARRIED))
    return tuple(found)


def read_tasks_agreed(message: dict) -> Optional[dict]:
    """What the person chose of the tasks that changed (`TASKS_AGREED`), or None; refused when malformed."""
    named = ((message.get('metadata') or {}).get(EXT) or {})
    if not isinstance(named, dict) or TASKS_AGREED not in named:
        return None
    found = named[TASKS_AGREED]
    if not (isinstance(found, dict) and set(found) == {'run', 'tasks'} and isinstance(found['run'], bool) and isinstance(found['tasks'], list) and all(
            isinstance(task, dict) and set(task) == set(TASK_SEEN) and isinstance(task['planId'], str) and _whole(task['number']) and _whole(task['revision'])
            and isinstance(task['done'], bool) and isinstance(task['out'], bool) for task in found['tasks'])):
        raise InvalidRequest(f'message/metadata/{EXT}/{TASKS_AGREED}: run, and tasks, each with {", ".join(TASK_SEEN)}',
                             ('message', 'metadata', EXT, TASKS_AGREED))
    return found


def with_tasks_agreed(params: dict, tasks: Iterable[dict], run: bool) -> dict:
    """The params of an answer that was refused since `tasks` had changed (`ProjectTaskChangedError`), with what the person chose; what else its metadata says stays."""
    sent = params['message']
    metadata = sent.get('metadata') or {}
    said = {'run': run, 'tasks': [{key: task[key] for key in TASK_SEEN} for task in tasks]}
    return {**params, 'message': {**sent, 'metadata': {**metadata, EXT: {**(metadata.get(EXT) or {}), TASKS_AGREED: said}}}}


def read_draft(message: dict) -> Optional[tuple]:
    """The (id, revision) of the draft a message names in its metadata, or None; refused when malformed."""
    named = ((message.get('metadata') or {}).get(EXT) or {})
    if not isinstance(named, dict) or 'draft' not in named:
        return None
    draft = named['draft']
    if (not isinstance(draft, dict) or set(draft) != {'id', 'revision'} or not isinstance(draft['id'], str)
            or not draft['id'] or not isinstance(draft['revision'], int) or isinstance(draft['revision'], bool)
            or draft['revision'] < 0):
        raise InvalidRequest(f'message/metadata/{EXT}/draft: an id and a revision, a whole number from 0',
                             ('message', 'metadata', EXT, 'draft'))
    return draft['id'], draft['revision']


def send_params(message: dict, request: Optional[dict] = None, if_generation_match: Optional[int] = None) -> dict:
    """The params of a `SendMessage`, as a Tureen client sends them: always returning at once."""
    configuration: dict = {'returnImmediately': True}
    if if_generation_match is not None:
        configuration['ifGenerationMatch'] = int64(if_generation_match)
    params = {'message': message, 'configuration': configuration}
    if request is not None:
        params['metadata'] = {EXT: check_request(request)}
    return check('SendMessageRequest', params)


def resume_message(message_id: str, task_id: str, entries: Iterable[dict]) -> dict:
    """An answer to every open interrupt of a waiting run."""
    return message(message_id, ROLE_USER, [data_part(list(entries), RESUME)], task_id=task_id)


def tool_results_message(message_id: str, task_id: str, tool_messages: Iterable[dict]) -> dict:
    """The results of tool calls the user answers by hand."""
    return message(message_id, ROLE_USER, [data_part(list(tool_messages), TOOL_RESULTS)], task_id=task_id)


def answers_in(message: dict) -> dict:
    """The answers a message carries, by media type, each list checked against AG-UI's definition."""
    found: dict = {}
    for index, part in enumerate(message['parts']):
        definition = ANSWERS.get(part.get('mediaType', ''))
        if definition is None or 'data' not in part:
            continue
        if not isinstance(part['data'], list):
            raise InvalidRequest(f'parts/{index}/data: an answer is a list', ('parts', index, 'data'))
        for number, item in enumerate(part['data']):
            try:
                validate(item, definition)
            except SchemaViolation as error:
                raise InvalidRequest(str(error), ('parts', index, 'data', number, *error.path)) from None
        found.setdefault(part['mediaType'], []).extend(part['data'])
    return found


def read_send(params: Any) -> Sent:
    """Read the params of a `SendMessage`, refusing what this protocol cannot accept."""
    check('SendMessageRequest', params)
    sent, metadata = params['message'], params.get('metadata', {})
    request = metadata.get(EXT)
    match = params.get('configuration', {}).get('ifGenerationMatch')
    answers = answers_in(sent)
    if 'taskId' not in sent:
        chosen, agreed, named = read_models(sent)
        if request is None:
            raise InvalidRequest(f'metadata/{EXT}: a message that starts a run carries a request record', ('metadata', EXT))
        if answers:
            raise InvalidRequest('message: a message that starts a run answers nothing', ('message',))
        return Sent('start', sent, check_request(request), None if match is None else read_int64(match), answers,
                    read_draft(sent), read_session_settings(sent), read_session_project(sent), chosen, agreed, named,
                    read_task_revision(sent), carried=read_carried(sent))
    if read_session_settings(sent) is not None:
        raise InvalidRequest(f'message/metadata/{EXT}/sessionSettings: only a message that starts a run, and makes its '
                             'session, gives the session its settings', ('message', 'metadata', EXT, 'sessionSettings'))
    if read_session_project(sent) is not None:
        raise InvalidRequest(f'message/metadata/{EXT}/projectId: only a message that starts a run, and makes its session, '
                             'puts the session in a project', ('message', 'metadata', EXT, 'projectId'))
    use = 'answer' if answers else 'steer'
    chosen, agreed, named = read_models(sent)
    if chosen or named or agreed and use != 'answer':
        raise InvalidRequest(f'message/metadata/{EXT}: only a message that starts a run says of its models, and an answer that the '
                             f'person said yes to them ({project_models.AGREED})', ('message', 'metadata', EXT))
    if read_task_revision(sent) is not None:
        raise InvalidRequest(f'message/metadata/{EXT}/{TASK_REVISION}: only a message that starts a run was written for a task',
                             ('message', 'metadata', EXT, TASK_REVISION))
    if read_carried(sent):
        raise InvalidRequest(f'message/metadata/{EXT}/{CARRIED}: only a message that starts a run says it', ('message', 'metadata', EXT, CARRIED))
    tasks = read_tasks_agreed(sent)
    if tasks is not None and use != 'answer':
        raise InvalidRequest(f'message/metadata/{EXT}/{TASKS_AGREED}: only an answer says it', ('message', 'metadata', EXT, TASKS_AGREED))
    if request is not None:
        raise InvalidRequest(f'metadata/{EXT}: only a message that starts a run carries a request record', ('metadata', EXT))
    return Sent(use, sent, None, None if match is None else read_int64(match), answers, agreed=agreed, tasks=tasks)


# Parts: A2A in, AG-UI out, and back.

def media_kind(media_type: Optional[str]) -> str:
    """The AG-UI content part a media type becomes: image, audio, video, or a document for anything else."""
    major = (media_type or '').partition('/')[0]
    return major if major in ('image', 'audio', 'video') else 'document'


SERVED = {'server': str, 'address': str, 'size': int}


def _served(told: Any) -> dict:
    """Where a text part came from, of the metadata `told` under Tureen's key: `SERVED`'s, each of its type."""
    return {key: told[key] for key, kind in SERVED.items() if type(told.get(key)) is kind} if isinstance(told, dict) else {}


def _part_metadata(part):
    made: dict = {'filename': part['filename']} if 'filename' in part else {}
    served = _served((part.get('metadata') or {}).get(EXT))
    if served:
        made[ev.TUREEN] = served
    return made or None


def agui_part(part: dict, store: Optional[Callable[[dict], str]] = None) -> Optional[dict]:
    """A2A part to AG-UI content part. Bytes sent `raw` are stored by `store`, which returns their URL, so no event
    carries them; `data` becomes text holding its JSON; an answer is not content and gives None."""
    check('Part', part)
    kind = part_kind(part)
    if kind == 'text':
        return ev.text_part(part['text'])
    if kind == 'data':
        if part.get('mediaType') in ANSWERS:
            return None
        return ev.text_part(json.dumps(part['data'], ensure_ascii=False))
    if kind == 'raw':
        if store is None:
            raise InvalidRecord('Bytes sent raw are stored before an event can name them')
        url = store(part)
    else:
        url = part['url']
    return ev.media_part(media_kind(part.get('mediaType')), url, part.get('mediaType'), _part_metadata(part))


def agui_content(parts: Iterable[dict], store: Optional[Callable[[dict], str]] = None) -> list:
    """A message's parts as AG-UI content, answers left out."""
    return [converted for converted in (agui_part(part, store) for part in parts) if converted is not None]


def a2a_part(content: dict) -> dict:
    """AG-UI content part to A2A part. A provider's file handle has no A2A form and is refused."""
    validate(content, 'ContentPart')
    if content['type'] == 'text':
        return text_part(content['text'])
    source, metadata = content['source'], content.get('metadata')
    filename = metadata.get('filename') if isinstance(metadata, dict) else None
    if source['type'] == 'url':
        return url_part(source['value'], source.get('mimeType'), filename,
                        _served(metadata.get(ev.TUREEN)) if isinstance(metadata, dict) else None)
    if source['type'] == 'data':
        return check('Part', _clean({'raw': source['value'], 'mediaType': source['mimeType'], 'filename': filename}))
    raise InvalidRecord("A provider's file handle has no A2A part")


def user_message_from(message_: dict, store: Optional[Callable[[dict], str]] = None) -> dict:
    """A client's A2A message as the AG-UI user message a stretch is given, under the same id."""
    check('Message', message_)
    if message_['role'] != ROLE_USER:
        raise InvalidRecord('role: a message sent to a run is the user\'s', ('role',))
    return ev.user_message(message_['messageId'], agui_content(message_['parts'], store))


# The request record: Tureen's, under EXT in the request's metadata.

def target(host_id: str, model: str, host_name: Optional[str] = None, host_url: Optional[str] = None) -> dict:
    """Where a request goes: a host by its id, and a model on it. `host_name` and `host_url` are what the host
    was called and where it was when the request was made, for showing it after a rename or a removal; they
    are never used to reach it."""
    made = {'hostId': host_id, 'model': model}
    if host_name is not None:
        made['hostName'] = host_name
    if host_url is not None:
        made['hostUrl'] = host_url
    return made


def _is_text(value):
    return isinstance(value, str) and bool(value)


def _is_target(value):
    return (isinstance(value, dict) and {'hostId', 'model'} <= set(value) <= {'hostId', 'model', 'hostName', 'hostUrl'}
            and _is_text(value['hostId']) and _is_text(value['model'])
            and all(isinstance(value[key], str) for key in ('hostName', 'hostUrl') if key in value))


def _is_tools(value):
    if not isinstance(value, list):
        return False
    try:
        for item in value:
            validate(item, 'Tool')
    except SchemaViolation:
        return False
    return True


def _is_resolved(value):
    return isinstance(value, dict) and all(
        isinstance(item, dict) and set(item) == {'value', 'layer'} and item['layer'] in LAYERS and _json_value(item['value'])
        for item in value.values())


def _strings(value):
    return isinstance(value, list) and all(_is_text(item) for item in value)


def _between(low, high):
    return lambda v: isinstance(v, int) and not isinstance(v, bool) and low <= v <= high


# Where a command's session is kept (`keep`): `none`, deleted once its run has ended and the command has gone
# (`--no-log`, a new session only); `activity`, in the activity record, origin `cli`; `history`, in the history,
# origin `window` (`--save`). The daemon writes the one it chose into a new session's first record: `activity`, or
# `none` with the setting `activity.record_commands` off, when the command did not say.
NOT_KEPT, ACTIVITY, HISTORY = 'none', 'activity', 'history'
KEEPS = (NOT_KEPT, ACTIVITY, HISTORY)


def _is_yes(value):
    """`yes`: risk classes from `SKIPPABLE`, each once."""
    return isinstance(value, list) and all(item in SKIPPABLE for item in value) and len(set(value)) == len(value)


def _is_run_grants(value) -> bool:
    """`runGrants`: one or more `{path, homeConfirmed?}`, each path text."""
    return isinstance(value, list) and bool(value) and all(
        isinstance(item, dict) and set(item) <= {'path', 'homeConfirmed'} and _is_text(item.get('path'))
        and isinstance(item.get('homeConfirmed', False), bool) for item in value)


def _is_started_for(value) -> bool:
    """`startedFor`: `{client, agent}`, each text."""
    return isinstance(value, dict) and set(value) == {'client', 'agent'} and all(map(_is_text, value.values()))


_object = SCALARS['object']
# The most a chat's, a comparison's or a conversation's `editor` takes, as UTF-8 JSON.
EDITOR_BYTES = 64 * 1024
# Fields every kind may have: what it replaces, the request's own layer of settings (as a session's, checked
# against the descriptors by the settings store), and the settings the run started with and the policy profile it
# started from, both written by the daemon. A command's own four: `canAnswer`, that a person at a terminal answers
# the run's approvals, `askWindow`, that a window may answer them where no terminal can (`--ask-window`), `yes`, the
# risk classes `--yes` stops the asking for (`SKIPPABLE`), and `keep`, where the session is kept (`KEEPS`). And
# `typed`, written by the daemon: the run's one call is the one the user typed (`with_settings`). And `askClient`, that
# the outside client which started the run asks its own user the run's approvals (WP-137), which only the daemon's
# own MCP server sends (`MCP_FIELDS`), as it does an agent's `startedFor` and a tool run's `resource`. And `quick`, that the run is a quick ask's: sent by a window on the chat that
# makes the session, and written by the daemon into every later run of that session (`engine`, `is_quick`).
COMMON: dict = {
    'kind': _is_text, 'supersedes': _strings,
    'overrides': _object, 'allowedModels': lambda v: isinstance(v, list) and all(isinstance(i, dict) for i in v),
    'roles': _object, 'settings': _is_resolved, 'profile': lambda v: v in PROFILES,
    'canAnswer': lambda v: isinstance(v, bool), 'askWindow': lambda v: isinstance(v, bool), 'yes': _is_yes,
    'typed': lambda v: v is True, 'noPlan': lambda v: v is True,
    # The hosts whose switch for a cache kept an hour (`hosts.cache_hour`) was on as an agent's or a recipe's run began,
    # by id; left out where none was. A later stretch and a restart go by it, whatever the switch says by then.
    'cacheHourHosts': _strings,
    # The collections of the project the run began in (step 23, WP-437, `project_words`), written as the run is stored, where a tool
    # that finds collections is on; left out where the project has none.
    'projectCollections': project_words.reads_collections,
    # Its plans that are not finished (step 25, WP-467), written then too, where the run's agents are told of them
    # (`agent.presets.told_of_plans`); left out where there is none. Not for a program an agent started (`plan_work.untold`).
    'projectPlans': project_words.reads_plans,
    # What each model the run is sent for was as it was sent (step 23, WP-445, `project_models`): its host's id, type and address, and
    # whether it was near and paid. Every stretch, a restart's too, goes by it; left out in a quick ask's and in a run from before.
    project_models.SENT: project_models.sent_reads,
    'keep': lambda v: v in KEEPS, 'askClient': lambda v: v is True, 'quick': lambda v: v is True,
}
# What the daemon writes into a request record, and a client may not send.
DAEMON_FIELDS = ('settings', 'profile', 'typed', 'cacheHourHosts', 'noPlan', 'projectCollections', 'projectPlans', project_models.SENT)
# What only a client of kind `command` may send (the `cli` profile, `names.CLIENT_KINDS`); from any other the
# request is refused (`engine`). `runGrants` among them (WP-184): an agent's run's, and that of a recipe that works in
# a folder (WP-230).
COMMAND_FIELDS = ('canAnswer', 'askWindow', 'yes', 'keep', 'runGrants')
# What only a run of the `mcp` profile may carry: the daemon's own MCP server, in process, alone starts one (`engine`).
MCP_FIELDS = ('askClient', 'startedFor', 'resource')
# A model's reply as a chat asks for it. `keepAlive` is how long the host keeps the model loaded after (seconds,
# or the host's own form such as "5m"); `logprobs` asks for each token's log probability, and `topLogprobs` for
# that many alternatives to each.
CHAT: dict = {
    'target': _is_target, 'system': lambda v: isinstance(v, str), 'thinking': lambda v: isinstance(v, (bool, str)),
    'options': _object, 'format': lambda v: v == 'json' or isinstance(v, dict) and _json_value(v),
    'tools': _is_tools, 'knowledge': _object,
    'keepAlive': lambda v: (isinstance(v, int) and not isinstance(v, bool)) or _is_text(v),
    'logprobs': lambda v: isinstance(v, bool), 'topLogprobs': _between(0, 20),
}
PARTICIPANT = {**CHAT, 'name': _is_text}
# The speed a chat's or an agent's request asks for: Fast (`records.FAST`), Standard being the field left out. No other
# kind has it: every other request is at Standard.
SPEED: dict = {'speed': lambda v: v == 'fast'}
# How full its replies are to be, Reply Detail (`records.VERBOSITIES`), Automatic being the field left out; no other kind
# has it either.
VERBOSITY: dict = {'verbosity': lambda v: v in ('low', 'medium', 'high')}
# The most tokens a size a client gives of a turn it is to send may be.
TOKENS_MOST = 1_000_000_000
# The kind of a compact made between runs, and the most characters its words on what to keep hold.
COMPACT = 'compact'
KEEP_WORDS = 2000
# Each kind's own fields, and those it requires.
KINDS: dict = {
    # `toolNames`: the registered tools (Tureen's own, `tools.tureen`) switched on for the turn, by name; `tools`
    # stays the playground's, the definitions whose calls the user answers by hand. `askSearch`: the person switched the
    # host's search on since the turn before, so that the turn asks about it whatever that one was answered (WP-379).
    'chat': ({**CHAT, **SPEED, **VERBOSITY, 'editor': _object, 'toolNames': _strings,
              'askSearch': lambda v: v is True, 'quickProvider': _is_text,
              'quickGeneration': _between(0, 2**63 - 1)}, ('target',)),
    # `editor` (a chat's, a comparison's, a conversation's) is client state: what the tab's editor held that is not sent (its panel as a draft keeps it, and
    # what the panel holds for options a target lacks), for Run Again. Nothing is sent from it and a reader
    # other than the client ignores it. At most `EDITOR_BYTES` as JSON.
    'comparison': ({**{k: v for k, v in CHAT.items() if k != 'target'},
                    'targets': lambda v: isinstance(v, list) and 2 <= len(v) <= 4 and all(_is_target(t) for t in v),
                    'editor': _object},
                   ('targets',)),
    'conversation': ({'participants': lambda v: isinstance(v, list) and len(v) == 2 and all(
                         isinstance(p, dict) and 'target' in p and all(k in PARTICIPANT and PARTICIPANT[k](i)
                                                                       for k, i in p.items()) for p in v),
                      'rounds': _between(1, 100), 'editor': _object, 'continues': _is_text},
                     ('participants', 'rounds')),
    # A single response: one prompt (and its images, in the message) to one model, with no history, tools or
    # sources; what a single-response tab sends, its `editor` the tab's panel state as a chat's is.
    'generate': ({**{key: CHAT[key] for key in ('target', 'system', 'thinking', 'options', 'format', 'keepAlive',
                                                'logprobs', 'topLogprobs')}, 'editor': _object}, ('target',)),
    'decision': ({'target': _is_target, 'questions': _object, 'stateMode': lambda v: v in ('text', 'json')},
                 ('target', 'questions')),
    'image': ({'target': _is_target, 'options': _object}, ('target',)),
    # An agent's loop (`agent`): its orchestrator's `target`, or the role `orchestrator` when it names none; `system`,
    # the editable part of its system prompt in place of the setting's; `tools`, the registered tools switched on, by
    # name; `preset`, which no client writes now, taken from one of before (`agent.presets`, which the kind checks, so
    # that a command need not load it) and read where nothing names the tools. The daemon fills the system prompt and
    # the tools from the session when the request leaves them out (`agent.loop.AgentKind.fill`). `folder` is the run's
    # working folder and `allowedFolders` its further folders, each a full path (one that is not is not used), filled
    # from the session as the tools are; what they let the run reach is the granted folders' (`tools.paths`).
    # `environment` is taken and unused: a command's environment is fixed by the daemon and the folder's own values,
    # never a request's (step 7). `runGrants`, a command's alone (WP-184): the run's folders the person at its terminal
    # granted for this run only, each `{path}` resolved, with `homeConfirmed` where the second question was answered;
    # checked as `folders/add` checks a folder as the run starts (`engine.folders.FolderCalls.run_grants`), kept in
    # the run's record and never in the store (`tools.paths.with_run_grants`). `agentRecipes` (WP-261): the ids of
    # the saved prompt recipes its sub-agents may run (`spawn_agent`'s `recipe`), filled from the session as the tools
    # are, each checked as the run starts (`agent.loop.AgentKind.refuse`). `skills` (WP-303): whether the run has skills
    # and what is chosen for each by name (`skill_choice`), filled from the session too. `loadSkills` (WP-304): the
    # skills loaded for this run alone, by name, the one `/name` at the message's head names among them, which the engine
    # adds; no session keeps it and none fills it, and no sub-agent's record has it. `memory` (WP-374): whether the run
    # has the notes kept between sessions (`agent.notes`), filled from the session as `skills` is. `projectInstructions` (step
    # 23, WP-436): the instructions the session took from its project as it was made (`project_words`), filled from it too. `startedFor` (WP-360): of a run an
    # outside MCP client started, that client's name and the agent's, each on one line, which the daemon's MCP server
    # writes from the connection and the person's setting, and never from what the client asks (`started_for`).
    'agent': ({'target': _is_target, 'system': CHAT['system'], 'thinking': CHAT['thinking'], **SPEED, **VERBOSITY,
               'tools': _strings, 'preset': _is_text, 'folder': _is_text, 'allowedFolders': _strings, 'runGrants': _is_run_grants,
               'agentRecipes': _strings, 'skills': reads_skills, 'memory': reads_memory,
               'projectInstructions': project_words.reads, 'loadSkills': reads_loads, 'startedFor': _is_started_for,
               'environment': lambda v: isinstance(v, dict) and all(isinstance(i, str) for i in v.values())}, ()),
    # A recipe's run (`agent.player`): a stored recipe by its `recipeId` or its `recipeName`, or a `document` carried
    # whole, exactly one of the three, and its variables' `values` (a file variable's, `attachment#k`: the k-th file
    # of the message). The daemon fills the rest as the run starts, and refuses it from a client: the document of a
    # stored one, every variable's value, `recipe` (what ran: its `id` when stored, `name`, `format` and `updatedAt`),
    # `tools` (the session's, narrowed by the recipe's), `thinking`, a prompt's `system`, filled, and what the executor
    # reads without knowing the kind: `recipeLayer` (the recipe's settings layer) and, for fixed steps,
    # `namesAttachments` (`attachment#k` names the message's files); and `preset`, which it wrote before. A recipe's
    # folders are the request's, as an agent's are: `folder`, `allowedFolders` and a command's `runGrants`, which a
    # recipe that works in no folder is refused (`agent.recipe.works_in_folder`).
    'recipe': ({'recipeId': _is_text, 'recipeName': _is_text, 'document': _object, 'values': _object,
                'recipe': lambda v: (isinstance(v, dict) and set(v) <= {'id', 'name', 'format', 'updatedAt'}
                                     and _is_text(v.get('name')) and _between(1, 2 ** 31)(v.get('format'))
                                     and all(_is_text(v[key]) for key in ('id', 'updatedAt') if key in v)),
                'tools': _strings, 'thinking': CHAT['thinking'], 'system': CHAT['system'], 'recipeLayer': _object,
                'namesAttachments': lambda v: v is True, 'preset': _is_text, 'folder': _is_text,
                'allowedFolders': _strings, 'runGrants': _is_run_grants}, ()),
    # A compact made between an agent's session's runs (`agent.compact_run`, WP-336), which the engine alone starts
    # (`Engine.compact`; refused from a client): `target`, the model that writes the summary; `outline`, what it is told
    # to write, `share`, the percent of the room kept word for word, each the kind's own where left out; `reason`, as the
    # summary's record says why; `keep_words` (`keepWords`), the person's words on what to keep, added to the outline;
    # `turn`, of a chat's Autocompact (WP-339), the message it is made for, as `sessions/compact` was told of it;
    # `rebuild`, that it reads the full history and no earlier summary (WP-343).
    'compact': ({'target': _is_target, 'outline': _is_text, 'share': _between(0, 100), 'reason': _is_text,
                 'keepWords': lambda v: _is_text(v) and len(v) <= KEEP_WORDS, 'turn': _object,
                 'rebuild': lambda v: v is True}, ('target',)),
    # A tool run: one call of the tool `name` with its `arguments`; `folder` and `allowedFolders` as an agent's, the
    # folders an OS tool's typed call works in (a typed `shell` runs in `folder`, step 7, decision 7). `resource`
    # (WP-363): that the call is an outside client's read of a resource, which the daemon's MCP server alone writes, and
    # no argument of a client's call sets: its result is measured as a resource's part (`tools.types.RESOURCE_BYTES`).
    'tool': ({'name': _is_text, 'arguments': _object, 'folder': _is_text, 'allowedFolders': _strings,
              'resource': lambda v: v is True}, ('name',)),
}


def _camel(name):
    head, *rest = name.split('_')
    return head + ''.join(word.title() for word in rest)


def request_record(kind: str, **fields) -> dict:
    """A request record of `kind`, its fields given in snake case (`state_mode` for `stateMode`), absent ones out."""
    record = {'kind': kind, **{_camel(key): value for key, value in fields.items() if value is not None}}
    return check_request(record, from_client=False)


def check_request(record: Any, from_client: bool = True) -> dict:
    """Refuse a request record that is unknown or malformed; return it if not.

    From a client it may not carry `settings`, `profile`, `typed`, `noPlan`, `cacheHourHosts`, `projectCollections`, `projectPlans` or `sentFor`:
    the daemon writes what the run started with. Whether the client may send `canAnswer`, `askWindow`, `yes` and `keep` depends on its kind, which only the engine knows. A chat's, a comparison's or a
    conversation's `editor` is client state, kept and echoed, which no reader but its client reads; it may hold no more than
    `EDITOR_BYTES`.
    """
    if not isinstance(record, dict):
        raise InvalidRequest('A request record is a JSON object')
    kind = record.get('kind')
    if kind not in KINDS:
        raise InvalidRequest(f'kind: {kind!r} is not a kind of run', ('kind',))
    if from_client and kind == COMPACT:
        raise InvalidRequest('kind: a compact is started by the engine, not by a message', ('kind',))
    own, required = KINDS[kind]
    for key, value in record.items():
        accepts = own.get(key) or COMMON.get(key)
        if accepts is None:
            raise InvalidRequest(f'{key}: a {kind} request has no field {key!r}', (key,))
        if value is None or not accepts(value):
            if key == 'yes':
                raise InvalidRequest(f'yes: {value!r} is not a list of {", ".join(SKIPPABLE)}, each at most once',
                                     (key,))
            raise InvalidRequest(f'{key}: {value!r} is not what a {kind} request takes', (key,))
    for key in required:
        if key not in record:
            raise InvalidRequest(f'{key}: a {kind} request requires {key!r}', (key,))
    if from_client:
        for key in DAEMON_FIELDS:
            if key in record:
                raise InvalidRequest(f'{key}: the daemon writes the {key} a run starts with', (key,))
    if 'editor' in record:
        try:
            size = len(json.dumps(record['editor'], ensure_ascii=False).encode('utf-8'))
        except (TypeError, ValueError):
            raise InvalidRequest('editor: not a JSON value', ('editor',)) from None
        if size > EDITOR_BYTES:
            raise InvalidRequest(f'editor: {size} bytes, more than the {EDITOR_BYTES} it may hold', ('editor',))
    return record


def with_settings(record: dict, resolved: dict, profile: Optional[str] = None, typed: bool = False) -> dict:
    """The record a run keeps and echoes: as it was sent, with the settings it started with (`resolve_all`) and,
    given, the policy profile it started from; `typed` when its one call is the one the user typed (`engine`)."""
    kept = {**record, 'settings': resolved}
    if profile is not None:
        kept['profile'] = profile
    if typed:
        kept['typed'] = True
    return check_request(kept, from_client=False)


def profile_of(record: Any) -> str:
    """The policy profile a run started from, as its kept record says; `tab` for one kept before it was written."""
    profile = record.get('profile') if isinstance(record, dict) else None
    return profile if profile in PROFILES else 'tab'


def asks_client(record: Any) -> bool:
    """Whether a run's kept record says its outside client asks its own user the run's approvals (`askClient`, on a
    run of the `mcp` profile): no window or notification is asked, and only that client answers."""
    return isinstance(record, dict) and profile_of(record) == 'mcp' and record.get('askClient') is True


def started_for(record: Any) -> Optional[tuple]:
    """(the outside client's name, the agent's) of a run's kept record, for an agent's run a client started
    (`startedFor`, on a run of kind `agent` and the `mcp` profile); None for any other."""
    if not isinstance(record, dict) or record.get('kind') != 'agent' or profile_of(record) != 'mcp':
        return None
    found = record.get('startedFor')
    return (found['client'], found['agent']) if isinstance(found, dict) and _is_started_for(found) else None


def is_quick(record: Any) -> bool:
    """Whether a run's kept record says it is a quick ask's (`quick`): no notice is sent for it."""
    return isinstance(record, dict) and record.get('quick') is True


def keep_of(record: Any) -> Optional[str]:
    """Where a run's request record says its session is kept (`KEEPS`), or None where it says nothing."""
    keep = record.get('keep') if isinstance(record, dict) else None
    return keep if keep in KEEPS else None


def supersedes(record: Any) -> list:
    """The message ids a run's request record names as replaced. Read leniently: the log is kept as written."""
    named = record.get('supersedes') if isinstance(record, dict) else None
    if not isinstance(named, list):
        return []
    return [uid for uid in named if isinstance(uid, str)]
