"""Tureen as a client of an outside MCP server over Streamable HTTP (step 6, WP-153): the protocol of
`client.BaseConnection` carried by HTTP POSTs to the server's address. Headless, no GLib, and only the standard
library (`http.client`, `ssl.create_default_context()` for https): the lead chose it over libsoup, as Tureen's own MCP
server and the tests speak MCP over HTTP with it. No proxy is used.

**The address** is the row's `url`, `http` or `https`, any host: it is the user's own entry, so loopback and private
addresses are allowed. It is named in words and in the log as `address` gives it, with no user, query or fragment.

**Headers.** Each message is a POST of its own, with the row's headers (a secret one read from the keyring as the
connection starts: none read, or the keyring locked or absent, and it does not connect, saying so), and Tureen's own,
which a row's of the same name never replaces (`OWN`). A header's value is in no log line and no error.

**A sign-in** (WP-357). A server a person signed in to is given its token by `signer` (`sign_in.Signer`), in each request's
`Authorization` and to the row's own address alone: renewed before it ends, and once where the server refuses it, the
request then made once more (`_open_one`). A server whose row sets `Authorization` has none. A token sent is taken out of
what the server answers before anything reads it (`_hidden`).

**The answer** is one JSON object, or an event stream (`Events`: the WHATWG rules, lines ended by CR, LF or both,
comments ignored, an event's data lines joined, its id and the stream's retry kept, an event or line over the limit
left out and noted) of messages about the request, read until its response; each message goes to the protocol as a
line of stdio's would. A notification or a response is answered 202.

**The first form** (2025-11-25): `initialize` opens without a session; the `Mcp-Session-Id` its answer gives is sent
with every later message, with `MCP-Protocol-Version` the revision agreed. A 404 to a message that gave the session
means the server forgot it: `initialize` is sent again, once for that request, which is sent again in the new session.
A stream that ends before its response, after an event with an id, is taken up again by a GET with `Last-Event-ID`
after the retry the server gave (at most `RESUMES_MOST` times, within the request's limit); else the request fails,
saying the stream dropped. The server's own requests come on a request's stream and are answered by POST. A request
given up is told to the server by `notifications/cancelled`, and its stream closed. Ending the connection sends DELETE
for its session, at best and within `DELETE_SECONDS`.

**The second form** (2026-07-28): no session; each request's headers say what its body does (`MCP-Protocol-Version`
its `_meta`'s revision, `Mcp-Method`, `Mcp-Name` for a call or a read, base64 between `SENTINEL`'s marks when the
value is not plain), and a call's arguments a tool marks with `x-mcp-header` go in `Mcp-Param-` headers; a tool whose
marks break the rules is left out of the list (`header_names`). A request given up is cancelled by closing its stream,
which is that form's cancel: no notice is sent. A stream that drops is not taken up again (the form has none).

**The probe** (2026-07-28, transports/streamable-http, "Backward Compatibility"): a refusal of `server/discover`
other than 401 or 403 is read for its JSON-RPC error, which the protocol weighs as over stdio (`client._probe`); one
with no such error is an older server's, which is sent `initialize`.

**Time limits** hold over each HTTP request whole (`_Held`): the name is looked up on a thread waited for no longer
than the request's limit, and the socket is shut at its deadline, so a server that trickles is cut off there. A request
given up (its time out, a cancel, the ending) before it is sent is never sent.

**Failures in words:** an address that cannot be used (a control character, a port that is not 1 to 65535); a
redirect, which is not followed; no answer at the address; 401 (the token missing or wrong; with a challenge that names
`resource_metadata`, a sign-in, which a person makes: `client.SignInNeeded`); 403; 404 at the address; a stream that drops in the
middle of a call; an answer Tureen does not take. Each request has its own time limit, as over stdio. Nothing here
starts a process or sends a signal.
"""
import base64
import http.client
import logging
import re
import socket
import ssl
import threading
import time
from gettext import gettext as _
from typing import Any, Callable, Iterator, Optional
from urllib.parse import quote, unquote, unquote_plus, urljoin, urlsplit

from ..engine.errors import EngineError
from ..keys import CredentialError
from . import client, jsonrpc
from .client import ClientError, ConnectionLost, RemoteError, SignInNeeded, StartFailed

# The fewest characters of a part of a secret header's value that is looked for by itself (`_secret_forms`).
SECRET_PART = 6

log = logging.getLogger(__name__)

JSON, EVENTS = 'application/json', 'text/event-stream'
ACCEPT = f'{JSON}, {EVENTS}'
SESSION, VERSION, METHOD, NAME, PARAM = 'Mcp-Session-Id', 'MCP-Protocol-Version', 'Mcp-Method', 'Mcp-Name', 'Mcp-Param-'
LAST_EVENT = 'Last-Event-ID'
SENTINEL = ('=?base64?', '?=')
# The headers Tureen writes itself (by their names in lower case, and those that begin with `mcp-param-`): a row's
# header of such a name is not sent, and is noted, by its name, in the log.
OWN = frozenset(('host', 'content-type', 'content-length', 'accept', 'accept-encoding', 'connection',
                 'transfer-encoding', 'te',
                 'last-event-id', 'mcp-protocol-version', 'mcp-session-id', 'mcp-method', 'mcp-name'))
# The requests whose name or address the second form carries in `Mcp-Name`, by the field of their params.
NAMED = {'tools/call': 'name', 'resources/read': 'uri', 'prompts/get': 'name'}
# How much is read of the stream at once, and the most read of a refusal's body.
READ_BYTES = 64 * 1024
REFUSAL_BYTES = 64 * 1024
CALL = 'tools/call'
# How many times a first-form stream that dropped is taken up again, and the longest retry waited for each time.
RESUMES_MOST = 5
RETRY_MOST_SECONDS = 10.0
# How long ending a session (DELETE) may take.
DELETE_SECONDS = 2.0
# `x-mcp-header`'s rules (2026-07-28, transports/streamable-http, "Schema Extension").
HEADER_TOKEN = re.compile(r"[!#$%&'*+.^_`|~0-9A-Za-z-]+")
HEADER_TYPES = ('string', 'integer', 'boolean')
SAFE_INTEGER = 2 ** 53 - 1
# Keywords whose values are data, not schemas: an `x-mcp-header` inside one is no mark.
DATA_KEYWORDS = ('default', 'examples', 'const', 'enum')
# A session id: visible ASCII (2025-11-25, "Session Management").
SESSION_ID = re.compile(r'[\x21-\x7e]+')
NEWLINE = re.compile(rb'\r\n|\r|\n')
CONTROL = re.compile(r'[\x00-\x1f\x7f]')
EXCERPT = client.EXCERPT


class StreamDropped(ClientError):
    """The stream that carried a request's answer ended before its response."""


class NotAuthorized(ClientError):
    """The server refused the connection's credentials (401 or 403)."""


def usable_port(url: str):
    """The port an address names (None for its scheme's own), or False for one that is not a number from 1 to
    65535."""
    try:
        port = urlsplit(url).port
    except ValueError:
        return False
    return False if port == 0 else port


def address(url: str) -> str:
    """An address as it is named in words and in the log: its scheme, host, port and path, without a user, a query or
    a fragment, which may carry a secret."""
    parts = urlsplit(url)
    host = parts.hostname or ''
    if ':' in host:
        host = f'[{host}]'
    try:
        port = f':{parts.port}' if parts.port is not None else ''
    except ValueError:
        port = ''
    return CONTROL.sub('?', f'{parts.scheme}://{host}{port}{parts.path}')


def header_value(value: str) -> str:
    """A value as a header of revision 2026-07-28 carries it: as it is when it is plain (visible ASCII and spaces, no
    space at either end, and not looking like an encoded one), else its UTF-8 in base64 between `SENTINEL`'s marks."""
    plain = all(' ' <= character <= '~' for character in value) and value == value.strip()
    if plain and not (value.startswith(SENTINEL[0]) and value.endswith(SENTINEL[1])):
        return value
    return SENTINEL[0] + base64.b64encode(value.encode('utf-8', 'surrogatepass')).decode('ascii') + SENTINEL[1]


def header_names(schema: Any) -> dict:
    """The `x-mcp-header` marks of a tool's input schema: each property path (a tuple of names) to its header's name
    part. ValueError, saying which rule, when a mark breaks one: empty or not a header token, twice the same (in any
    case), on a property not reached through `properties` alone, or on one whose type is not a string, an integer or a
    boolean."""
    found: dict = {}

    def walk(node: Any, path: Optional[tuple]):
        if isinstance(node, list):
            for each in node:
                walk(each, None)
            return
        if not isinstance(node, dict):
            return
        if 'x-mcp-header' in node:
            name = node['x-mcp-header']
            if not isinstance(name, str) or not HEADER_TOKEN.fullmatch(name):
                raise ValueError(f'x-mcp-header {str(name)[:64]!r} is not a header name')
            if path is None or not path:
                raise ValueError(f'x-mcp-header {name!r} is on a property not reached through properties alone')
            if node.get('type') not in HEADER_TYPES:
                raise ValueError(f'x-mcp-header {name!r} is on a property that is not a string, integer or boolean')
            if name.lower() in {each.lower() for each in found.values()}:
                raise ValueError(f'x-mcp-header {name!r} is given twice')
            found[path] = name
        for key, value in node.items():
            if key in DATA_KEYWORDS or key == 'x-mcp-header':
                continue
            if key == 'properties' and isinstance(value, dict):
                for name, sub in value.items():
                    walk(sub, path + (name,) if path is not None else None)
            else:
                walk(value, None)

    walk(schema, ())
    return found


def param_headers(schema: Any, arguments: Any) -> list:
    """The `Mcp-Param-` headers of a call's arguments, by the marks of the tool's schema (`header_names`): a value
    absent or null gives none; a boolean is `true` or `false`, an integer its decimal digits, a string itself, each
    encoded as `header_value` says. A schema whose marks break the rules gives none."""
    try:
        names = header_names(schema)
    except ValueError:
        return []
    made = []
    for path, name in names.items():
        value: Any = arguments
        for key in path:
            value = value.get(key) if isinstance(value, dict) else None
        if value is None:
            continue
        if isinstance(value, bool):
            text = 'true' if value else 'false'
        elif isinstance(value, int):
            if abs(value) > SAFE_INTEGER:
                continue  # beyond what the specification lets a header carry
            text = str(value)
        elif isinstance(value, float) and value.is_integer() and abs(value) <= SAFE_INTEGER:
            text = str(int(value))
        elif isinstance(value, str):
            text = value
        else:
            continue
        made.append((PARAM + name, header_value(text)))
    return made


def signs_in(challenge: Optional[str]) -> bool:
    """Whether a 401's `WWW-Authenticate` asks for a sign-in (OAuth, as MCP's authorization has it: a Bearer challenge
    that names the server's `resource_metadata`), not merely a token."""
    return challenge is not None and 'resource_metadata' in challenge.lower()


def lines(read: Callable[[], bytes], limit: int) -> Iterator[Optional[bytes]]:
    """The lines of a stream `read` gives in pieces (empty at its end), each without its end: CR LF, LF or CR, as an
    event stream ends a line. A line over `limit` bytes is None, its bytes not kept; a last line with no end is
    dropped, as the stream ended in the middle of it."""
    parts: list = []
    size = 0
    over = after_cr = False
    while True:
        chunk = read()
        if not chunk:
            return
        if after_cr and chunk[:1] == b'\n':
            chunk = chunk[1:]
        after_cr = False
        start = 0
        for match in NEWLINE.finditer(chunk):
            piece = chunk[start:match.start()]
            start = match.end()
            yield None if over or size + len(piece) > limit else b''.join(parts) + piece
            parts, size, over = [], 0, False
            after_cr = match.group() == b'\r' and match.end() == len(chunk)
        rest = chunk[start:]
        if rest and not over:
            if size + len(rest) > limit:
                parts, size, over = [], 0, True
            else:
                parts.append(rest)
                size += len(rest)


class Events:
    """The events of a server-sent event stream (the WHATWG rules): iterated, each (its type, its data), the data's
    lines joined by LF; comments ignored; an event with no data not given; `last_id` the last id the stream set and
    `retry` the last wait it asked for, in milliseconds. An event, or a line, over `limit` bytes is left out and
    counted in `skipped`. The id an event's `id` line sets becomes `last_id` only as the event ends (its blank line),
    as the standard has it; `last_id` begins as the one given, a stream taken up again going on from its own."""

    def __init__(self, read: Callable[[], bytes], limit: int, last_id: Optional[str] = None):
        self.read, self.limit = read, limit
        self.last_id = last_id
        self._id = last_id  # the id buffer
        self.retry: Optional[int] = None
        self.skipped = 0

    def __iter__(self) -> Iterator[tuple]:
        data: list = []
        size = 0
        kind = ''
        over = False
        for line in lines(self.read, self.limit):
            if line is None:
                over = True
                continue
            if not line:
                self.last_id = self._id
                if over:
                    self.skipped += 1
                elif data and (len(data) > 1 or data[0]):
                    yield kind or 'message', b'\n'.join(data)
                data, size, kind, over = [], 0, '', False
                continue
            if line.startswith(b':'):
                continue
            field, colon, value = line.partition(b':')
            if colon and value.startswith(b' '):
                value = value[1:]
            if field == b'data':
                size += len(value) + 1
                if size > self.limit:
                    over, data = True, []
                elif not over:
                    data.append(value)
            elif field == b'event':
                kind = value.decode('utf-8', 'replace')
            elif field == b'id':
                if b'\0' not in value:
                    self._id = value.decode('utf-8', 'replace')
            elif field == b'retry':
                if value.isdigit():
                    self.retry = int(value)


def _secret_forms(value: str) -> set:
    """What a secret header's value is known by: the whole; what follows its scheme; each part of it, between `;`, `,`, `=` and
    spaces, of `SECRET_PART` characters or more; and the user and the password of a `Basic` one. None is empty."""
    value = value.strip()
    scheme, _space, rest = value.partition(' ')
    found = {value, rest.strip(), *(part for part in re.split(r'[;,=\s]+', value) if len(part) >= SECRET_PART)}
    if scheme.casefold() == 'basic':
        try:
            given = base64.b64decode(rest.strip() + '=' * (-len(rest.strip()) % 4))
        except ValueError:
            given = b''
        for code in ('utf-8', 'latin-1'):
            pair = given.decode(code, 'replace')
            found |= {pair, *pair.partition(':')[::2]}
    return found - {''}


class HttpConnection(client.BaseConnection):
    """One outside MCP server at an address, over Streamable HTTP: `start`, `request`, `notify`, `close`, as a stdio
    connection. See the module."""

    where = 'in an answer'

    def __init__(self, server: dict, folder: str, secrets=None, version: str = '',
                 start_seconds: float = client.START_SECONDS, line_limit: int = client.LINE_LIMIT,
                 requested: Optional[Callable[[str, dict], Any]] = None,
                 noticed: Optional[Callable[[str, Any], None]] = None,
                 keep: Optional[Callable[[str, dict], None]] = None,
                 remember: Optional[Callable[[str, str], None]] = None,
                 probe_seconds: float = client.PROBE_SECONDS, signer=None):
        super().__init__(server, folder, secrets, version, start_seconds, line_limit, requested, noticed, keep,
                         remember, probe_seconds)
        self.signer = signer  # its server's sign-in (`sign_in.Signer`), None where the row sets its own token
        self.url = server['url']
        self.address = address(self.url)
        parts = urlsplit(self.url)
        self.secure = parts.scheme == 'https'
        self.host = parts.hostname or ''
        found = usable_port(self.url)
        self.usable = found is not False and not CONTROL.search(self.url)
        self.port: Optional[int] = found or None
        self.target = (parts.path or '/') + (f'?{parts.query}' if parts.query else '')
        self.session: Optional[str] = None  # the first form's, from `initialize`
        self.pid = None  # no process
        self._headers: list = []  # the row's, as sent, its secrets read
        self._started = False
        self._open: dict = {}  # request id -> (the HTTP connection its answer comes on, its socket), while it does
        self._open_lock = threading.Lock()
        self._restart_lock = threading.Lock()

    @property
    def alive(self) -> bool:
        return self._started and not self._over.is_set()

    def _left_out(self, tool: dict) -> Optional[str]:
        """In the second form, a tool whose `x-mcp-header` marks break the rules (`header_names`)."""
        if not self.modern:
            return None
        try:
            header_names(tool.get('inputSchema'))
        except ValueError as error:
            return str(error)
        return None

    # Starting.

    def start(self) -> 'HttpConnection':
        """Read the row's secret headers and make the first exchange, within `start_seconds`; StartFailed, in words,
        if it cannot."""
        assert not self._started, 'a connection starts once'
        if not self.usable:
            raise StartFailed(_('The address of the server {name} cannot be used: it holds a control character, or a '
                                'port that is not a number from 1 to 65535.').format(name=self.name))
        self._headers = self._row_headers()
        began = time.monotonic()
        with self._end_lock:
            if self._over.is_set():
                assert self.error is not None
                raise self.error
            self.log = client.ServerLog(client.log_path(self.folder, self.id))
            self._started = self._starting = True
        try:
            self.log.note(f'connecting to {self.address}')
            thread = threading.Thread(target=self._refuse, name=f'TureenMcp-{self.name}-refusals', daemon=True)
            self._threads.append(thread)
            thread.start()
            self._handshake(began + self.start_seconds)
        except ClientError as error:
            self._finish(error if isinstance(error, StartFailed) else StartFailed(str(error)))
            self.join()
            assert self.error is not None
            raise self.error from None
        except BaseException:
            self._finish(StartFailed(self._closed_words()))
            self.join()
            raise
        finally:
            self._starting = False
        return self

    def _row_headers(self) -> list:
        """The row's headers as they are sent: a secret one read from the keyring; one Tureen writes itself left out.
        StartFailed when a secret cannot be read, or a value cannot be a header's; never with the value."""
        made = []
        for name, value in self.server.get('headers', {}).items():
            if name.lower() in OWN or name.lower().startswith(PARAM.lower()):
                log.warning('The header %s of the server %s is Tureen\'s own to write; it is not sent', name, self.name)
                continue
            if value == client.SECRET:
                value = self._secret(name)
            if not isinstance(value, str) or any(character in value for character in '\r\n\0') or \
                    not all(ord(character) < 256 for character in value):
                raise StartFailed(_('The value of the header {header} of the server {name} cannot be sent in a '
                                    'header; the server was not connected.').format(header=name, name=self.name))
            made.append((name, value))
        return made

    def holds_secret(self, server: dict, text: str) -> bool:
        """`BaseConnection.holds_secret`, by the headers this connection sends: a value of one, or what tells of it
        (`_secret_forms`), anywhere in the text, whatever its case and whichever of the two is percent-encoded; yes too for one
        marked secret that is not among them."""
        marked, sent = client.secret_names(server), dict(self._headers)
        if marked - sent.keys() or marked != client.secret_names(self.server):
            return True
        texts = [each.casefold() for each in (text, unquote(text), unquote_plus(text))]
        for name in marked:
            for form in _secret_forms(sent[name]):
                if any(each.casefold() in found for each in (form, quote(form, safe=''), unquote(form)) for found in texts):
                    return True
        return False

    def _secret(self, header: str) -> str:
        try:
            if self.secrets is None:
                raise CredentialError('No keyring')
            value = self.secrets.server_secret(self.id, 'headers', header)
        except CredentialError:
            raise StartFailed(_('The keyring is locked or could not be reached, so the secret header {header} of the '
                                'server {name} could not be read; the server was not connected.')
                              .format(header=header, name=self.name)) from None
        if value is None:
            raise StartFailed(_('The secret header {header} of the server {name} is not in the keyring; the server '
                                'was not connected.').format(header=header, name=self.name))
        return value

    # Writing.

    def call(self, method: str, params: Any = None, seconds: float = client.CALL_SECONDS,
             progress: Optional[Callable[[dict], None]] = None, cancel: bool = True,
             stop: Optional[threading.Event] = None, asked: Optional[Callable[[Any], dict]] = None,
             roots: Optional[Callable[[], list]] = None) -> dict:
        """As the protocol's, and in the second form a `tools/call` carries the `Mcp-Param-` headers its tool's
        definition marks: the list is read first when this connection has not read it, and read again once, and the
        call sent again once, when the server answers that its headers do not match (the specification's SHOULD). A
        call whose server has asked a question by then is not sent again, which would put the question again: it fails
        in words. A request for roots is answered again as often as it comes (`roots`)."""
        if method != CALL or not self.modern:
            return super().call(method, params, seconds, progress, cancel, stop, asked, roots)
        deadline = time.monotonic() + seconds
        if self._tools is None:
            self._read_for_headers(deadline)
        put = [False]

        def counted(given: Any) -> dict:
            put[0] = True
            assert asked is not None
            return asked(given)
        try:
            return super().call(method, params, max(0.0, deadline - time.monotonic()), progress, cancel, stop,
                                counted if asked is not None else None, roots)
        except RemoteError as error:
            if error.code != jsonrpc.HeaderMismatchError.code:
                raise
            if put[0]:
                raise ClientError(_('The server {name} refused the call\'s headers after its question was answered; '
                                    'the call was not sent again, so as not to ask the question again.')
                                  .format(name=self.name)) from None
            self._note(f'the headers of a call of {str((params or {}).get("name"))[:EXCERPT]!r} did not match; '
                       'reading the tool list again')
            with self._tools_lock:
                self._fresh_until = 0.0
            self._read_for_headers(deadline)
            return super().call(method, params, max(0.0, deadline - time.monotonic()), progress, cancel, stop, asked,
                                roots)

    def _read_for_headers(self, deadline: float):
        try:
            self.tools(max(0.0, deadline - time.monotonic()))
        except ClientError as error:
            self._note(f'the tool list could not be read for a call\'s headers: {error}')

    def _send(self, message: dict, deadline: float, seconds: float):
        """A request: its POST made and its answer read on a thread of its own, which hands what comes to the protocol
        or fails the request in words. A notification or a response: its POST made here, by `deadline`. In the second
        form neither a cancel nor a response is sent: a request is cancelled by closing its stream, and a client of
        that form sends no response."""
        if self._over.is_set():
            raise self.error or ConnectionLost(self._closed_words())
        if 'method' in message and 'id' in message:
            threading.Thread(target=self._exchange, args=(message, deadline, seconds),
                             name=f'TureenMcp-{self.name}-request', daemon=True).start()
            return
        if self.modern and (message.get('method') == jsonrpc.CANCELLED or 'method' not in message):
            return
        session = self.session
        held = self._post(message, deadline, session)
        try:
            if not 200 <= held.response.status < 300:
                raise self._refusal(held.response, message.get('method') or 'a response', session)
        finally:
            held.close()

    def _headers_for(self, message: dict, session: Optional[str]) -> dict:
        made = dict(self._headers)
        made.update({'Content-Type': JSON, 'Accept': ACCEPT})
        given = message.get('params')
        params: dict = given if isinstance(given, dict) else {}
        meta = params.get('_meta')
        revision = meta.get(jsonrpc.META_VERSION) if isinstance(meta, dict) else None
        method = message.get('method')
        if revision in jsonrpc.MODERN:
            made[VERSION] = revision
            if 'id' in message and isinstance(method, str):
                made[METHOD] = method
                named = NAMED.get(method)
                if named is not None and isinstance(params.get(named), str):
                    made[NAME] = header_value(params[named])
                if method == CALL:
                    made.update(self._param_headers(params))
            return made
        if method != client.INITIALIZE:
            if self.revision in jsonrpc.FIRST_FORM:
                made[VERSION] = self.revision
            if session is not None:
                made[SESSION] = session
        return made

    def _param_headers(self, params: dict) -> list:
        """A call's `Mcp-Param-` headers, by the tool's definition as last read (none for a tool not read)."""
        found = (self._tools or {}).get(params.get('name'))
        if found is None:
            return []
        return param_headers(found[0].get('inputSchema'), params.get('arguments'))

    def _post(self, message: dict, deadline: float, session: Optional[str], request_id=None) -> '_Held':
        """POST one message: what is held of it, its response's head read. ClientError, in words, when the address
        does not answer, and when the request is no longer waited for."""
        body = jsonrpc.encode(message)[:-1]
        return self._open_one('POST', body, self._headers_for(message, session), deadline, request_id)

    def _open_one(self, verb: str, body: Optional[bytes], headers: dict, deadline: float, request_id=None) -> '_Held':
        """Make one HTTP request (`_opened`), with the token of the server's sign-in where there is one. One refused
        (401) is made once more with the token renewed; SignInNeeded where only a person can go on. The session's end
        is sent with the token as it is."""
        signer = self.signer
        if signer is None or verb == 'DELETE':
            token = signer.held() if signer is not None else None
            return self._opened(verb, body, self._signed(headers, token), deadline, request_id)
        token = signer.token(deadline)
        for last in (False, True):
            held = self._opened(verb, body, self._signed(headers, token), deadline, request_id)
            if held.response.status != 401:
                break
            try:
                renewed = signer.refused(token, self._said(held.response.getheader('WWW-Authenticate')), deadline, last)
            except BaseException:
                held.close()
                self._let_go(request_id, held)
                raise
            if renewed is None:
                break
            token = renewed
            held.close()
            self._let_go(request_id, held)
        return held

    @staticmethod
    def _signed(headers: dict, token: Optional[str]) -> dict:
        return headers if token is None else dict(headers, Authorization=f'Bearer {token}')

    def _hidden(self, data: bytes) -> bytes:
        """What the server said, without the token it was sent."""
        return data if self.signer is None else self.signer.hidden(data)

    def _said(self, text: Optional[str]) -> str:
        """A header's value, or a field of an event, without the token it was sent: asked of the whole of it, which is
        cut or put in lower case only after."""
        return self._hidden((text or '').encode('utf-8', 'replace')).decode('utf-8', 'replace')

    def _opened(self, verb: str, body: Optional[bytes], headers: dict, deadline: float, request_id=None) -> '_Held':
        """Make one HTTP request by `deadline`, all of it (the name looked up, the connection, the head of the
        answer, and every later read, which `_Held` shuts at the deadline). A request's is held in `_open` from before
        its connection, so a cancel or the ending shuts it; one no longer waited for is never sent."""
        held = _Held(deadline)
        try:
            if request_id is not None:
                with self._open_lock:
                    if self._over.is_set() or not self.requests.waits(request_id):
                        raise _Gone()
                    self._open[request_id] = held
            sock = self._socket(held, deadline)
            if request_id is not None and (self._over.is_set() or not self.requests.waits(request_id)):
                raise _Gone()
            connection_type = http.client.HTTPSConnection if self.secure else http.client.HTTPConnection
            held.connection = connection_type(self.host, self.port, timeout=max(0.05, deadline - time.monotonic()))
            held.connection.sock = sock
            held.connection.request(verb, self.target, body, headers)
            held.response = held.connection.getresponse()
            if held.shut:  # cut at the deadline: what was read is not whole, whatever http.client made of it
                raise socket.timeout('The answer did not come in time')
            sock.settimeout(None)  # from here only the timer limits it (see `_Held`)
            return held
        except _Gone:
            held.close()
            self._let_go(request_id, held)
            raise self.error or ConnectionLost(self._closed_words()) from None
        except (OSError, http.client.HTTPException, ValueError) as error:
            held.close()
            self._let_go(request_id, held)
            raise self._unreached(error, held.shut) from None

    def _socket(self, held: '_Held', deadline: float) -> socket.socket:
        """A socket connected to the address by `deadline` (the name looked up on a thread of its own, waited for no
        longer), wrapped in TLS for https."""
        port = self.port or (443 if self.secure else 80)
        found = _resolve(self.host, port, deadline)
        error: Optional[OSError] = None
        for family, kind, protocol, _name, where in found:
            sock = socket.socket(family, kind, protocol)
            if not held.take(sock):
                sock.close()
                raise _Gone()
            try:
                sock.settimeout(max(0.05, deadline - time.monotonic()))
                sock.connect(where)
                if self.secure:
                    sock = ssl.create_default_context().wrap_socket(sock, server_hostname=self.host)
                    if not held.take(sock):
                        sock.close()
                        raise _Gone()
                return sock
            except OSError as failed:
                sock.close()
                if held.shut:
                    raise _Gone() from None
                error = failed
        raise error or OSError('no address')

    def _unreached(self, error: BaseException, shut: bool = False) -> ClientError:
        if self._over.is_set():
            return self.error or ConnectionLost(self._closed_words())
        late = shut or isinstance(error, (socket.timeout, TimeoutError))
        if late:
            reason = _('no answer in time')
        elif isinstance(error, ssl.SSLError):
            reason = getattr(error, 'reason', None) or error.__class__.__name__
        elif isinstance(error, socket.gaierror):
            reason = error.strerror or error.__class__.__name__
        elif isinstance(error, OSError):
            reason = error.strerror or error.__class__.__name__
        elif isinstance(error, http.client.InvalidURL):
            reason = _('the address holds a character an address cannot')  # never with the address
        elif isinstance(error, ValueError):
            reason = _('a header could not be sent')  # never with its value
        else:
            reason = error.__class__.__name__
        # Its own time limit is the request's, and either may see it first: both say so by the same error, by which a
        # server that never answers the probe is taken for an older one.
        made = client.RequestTimedOut if late else ClientError
        return made(_('The server {name} did not answer at {address}: {reason}.')
                    .format(name=self.name, address=self.address, reason=reason))

    def _let_go(self, request_id, held: '_Held'):
        if request_id is None:
            return
        with self._open_lock:
            if self._open.get(request_id) is held:
                del self._open[request_id]

    def _abandon(self, request_id):
        """A request given up: its stream is closed, which in the second form is its cancel; one not yet sent is not
        sent."""
        with self._open_lock:
            found = self._open.pop(request_id, None)
        if found is not None:
            found.shut_now()

    # A request's exchange, on its own thread.

    def _exchange(self, message: dict, deadline: float, seconds: float):
        request_id, method = message['id'], message['method']
        restarted = False
        while True:
            session = None if method == client.INITIALIZE else self.session
            try:
                held = self._post(message, deadline, session, request_id)
            except ClientError as error:
                self.requests.fail(request_id, error)
                return
            response = held.response
            try:
                if response.status == 404 and session is not None:
                    if restarted:
                        self.requests.fail(request_id, ClientError(_(
                            'The server {name} forgot its session again.').format(name=self.name)))
                    else:
                        restarted = True
                        if self._restart(session, deadline):
                            continue
                        self.requests.fail(request_id, ClientError(_(
                            'The server {name} forgot its session, and a new one could not be started.')
                            .format(name=self.name)))
                elif 200 <= response.status < 300:
                    if method == client.INITIALIZE:
                        self._take_session(response)
                    self._read_answer(message, held, deadline)
                else:
                    self.requests.fail(request_id, self._refusal(response, method, session))
            except ClientError as error:
                self.requests.fail(request_id, error)
            except (OSError, http.client.HTTPException):
                self.requests.fail(request_id, self._dropped(method))
            except Exception:
                log.exception('The answer of the server %s to %s could not be read', self.name, method)
                self.requests.fail(request_id, ClientError(self._not_taken(method)))
            finally:
                held.close()
                self._let_go(request_id, held)
            return

    def _take_session(self, response):
        given = response.getheader(SESSION)
        if given is not None and not SESSION_ID.fullmatch(given.strip()):
            self._note('the session id the server gave is not visible ASCII; it is not kept')
            given = None
        self.session = given.strip() if given is not None else None

    def _restart(self, sent: str, deadline: float) -> bool:
        """The server forgot the session `sent` (404): start a new one, unless another request already has. Whether
        there is one now."""
        with self._restart_lock:
            if self.session != sent:
                return True  # another request started one
            self.session = None
            self._note('the server forgot its session; starting a new one')
            try:
                self._initialize(deadline)
            except SignInNeeded:
                raise
            except ClientError as error:
                self._note(f'a new session could not be started: {error}')
                return False
            return True

    def _read_answer(self, message: dict, held: '_Held', deadline: float):
        request_id, method = message['id'], message['method']
        response = held.response
        kind = (response.getheader('Content-Type') or '').split(';')[0].strip().lower()
        if kind == JSON:
            data = _bounded(response, self.line_limit)
            if held.shut:
                raise socket.timeout('The answer did not come in time')
            if data is None:
                self.requests.fail(request_id, self._too_large())
                return
            self._deliver(request_id, data)
            if self.requests.fail(request_id, ClientError(self._not_taken(method))):
                self._note(f'the answer to {method} held no response to it')
        elif kind == EVENTS:
            self._stream(message, held, deadline)
        else:
            self.requests.fail(request_id, ClientError(self._not_taken(method)))
            kind = self._said(response.getheader('Content-Type')).split(';')[0].strip().lower()
            self._note(f'the answer to {method} was of the type {kind[:EXCERPT]!r}')

    def _stream(self, message: dict, held: '_Held', deadline: float):
        """Read a request's stream until its response; one that drops before it is taken up again in the first form
        when it gave an event id, at most `RESUMES_MOST` times in a row with no event between, else the request fails,
        saying so."""
        request_id, method = message['id'], message['method']
        idle = 0  # the resumes in a row that brought no event
        last_id: Optional[str] = None
        try:
            while True:
                response = held.response
                events = Events(lambda: response.read1(READ_BYTES), self.line_limit, last_id)
                came = False
                try:
                    for kind, data in events:
                        came = True
                        if kind != 'message':
                            self._note(f'an event of the type {self._said(kind)[:EXCERPT]!r} was ignored')
                            continue
                        self._deliver(request_id, data)
                        if not self.requests.waits(request_id):
                            return
                except (OSError, http.client.HTTPException):
                    pass  # dropped: as an end before the response
                finally:
                    for _number in range(events.skipped):
                        self._bad(None)
                came = came or events.last_id != last_id
                last_id = events.last_id
                if not self.requests.waits(request_id) or self._over.is_set():
                    return
                idle = 0 if came else idle + 1
                if self.modern or last_id is None or idle >= RESUMES_MOST:
                    self.requests.fail(request_id, self._dropped(method))
                    return
                until = self._until(request_id, deadline)
                wait = min((events.retry or 0) / 1000, RETRY_MOST_SECONDS, max(0.0, until - time.monotonic()))
                if self._stop.wait(wait) or time.monotonic() >= self._until(request_id, deadline):
                    return
                held.close()
                self._let_go(request_id, held)
                self._note(f'the stream of {method} dropped; taking it up again after the event '
                           f'{self._said(last_id)[:EXCERPT]!r}')
                try:
                    held = self._resume(request_id, last_id, self._until(request_id, deadline))
                except ClientError:
                    if self.requests.waits(request_id):
                        self.requests.fail(request_id, self._dropped(method))
                    return
                kind = (held.response.getheader('Content-Type') or '').split(';')[0].strip().lower()
                if held.response.status != 200 or kind != EVENTS:
                    self.requests.fail(request_id, self._dropped(method))
                    return
        finally:
            held.close()
            self._let_go(request_id, held)

    def _until(self, request_id, deadline: float) -> float:
        """A request's deadline, moved on by the time its server's questions have waited (`client._Asking`)."""
        with self._ask_lock:
            asking = self._askers.get(request_id)
        return deadline + (asking.waited() if asking is not None else 0.0)

    def _resume(self, request_id, last_id: str, deadline: float) -> '_Held':
        """Take a dropped stream up again by `deadline` (moved on already by the questions' time); while a question
        of the request waits, the new stream's time is held as the old one's was."""
        headers = dict(self._headers)
        headers.update({'Accept': EVENTS, LAST_EVENT: last_id})
        if self.revision in jsonrpc.FIRST_FORM:
            headers[VERSION] = self.revision
        if self.session is not None:
            headers[SESSION] = self.session
        held = self._open_one('GET', None, headers, deadline, request_id)
        with self._ask_lock:
            asking = self._askers.get(request_id)
        if asking is not None and asking.active:
            held.pause()
            if not asking.active:
                held.go_on()  # answered meanwhile: its `_go_on` may have come before the pause
        return held

    def _pause(self, request_id):
        with self._open_lock:
            held = self._open.get(request_id)
        if held is not None:
            held.pause()

    def _go_on(self, request_id):
        with self._open_lock:
            held = self._open.get(request_id)
        if held is not None:
            held.go_on()

    def _deliver(self, request_id, data: bytes):
        """A message read in a request's answer: an error with no id fails that request; any other goes to the
        protocol."""
        if not data.strip():
            return
        data = self._hidden(data)
        try:
            message = jsonrpc.parse(data)
        except EngineError:
            self._bad(data)
            return
        if message.kind == jsonrpc.RESPONSE and message.id is None and isinstance(message.error, dict):
            self.good_lines += 1
            self.requests.fail(request_id, RemoteError(message.error))
            return
        self._handle(message, data, request_id)

    # Refusals.

    def _refusal(self, response, method: str, session: Optional[str]) -> ClientError:
        """What a status other than 2xx means: a redirect, 401 and 403 in words; else the JSON-RPC error its body
        holds (one with none, of a probe, an older server's), and 404 at the address in words unless it is the second
        form's method not found."""
        status = response.status
        try:
            body = self._hidden(_bounded(response, REFUSAL_BYTES) or b'')
        except (OSError, http.client.HTTPException):
            body = b''
        if 300 <= status < 400:
            location = response.getheader('Location')
            # One that holds the token is not shown: in an address's parts the token may no longer be its own text.
            where = address(urljoin(self.url, location.strip())) if location and self._said(location) == location else '—'
            return ClientError(_('The server {name} redirected to {address} (HTTP {status}), and Tureen does not '
                                 'follow redirects.').format(name=self.name, address=where, status=status))
        if status == 401:
            if signs_in(self._said(response.getheader('WWW-Authenticate'))):
                return SignInNeeded(client.asks_you(self.name))
            return NotAuthorized(_('The server {name} refused the connection (HTTP 401): its token is missing or '
                                   'wrong.').format(name=self.name))
        if status == 403:
            more = self.signer.more(self._said(response.getheader('WWW-Authenticate'))) if self.signer is not None else None
            if more is not None:
                return more
            return NotAuthorized(_('The server {name} refused access (HTTP 403): its token is wrong or does not '
                                   'allow this.').format(name=self.name))
        error = _error_of(body)
        if status == 404 and method != client.DISCOVER and (error is None or error.get('code') != -32601):
            return ClientError(_('Nothing was found at the address {address} of the server {name} (HTTP 404).')
                               .format(address=self.address, name=self.name))
        if error is not None:
            return RemoteError(error)
        reason = self._said(response.reason)
        return RemoteError({'code': None, 'message': f'HTTP {status} {reason[:EXCERPT]}'.strip()})

    def _dropped(self, method: str) -> ClientError:
        if self._over.is_set():
            return self.error or ConnectionLost(self._closed_words())
        return StreamDropped(_('The answer of the server {name} to {method} dropped before it was complete.')
                             .format(name=self.name, method=method))

    def _too_large(self) -> ClientError:
        return ClientError(_('The server {name} sent an answer larger than {size} MiB; it was not taken.')
                           .format(name=self.name, size=f'{self.line_limit / (1024 * 1024):g}'))

    # Ending.

    def _finish(self, error: ClientError) -> None:
        """The one ending: every waiting request fails with `error`, every stream is closed, and the first form's
        session is ended (DELETE), at best, within `DELETE_SECONDS` in all."""
        with self._end_lock:
            if self._over.is_set():
                return None
            self.error = error
            self._over.set()
            try:
                waiting = self.requests.fail_all(error)
                self.incoming.cancel_all()
                with self._open_lock:
                    streams, self._open = list(self._open.values()), {}
                for held in streams:
                    held.shut_now()
                session, self.session = self.session, None
            finally:
                self._stop.set()
        if session is not None:
            self._delete(session)
        if self.log is not None:
            self.log.note(f'the connection to {self.address} ended; {waiting} calls were waiting: {error}')
            self.log.close()
        log.info('The connection to the server %s ended: %s', self.name, error)
        self._ended_now()
        return None

    def _delete(self, session: str):
        headers = dict(self._headers)
        headers[SESSION] = session
        if self.revision in jsonrpc.FIRST_FORM:
            headers[VERSION] = self.revision
        try:
            held = self._open_one('DELETE', None, headers, time.monotonic() + DELETE_SECONDS)
        except ClientError as failed:
            if self.log is not None:
                self.log.note(f'the session could not be ended: {failed}')
            return
        try:
            held.response.read(EXCERPT)
            if self.log is not None:
                self.log.note(f'the session was ended (HTTP {held.response.status})')
        except (OSError, http.client.HTTPException):
            pass
        finally:
            held.close()


class _Gone(Exception):
    """A request no longer waited for, or a connection ended, before its HTTP request was made."""


class _Held:
    """One HTTP request while it is open: its socket, shut by a timer at its deadline (so that a server that trickles
    is cut off there), or at once by `shut_now` (a cancel, the ending); a socket taken after it is shut is refused.
    Once the head of its answer is read, its socket blocks with no timeout of its own, so that a pause touches only
    the timer: a socket's timeout set from another thread while a read is under way can make that read end as if the
    stream had (CPython reads the timeout and the socket's blocking mode at separate moments)."""

    def __init__(self, deadline: float):
        self.connection: Optional[http.client.HTTPConnection] = None
        self.response: Any = None
        self.shut = False
        self._sock: Optional[socket.socket] = None
        self._lock = threading.Lock()
        self._deadline = deadline
        self._paused: Optional[float] = None  # the seconds that were left as its time stopped (a question waits)
        self._timer = self._timed(deadline - time.monotonic())

    def _timed(self, seconds: float) -> threading.Timer:
        timer = threading.Timer(max(0.0, seconds), self.shut_now)
        timer.daemon = True
        timer.start()
        return timer

    def pause(self):
        """Its time stops while a question of the server's waits for an answer: no timer."""
        with self._lock:
            if self.shut or self._paused is not None:
                return
            self._timer.cancel()
            self._paused = max(0.0, self._deadline - time.monotonic())

    def go_on(self):
        """Its time counts again, from what was left as it stopped."""
        with self._lock:
            if self.shut or self._paused is None:
                return
            left, self._paused = self._paused, None
            self._deadline = time.monotonic() + left
            self._timer = self._timed(left)

    def take(self, sock: socket.socket) -> bool:
        with self._lock:
            if self.shut:
                return False
            self._sock = sock
            return True

    def shut_now(self):
        with self._lock:
            self.shut = True
            sock = self._sock
        _shut(sock)

    def close(self):
        self._timer.cancel()
        if self.connection is not None:
            self.connection.close()
        with self._lock:
            sock = self._sock
        if sock is not None:
            sock.close()


def _lookup(host: str, port: int) -> list:
    return socket.getaddrinfo(host, port, type=socket.SOCK_STREAM)


def _resolve(host: str, port: int, deadline: float) -> list:
    """The addresses of `host`, looked up on a thread of its own and waited for until `deadline` (a lookup has no
    time limit of its own); socket.timeout past it."""
    found: dict = {}

    def look():
        try:
            found['addresses'] = _lookup(host, port)
        except OSError as error:
            found['error'] = error
    thread = threading.Thread(target=look, name='TureenMcpLookup', daemon=True)
    thread.start()
    thread.join(max(0.0, deadline - time.monotonic()))
    if thread.is_alive():
        raise socket.timeout('The name was not looked up in time')
    if 'error' in found:
        raise found['error']
    return found['addresses']


def _bounded(response, limit: int) -> Optional[bytes]:
    """A body read whole, in pieces, up to `limit` bytes; None when it holds more."""
    parts: list = []
    size = 0
    while True:
        piece = response.read(min(READ_BYTES, limit + 1 - size))
        if not piece:
            return b''.join(parts)
        parts.append(piece)
        size += len(piece)
        if size > limit:
            return None


def _error_of(body: bytes) -> Optional[dict]:
    """The JSON-RPC error an HTTP refusal's body holds, or None."""
    try:
        message = jsonrpc.parse(body) if body.strip() else None
    except EngineError:
        return None
    if message is None or message.kind != jsonrpc.RESPONSE or not isinstance(message.error, dict):
        return None
    return message.error


def _shut(sock: Optional[socket.socket]):
    """Shut a socket from another thread: a read on it ends at once."""
    if sock is not None:
        try:
            sock.shutdown(socket.SHUT_RDWR)
        except OSError:
            pass

