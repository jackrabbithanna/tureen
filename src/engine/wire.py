"""The framing of the socket: JSON-RPC 2.0, one message to a line, in UTF-8, ended by a newline.

The same framing serves the engine protocol and MCP over standard input and output (`mcp.jsonrpc`, which reads it
as MCP allows: `parse` with `strict` false, and an error whose id is unknown written without one). A message is
written with every newline inside it escaped, as JSON does, and with U+0085, U+2028 and U+2029 escaped as well,
so that a line never holds more or less than one message for a reader that splits on any line separator.
A line is read whole whatever the reads it arrives in. Batches (a JSON array) are not part of this binding.
"""
import json
from typing import Any, NamedTuple, Optional

from .errors import EngineError, InvalidRequestError, ParseError

VERSION = '2.0'
# The longest line the daemon takes, the newline included. A line over it closes the connection.
LINE_LIMIT = 16 * 1024 * 1024
# The longest line the daemon writes and a client takes: an answer (a run's events, a session read whole) may be
# far larger than any request.
ANSWER_LIMIT = 256 * 1024 * 1024

REQUEST, NOTIFICATION, RESPONSE = 'request', 'notification', 'response'
# What `str.splitlines` also ends a line at and JSON does not escape: next line, line and paragraph separators.
SEPARATORS = (('\x85', '\\u0085'), ('\u2028', '\\u2028'), ('\u2029', '\\u2029'))


class Message(NamedTuple):
    """A message read: its `kind`, and the fields that kind has (absent ones None)."""
    kind: str
    id: Any = None
    method: Optional[str] = None
    params: Any = None
    result: Any = None
    error: Optional[dict] = None


def encode(message: dict, limit: int = LINE_LIMIT) -> bytes:
    """One message as its line. ValueError for a value JSON cannot hold (NaN, a set) or a line over `limit`."""
    try:
        text = json.dumps(message, ensure_ascii=False, separators=(',', ':'), allow_nan=False)
    except TypeError as error:
        raise ValueError(f'Not JSON: {error}') from None
    except RecursionError:
        raise ValueError('Nested too deeply to write') from None
    # JSON escapes the control characters; these are the line separators it leaves as they are. Outside strings
    # JSON has none of them, so only characters inside strings are replaced.
    for separator, escaped in SEPARATORS:
        text = text.replace(separator, escaped)
    line = text.encode('utf-8') + b'\n'
    if len(line) > limit:
        raise ValueError(f'A message of {len(line)} bytes is over the limit of {limit}')
    return line


def request(request_id, method: str, params: Any = None) -> dict:
    made = {'jsonrpc': VERSION, 'id': request_id, 'method': method}
    if params is not None:
        made['params'] = params
    return made


def notification(method: str, params: Any = None) -> dict:
    made: dict = {'jsonrpc': VERSION, 'method': method}
    if params is not None:
        made['params'] = params
    return made


def response(request_id, result: Any) -> dict:
    return {'jsonrpc': VERSION, 'id': request_id, 'result': result}


def error_response(request_id, error: EngineError, null_id: bool = True) -> dict:
    """The error answering `request_id`, which is None when the request could not be read: then the id is null, or,
    without `null_id`, left out, as MCP has it (its ids are never null)."""
    made = {'jsonrpc': VERSION, 'id': request_id, 'error': error.to_error()}
    if request_id is None and not null_id:
        del made['id']
    return made


class LineReader:
    """Gathers what a socket gives into whole lines: any number of lines in one read, a line over many reads.

    `feed` returns the lines completed, each without its newline. A line that grows past `limit` sets
    `failed`: the lines before it are returned, and nothing more is taken. With `skip` such a line is left out
    instead, counted in `skipped`, and the lines after it are taken (an outside MCP server's output, `mcp.client`).
    """

    def __init__(self, limit: int = LINE_LIMIT, skip: bool = False):
        self.limit = limit
        self.skip = skip
        self.skipped = 0
        self._pending = bytearray()
        self._scanned = 0  # how much of what is held has been looked through for a newline
        self._skipping = False  # the rest of a line over the limit is still to come, and left out
        self.failed = False

    def feed(self, data: bytes) -> list:
        if self.failed:
            return []
        if self._skipping:
            end = data.find(b'\n')
            if end < 0:
                return []
            self._skipping = False
            data = data[end + 1:]
        self._pending += data
        lines: list = []
        start, scan = 0, self._scanned
        while True:
            end = self._pending.find(b'\n', scan)
            if end < 0:
                break
            if end + 1 - start > self.limit:
                if not self.skip:
                    return self._fail(lines)
                self.skipped += 1
            else:
                lines.append(bytes(self._pending[start:end]))
            start = scan = end + 1
        del self._pending[:start]
        self._scanned = len(self._pending)
        if len(self._pending) >= self.limit:
            if not self.skip:
                return self._fail(lines)
            self.skipped += 1
            self._pending.clear()
            self._scanned = 0
            self._skipping = True
        return lines

    def _fail(self, lines):
        self.failed = True
        self._pending.clear()
        self._scanned = 0
        return lines

    @property
    def partial(self) -> bool:
        """Whether part of a line is held: a connection that ends now ended in the middle of a message."""
        return bool(self._pending) or self._skipping


def is_id(value) -> bool:
    return isinstance(value, str) or (isinstance(value, int) and not isinstance(value, bool))


# How deep a line may nest. Without a bound of its own the depth read would be whatever the thread's stack holds,
# which differs from one machine to the next, and a value read that deep fails later wherever it is walked.
# A line is always read to DEPTH_SURE deep and never past DEPTH_LIMIT; between the two it may be refused.
DEPTH_LIMIT = 128
DEPTH_SURE = DEPTH_LIMIT // 2
_NOT_BRACKETS = bytes(set(range(256)) - set(b'[]{}'))


def too_deep(line: bytes) -> bool:
    """Whether `line` nests arrays and objects too deep to be read, counted outside its strings.

    A line with no more opening brackets than the limit is passed at once. Otherwise its brackets are counted a
    stretch at a time, and a stretch that could reach past the limit, were its opening brackets all ahead of its
    closing ones, refuses the line: so nothing deeper than DEPTH_LIMIT is read, and nothing as shallow as
    DEPTH_SURE is refused. A line that is not JSON may be counted deeper than it is, and is refused either way.
    """
    if line.count(b'[') + line.count(b'{') <= DEPTH_LIMIT:
        return False
    # With the escaped backslashes and quotes gone, every quote left opens or closes a string.
    outside = b''.join(line.replace(b'\\\\', b'').replace(b'\\"', b'').split(b'"')[::2])
    brackets = outside.translate(None, _NOT_BRACKETS)
    depth = 0
    for start in range(0, len(brackets), DEPTH_SURE):
        stretch = brackets[start:start + DEPTH_SURE]
        opened = stretch.count(b'[') + stretch.count(b'{')
        if depth + opened > DEPTH_LIMIT:
            return True
        depth += 2 * opened - len(stretch)
    return False


def parse(line: bytes, bounded: bool = True, strict: bool = True) -> Message:
    """Read one line as a JSON-RPC message, or raise the error that answers it (with no id: the id is unknown).

    ParseError for a line that is not JSON in UTF-8; InvalidRequestError for one that is not an object (a
    batch included), or not a request, a notification or a response. An id is a string or a whole number;
    null is refused, as MCP refuses it. A line nested too deep (`too_deep`) is a ParseError as well, unless
    `bounded` is false: a client reads its own daemon's answers so, which the daemon made from lines it bounded.

    `strict` refuses a member JSON-RPC does not name, and a response with no id, as the engine's protocol does.
    MCP's schema allows other members, and an error response with no id (to a request whose id was unknown): with
    `strict` false they are taken, the other members ignored and the missing id read as None.
    """
    if bounded and too_deep(line):
        raise ParseError('The line nests deeper than can be read')
    try:
        value = json.loads(line.decode('utf-8'))
    except UnicodeDecodeError:
        raise ParseError('The line is not UTF-8') from None
    except ValueError:
        raise ParseError('The line is not JSON') from None
    except RecursionError:
        raise ParseError('The line nests deeper than can be read') from None
    if isinstance(value, list):
        raise InvalidRequestError('A batch is not part of this binding: send one message to a line')
    if not isinstance(value, dict):
        raise InvalidRequestError('A message is a JSON object')
    if value.get('jsonrpc') != VERSION:
        raise InvalidRequestError('jsonrpc must be "2.0"')
    if 'method' in value:
        method = value['method']
        unknown = set(value) - {'jsonrpc', 'id', 'method', 'params'} if strict else set()
        if not isinstance(method, str) or not method or unknown:
            raise InvalidRequestError('A request has a method and nothing but id and params')
        params = value.get('params')
        if 'params' in value and not isinstance(params, (dict, list)):
            raise InvalidRequestError('params is an object or an array')
        if 'id' not in value:
            return Message(NOTIFICATION, method=method, params=params)
        if not is_id(value['id']):
            raise InvalidRequestError('An id is a string or a whole number')
        return Message(REQUEST, value['id'], method, params)
    if ('id' in value or not strict and 'error' in value) and ('result' in value) != ('error' in value):
        unknown = set(value) - {'jsonrpc', 'id', 'result', 'error'} if strict else set()
        error = value.get('error')
        if unknown or (value.get('id') is not None and not is_id(value['id'])):
            raise InvalidRequestError('A response has an id and one of result and error')
        if 'error' in value and not (isinstance(error, dict) and isinstance(error.get('code'), int)
                                     and isinstance(error.get('message'), str)):
            raise InvalidRequestError('An error has a code and a message')
        return Message(RESPONSE, value.get('id'), result=value.get('result'), error=error)
    raise InvalidRequestError('Not a request, a notification or a response')
