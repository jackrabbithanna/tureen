"""Tureen's own calls for sessions, drafts and artifacts: the JSON Schema of each one's params and result, the
check the engine makes of what it is sent, and the records they share.

Every record is plain JSON in lowerCamelCase: ids as text, times as RFC 3339 in UTC, a list's place as an opaque
`cursor` (`nextCursor` absent at the end). Bytes cross as base64 in pieces (`artifacts/read`, `artifacts/write`),
so that no line nears the socket's limits; no call takes or gives a file path.
"""
import base64
import binascii
import json
from functools import lru_cache
from typing import Any, Callable, Optional

from jsonschema import Draft202012Validator
from jsonschema.exceptions import best_match

from ..history import CATEGORIES, DRAFT_MODES, LISTED
from . import records as rec
from .errors import invalid

# Told to every connection when a session is made, renamed, pinned, given settings or deleted: `{contextIds}`.
# A run added to a session, or one whose state moves, is `notifications/tasks/list_changed`; a send that makes a
# session, and a delete, cause both.
SESSIONS_CHANGED = 'notifications/sessions/list_changed'

# The bytes a client reads or writes in one piece, and the most one piece may hold: base64 makes a piece of the most
# 11 MiB of text, under the 16 MiB line the daemon reads.
PIECE = 4 * 1024 * 1024
PIECE_MOST = 8 * 1024 * 1024
# An upload in pieces whose next piece does not come in this long is dropped, its file removed.
UPLOAD_SECONDS = 60.0
MOST_UPLOADS = 16
# The most an upload may hold: the largest image the window takes (50 MiB), with room to spare.
MOST_UPLOAD_BYTES = 64 * 1024 * 1024
# A list's page, when the call names none, and the most it may ask.
PAGE, PAGE_MOST = 50, 100

ID = {'type': 'string', 'minLength': 1}
TIME = {'type': 'string', 'pattern': '^' + rec.TIME.pattern + '$'}  # the whole text, not a part of it
BASE64 = {'type': 'string', 'pattern': r'^[A-Za-z0-9+/]*={0,2}$'}
LIMIT = {'type': 'integer', 'minimum': 1, 'maximum': PAGE_MOST}
KINDS = {'type': 'array', 'items': {'enum': list(LISTED)}, 'uniqueItems': True}
MODES = {'type': 'array', 'items': {'enum': list(DRAFT_MODES)}, 'uniqueItems': True}


def _object(required: dict, optional: Optional[dict] = None) -> dict:
    return {'type': 'object', 'properties': {**required, **(optional or {})}, 'required': list(required),
            'additionalProperties': False}


def _ref(name: str) -> dict:
    return {'$ref': f'#/$defs/{name}'}


def _list(name: str, item: str) -> dict:
    return _object({name: {'type': 'array', 'items': _ref(item)}}, {'nextCursor': ID})


DEFS: dict = {
    # Records.
    'Session': _object({'contextId': ID, 'kind': ID, 'title': {'type': 'string'}, 'isPinned': {'type': 'boolean'},
                        'origin': {'enum': ['window', 'cli', 'mcp']}, 'settings': {'type': 'object'},
                        'createdAt': TIME, 'updatedAt': TIME}),
    'SessionRow': _object({'contextId': ID, 'kind': {'enum': list(LISTED)}, 'title': {'type': 'string'},
                           'isPinned': {'type': 'boolean'}, 'updatedAt': TIME},
                          {'matchId': ID, 'snippet': {'type': 'string'}}),
    'DraftRow': _object({'id': ID, 'mode': {'enum': list(DRAFT_MODES)}, 'title': {'type': 'string'},
                         'updatedAt': TIME}, {'contextId': ID}),
    'Section': {'oneOf': [
        _object({'name': {'const': 'drafts'}, 'items': {'type': 'array', 'items': _ref('DraftRow')},
                 'more': {'type': 'boolean'}}),
        _object({'name': {'enum': list(CATEGORIES[1:])}, 'items': {'type': 'array', 'items': _ref('SessionRow')},
                 'more': {'type': 'boolean'}})]},
    'Suggestion': _object({'title': {'type': 'string'}, 'kind': {'enum': ['drafts', *LISTED]},
                           'isPinned': {'type': 'boolean'}, 'updatedAt': TIME}),
    'Hit': _object({'contextId': ID, 'kind': ID, 'title': {'type': 'string'}, 'snippet': {'type': 'string'}},
                   {'taskId': ID, 'messageId': ID}),
    'ContextMessage': _object({'role': ID, 'content': {'type': 'string'}},
                              {'thinking': {'type': 'string'}, 'toolCalls': {'type': 'array'},
                               'images': {'type': 'array', 'items': ID}}),
    'Attachment': _object({'artifactId': ID, 'mediaType': ID}),
    'Draft': _object({'id': ID, 'mode': {'enum': list(DRAFT_MODES)}, 'text': {'type': 'string'},
                      'settings': {'type': 'object'}, 'targets': {'type': 'array'},
                      'attachments': {'type': 'array', 'items': _ref('Attachment')},
                      'revision': {'type': 'integer', 'minimum': 0}, 'updatedAt': TIME}, {'contextId': ID}),
    'DraftIn': _object({'id': ID, 'mode': {'enum': list(DRAFT_MODES)}, 'revision': {'type': 'integer', 'minimum': 0}},
                       {'contextId': ID, 'text': {'type': 'string'}, 'settings': {'type': 'object'},
                        'targets': {'type': 'array'}, 'attachments': {'type': 'array', 'items': ID}}),
    # Each call's params and result.
    'sessions/get#params': _object({'contextId': ID}),
    'sessions/get#result': {'oneOf': [{'type': 'null'}, _ref('Session')]},
    'sessions/overview#params': _object({}, {'query': {'type': 'string'}, 'kinds': KINDS, 'modes': MODES,
                                             'expanded': {'type': 'array', 'items': {'enum': list(CATEGORIES)},
                                                          'uniqueItems': True}}),
    'sessions/overview#result': _object({'sections': {'type': 'array', 'items': _ref('Section')},
                                         'suggestions': {'type': 'array', 'items': _ref('Suggestion')}}),
    'sessions/list#params': _object({}, {'kinds': KINDS, 'pinned': {'type': 'boolean'},
                                         'origin': {'enum': ['window', 'cli', 'mcp']}, 'cursor': ID, 'limit': LIMIT}),
    'sessions/list#result': _list('sessions', 'Session'),
    'sessions/search#params': _object({'query': {'type': 'string'}}, {'contextId': ID, 'cursor': ID, 'limit': LIMIT}),
    'sessions/search#result': _list('hits', 'Hit'),
    'sessions/update#params': {**_object({'contextId': ID}, {'title': {'type': 'string', 'minLength': 1},
                                                             'isPinned': {'type': 'boolean'},
                                                             'settings': {'type': 'object'}}),
                               'minProperties': 2},
    'sessions/update#result': _ref('Session'),
    'sessions/deleteAll#params': _object({}, {'kinds': KINDS, 'until': TIME}),
    'sessions/deleteAll#result': _object({'deleted': {'type': 'integer', 'minimum': 0}}),
    'sessions/export#params': _object({'contextId': ID, 'format': {'enum': ['markdown', 'json']}}),
    'sessions/export#result': _object({'artifactId': ID, 'mediaType': ID, 'size': {'type': 'integer', 'minimum': 0}}),
    'sessions/context#params': _object({'contextId': ID}),
    'sessions/context#result': _object({'messages': {'type': 'array', 'items': _ref('ContextMessage')}}),
    'drafts/list#params': _object({}, {'modes': MODES, 'query': {'type': 'string'}, 'cursor': ID, 'limit': LIMIT}),
    'drafts/list#result': _list('drafts', 'DraftRow'),
    'drafts/get#params': _object({'id': ID}),
    'drafts/get#result': {'oneOf': [{'type': 'null'}, _ref('Draft')]},
    'drafts/save#params': _object({'draft': _ref('DraftIn')}),
    'drafts/save#result': _object({'id': ID, 'revision': {'type': 'integer', 'minimum': 0}}),
    'drafts/delete#params': _object({'id': ID}, {'expectedRevision': {'type': 'integer', 'minimum': 0}}),
    'drafts/delete#result': _object({'deleted': {'type': 'boolean'}}),
    'artifacts/read#params': _object({'artifactId': ID}, {'offset': {'type': 'integer', 'minimum': 0},
                                                          'length': {'type': 'integer', 'minimum': 0,
                                                                     'maximum': PIECE_MOST}}),
    'artifacts/read#result': _object({'artifactId': ID, 'mediaType': ID, 'size': {'type': 'integer', 'minimum': 0},
                                      'sha256': {'type': 'string', 'pattern': '^[0-9a-f]{64}$'},
                                      'offset': {'type': 'integer', 'minimum': 0}, 'data': BASE64}),
    'artifacts/write#params': {'oneOf': [
        _object({'mediaType': ID, 'data': BASE64}, {'contextId': ID, 'draftId': ID, 'more': {'type': 'boolean'}}),
        _object({'uploadId': ID, 'data': BASE64}, {'more': {'type': 'boolean'}})]},
    'artifacts/write#result': {'oneOf': [
        _object({'uploadId': ID, 'size': {'type': 'integer', 'minimum': 0}}),
        _object({'artifactId': ID, 'url': {'type': 'string', 'pattern': '^tureen:artifact/'}, 'mediaType': ID,
                 'size': {'type': 'integer', 'minimum': 0},
                 'sha256': {'type': 'string', 'pattern': '^[0-9a-f]{64}$'}})]},
    'events/read#params': _object({'taskId': ID}, {'after': {'type': ['integer', 'string']}, 'limit': {
        'type': 'integer', 'minimum': 1}}),
    # The notice.
    SESSIONS_CHANGED: _object({'contextIds': {'type': 'array', 'items': ID, 'minItems': 1}}),
}

# Each call, its name on the engine and its class; the engine's own `sessions/get` is here since its record is.
CALLS = {
    'sessions/get': 'get_session', 'sessions/overview': 'sessions_overview', 'sessions/list': 'list_sessions',
    'sessions/search': 'search_sessions', 'sessions/update': 'update_session',
    'sessions/deleteAll': 'delete_all_sessions', 'sessions/export': 'export_session',
    'sessions/context': 'session_context', 'drafts/list': 'list_drafts', 'drafts/get': 'get_draft',
    'drafts/save': 'save_draft', 'drafts/delete': 'delete_draft', 'artifacts/read': 'read_artifact',
    'artifacts/write': 'write_artifact'}


@lru_cache(maxsize=None)
def validator(name: str) -> Draft202012Validator:
    if name not in DEFS:
        raise KeyError(name)
    return Draft202012Validator({'$defs': DEFS, **DEFS[name]})  # its own references are to the records


def violation(name: str, value: Any) -> Optional[tuple]:
    """(message, path) of the first fault of `value` against the schema `name`, or None."""
    fault = best_match(validator(name).iter_errors(value))
    if fault is None:
        return None
    path = tuple(fault.absolute_path)
    return f"{'/'.join(str(step) for step in path) or '(top)'}: {fault.message}", path


def params(method: str, value: Any) -> dict:
    """The params of `method`, checked: InvalidParamsError naming the first fault and its path."""
    found = violation(method + '#params', value)
    if found is not None:
        raise invalid(found[0], found[1] or None)
    return value


def result(method: str, value: Any) -> Any:
    """A result checked against its schema: a fault is the engine's own, an AssertionError."""
    found = violation(method + '#result', value)
    assert found is None, f'{method} gave {found[0]}'
    return value


# Cursors: what a list's next page begins after, opaque to a client.

def cursor(*place) -> str:
    return base64.urlsafe_b64encode(json.dumps(place, separators=(',', ':')).encode()).decode('ascii')


def read_cursor(text: Optional[str], shape: tuple) -> Optional[tuple]:
    """The place a cursor names, its parts of the types `shape` gives; InvalidParamsError for one not made here."""
    if text is None:
        return None
    try:
        place = json.loads(base64.urlsafe_b64decode(text.encode('ascii')))
    except (ValueError, binascii.Error, UnicodeError):
        place = None
    if (not isinstance(place, list) or len(place) != len(shape)
            or not all(isinstance(part, kind) and not isinstance(part, bool) for part, kind in zip(place, shape))):
        raise invalid('cursor: not one this listing gave', ('cursor',))
    return tuple(place)


def page(rows: list, limit: int, place) -> tuple:
    """(the page, the next cursor or None) of rows read with one more than `limit`; `place(row)` is where a row is."""
    if len(rows) <= limit:
        return rows, None
    rows = rows[:limit]
    return rows, cursor(*place(rows[-1]))


# Records.

def session(row: Optional[dict]) -> Optional[dict]:
    """A session's record from its row."""
    if row is None:
        return None
    settings = row['settings'] if isinstance(row['settings'], dict) else json.loads(row['settings'] or '{}')
    return {'contextId': row['id'], 'kind': row['kind'], 'title': row['title'], 'isPinned': bool(row['is_pinned']),
            'origin': row['origin'], 'settings': settings, 'createdAt': rec.timestamp(row['created_at']),
            'updatedAt': rec.timestamp(row['updated_at'])}


def session_row(row: dict) -> dict:
    """A session as the overview lists it, with what a search found in it."""
    made = {'contextId': row['id'], 'kind': row['kind'], 'title': row['title'], 'isPinned': bool(row['is_pinned']),
            'updatedAt': rec.timestamp(row['updated_at'])}
    if row.get('match_uid'):
        made['matchId'] = row['match_uid']
    if row.get('snippet'):
        made['snippet'] = row['snippet']
    return made


def draft_row(row: dict) -> dict:
    made = {'id': row['id'], 'mode': row['mode'], 'title': row['title'] or '',
            'updatedAt': rec.timestamp(row['updated_at'])}
    if row.get('chat_id'):
        made['contextId'] = row['chat_id']
    return made


def suggestion(row: dict) -> dict:
    return {'title': row['title'], 'kind': row['kind'], 'isPinned': bool(row['is_pinned']),
            'updatedAt': rec.timestamp(row['updated_at'])}


def hit(row: dict) -> dict:
    made = {'contextId': row['session_id'], 'kind': row['kind'], 'title': row['title'], 'snippet': row['snippet'] or ''}
    if row['uid']:
        made['messageId'] = row['uid']
    if row['run_id']:
        made['taskId'] = row['run_id']
    return made


def context_message(message: dict) -> dict:
    """A message a chat's next turn is sent after, as an estimate reads it."""
    made = {'role': message['role'], 'content': message.get('content') or ''}
    thinking = message.get('thinking', message.get('thinking_content'))
    if thinking:
        made['thinking'] = thinking
    if message.get('tool_calls'):
        made['toolCalls'] = message['tool_calls']
    if message.get('images'):
        made['images'] = [str(image) for image in message['images']]
    return made


class Part:
    """What the parts of `Engine` that make Tureen's own calls use of it (`sessions`, `drafts`, `artifacts`)."""
    run_store: Any
    settings_store: Any
    artifact_store: Any
    host_store: Any
    connections: Any
    queue_limit: int
    _lock: Any
    _ids: Any
    _stopped: bool
    _in: Callable[[Any], Any]
    _out: Callable[[Any], Any]
    _wrap: Callable[[Any], Any]
    _check_open: Callable[[], None]
    write: Callable[..., Any]
    delete_session: Callable[..., dict]
    _delete_session: Callable[..., bool]
    later: Callable[..., None]
    _exports: set
    _drop_export: Callable[[str], None]
