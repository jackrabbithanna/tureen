"""Tureen as a client of an outside MCP server (step 6): over stdio, the daemon starts the server's program and talks
JSON-RPC to it over its standard input and output, one message to a line (`jsonrpc`); over HTTP (`client_http`), it
reaches a server at an address. Headless, and no GLib.

The protocol is `BaseConnection`'s, whatever the transport: the handshake in both forms, requests in the connection's
form, the tool list, the server's own requests and notices, and a request's time limit and cancel (`stop`: the request
let go, and the server told where the form has a notice for it). A transport is a subclass: `Connection` for stdio,
`client_http.HttpConnection` for HTTP.

A `Connection` is one running server. It is started through `reaper.spawn`, never through a shell, with the row's
command, arguments and working folder, a command without a slash looked for in the `PATH` the server is given (the
daemon's own unless the row sets one, decision 7; one not found names it). Its environment is `PASSED` from the
daemon's own and then the row's values (C19), nothing else of the daemon's, so a server never sees a provider's key;
a value the row marks secret is read from the keyring, and a server whose secret cannot be read is not started.

**Contained** (step 7, WP-188): a server whose row has `contained` on runs in a sandbox of its own
(`tools.contain.server_arguments`): bubblewrap's arguments, then its program and arguments after `--`, started the same
way, its pipes passed through; with the row's `contained_network` off (WP-224), its sandbox has no network. It is
started so only where the daemon's start-up check for servers found the sandbox works (`sandbox`, which gives that
`tools.contain.Check`); elsewhere, and for a folder or a program the sandbox could not
show, it is not started at all and says why (it never starts uncontained). One that fails to start in the sandbox says
it was started there, and names the folders its program needs that the sandbox does not show (`StartFailed.folders`, by
`tools.contain`'s rule, never from what the server wrote); its log has bubblewrap's or its own words. Its ending is the same one signal, to
bubblewrap's PID, which takes the server and every child of its own with it (`--die-with-parent`, its PID namespace);
the kernel ends them a moment after, so what was left is looked at for `runner.SETTLE_SECONDS` before it is noted.

Its standard error goes to its log (`ServerLog`), one file for each server in the data folder, beside the daemon's
own log, bounded; never parsed, never shown to a model. A reader thread takes its standard output: a line over the
limit or one that is not JSON-RPC is counted (`bad_lines`) and noted in the log, and a server that sends only such
lines fails its start. From launch to the end of the handshake it has `start_seconds` (S23). Each request has a
time limit of its own. The server's own requests go to `requested` (`ping` alone answered, by default; sampling, and
roots where the server's switch is off, which Tureen then does not declare, refused as a method not found) and its
notifications to `noticed`; progress reaches the request that asked for it.

**A server's question** (WP-159). The client declares form elicitation alone (`CAPABILITIES`), never URL, in both
forms. A question belongs to the request that is running: a request made with `asked` (a `tools/call` of a run) has
its server's questions handed to that function, which waits for the answer and gives the `ElicitResult`. In the first
form a server's `elicitation/create` is given to the request whose stream carried it (HTTP), else to the one request
of the connection that takes questions (stdio); with none, or more than one, it is declined, and noted in the log. A
question that would open a web address is refused (invalid params). In the second form the call's `input_required`
result is answered by `asked` and the call sent again with `inputResponses` and the `requestState` it gave, at most
`ASKED_MOST` times. While a question waits its time is not counted against the request's own limit.

**A run's folders** (step 9, WP-232). Where the server's row has `roots` on, the client declares `roots` too, with
`listChanged` false (`capabilities`), in both forms, as the connection opens: a change of the switch reaches a server
at its next connection. A `roots/list` is tied to a request as a question is, and answered by that request's `roots`
(a `tools/call` of a run: what `tools.mcp` gives of the run's folders, often none); with no request to tie it to, or
more than one, it is answered with no folder. In the second form a request for roots among a result's input requests
is answered the same way, and the call sent again as for a question. `notifications/roots/list_changed` is never
sent: a run's folders are the run's for its whole life, and one connection serves every run. The log says how many
folders were told, never which. Where the switch is off nothing of this is: the request is refused as before.

**The handshake, in both forms** (2026-07-28, basic/transports/stdio, "Backward Compatibility"). The probe,
`server/discover` in the second form, has `PROBE_SECONDS` of the start's time: a `DiscoverResult`, or an error that
revision defines (`jsonrpc.DEFINED`: an unsupported revision names those the server has), makes the connection the
second form's, each request then carrying its revision, capabilities and client in `_meta` (`call`); any other error,
an answer with no list of `supportedVersions` (`{}`), or no answer in time, is an older server's, which is sent
`initialize` (revision `jsonrpc.LATEST`, any revision of `jsonrpc.FIRST_FORM` it answers with taken) and
`notifications/initialized`. The revision found is remembered with the server's entry (`remember`, C57) and used
without a probe for `FORM_SECONDS`: the first form's `initialize` sent at once, the second's first request sent as it
is. When the remembered form fails (`initialize` refused; the second form's first request refused or not answered) the
server is probed again, once, and the form found remembered.

**The tool list** (`tools`): `tools/list` read page by page, at most `PAGES_MOST` pages and `LIST_BYTES` of tools in
all, failing in words past either; each definition kept by its name with its `fingerprint` (`keep`), and read again
when it is no longer fresh: in the second form once the time-to-live its pages gave has passed (2026-07-28,
server/utilities/caching: a hint, checked when the list is needed, not a timer), in either once the server says its
list changed (`notifications/tools/list_changed`), which reads it again at once.

**What a server offers to read** (step 17, WP-366), asked for only where the server's row has `resources` on
(`reads_resources`) and its handshake declared `resources` (`capabilities`; a second-form connection opened by a
remembered form has had no handshake, and asks `server/discover` once first): the lists `resources` and
`resource_templates`, each kept as `Listed` and read again as the tools' list is, `notifications/resources/list_changed`
standing for both; and `read_resource`, one `resources/read`. A list past a most (`PAGES_MOST` pages, `RESOURCES_MOST` or
`TEMPLATES_MOST` entries, `OFFERED_BYTES`) is cut there, which `Listed.cut` says, and an entry Tureen cannot read is left
out and noted. Nothing is subscribed to, and nothing of this is declared: no capability of a client's covers it.

**Its prompts** (step 17, WP-368) follow its resources through all of this, under the same switch and the capability
`prompts`: the list `prompts` (`PROMPTS_MOST`), read again on `notifications/prompts/list_changed`, and `get_prompt`, one
`prompts/get`, whose messages hold at most `PROMPT_BYTES` of text. `complete` asks what an argument's value may be, only of
a server that declared `completions`.

A connection ends in one way (`close`, or the server going): every request still waiting fails with one error that
says why, and the process is ended by `reaper.end` (decision 4): its input closed, then SIGTERM, then SIGKILL, to its
one PID. A child of the server's own is never signalled; one left running is noted in the log, and the daemon, which
adopts orphans, reaps it when it ends. A server that crashed is not started again by itself: `Servers`, which the
daemon owns, starts it afresh at its next use, and ends every server side by side as the daemon stops. A running
server does not keep the daemon up (PM7). Over HTTP there is no process: see `client_http`.
"""
import hashlib
import json
import logging
import math
import os
import queue
import select
import threading
import time
from gettext import gettext as _
from typing import Any, Callable, NamedTuple, Optional

from .. import flatpak
from ..engine import reaper, wire
from ..tools import paths  # `tools.contain` and `tools.runner` are imported where used: they load GLib
from ..engine.errors import EngineError, InvalidParamsError, InvalidRequestError, MethodNotFoundError
from ..keys import CredentialError
from . import jsonrpc

log = logging.getLogger(__name__)

# What a server is given of the daemon's own environment (the official SDK's list), before its row's values.
PASSED = ('HOME', 'PATH', 'SHELL', 'TERM', 'USER', 'LOGNAME')
# A value the row keeps in the keyring (as `mcp_servers.SECRET`, which this headless module does not import).
SECRET = {'secret': True}
# The time limits when nobody gives one: a start (`mcp_client.start_seconds`) and a request (`call_seconds`).
START_SECONDS = 60.0
CALL_SECONDS = 300.0
# The longest line taken from a server, its newline included; a longer one is left out, counted and noted.
LINE_LIMIT = 16 * 1024 * 1024
READ_BYTES = 64 * 1024
# How often a reading thread looks whether its connection has ended, and whether the server's process has gone.
LOOK_SECONDS = 0.25
# How long a server that has gone is looked at for its exit status before its waiting calls fail.
STATUS_SECONDS = 0.5
# The server's requests being answered at once; one more is refused. The refusals waiting to be sent; one more
# request is dropped. How long an answer or a refusal may take to write, and a cancel.
INCOMING_MOST = 16
REFUSALS_MOST = 64
REPLY_SECONDS = 30.0
CANCEL_SECONDS = 1.0
# How often a request that may be cancelled looks whether it is.
STOP_LOOK_SECONDS = 0.05
# The log of one server: a file up to LOG_BYTES, then moved to `.1` (the one kept before it is dropped) and begun
# again, so at most twice that on disk. The lines of output that are not messages, noted up to NOTES_MOST each start.
LOG_FOLDER = 'mcp-logs'
LOG_BYTES = 1024 * 1024
NOTES_MOST = 100
EXCERPT = 200
CLIENT_NAME = 'tureen'
DISCOVER, INITIALIZE, LIST = 'server/discover', 'initialize', 'tools/list'
# What the client declares it answers: form questions (WP-159), and a run's folders to a server whose switch is on
# (`ROOTS_CAPABILITY`, WP-232), whose list it never announces as changed.
ELICIT = 'elicitation/create'
SAMPLING, ROOTS = 'sampling/createMessage', 'roots/list'
CAPABILITIES: dict = {'elicitation': {'form': {}}}
ROOTS_CAPABILITY: dict = {'roots': {'listChanged': False}}
INPUT_REQUIRED = 'input_required'
# The most times one call is answered and sent again in the second form.
ASKED_MOST = 16
INITIALIZED, LIST_CHANGED = 'notifications/initialized', 'notifications/tools/list_changed'
# How long the probe waits, within the start's own limit: an old server may say nothing to it at all.
PROBE_SECONDS = 5.0
# How long the form a server answered in is used without a probe (C57): 30 days.
FORM_SECONDS = 30 * 24 * 3600.0
# Reading the tool list: its time limit, the most pages taken, and the most bytes of tool definitions in all (each
# as compact JSON); past either, the list is not taken.
LIST_SECONDS = 60.0
PAGES_MOST = 100
LIST_BYTES = 4 * 1024 * 1024
# What a server offers to read (WP-366): its methods, the most of each list, the longest address, and the notice.
RESOURCES, TEMPLATES, READ = 'resources/list', 'resources/templates/list', 'resources/read'
RESOURCES_CHANGED = 'notifications/resources/list_changed'
RESOURCES_MOST, TEMPLATES_MOST = 2000, 200
OFFERED_BYTES = 1024 * 1024
ADDRESS_MOST = 2048
# Its prompts (WP-368): the most of their list, the longest name, and the most text one gives; and how long what an
# argument may be is waited for, and how many of its values are taken.
PROMPTS, GET_PROMPT, COMPLETION = 'prompts/list', 'prompts/get', 'completion/complete'
PROMPTS_CHANGED = 'notifications/prompts/list_changed'
PROMPTS_MOST, PROMPT_NAME_MOST = 500, 200
PROMPT_BYTES = 256 * 1024
ROLES = ('user', 'assistant')
COMPLETE_SECONDS = 5.0
VALUES_MOST = 20
# What a tool's fingerprint covers (decision 3): its name, its description, its input schema and its hints.
FINGERPRINTED = ('name', 'description', 'inputSchema', 'annotations')
# How a server is (`Servers.state`), besides off, which is its row's to say.
NOT_STARTED, STARTING, CONNECTED, FAILED = 'notStarted', 'starting', 'connected', 'failed'
# What only a stdio connection takes, of what the daemon gives each connection.
STDIO_OPTIONS = ('environ', 'ending', 'kill_seconds', 'sandbox')
COMPLETE = 'complete'


class ClientError(Exception):
    """A server could not be started or reached, or a request of it failed: the words say why."""


class StartFailed(ClientError):
    """The server did not start: not found, not run, a secret not read, or no handshake in time. `folders`: where it was
    to run in a sandbox, those its program needs and the sandbox does not show (`tools.contain.server_missing`)."""
    folders: list = []


class StartTimedOut(StartFailed):
    """The server did not finish starting within its time: what a run offers to try again with longer."""


class SignInNeeded(StartFailed):
    """The server is not used until a person signs in to it, for the first time or again: a start's failure or, once
    connected, a request's (`sign_in`, WP-357)."""


def asks_you(name: str) -> str:
    """What a server that asks for a sign-in fails with, and where it is made: only a person at the window makes one."""
    return _('The server {name} asks you to sign in.').format(name=name) + ' ' + where_to_sign_in()


def where_to_sign_in() -> str:
    return _('Sign in to it in Preferences, under MCP Servers.')


class NotOffered(ClientError):
    """The server is not asked for its resources or its prompts: its switch is off, or it declared none (WP-366)."""


class ConnectionLost(ClientError):
    """The connection ended, and every request waiting on it failed with this one error."""


class RequestTimedOut(ClientError):
    """The server did not answer a request within its time limit."""


class RequestCancelled(ClientError):
    """A request was cancelled by its caller (`stop`) before it was answered."""


class RemoteError(ClientError):
    """The server answered a request with an error: its own code, message and data."""

    def __init__(self, error: dict):
        super().__init__(str(error.get('message', '')))
        self.code = error.get('code')
        self.data = error.get('data')


def _settle_seconds() -> float:
    """How long a contained server's children are given to be gone (`tools.runner.SETTLE_SECONDS`)."""
    from ..tools.runner import SETTLE_SECONDS
    return SETTLE_SECONDS


def status_words(code: Optional[int]) -> str:
    if code is None:
        return _('did not end')
    if code is not None and code < 0:
        return _('signal {number}').format(number=-code)
    return _('exit status {code}').format(code=code)


def environment(server: dict, secrets, environ) -> dict:
    """What a server is given: `PASSED` from `environ`, then its row's values, a secret one read from `secrets` (a
    credential store, or None for no keyring). StartFailed for a secret that cannot be read."""
    made = {name: environ[name] for name in PASSED if name in environ}
    for name, value in server.get('environment', {}).items():
        if value == SECRET:
            try:
                if secrets is None:
                    raise CredentialError('No keyring')
                value = secrets.server_secret(server['id'], 'environment', name)
            except CredentialError:
                raise StartFailed(_('The keyring is locked or could not be reached, so the secret value {value} of '
                                    'the server {name} could not be read; the server was not started.')
                                  .format(value=name, name=server['name'])) from None
            if value is None:
                raise StartFailed(_('The secret value {value} of the server {name} is not in the keyring; the server '
                                    'was not started.').format(value=name, name=server['name']))
        made[name] = value
    return made


def secret_names(server: dict) -> set:
    """The names of the values a server's row marks secret, of those it is reached with: its headers over HTTP, its
    environment over stdio."""
    part = 'headers' if server.get('transport') == 'http' else 'environment'
    return {name for name, value in (server.get(part) or {}).items() if value == SECRET}


def _unreadable(entry: Any, address: str, seen: set) -> Optional[str]:
    """Why an entry of what a server offers is not taken; None to take it. The words name no address, which may hold a
    sign-in."""
    if not isinstance(entry, dict):
        return 'it is no object'
    given = entry.get(address)
    if not isinstance(given, str) or not given:
        return f'it has no {address}'
    if len(given) > ADDRESS_MOST:
        return f'its {address} is longer than {ADDRESS_MOST} characters'
    if not isinstance(entry.get('name'), str):
        return 'it has no name'
    return f'its {address} was given before' if given in seen else None


def _unreadable_prompt(entry: Any, address: str, seen: set) -> Optional[str]:
    """`_unreadable`, for a prompt, which is named by its `name` and has a list of arguments, each with a name of its own."""
    if not isinstance(entry, dict):
        return 'it is no object'
    given, arguments = entry.get(address), entry.get('arguments')
    if not isinstance(given, str) or not given:
        return f'it has no {address}'
    if len(given) > PROMPT_NAME_MOST:
        return f'its {address} is longer than {PROMPT_NAME_MOST} characters'
    if arguments is not None and not isinstance(arguments, list):
        return 'its arguments are no list'
    if not all(isinstance(each, dict) and isinstance(each.get('name'), str) and each['name'] for each in arguments or ()):
        return 'an argument of it has no name'
    return f'its {address} was given before' if given in seen else None


def _text_bytes(message: dict) -> int:
    """How much text a message of a prompt gives, a resource's in it and what names one included, as UTF-8."""
    content = message['content']
    given = [content.get(key) for key in ('text', 'uri', 'name', 'title')]
    given += [_object(content.get('resource')).get(key) for key in ('text', 'uri')]
    return sum(len(text.encode('utf-8', 'surrogatepass')) for text in given if isinstance(text, str))


class ServerLog:
    """One server's log: what it writes on its standard error, as it is, and Tureen's notes; mode 600, bounded
    (`LOG_BYTES`, one older file kept)."""

    def __init__(self, path: str, most: int = LOG_BYTES):
        self.path, self.most = path, most
        self._lock = threading.Lock()
        os.makedirs(os.path.dirname(path), 0o700, exist_ok=True)
        self._file = self._open()

    def _open(self):
        fd = os.open(self.path, os.O_WRONLY | os.O_CREAT | os.O_APPEND | os.O_CLOEXEC, 0o600)
        os.fchmod(fd, 0o600)
        return os.fdopen(fd, 'ab', buffering=0)

    def write(self, data: bytes):
        data = data[-self.most:]
        with self._lock:
            if self._file is None:
                return
            try:
                if self._file.tell() + len(data) > self.most:
                    self._file.close()
                    os.replace(self.path, self.path + '.1')
                    self._file = self._open()
                self._file.write(data)
            except OSError:
                log.warning('The log %s could not be written', self.path, exc_info=True)

    def note(self, text: str):
        self.write(f'[tureen {time.strftime("%Y-%m-%d %H:%M:%S")}] {text}\n'.encode('utf-8', 'replace'))

    def close(self):
        with self._lock:
            if self._file is not None:
                self._file.close()
                self._file = None


def log_path(folder: str, server_id: str) -> str:
    """Where a server's log is, in the daemon's data folder."""
    return os.path.join(folder, LOG_FOLDER, f'{server_id}.log')


def fingerprint(tool: dict) -> str:
    """What the user accepts of a tool (decision 3): the SHA-256 of its `FINGERPRINTED` fields as canonical JSON (keys
    sorted, no spaces, a field it lacks as null)."""
    picked = {key: tool.get(key) for key in FINGERPRINTED}
    text = json.dumps(picked, sort_keys=True, separators=(',', ':'), ensure_ascii=False)
    return hashlib.sha256(text.encode('utf-8', 'surrogatepass')).hexdigest()


def _object(value) -> dict:
    return value if isinstance(value, dict) else {}


def is_modern(revision: Optional[str]) -> bool:
    """Whether a revision is the second form's."""
    return revision in jsonrpc.MODERN


class _Asking:
    """A request's questions (`asked`): each answered by the function given, on the thread it came on; the time spent
    with at least one question waiting is kept, so that the request's own limit does not count it. Questions may wait
    at once: the transport holds the request's time from the first (`_pause`) until the last is answered (`_go_on`).
    `asked_any`: whether any question was put. `roots`, where given, says the request's folders (`told`)."""

    def __init__(self, asked: Optional[Callable[[Any], dict]], roots: Optional[Callable[[], list]] = None):
        self.asked = asked
        self.roots = roots
        self.held = 0.0
        self.asked_any = False
        self._since: Optional[float] = None
        self._active = 0
        self._lock = threading.Lock()
        # The request open while a question waits, whose transport holds its time meanwhile (`_pause`, `_go_on`).
        self.connection: Optional['BaseConnection'] = None
        self.request_id: Any = None

    def told(self) -> list:
        """The request's folders as `roots/list` gives them (WP-232): what `roots` says, none without it or where it
        fails."""
        if self.roots is None:
            return []
        try:
            found = self.roots()
        except Exception:
            log.exception('The folders of a call could not be told')
            return []
        return [dict(root) for root in found if isinstance(root, dict)] if isinstance(found, list) else []

    def ask(self, params: Any) -> dict:
        if self.asked is None:
            return {'action': 'decline'}
        with self._lock:
            self.asked_any = True
            self._active += 1
            if self._active == 1:
                self._since = time.monotonic()
                self._told('_pause')
        try:
            return self.asked(params)
        finally:
            with self._lock:
                self._active -= 1
                if self._active == 0:
                    if self._since is not None:
                        self.held += time.monotonic() - self._since
                    self._since = None
                    self._told('_go_on')

    def _told(self, what: str):
        """Tell the transport, with the lock held, so that a pause and the going on after it come in order."""
        connection, request_id = self.connection, self.request_id
        if connection is not None and request_id is not None:
            getattr(connection, what)(request_id)

    @property
    def active(self) -> bool:
        """Whether a question waits now."""
        with self._lock:
            return self._active > 0

    def waited(self) -> float:
        """The seconds spent waiting for answers so far, one under way included."""
        with self._lock:
            return self.held + (time.monotonic() - self._since if self._since is not None else 0.0)


class _Answer:
    """One request's answer, or the error it failed with, waited for."""

    def __init__(self) -> None:
        self.done = threading.Event()
        self.message: Optional[wire.Message] = None
        self.error: Optional[BaseException] = None

    def take(self, message: wire.Message):
        self.message = message
        self.done.set()

    def fail(self, error: BaseException):
        self.error = error
        self.done.set()

    def result(self) -> Any:
        if self.error is not None:
            raise self.error
        assert self.message is not None
        if self.message.error is not None:
            raise RemoteError(self.message.error if isinstance(self.message.error, dict) else {})
        return self.message.result


def _ping(method: str, params: dict) -> Any:
    """The server's requests a connection answers when nobody else does: `ping` alone."""
    if method == 'ping':
        return {}
    raise MethodNotFoundError(f'Method not found: {method}')


def _alive(pid: int) -> bool:
    try:
        with open(f'/proc/{pid}/stat', encoding='utf-8', errors='replace') as file:
            return file.read().rsplit(')', 1)[1].split()[0] not in ('Z', 'X')
    except (OSError, IndexError):
        return False


class Listed(NamedTuple):
    """One list of what a server offers, as last read: its entries as the server gave them, and whether it was cut at a
    most, more of it having been there."""
    entries: tuple
    cut: bool


class _Offered:
    """One list of what a server offers beside its tools, as a connection keeps it: `member` of the results of `method`,
    each entry named by its `address`, at most `most` of them, asked for where the server declared `capability`;
    `unreadable` says why an entry is not taken."""

    def __init__(self, method: str, member: str, address: str, most: int, capability: str = 'resources',
                 unreadable: Callable[[Any, str, set], Optional[str]] = _unreadable):
        self.method, self.member, self.address, self.most = method, member, address, most
        self.capability, self.unreadable = capability, unreadable
        self.lock = threading.Lock()
        self.rereads = threading.Semaphore(2)  # as the tools': one under way, and one waiting behind it
        self.found: Optional[Listed] = None
        self.fresh_until = 0.0
        self.changes = 0
        self.asked = False  # whether it has been asked for


class BaseConnection:
    """One outside MCP server, whatever carries its messages: the protocol (the handshake in either form, requests in
    the connection's form, the tool list, the server's own requests and notices) over a transport its subclass gives,
    stdio (`Connection`) or HTTP (`client_http.HttpConnection`). A transport starts the connection (`start`), sends one
    message (`_send`), hands each message it reads to `_take` or `_handle`, lets go of a request no longer waited for
    (`_abandon`), and ends (`_finish`)."""

    where = 'on standard output'  # where a server's messages are read, in the notes of its log

    def __init__(self, server: dict, folder: str, secrets=None, version: str = '',
                 start_seconds: float = START_SECONDS, line_limit: int = LINE_LIMIT,
                 requested: Optional[Callable[[str, dict], Any]] = None,
                 noticed: Optional[Callable[[str, Any], None]] = None,
                 keep: Optional[Callable[[str, dict], None]] = None,
                 remember: Optional[Callable[[str, str], None]] = None,
                 probe_seconds: float = PROBE_SECONDS):
        self.server, self.name, self.id = server, server['name'], server['id']
        self.folder, self.secrets, self.version = folder, secrets, version
        self.start_seconds, self.line_limit = start_seconds, line_limit
        self.requested = requested or _ping
        self.noticed = noticed
        self.keep, self.remember, self.probe_seconds = keep, remember, probe_seconds
        self.requests = jsonrpc.Requests()
        self.incoming = jsonrpc.Incoming()
        self.log: Optional[ServerLog] = None
        self.bad_lines = 0
        self.good_lines = 0
        self.result: Optional[dict] = None  # the handshake's: `initialize`'s or `server/discover`'s
        self.revision: Optional[str] = None  # the one agreed, of either form
        self.capabilities: dict = {}  # the server's, as its handshake gave them (`_declares`)
        self.probed = False  # whether this connection probed the server's form
        self._proven = False  # whether the form has been answered in on this connection
        self._form_lock = threading.Lock()
        self._tools: Optional[dict] = None  # name -> (definition, fingerprint), as last read
        self._fresh_until = 0.0  # `time.monotonic()` up to which that list is fresh
        self._tools_lock = threading.Lock()
        self._rereads = threading.Semaphore(2)  # a read again under way, and one waiting behind it
        self._changes = 0  # the server's notices that its list changed
        self._listed = False  # whether its list has been asked for
        self._resources = _Offered(RESOURCES, 'resources', 'uri', RESOURCES_MOST)
        self._templates = _Offered(TEMPLATES, 'resourceTemplates', 'uriTemplate', TEMPLATES_MOST)
        self._prompts = _Offered(PROMPTS, 'prompts', 'name', PROMPTS_MOST, 'prompts', _unreadable_prompt)
        self._declared_lock = threading.Lock()
        self.error: Optional[ClientError] = None
        self._noted = 0
        self._starting = False
        self._end_lock = threading.Lock()
        self._over = threading.Event()  # the ending has begun: nothing more is written
        self._stop = threading.Event()  # the ending is done: the reading threads stop
        self._threads: list = []
        self._refusals: queue.Queue = queue.Queue(REFUSALS_MOST)
        self.dropped = 0  # the server's requests dropped unanswered
        self.on_end: Optional[Callable[[], None]] = None  # told once the connection has ended, however it ended
        self._askers: dict = {}  # request id -> the _Asking its server's questions go to
        self._ask_lock = threading.Lock()

    def holds_secret(self, server: dict, text: str) -> bool:
        """Whether a text has in it a value that `server`, the row now, marks secret; yes as well where this connection does
        not keep those values, as one over stdio, whose environment is given to its process and not kept."""
        return bool(secret_names(server))

    def _ended_now(self):
        """Tell `on_end` that the connection ended."""
        if self.on_end is not None:
            try:
                self.on_end()
            except Exception:
                log.exception('The ending of the connection to the server %s could not be told', self.name)

    @property
    def alive(self) -> bool:
        raise NotImplementedError

    def start(self) -> 'BaseConnection':
        raise NotImplementedError

    def _send(self, message: dict, deadline: float, seconds: float):
        """Send one message by `deadline` (`seconds` from its call), or raise the ClientError that says why not."""
        raise NotImplementedError

    def _abandon(self, request_id):
        """A request is no longer waited for (its time ran out, or it was cancelled): over stdio, nothing to do."""

    def _pause(self, request_id):
        """A question of a request's waits for its answer: the transport stops counting the request's time (over
        HTTP, its stream's); over stdio, nothing to do."""

    def _go_on(self, request_id):
        """The question was answered: the request's time counts again, from where it was."""

    def _finish(self, error: ClientError) -> Optional[reaper.Ended]:
        raise NotImplementedError

    def _left_out(self, tool: dict) -> Optional[str]:
        """Why a tool of the list is not taken, by the transport's own rules; None to take it."""
        return None

    def _handshake(self, deadline: float):
        """The first exchange in the form remembered, or found by a probe (see the module)."""
        try:
            remembered = self._remembered()
            if remembered is None:
                self._probe(deadline)
            elif is_modern(remembered):
                self.revision = remembered  # nothing to open: its first request proves it (`call`)
            else:
                try:
                    self._initialize(deadline)
                except RemoteError:
                    self._probe(deadline)
        except RequestTimedOut:
            if self.bad_lines and not self.good_lines:
                raise StartTimedOut(_('The server {name} wrote only lines that are not JSON-RPC messages, and did '
                                      'not finish starting within {seconds} seconds.')
                                    .format(name=self.name, seconds=f'{self.start_seconds:g}')) from None
            raise StartTimedOut(_('The server {name} did not finish starting within {seconds} seconds.')
                                .format(name=self.name, seconds=f'{self.start_seconds:g}')) from None
        except RemoteError as error:
            raise StartFailed(self._refused_words(error)) from None

    def _refused_words(self, error: 'RemoteError') -> str:
        return _('The server {name} refused to start the connection: {message}').format(name=self.name,
                                                                                         message=error)

    def _remembered(self) -> Optional[str]:
        """The revision remembered with the server's entry, while it is to be used without a probe."""
        revision, at = self.server.get('protocol_form'), self.server.get('protocol_probed_at')
        if revision not in jsonrpc.SUPPORTED or not isinstance(at, (int, float)):
            return None
        return revision if 0 <= time.time() - at < FORM_SECONDS else None

    def _probe(self, deadline: float):
        """Ask `server/discover` in the second form (basic/transports/stdio, "Backward Compatibility"), and take the
        form its answer says; the revision found is remembered."""
        self.probed = True
        seconds = max(0.0, min(self.probe_seconds, deadline - time.monotonic()))
        versions: Any = None
        try:
            result = self.request(DISCOVER, self._meta(None, jsonrpc.MODERN[0]), seconds, cancel=False)
        except RemoteError as error:
            if error.code not in jsonrpc.DEFINED:
                self._initialize(deadline)  # an older server's error
                return self._remember()
            if error.code != jsonrpc.UnsupportedProtocolVersionError.code:
                raise
            versions = error.data.get('supported') if isinstance(error.data, dict) else None
        except RequestTimedOut:
            self._initialize(deadline)  # an older server that does not answer what it does not know
            return self._remember()
        else:
            if not isinstance(result, dict):
                raise StartFailed(self._not_taken(DISCOVER))
            if not isinstance(result.get('supportedVersions'), list):
                self._initialize(deadline)  # an older server that answers what it does not know with `{}`
                return self._remember()
            versions = result.get('supportedVersions')
            self.result = result
            self.capabilities = _object(result.get('capabilities'))
        versions = [version for version in versions if isinstance(version, str)] if isinstance(versions, list) else []
        chosen = next((version for version in jsonrpc.MODERN if version in versions), None)
        if chosen is not None:
            self.revision, self._proven = chosen, True
        elif any(version in jsonrpc.FIRST_FORM for version in versions):
            self._initialize(deadline)
        else:
            raise StartFailed(_('The server {name} speaks only protocol revisions Tureen does not: {revisions}.')
                              .format(name=self.name, revisions=', '.join(versions) or '—'))
        self._remember()

    def _initialize(self, deadline: float):
        """The first form's opening: `initialize`, then `notifications/initialized`."""
        params = {'protocolVersion': jsonrpc.LATEST, 'capabilities': self.declared(), 'clientInfo': self._client()}
        result = self.request(INITIALIZE, params, max(0.0, deadline - time.monotonic()), cancel=False)
        revision = result.get('protocolVersion') if isinstance(result, dict) else None
        if revision not in jsonrpc.FIRST_FORM:
            raise StartFailed(_('The server {name} answered with the protocol revision {revision}, which Tureen does '
                                'not speak.').format(name=self.name, revision=revision))
        self.result, self.revision, self._proven = result, revision, True
        self.capabilities = _object(result.get('capabilities'))
        self.notify(INITIALIZED, seconds=max(0.0, deadline - time.monotonic()))

    def _remember(self):
        if self.remember is None or self.revision is None:
            return
        try:
            self.remember(self.id, self.revision)
        except Exception:
            log.exception('The protocol form of the server %s could not be remembered', self.name)

    def _client(self) -> dict:
        return {'name': CLIENT_NAME, 'version': self.version or '0'}

    @property
    def tells_roots(self) -> bool:
        """Whether this server is told a run's folders (WP-232): its row's switch, as the connection was made."""
        return self.server.get('roots') is True

    def declared(self) -> dict:
        """What the client declares to this server, in either form: form questions, and roots where it is told them."""
        return dict(CAPABILITIES, **ROOTS_CAPABILITY) if self.tells_roots else CAPABILITIES

    def _meta(self, params: Any, revision: str) -> dict:
        """A second-form request's params: its own, and in `_meta` its revision, what it answers, and the client."""
        made = dict(params or {})
        made['_meta'] = dict(made.get('_meta') or {}, **{jsonrpc.META_VERSION: revision,
                                                        jsonrpc.META_CAPABILITIES: self.declared(),
                                                        jsonrpc.META_CLIENT: self._client()})
        return made

    def _not_taken(self, method: str) -> str:
        return _('The server {name} answered {method} with a result Tureen does not take.').format(name=self.name,
                                                                                                   method=method)

    # Requests in the connection's form.

    @property
    def modern(self) -> bool:
        return is_modern(self.revision)

    def call(self, method: str, params: Any = None, seconds: float = CALL_SECONDS,
             progress: Optional[Callable[[dict], None]] = None, cancel: bool = True,
             stop: Optional[threading.Event] = None, asked: Optional[Callable[[Any], dict]] = None,
             roots: Optional[Callable[[], list]] = None) -> dict:
        """A request in the connection's form (`request`): in the second, with its `_meta`, and its result one that
        is complete. A form remembered and not yet answered in that fails here is probed again, once; a request
        refused by an older server is then sent again in the first form. With `asked`, the server's questions while
        it runs are answered by it; with `roots`, its requests for roots (see the module)."""
        asking = _Asking(asked, roots) if asked is not None or roots is not None else None
        if not self.modern:
            result = self.request(method, params, seconds, progress, cancel, stop, asking)
            if not isinstance(result, dict):
                raise ClientError(self._not_taken(method))
            return result
        assert self.revision is not None
        began = time.monotonic()
        try:
            result = self.request(method, self._meta(params, self.revision), seconds, progress, cancel, stop)
        except (RemoteError, RequestTimedOut):
            if self._proven or not self._probe_again():
                raise
            return self.call(method, params, seconds, progress, cancel, stop, asked, roots)
        self._proven = True
        for _round in range(ASKED_MOST):
            if not (asking is not None and isinstance(result, dict) and result.get('resultType') == INPUT_REQUIRED):
                break
            again = self._answered(method, params, result, asking)
            left = seconds - (time.monotonic() - began - asking.waited())
            result = self.request(method, self._meta(again, self.revision), max(0.0, left), progress, cancel, stop)
        if not isinstance(result, dict) or result.get('resultType', COMPLETE) != COMPLETE:
            raise ClientError(self._not_taken(method))
        return result

    def _answered(self, method: str, params: Any, result: dict, asking: _Asking) -> dict:
        """The second form's `input_required` result answered (2026-07-28, basic/patterns/mrtr): each input request
        put to `asking` (a request for roots answered by it, where this server is told them), and the request's params
        again with `inputResponses` and the `requestState` it gave. ClientError for anything else, or a result that is
        not one."""
        requests, state = result.get('inputRequests'), result.get('requestState')
        if requests is None and state is None or requests is not None and not isinstance(requests, dict) \
                or state is not None and not isinstance(state, str):
            raise ClientError(self._not_taken(method))
        responses: dict = {}
        for key, item in (requests or {}).items():
            if isinstance(item, dict) and item.get('method') == ROOTS and self.tells_roots:
                responses[key] = {'roots': self._told(asking)}
                continue
            if not isinstance(item, dict) or item.get('method') != ELICIT:
                raise ClientError(self._unanswered(item.get('method') if isinstance(item, dict) else None))
            given = item.get('params')
            if isinstance(given, dict) and given.get('mode', 'form') != 'form':
                self._note('a question that would open a web address was declined')
                responses[key] = {'action': 'decline'}
                continue
            responses[key] = asking.ask(given)
        again = {key: value for key, value in dict(params or {}).items() if key not in ('inputResponses',
                                                                                         'requestState')}
        if responses:
            again['inputResponses'] = responses
        if state is not None:
            again['requestState'] = state
        return again

    def _unanswered(self, method: Any) -> str:
        """Why a call ended whose server asked, in the second form, for something other than a form question."""
        if method == SAMPLING:
            return _('The server {name} asked Tureen to have a model write something for it during the call '
                     '(sampling), which Tureen does not do, so the call was ended.').format(name=self.name)
        if method == ROOTS:
            return _('The server {name} asked which folders Tureen shares with it during the call (roots), which '
                     'Tureen does not say, so the call was ended.').format(name=self.name)
        return _('The server {name} asked for {method} during the call; Tureen answers only questions with a form '
                 'there, so the call was ended.').format(
                     name=self.name, method=str(method)[:EXCERPT] if isinstance(method, str) else _('something unnamed'))

    def _probe_again(self) -> bool:
        """The remembered second form failed: probe once, and remember what is found. Whether it is now the first."""
        with self._form_lock:
            if not self._proven:
                if self.log is not None:
                    self.log.note('the remembered protocol form failed; probing again')
                try:
                    self._probe(time.monotonic() + self.start_seconds)
                except RemoteError as error:
                    raise ClientError(self._refused_words(error)) from None
                except RequestTimedOut:
                    raise StartFailed(_('The server {name} did not finish starting within {seconds} seconds.')
                                      .format(name=self.name, seconds=f'{self.start_seconds:g}')) from None
            return not self.modern

    # The tool list.

    def tools(self, seconds: float = LIST_SECONDS) -> dict:
        """The server's tools by name, each its definition as the server gave it: as last read while that is fresh,
        else read again, and kept (`keep`) with each one's fingerprint. ClientError, in words, for a list over
        `PAGES_MOST` pages or `LIST_BYTES`, or one Tureen cannot read."""
        self._listed = True
        with self._tools_lock:
            if self._tools is None or time.monotonic() >= self._fresh_until:
                changes = self._changes
                self._tools, self._fresh_until = self._read_tools(seconds)
                if self._changes != changes:
                    self._fresh_until = 0.0  # it changed while it was read: read again when next needed
                if self.keep is not None:
                    self.keep(self.id, dict(self._tools))
            return {name: definition for name, (definition, _print) in self._tools.items()}

    def _read_tools(self, seconds: float) -> tuple:
        deadline = time.monotonic() + seconds
        found: dict = {}
        size = 0
        fresh = math.inf  # in the first form, until the server says its list changed
        cursor: Optional[str] = None
        for _page in range(PAGES_MOST):
            result = self.call(LIST, {} if cursor is None else {'cursor': cursor},
                               max(0.0, deadline - time.monotonic()))
            listed, cursor = result.get('tools'), result.get('nextCursor')
            if not isinstance(listed, list) or cursor is not None and not isinstance(cursor, str):
                raise ClientError(self._not_taken(LIST))
            for tool in listed:
                size += len(json.dumps(tool, separators=(',', ':'), ensure_ascii=False).encode('utf-8',
                                                                                             'surrogatepass'))
                if size > LIST_BYTES:
                    raise ClientError(_('The tool list of the server {name} is larger than {size} KiB; it was not '
                                        'taken.').format(name=self.name, size=LIST_BYTES // 1024))
                name = tool.get('name') if isinstance(tool, dict) else None
                if not isinstance(name, str) or not name or name in found:
                    self._note(f'a tool of the list was left out, unnamed or named twice: {str(tool)[:EXCERPT]!r}')
                    continue
                why = self._left_out(tool)
                if why is not None:
                    log.warning('The tool %r of the server %s was left out: %s', name[:EXCERPT], self.name, why)
                    self._note(f'the tool {name[:EXCERPT]!r} was left out: {why}')
                    continue
                found[name] = (tool, fingerprint(tool))
            if self.modern:
                # 2026-07-28, server/utilities/caching: fresh for ttlMs from each page's receipt; one absent or
                # below 0 is 0.
                ttl = result.get('ttlMs')
                ttl = ttl if isinstance(ttl, (int, float)) and not isinstance(ttl, bool) and ttl > 0 else 0
                fresh = min(fresh, time.monotonic() + ttl / 1000)
            if cursor is None:
                return found, fresh
        raise ClientError(_('The tool list of the server {name} has more than {count} pages; it was not taken.')
                          .format(name=self.name, count=PAGES_MOST))

    def _list_changed(self):
        """The server's list changed: what was read is stale, and is read again now, on a thread of its own, when
        it has been asked for before; a notice while a read is under way reads again after it."""
        self._changes += 1
        self._fresh_until = 0.0
        if not self._listed or not self._rereads.acquire(blocking=False):
            return
        threading.Thread(target=self._read_again, name=f'TureenMcp-{self.name}-tools', daemon=True).start()

    def _read_again(self):
        try:
            if self.alive:
                self.tools()
        except ClientError as error:
            log.warning('The tool list of the server %s could not be read again: %s', self.name, error)
        except Exception:
            log.exception('The tool list of the server %s could not be read again', self.name)
        finally:
            self._rereads.release()

    # What it offers to read.

    @property
    def reads_resources(self) -> bool:
        """Whether this server may be asked for its resources and prompts (WP-366): its row's switch, as the connection
        was made."""
        return self.server.get('resources') is True

    def _declares(self, capability: str, seconds: float, stop: Optional[threading.Event] = None) -> bool:
        """Whether the server's handshake declared `capability`. A connection opened in the second form as remembered had
        none: `server/discover` is asked once, and its answer kept as the probe's is."""
        with self._declared_lock:
            if self.modern and self.result is None:
                try:
                    result = self.call(DISCOVER, None, seconds, stop=stop)
                except (RemoteError, RequestTimedOut):
                    if self.result is None:  # not found meanwhile by a new probe either (`_probe_again`)
                        raise
                else:
                    self.result, self.capabilities = result, _object(result.get('capabilities'))
            return isinstance(self.capabilities.get(capability), dict)

    def _asks(self, capability: str, seconds: float, stop: Optional[threading.Event] = None) -> None:
        """NotOffered, in words, unless the server may be asked for its `resources` or `prompts` and declared that it has
        them: before each request of one, so that none is sent to any other."""
        if not self.reads_resources:
            raise NotOffered(_('The switch Resources and Prompts of the server {name} is off.').format(name=self.name))
        if not self._declares(capability, seconds, stop):
            words = _('The server {name} offers no prompts.') if capability == 'prompts' else \
                _('The server {name} offers no resources.')
            raise NotOffered(words.format(name=self.name))

    def resources(self, seconds: float = LIST_SECONDS, stop: Optional[threading.Event] = None) -> Listed:
        """The server's resources, each entry as it gave it: as last read while that is fresh, else read again.
        NotOffered where it may not be asked or has none; ClientError, in words, for a list that cannot be read."""
        return self._offers(self._resources, seconds, stop)

    def resource_templates(self, seconds: float = LIST_SECONDS, stop: Optional[threading.Event] = None) -> Listed:
        """The server's templates of resources, as `resources`; none for a server that has no such list."""
        return self._offers(self._templates, seconds, stop)

    def read_resource(self, uri: str, seconds: float = CALL_SECONDS, stop: Optional[threading.Event] = None) -> list:
        """One `resources/read` of `uri`: its `contents`, each an object as the server gave it. `stop` lets it go as a
        call's does. Its answer is held to what one message may be (`line_limit`), as a tool's result is. Whether the
        server gave `uri` is the caller's to have checked."""
        deadline = time.monotonic() + seconds
        self._asks('resources', seconds, stop)
        found = self.call(READ, {'uri': uri}, max(0.0, deadline - time.monotonic()), stop=stop).get('contents')
        if not isinstance(found, list) or not all(isinstance(part, dict) for part in found):
            raise ClientError(self._not_taken(READ))
        return found

    def prompts(self, seconds: float = LIST_SECONDS, stop: Optional[threading.Event] = None) -> Listed:
        """The server's prompts, as `resources`."""
        return self._offers(self._prompts, seconds, stop)

    def get_prompt(self, name: str, arguments: dict, seconds: float = CALL_SECONDS,
                   stop: Optional[threading.Event] = None) -> list:
        """One `prompts/get` with `arguments`, each a text: its `messages`, each with its `role` and its `content` as the
        server gave it. ClientError, in words, for one that gives more than `PROMPT_BYTES` of text."""
        deadline = time.monotonic() + seconds
        self._asks('prompts', seconds, stop)
        found = self.call(GET_PROMPT, {'name': name, **({'arguments': arguments} if arguments else {})},
                          max(0.0, deadline - time.monotonic()), stop=stop).get('messages')
        if not isinstance(found, list) or not all(
                isinstance(each, dict) and each.get('role') in ROLES and isinstance(each.get('content'), dict)
                for each in found):
            raise ClientError(self._not_taken(GET_PROMPT))
        if sum(map(_text_bytes, found)) > PROMPT_BYTES:
            raise ClientError(_('The prompt {prompt} of the server {name} gives more than {size} KiB of text; it was not '
                                'taken.').format(prompt=name, name=self.name, size=PROMPT_BYTES // 1024))
        return found

    def complete(self, prompt: str, argument: str, value: str, seconds: float = COMPLETE_SECONDS,
                 stop: Optional[threading.Event] = None) -> list:
        """What the server suggests for an argument of a prompt whose value so far is `value`, `VALUES_MOST` at most; none
        of a server that did not declare `completions`, which is not asked."""
        deadline = time.monotonic() + seconds
        if not self.reads_resources or not self._declares('completions', seconds, stop):
            return []
        found = _object(self.call(COMPLETION, {'ref': {'type': 'ref/prompt', 'name': prompt},
                                               'argument': {'name': argument, 'value': value}},
                                  max(0.0, deadline - time.monotonic()), stop=stop).get('completion')).get('values')
        return [each for each in found if isinstance(each, str)][:VALUES_MOST] if isinstance(found, list) else []

    def _offers(self, kept: _Offered, seconds: float, stop: Optional[threading.Event] = None) -> Listed:
        deadline = time.monotonic() + seconds
        self._asks(kept.capability, seconds, stop)
        kept.asked = True
        with kept.lock:
            if kept.found is None or time.monotonic() >= kept.fresh_until:
                changes = kept.changes
                kept.found, kept.fresh_until = self._read_offered(kept, deadline, stop)
                if kept.changes != changes:
                    kept.fresh_until = 0.0  # it changed while it was read: read again when next needed
            return kept.found

    def _read_offered(self, kept: _Offered, deadline: float, stop: Optional[threading.Event]) -> tuple:
        """(The list read page by page and cut at its mosts, until when it is fresh), as `_read_tools`."""
        entries: list = []
        seen: set = set()
        size = 0
        fresh = math.inf
        cursor: Optional[str] = None
        for _page in range(PAGES_MOST):
            try:
                result = self.call(kept.method, {} if cursor is None else {'cursor': cursor},
                                   max(0.0, deadline - time.monotonic()), stop=stop)
            except RemoteError as error:
                if kept is self._templates and error.code == MethodNotFoundError.code:
                    return Listed((), False), math.inf  # a server of resources that has no templates
                raise
            listed, cursor = result.get(kept.member), result.get('nextCursor')
            if not isinstance(listed, list) or cursor is not None and not isinstance(cursor, str):
                raise ClientError(self._not_taken(kept.method))
            if self.modern:
                ttl = result.get('ttlMs')
                ttl = ttl if isinstance(ttl, (int, float)) and not isinstance(ttl, bool) and ttl > 0 else 0
                fresh = min(fresh, time.monotonic() + ttl / 1000)
            for entry in listed:
                size += len(json.dumps(entry, separators=(',', ':'), ensure_ascii=False).encode('utf-8',
                                                                                              'surrogatepass'))
                if size > OFFERED_BYTES or len(entries) >= kept.most:
                    return self._cut(kept, entries), fresh
                why = kept.unreadable(entry, kept.address, seen)
                if why is not None:
                    self._note(f'an entry of {kept.method} was left out: {why}')
                    continue
                seen.add(entry[kept.address])
                entries.append(entry)
            if cursor is None:
                return Listed(tuple(entries), False), fresh
        return self._cut(kept, entries), fresh

    def _cut(self, kept: _Offered, entries: list) -> Listed:
        self._note(f'the answer to {kept.method} was cut at {len(entries)} entries')
        return Listed(tuple(entries), True)

    def _offers_changed(self, *lists: _Offered):
        """The server's resources (the notice speaks of both lists) or its prompts changed: as `_list_changed`."""
        for kept in lists:
            kept.changes += 1
            kept.fresh_until = 0.0
            if kept.asked and self.reads_resources and kept.rereads.acquire(blocking=False):
                threading.Thread(target=self._offers_again, args=(kept,), name=f'TureenMcp-{self.name}-offers',
                                 daemon=True).start()

    def _offers_again(self, kept: _Offered):
        try:
            if self.alive:
                self._offers(kept, LIST_SECONDS)
        except ClientError as error:
            log.warning('The answer to %s of the server %s could not be read again: %s', kept.method, self.name, error)
        except Exception:
            log.exception('The answer to %s of the server %s could not be read again', kept.method, self.name)
        finally:
            kept.rereads.release()

    # Writing.

    def request(self, method: str, params: Any = None, seconds: float = CALL_SECONDS,
                progress: Optional[Callable[[dict], None]] = None, cancel: bool = True,
                stop: Optional[threading.Event] = None, asking: Optional[_Asking] = None) -> Any:
        """Send a request and wait `seconds` for its answer: its result, or RemoteError, RequestTimedOut,
        RequestCancelled once `stop` is set, or the error the connection ended with. A request given up is let go by
        the transport (`_abandon`: over HTTP its stream is closed) and, with `cancel`, the server is told so where the
        form has a notice for it. The time limit holds from the call, a write of another's that is stuck included;
        the time its questions waited (`asking`) is not counted."""
        answer = _Answer()
        message = self.requests.make(method, params, answer.take, answer.fail, progress)
        deadline = time.monotonic() + seconds
        if asking is not None:
            asking.connection, asking.request_id = self, message['id']
            with self._ask_lock:
                self._askers[message['id']] = asking
        try:
            return self._requested(method, message, answer, deadline, seconds, cancel, stop, asking)
        finally:
            if asking is not None:
                with self._ask_lock:
                    self._askers.pop(message['id'], None)

    def _requested(self, method: str, message: dict, answer: '_Answer', deadline: float, seconds: float,
                   cancel: bool, stop: Optional[threading.Event], asking: Optional[_Asking]) -> Any:
        try:
            self._send(message, deadline, seconds)
        except ClientError:
            self.requests.cancel(message['id'])
            raise
        if not self._wait(answer, deadline, stop, asking):
            stopped = stop is not None and stop.is_set()
            told = self.requests.cancel(message['id'], 'cancelled' if stopped else 'timed out')
            self._abandon(message['id'])
            if told is not None and cancel:
                try:
                    self._send(told, time.monotonic() + CANCEL_SECONDS, CANCEL_SECONDS)
                except ClientError:
                    pass
            if told is None:
                answer.done.wait(LOOK_SECONDS * 4)  # it was answered, or failed, at the last moment
            elif stopped:
                raise RequestCancelled(_('The request {method} to the server {name} was cancelled.')
                                       .format(method=method, name=self.name))
            else:
                raise self._timed_out(method, seconds)
        return answer.result()

    @staticmethod
    def _wait(answer: _Answer, deadline: float, stop: Optional[threading.Event],
              asking: Optional[_Asking] = None) -> bool:
        """Whether the answer came by `deadline` (moved on by the time its questions waited), and before `stop` was
        set."""
        while True:
            left = deadline + (asking.waited() if asking is not None else 0.0) - time.monotonic()
            if stop is None and asking is None:
                return answer.done.wait(max(0.0, left))
            if answer.done.wait(max(0.0, min(left, STOP_LOOK_SECONDS))):
                return True
            if stop is not None and stop.is_set() or left <= 0:
                return False

    def notify(self, method: str, params: Any = None, seconds: float = CALL_SECONDS):
        self._send(jsonrpc.notification(method, params), time.monotonic() + seconds, seconds)

    def _timed_out(self, method: str, seconds: float) -> RequestTimedOut:
        return RequestTimedOut(_('The server {name} did not answer {method} within {seconds} seconds.')
                               .format(name=self.name, method=method, seconds=f'{seconds:g}'))

    def _take(self, line: bytes):
        if not line.strip():
            return
        try:
            message = jsonrpc.parse(line)
        except EngineError:
            self._bad(line)
            return
        self._handle(message, line)

    def _handle(self, message: wire.Message, line: bytes, related=None):
        """One message the server sent, as read (`line`, for a note); `related`, the request whose stream carried
        it, where the transport knows it."""
        self.good_lines += 1
        if message.kind == jsonrpc.RESPONSE:
            if message.id is None or not self.requests.answered(message):
                self._note(f'a response to no request waiting: {line[:EXCERPT]!r}')
        elif message.kind == jsonrpc.REQUEST:
            self._incoming(message, related)
        elif message.method == jsonrpc.PROGRESS:
            self.requests.progressed(message.params)
        elif message.method == jsonrpc.CANCELLED:
            self.incoming.cancel(message.params)
        else:
            if message.method == LIST_CHANGED:
                self._list_changed()
            elif message.method == RESOURCES_CHANGED:
                self._offers_changed(self._resources, self._templates)
            elif message.method == PROMPTS_CHANGED:
                self._offers_changed(self._prompts)
            self._noticed(message)

    def _noticed(self, message: wire.Message):
        if self.noticed is not None:
            try:
                self.noticed(message.method or '', message.params)
            except Exception:
                log.exception('A notice of the server %s could not be taken', self.name)

    def _bad(self, line: Optional[bytes]):
        self.bad_lines += 1
        if self.bad_lines == 1:
            log.warning('The server %s writes lines that are not JSON-RPC messages; see its log', self.name)
        if line is None:
            self._note(f'a line over the limit of {self.line_limit} bytes {self.where} was left out')
        else:
            self._note(f'a line {self.where} is not a JSON-RPC message: {line[:EXCERPT]!r}')

    def _note(self, text: str):
        if self.log is None or self._noted > NOTES_MOST:
            return
        self._noted += 1
        self.log.note(text if self._noted <= NOTES_MOST else 'further such lines are not noted')

    def _incoming(self, message: wire.Message, related=None):
        """A request of the server's: answered on a thread of its own, at most INCOMING_MOST at once. One past
        them, or with an id in use, is refused through the one thread that sends refusals (`_refuse`); past
        REFUSALS_MOST refusals waiting to be sent, a request is dropped unanswered, and that is noted."""
        if len(self.incoming) >= INCOMING_MOST or not self.incoming.begin(message.id, lambda: None):
            refused = InvalidRequestError('Too many requests at once, or one whose id is in use')
            try:
                self._refusals.put_nowait(jsonrpc.error_response(message.id, refused))
            except queue.Full:
                self.dropped += 1
                if self.dropped == 1:
                    log.warning('The server %s sends requests faster than they are refused; some are dropped',
                                self.name)
                self._note(f'a request of the server, {message.method}, was dropped unanswered')
            return
        threading.Thread(target=self._answer, args=(message, related), name=f'TureenMcp-{self.name}-asked',
                         daemon=True).start()

    def _refuse(self):
        while not self._stop.is_set():
            try:
                reply = self._refusals.get(timeout=LOOK_SECONDS)
            except queue.Empty:
                continue
            self._reply(reply)

    def _answer(self, message: wire.Message, related=None):
        try:
            params = jsonrpc.params_of(message)
            if message.method == ELICIT:
                reply = jsonrpc.response(message.id, self._elicited(params, related))
            elif message.method == ROOTS and self.tells_roots:
                reply = jsonrpc.response(message.id, {'roots': self._told(self._tied(related))})
            else:
                reply = jsonrpc.response(message.id, self.requested(message.method or '', params))
        except EngineError as error:
            reply = jsonrpc.error_response(message.id, error)
        except Exception:
            log.exception('A request of the server %s could not be answered', self.name)
            reply = jsonrpc.error_response(message.id, EngineError('Internal error'))
        # Its place among the INCOMING_MOST is kept until its answer is written: given up before, a server that
        # reads slowly would have a thread waiting to write for every request it sent.
        try:
            if message.id in self.incoming:  # not cancelled meanwhile
                self._reply(reply)
        finally:
            self.incoming.end(message.id)

    def _elicited(self, params: Any, related) -> dict:
        """A first-form question (see the module): its answer, given by the request it belongs to."""
        if isinstance(params, dict) and params.get('mode', 'form') != 'form':
            self._note('a question that would open a web address was refused')
            raise InvalidParamsError('Tureen does not take questions that open a web address')
        asking, many = self._belongs(related)
        if asking is None:
            self._note('a question that belongs to none of Tureen\'s calls was declined' if not many else
                       'a question was declined: several calls were running, and it did not say whose it is')
            return {'action': 'decline'}
        return asking.ask(params)

    def _belongs(self, related) -> tuple:
        """(the request a server's own request belongs to, or None; whether several might have been it): the one
        whose stream carried it (HTTP), else the one request of the connection that takes them (stdio)."""
        with self._ask_lock:
            asking = self._askers.get(related) if related is not None else None
            if asking is None and related is None and len(self._askers) == 1:
                asking = next(iter(self._askers.values()))
            return asking, related is None and len(self._askers) > 1

    def _tied(self, related) -> Optional[_Asking]:
        """The request a first-form `roots/list` belongs to (`_belongs`), or None, which is noted."""
        asking, many = self._belongs(related)
        if asking is None:
            self._note('a request for roots that belongs to none of Tureen\'s calls was told no folder' if not many
                       else 'a request for roots was told no folder: several calls were running, and it did not say '
                            'whose it is')
        return asking

    def _told(self, asking: Optional[_Asking]) -> list:
        """The folders a request for roots is told: those of the request it belongs to (`_Asking.told`), none for
        none. The log says how many, never which (see the module)."""
        told = asking.told() if asking is not None else []
        self._note(f'the server asked for roots; {len(told)} folders were told')
        log.info('The server %s asked for roots; %d folders were told', self.name, len(told))
        return told

    def _reply(self, reply: dict):
        try:
            self._send(reply, time.monotonic() + REPLY_SECONDS, REPLY_SECONDS)
        except ClientError:
            pass

    # Ending.

    def _closed_words(self) -> str:
        return _('The connection to the server {name} was closed.').format(name=self.name)

    def close(self) -> Optional[reaper.Ended]:
        """End the connection, and over stdio its process (see the module): how the process ended (None over HTTP).
        Before its start has launched anything, nothing is launched after."""
        ended = self._finish(ConnectionLost(self._closed_words()))
        self.join()
        return ended

    def join(self, seconds: float = LOOK_SECONDS * 4):
        for thread in self._threads:
            if thread is not threading.current_thread():
                thread.join(seconds)


class Connection(BaseConnection):
    """One outside MCP server over stdio: `start`, `request`, `notify`, `close`. See the module."""

    def __init__(self, server: dict, folder: str, secrets=None, version: str = '', environ=None,
                 start_seconds: float = START_SECONDS, ending: tuple = reaper.ENDING_SECONDS,
                 kill_seconds: float = reaper.KILL_SECONDS, line_limit: int = LINE_LIMIT,
                 requested: Optional[Callable[[str, dict], Any]] = None,
                 noticed: Optional[Callable[[str, Any], None]] = None,
                 keep: Optional[Callable[[str, dict], None]] = None,
                 remember: Optional[Callable[[str, str], None]] = None,
                 probe_seconds: float = PROBE_SECONDS, sandbox: Optional[Callable[[], Any]] = None):
        super().__init__(server, folder, secrets, version, start_seconds, line_limit, requested, noticed, keep,
                         remember, probe_seconds)
        self.environ = os.environ if environ is None else environ
        self.sandbox = sandbox or (lambda: None)  # the start-up check for servers (`tools.contain.Check`), or None
        self.contained = bool(server.get('contained'))
        self.trial = False  # whether its log goes as it ends (`Servers.trial`), so that no words send a person there
        self.ending, self.kill_seconds = ending, kill_seconds
        self.lines = jsonrpc.LineReader(line_limit, skip=True)
        self.child: Optional[reaper.Child] = None
        self.ended: Optional[reaper.Ended] = None
        self.left: list = []  # the server's own children left running as it ended
        self._write_lock = threading.Lock()

    @property
    def pid(self) -> Optional[int]:
        return self.child.pid if self.child is not None else None

    @property
    def alive(self) -> bool:
        return self.child is not None and not self._over.is_set()

    # Starting.

    def _executable(self, env: dict) -> str:
        """The program to run (`tools.contain.command_path`): the command itself when it holds a slash, else the
        first found in the PATH given, looking only in its entries that are full paths."""
        from ..tools import contain
        command = self.server['command']
        path = env.get('PATH', os.defpath)
        found = contain.command_path(command, path)
        if found is None:
            raise StartFailed(_('The command {command} was not found. The PATH searched was {path}.')
                              .format(command=command, path=path))
        return found

    def _contained(self, executable: str, search: str) -> list:
        """The sandbox's arguments, before the program (see the module), `search` the server's `PATH`; StartFailed, in
        words, where it cannot be used, with nothing started."""
        from ..tools import contain
        found = self.sandbox()
        why = contain.server_sandbox_words(found) if not flatpak.in_flatpak() else flatpak.stdio_refused()
        if why is None and not os.path.exists(contain.BWRAP):
            why = contain.server_sandbox_words(contain.Check(contain.ASK_BY_RULE, contain.MISSING))
        working = self.server.get('working_folder') or None
        try:
            if why is not None:
                raise contain.Refused(why, contain.MISSING, why)
            working = os.path.realpath(working) if working else None
            program = self._program(executable, working)
            return contain.server_arguments(working, self.server.get('contained_folders') or [],
                                            paths.home_folder(self.environ),
                                            paths.own_folders(self.environ, self.folder), program,
                                            network=bool(self.server.get('contained_network', True)), search=search)
        except contain.Refused as refused:
            failed = StartFailed(_('The server {name} is set to run in a sandbox, so it was not started. {reason}')
                                 .format(name=self.name, reason=refused.sentence))
            failed.folders = refused.folders
            raise failed from None

    @staticmethod
    def _program(executable: str, working: Optional[str]) -> str:
        from ..tools import contain
        return os.path.join(working or contain.SERVER_CWD, executable)

    def _failed_inside(self, error: StartFailed, executable: str, search: str) -> StartFailed:
        """`error`, of a server that started in its sandbox and failed, saying so, with the folders its program needs
        that the sandbox does not show."""
        from ..tools import contain
        working = self.server.get('working_folder') or None
        working = os.path.realpath(working) if working else None
        shown = [item['path'] for item in self.server.get('contained_folders') or []] + ([working] if working else [])
        missing = contain.server_missing(self._program(executable, working), search, paths.home_folder(self.environ),
                                         paths.own_folders(self.environ, self.folder), shown)
        if missing:
            words = _('It was started in a sandbox, which hides from it what its program needs: {folders}. Add that to the '
                      'server’s sandbox, read-only, or run it without the sandbox.').format(
                          folders=', '.join(item['path'] for item in missing))
        elif self.trial:
            words = _('It was started in a sandbox, which hides your home folder and Tureen’s data from it. If it needs a '
                      'folder there, add that folder to the server’s sandbox, or run it without the sandbox.')
        else:  # its log may say what it lacked
            words = _('It was started in a sandbox, which hides your home folder and Tureen’s data from it: its log may '
                      'say what it could not reach. Add that folder to the server’s sandbox, or run it without the '
                      'sandbox.')
        failed = type(error)(f'{error} {words}')
        failed.folders = missing
        return failed

    def start(self) -> 'Connection':
        """Start the server and make the first exchange, within `start_seconds` from launch; StartFailed (and the
        process ended) if it does not. A connection closed before or while it starts ends what it started, and
        start raises the error it was closed with."""
        assert self.child is None, 'a connection starts once'
        env = environment(self.server, self.secrets, self.environ)
        executable = self._executable(env)
        command = self.server['command']
        search = env.get('PATH', os.defpath)
        front = self._contained(executable, search) if self.contained else None
        began = time.monotonic()
        with self._end_lock:  # a close waits for the launch, and a launch never follows a close
            if self._over.is_set():
                assert self.error is not None
                raise self.error
            self.log = ServerLog(log_path(self.folder, self.id))
            arguments = self.server.get('arguments', [])
            launch = dict(args=[command, *arguments], executable=executable,
                          cwd=self.server.get('working_folder') or None) if front is None else \
                dict(args=[*front, executable, *arguments], executable=front[0], cwd=None)  # front[0]: bwrap
            try:
                self.child = reaper.spawn(launch.pop('args'), stdin=reaper.PIPE, stdout=reaper.PIPE,
                                          stderr=reaper.PIPE, bufsize=0, env=env, start_new_session=True, **launch)
            except OSError as error:
                self.log.note(f'{command} could not be started: {error}')
                self.log.close()
                reason = f'{error.strerror}: {error.filename}' if error.filename else str(error.strerror or error)
                raise StartFailed(_('The server {name} could not be started: {reason}')
                                  .format(name=self.name, reason=reason)) from None
            self._starting = True
        try:
            assert self.child.stdin is not None
            os.set_blocking(self.child.stdin.fileno(), False)
            self.log.note(f'process {self.child.pid} started' + (', contained' if self.contained else ''))
            log.info('The server %s started%s (process %s)', self.name, ', contained' if self.contained else '',
                     self.child.pid)
            for target, name in ((self._read, 'output'), (self._errors, 'errors'), (self._refuse, 'refusals')):
                thread = threading.Thread(target=target, name=f'TureenMcp-{self.name}-{name}', daemon=True)
                self._threads.append(thread)
                thread.start()
            self._handshake(began + self.start_seconds)
        except ClientError as error:
            self._finish(error if isinstance(error, StartFailed) else StartFailed(str(error)))
            self.join()
            assert self.error is not None
            if self.contained and isinstance(self.error, StartFailed):
                raise self._failed_inside(self.error, executable, search) from None
            raise self.error from None
        except BaseException:
            self._finish(StartFailed(self._closed_words()))
            self.join()
            raise
        finally:
            self._starting = False
        return self

    def _send(self, message: dict, deadline: float, seconds: float):
        """Write one line by `deadline` (`seconds` from its call): the write lock is waited for no longer, so that a
        write stuck on a server that does not read keeps no other call past its own time limit. A line part written
        when time runs out ends the connection."""
        line = jsonrpc.encode(message)
        what = message.get('method') or 'a response'
        if not self._write_lock.acquire(timeout=max(0.0, deadline - time.monotonic())):
            raise self._timed_out(what, seconds)
        try:
            if self._over.is_set() or self.child is None or self.child.stdin is None:
                raise self.error or ConnectionLost(self._closed_words())
            fd = self.child.stdin.fileno()
            writable = select.poll()
            writable.register(fd, select.POLLOUT)
            view = memoryview(line)
            while view:
                if self._over.is_set():
                    raise self.error or ConnectionLost(self._closed_words())
                try:
                    view = view[os.write(fd, view):]
                    continue
                except BlockingIOError:
                    pass
                except OSError:
                    break  # its input is closed: the reading thread finds out why
                left = deadline - time.monotonic()
                if left <= 0:
                    if len(view) < len(line):
                        threading.Thread(target=self.close, daemon=True).start()
                    raise self._timed_out(what, seconds)
                writable.poll(min(left, LOOK_SECONDS) * 1000)
            if not view:
                return
        finally:
            self._write_lock.release()
        self._lost()
        raise self.error or ConnectionLost(self._closed_words())

    # Reading.

    def _readable(self, fd: int):
        """Each look for what `fd` gives: True when there is something to read (or its end), within LOOK_SECONDS."""
        looked = select.poll()
        looked.register(fd, select.POLLIN | select.POLLHUP | select.POLLERR)
        return lambda: bool(looked.poll(LOOK_SECONDS * 1000))

    def _read(self):
        assert self.child is not None and self.child.stdout is not None
        stream = self.child.stdout
        fd = stream.fileno()
        ready = self._readable(fd)
        try:
            while not self._stop.is_set():
                if not ready():
                    if not self._over.is_set() and reaper.poll(self.child) is not None:
                        self._lost()  # gone, though something of its own holds its output open
                    continue
                try:
                    data = os.read(fd, READ_BYTES)
                except OSError:
                    data = b''
                if not data:
                    self._lost()
                    break
                skipped = self.lines.skipped
                for line in self.lines.feed(data):
                    self._take(line)
                for _number in range(self.lines.skipped - skipped):
                    self._bad(None)
        except Exception:
            log.exception('The output of the server %s could not be read', self.name)
            self._lost()
        finally:
            stream.close()

    def _errors(self):
        assert self.child is not None and self.child.stderr is not None and self.log is not None
        stream = self.child.stderr
        fd = stream.fileno()
        ready = self._readable(fd)
        try:
            while not self._stop.is_set():
                if not ready():
                    continue
                try:
                    data = os.read(fd, READ_BYTES)
                except OSError:
                    data = b''
                if not data:
                    break
                self.log.write(data)
        finally:
            stream.close()

    # Ending.

    def _lost(self):
        """The server's output ended, or the server went: its waiting calls fail, saying so, and it is ended."""
        if self._over.is_set() or self.child is None:
            return
        end = time.monotonic() + STATUS_SECONDS
        code = reaper.poll(self.child)
        while code is None and time.monotonic() < end:
            time.sleep(0.02)
            code = reaper.poll(self.child)
        if code is None:
            words = _('The server {name} closed its output and stopped answering.').format(name=self.name)
        elif self._starting:
            words = _('The server {name} ended before it finished starting ({status}).').format(
                name=self.name, status=status_words(code))
        else:
            words = _('The server {name} ended unexpectedly ({status}); its waiting calls failed.').format(
                name=self.name, status=status_words(code))
        self._finish(StartFailed(words) if self._starting else ConnectionLost(words))

    def _finish(self, error: ClientError) -> Optional[reaper.Ended]:
        """The one ending (see the module), once; the reading threads stop at its end, whatever happens in it."""
        with self._end_lock:
            if self._over.is_set():
                return self.ended
            self.error = error
            self._over.set()
            try:
                waiting = self.requests.fail_all(error)
                self.incoming.cancel_all()
                if self.child is None:
                    return None
                with self._write_lock:
                    pass  # a write under way has given up
                # Its children while it is still held unreaped, so that the number is still its own.
                children = reaper.children_of(self.child.pid) if self.child.returncode is None else []
                self.ended = reaper.end(self.child, self.ending, self.kill_seconds)
                self.left = [pid for pid in children if _alive(pid)]
                settle = time.monotonic() + (_settle_seconds() if self.contained and self.left else 0.0)
                while self.left and time.monotonic() < settle:
                    # Those in its sandbox end with it, but a moment after: the kernel ends them once its first is gone.
                    time.sleep(LOOK_SECONDS / 5)
                    self.left = [pid for pid in self.left if _alive(pid)]
            finally:
                self._stop.set()
        if self.log is not None:
            self.log.note(f'process {self.child.pid} ended ({status_words(self.ended.code)}, at {self.ended.stage}); '
                          f'{waiting} calls were waiting: {error}')
            for pid in self.left:
                self.log.note(f'process {pid}, which the server started, was left running; '
                              'Tureen reaps it when it ends')
            self.log.close()
        log.info('The server %s (process %s) ended at %s: %s', self.name, self.child.pid, self.ended.stage, error)
        self._ended_now()
        return self.ended


class _SecretsOf:
    """A kept server's secrets, for a trial of it under another id."""

    def __init__(self, secrets, server_id: str):
        self.secrets, self.server_id = secrets, server_id

    def server_secret(self, _trial_id: str, part: str, name: str) -> Optional[str]:
        return self.secrets.server_secret(self.server_id, part, name)


class Servers:
    """The daemon's live connections, one for each server by its id, over the transport its row names (stdio,
    `Connection`; HTTP, `client_http.HttpConnection`). `connection(row)` gives the server's
    running connection, or starts one (afresh, after a crash), one start of a server at a time; `end(id)` ends one,
    a start under way included; `end_all` ends every one side by side, as the daemon stops, after which none is
    started; `tools(row)` gives a server's tool list, read again and kept when it is no longer fresh. `options` go
    to each connection, `keep` and `remember` among them (those of stdio's alone, `STDIO_OPTIONS`, not to one over
    HTTP): the daemon's, which write on its writer thread. Calls from runs, and ending a connection once idle, are
    `tools.mcp.OutsideTools`'s.

    `state(id)` says how a server is, from what is held in memory alone: not started, starting, connected, or failed
    with the words of its error; `moved(id)`, when given, is told each time that changes by a start, an ending, or a
    connection that drops by itself (its server crashed, its stream ended). `trial(row, secrets)` makes a connection
    that is not held, for a test of a server not yet kept as it is (the window's Test): it keeps no list and
    remembers no form, and `end_all` ends it as it ends the rest.

    `sign_ins` is the sign-ins to servers over HTTP (`sign_in.SignIns`, WP-357), made when first needed: the row's part of
    one is kept through `signed`, and `sign_in` gives it other options than its own (a test's, the conformance
    program's). `signed_in(id)`, where it is set (`tools.mcp`), is called after a sign-in that ended well.

    In the Flatpak (CF4) no server is started over stdio, by any of these: `stdio` False refuses one in words, True
    allows one, and None, the default, asks `flatpak.in_flatpak` at each start."""

    def __init__(self, folder: str, secrets=None, version: str = '',
                 start_seconds: Callable[[], float] = lambda: START_SECONDS,
                 moved: Optional[Callable[[str], None]] = None, stdio: Optional[bool] = None,
                 signed: Optional[Callable[[str, str, dict], None]] = None, sign_in: Optional[dict] = None, **options):
        self.folder, self.secrets, self.version = folder, secrets, version
        self._signed, self._sign_in_options, self._sign_ins = signed, sign_in or {}, None
        self.stdio = stdio
        self.start_seconds = start_seconds
        self.moved = moved
        self.signed_in: Optional[Callable[[str], None]] = None
        self.options = options
        self._lock = threading.Lock()
        self._live: dict = {}  # id -> Connection, a starting one included
        self._starting: dict = {}  # id -> [the lock held while it starts, how many hold or wait for it]
        self._ready: set = set()  # the ids whose held connection finished its start
        self._failed: dict = {}  # id -> the words of its last start's failure, until it starts or is ended
        self._trials: set = set()  # the connections `trial` made, not yet ended
        self._ended = False

    @property
    def sign_ins(self):
        from .sign_in import SignIns  # it builds on this module
        with self._lock:
            if self._sign_ins is None:
                self._sign_ins = SignIns(self.secrets, keep=self._signed, moved=self._told,
                                         end=lambda server_id: self.end(server_id, wait=False, tell=False),
                                         asks=self._ask, made=self._made_sign_in, **self._sign_in_options)
            return self._sign_ins

    def _made_sign_in(self, server_id: str):
        if self.signed_in is not None:
            self.signed_in(server_id)

    def _ask(self, server: dict, seconds: float, stop):
        """Connect to a server nobody signed in to and read its tools, so that its refusal says how to sign in to it.
        The trial has an id of its own, so that its log is not the server's; the row's secrets are read by the row's."""
        made = self.trial(dict(server, id=f'{server["id"]}.ask', start_seconds=seconds),
                          _SecretsOf(self.secrets, server['id']) if self.secrets is not None else None, signs_as=server)
        try:
            with stop.ending(made.close):
                made.start()
                made.tools(seconds)
        except ClientError:
            pass  # what it asks for is kept by its signer
        finally:
            made.close()
            self.let_go(made)
            for path in (log_path(self.folder, made.id), log_path(self.folder, made.id) + '.1'):
                try:
                    os.remove(path)
                except OSError:
                    pass

    def _told(self, server_id: str):
        if self.moved is not None:
            try:
                self.moved(server_id)
            except Exception:
                log.exception('The state of the MCP server %s could not be told', server_id)

    def state(self, server_id: str) -> tuple:
        """(`NOT_STARTED`, `STARTING`, `CONNECTED` or `FAILED`, the words of the failure or None), from memory."""
        with self._lock:
            found = self._live.get(server_id)
            ready = server_id in self._ready
            failed = self._failed.get(server_id)
        if found is None:
            return (FAILED, failed) if failed is not None else (NOT_STARTED, None)
        if not ready:
            return STARTING, None
        if found.alive:
            return CONNECTED, None
        return FAILED, str(found.error) if found.error is not None else self._closed(found.server).args[0]

    def holds_secret(self, server: dict, text: str) -> bool:
        """Whether a text has a secret value of the server's in it, by what its running connection keeps in memory; yes where
        it has secrets and no connection is there to say."""
        if not secret_names(server):
            return False
        with self._lock:
            found = self._live.get(server['id']) if server['id'] in self._ready else None
        return found is None or not found.alive or found.holds_secret(server, text)

    def _refuse_stdio(self, server: dict):
        """StartFailed, in words, for a server over stdio where none is started (see the class)."""
        allowed = not flatpak.in_flatpak() if self.stdio is None else self.stdio
        if server.get('transport') != 'http' and not allowed:
            raise StartFailed(flatpak.stdio_refused())

    def _dropped(self, server_id: str, connection: 'BaseConnection'):
        """A held connection ended: told when it ended by itself, while it was the server's and had started."""
        with self._lock:
            held = self._live.get(server_id) is connection and server_id in self._ready
        if held:
            self._told(server_id)

    def _closed(self, server: dict) -> ConnectionLost:
        return ConnectionLost(_('The connection to the server {name} was closed.').format(name=server['name']))

    def connection(self, server: dict) -> BaseConnection:
        key = server['id']
        with self._lock:
            starting = self._starting.setdefault(key, [threading.Lock(), 0])
            starting[1] += 1
        try:
            with starting[0]:
                with self._lock:
                    if self._ended:
                        raise self._closed(server)
                    found = self._live.get(key)
                    if found is not None and found.alive:
                        return found
                seconds = server.get('start_seconds') or self.start_seconds()  # not under the lock: it reads settings
                try:
                    made = self._made(server, seconds)
                except ClientError as error:
                    with self._lock:
                        self._live.pop(key, None)
                        self._ready.discard(key)
                        self._failed[key] = str(error)
                    self._told(key)
                    raise
                made.on_end = lambda key=key, made=made: self._dropped(key, made)
                with self._lock:
                    if self._ended:
                        raise self._closed(server)
                    self._live[key] = made
                    self._ready.discard(key)
                self._told(key)
                try:
                    made.start()
                except BaseException as error:
                    with self._lock:
                        if self._live.get(key) is made:
                            del self._live[key]
                            self._failed[key] = str(error) or self._closed(server).args[0]
                    self._told(key)
                    raise
                with self._lock:
                    if self._live.get(key) is made:
                        self._ready.add(key)
                        self._failed.pop(key, None)
                self._told(key)
                return made
        finally:
            with self._lock:
                starting[1] -= 1
                if starting[1] == 0 and self._starting.get(key) is starting:
                    del self._starting[key]

    def _made(self, server: dict, seconds: float) -> BaseConnection:
        self._refuse_stdio(server)
        if server.get('transport') == 'http':
            from .client_http import HttpConnection  # it builds on this module
            options = {key: value for key, value in self.options.items() if key not in STDIO_OPTIONS}
            return HttpConnection(server, self.folder, self.secrets, self.version, start_seconds=seconds,
                                  signer=self.sign_ins.signer(server), **options)
        return Connection(server, self.folder, self.secrets, self.version, start_seconds=seconds, **self.options)

    def trial(self, server: dict, secrets=None, signs_as: Optional[dict] = None) -> BaseConnection:
        """A connection to `server` that is not held, not yet started: it keeps no list and remembers no form, and
        reads a secret from `secrets` (the holder's when None). `signs_as` is the row of the kept server it is a trial
        of, at that server's own address: its sign-in is then used. `let_go` once it is closed. StartFailed for one over
        stdio where none is started."""
        self._refuse_stdio(server)
        options = {key: value for key, value in self.options.items() if key not in ('keep', 'remember')}
        seconds = server.get('start_seconds') or self.start_seconds()
        secrets = self.secrets if secrets is None else secrets
        if server.get('transport') == 'http':
            from .client_http import HttpConnection
            options = {key: value for key, value in options.items() if key not in STDIO_OPTIONS}
            signs = signs_as is not None and self.sign_ins.signer(dict(server, id=signs_as['id'], name=signs_as['name'],
                                                                       sign_in=signs_as.get('sign_in')))
            made: BaseConnection = HttpConnection(server, self.folder, secrets, self.version, start_seconds=seconds,
                                                  signer=signs or None, **options)
        else:
            made = Connection(server, self.folder, secrets, self.version, start_seconds=seconds, **options)
            made.trial = True
        with self._lock:
            if self._ended:
                raise self._closed(server)
            self._trials.add(made)
        return made

    def let_go(self, connection: BaseConnection):
        """A trial's connection, closed: no longer the holder's to end."""
        with self._lock:
            self._trials.discard(connection)

    def tools(self, server: dict, seconds: float = LIST_SECONDS) -> dict:
        """The server's tools by name (`Connection.tools`), from its running connection, started if need be."""
        return self.connection(server).tools(seconds)

    def end(self, server_id: str, wait: bool = True, tell: bool = True) -> Optional[reaper.Ended]:
        """End a server's connection: taken away now, so the next `connection` starts another, and closed now, its
        ending given, or without `wait` on a thread of its own (None). Without `tell`, `moved` is not told: the
        caller tells the change itself."""
        with self._lock:
            found = self._live.pop(server_id, None)
            self._ready.discard(server_id)
            failed = self._failed.pop(server_id, None)
        if tell and (found is not None or failed is not None):
            self._told(server_id)
        if found is None:
            return None
        if wait:
            return found.close()
        threading.Thread(target=found.close, name='TureenMcpEnding', daemon=True).start()
        return None

    def end_all(self) -> dict:
        """End every server side by side; their endings by id."""
        with self._lock:
            self._ended = True
            live, self._live = self._live, {}
            trials, self._trials = self._trials, set()
            self._ready.clear()
            signing = self._sign_ins
        if signing is not None:
            signing.close()
        endings: dict = {}

        def ending(server_id, connection):
            endings[server_id] = connection.close()
        threads = [threading.Thread(target=ending, args=item, name='TureenMcpEnding', daemon=True)
                   for item in live.items()]
        threads += [threading.Thread(target=connection.close, name='TureenMcpEnding', daemon=True)
                    for connection in trials]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join()  # each bounded by its ending's waits
        return endings
