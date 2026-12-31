"""Tureen's own calls on the outside MCP servers it may use (step 6), as the engine makes them in process: the list,
one server by its id or its name with its tools as last read, and adding, changing and removing one.

Any client may list and read; only a window that is not marked may add, change or remove (`calls.OWN_ACCESS`). A
secret value crosses once, inwards: `{"secret": "<value>"}` in a server's `environment` or `headers` keeps it in the
keyring (`credentials`), and `{"secret": true}` in a change keeps the one kept. The row, every answer and every
refusal hold only `{"secret": true}` in its place (`own.SECRET`), and nothing here logs one. The keyring is asked on
the calling thread, as the host calls ask it, and only for a server that has a secret. A server a window imported
from a file (WP-157, `servers/add` with `importedFrom`, the file's name and never its path) arrives off, added by
`import`; the file is read and written by the window alone (`mcp_import`).

Changing a server's command, arguments or address removes its rules and what it had earned (S21, `mcp_servers`):
`servers/update` says so in `reset`. A server switched off or removed, or changed in how it is reached (a secret value
included), has its connection ended, the calls waiting on it failing in words; any change registers its tools again
(`tools.mcp`). Each change is told to every listener of `listen_changes` as `notifications/servers/list_changed`
with the server's id; a rule removed with it, as a change of the rules.

**How a server is** (`state` in each record): `off` by its row, else as the daemon's holder of connections has it in
memory (`mcp.client.Servers.state`): `notStarted`, `starting`, `connected`, or `failed` with the words of its error
(`message`). Each change is told as a change of the server, a connection that drops by itself included, as is a tool
list the daemon read and kept (`keep_server_tools`), so that a window shows a new or changed tool as it comes.

**A sandbox for a server over stdio** (step 7, WP-188): `contained` and `containedFolders` are given and shown as
the other fields are, for a server over stdio alone; each folder given is resolved, and refused, in words, where the
sandbox may not show it (`tools.contain.server_folder_fault`). A record also shows `suggestedFolders`, the folders
Tureen suggests for the server's command and the user has not added (`tools.contain.server_suggestions`, made again
at each read: a suggestion is no row); the window adds one as a further folder. `servers/list` says whether servers can
run in a sandbox here (`sandbox`: `available`, and `why` not), by the start-up check the daemon made for servers
(`Engine.server_containment`). `containedNetwork` (step 9, WP-224, on to begin with) is whether that sandbox has the
network; off, it has none. Changing any of the three is a change to how the server runs: its connection is ended,
and its rules and accepted tools stay, since the program is the same (`mcp_servers.PROGRAM`). A test of a saved
server that does not give them is run as the server is kept, contained or not.

**A run's folders** (step 9, WP-232): `roots`, off to begin with, for a server of either transport, is whether the
server is told the folders of an agent's run that asks while one of its calls waits (`tools.mcp`). The client
declares it as a connection opens, so a change of it ends the server's connection as a change of how it runs does,
and the next call connects with the switch as it then is; its rules and accepted tools stay (`mcp_servers.PROGRAM`).

**Resources and prompts** (step 17, WP-366): `resources`, off to begin with, for a server of either transport, is
whether what the server offers to read, and its prompts, may be asked for. A change of it ends the connection as one of
`roots` does, so that nothing read under the switch outlasts it.

**Signing in** (step 16, WP-357) is `mcp.sign_in`'s, by the daemon's holder of connections; here are the client id a
person gives for a server over HTTP (`clientId`, no secret) and its secret (`clientSecret`, given and shown as a secret
header's value is, kept in the keyring with the id it is for; another id without its own secret loses it), and what a change
takes away: another address the sign-in, its tokens with it, and a removal everything the keyring has of the server, whatever
its row says. A test of a server at its own address is signed in as the server is. **Three calls, the window's alone**
(WP-358): `servers/signIn` finds where to sign in, on the calling thread, and gives the sign-in server's `site` and the
address the browser `opens`, which holds the sign-in's `state`: it goes to the window that asked and into no log, notice,
record or error; `servers/giveUpSignIn` ends the one under way for a server, one still finding included; `servers/signOut`
forgets it. How a sign-in ends is told as a change of the server: its record's `signIn` (`SignIns.state`).

**What servers offer to read, for a person** (step 17, WP-367), the window's alone, asked at the person's own click: no
question, whatever the trust level, no run, and nothing written to a session. `servers/resources` gives the servers that can
be read from, or what one offers, as `tools.resources` shows it to a model; `servers/readResource` reads one by its address
as shown, which must be one of the server's list or made by a template of it before anything is asked. What can be attached
to a message is kept as an artifact for whoever asked to read to its end, as an export's text is; the server's own address,
and a sign-in in it, are in no answer. Either is given up by `collections/cancelSearch`, by its `searchId`, and with its
connection.

**Their prompts, for a person** (step 17, WP-368), under the same switch and the window's alone too: `servers/prompts` lists
them, `servers/getPrompt` gives what one puts into a message (`tools.prompts`), and `servers/completePrompt` what the server
suggests for an argument of one, which is nothing wherever it cannot say. They ask, end and fail as the two above do, and
write to no session: what is put into a message is the person's own from then on, and nothing notes where it came from.

**In the Flatpak** (CF4, `flatpak.in_flatpak`) no server is started over stdio: a server over stdio is not added
or changed so as to be on, nor tested, and one that is on all the same is `failed`, saying why.

**Test** (`servers/test`, the window's): a job (`jobs`, cancelled by `jobs/cancel`) that starts the server as the
call gives it, without keeping it, reads its tools, and ends it; its result is the tools found, its failure the
server's error in words, and beside them, where a sign-in is what the server asks for, `errorData`'s `code`: `signIn`, or
`header` for a server given an `Authorization` header, which is never signed in to (the words then say so); or `folders`,
for a server in a sandbox that does not show what its program needs, with those `folders`, each `{path, write}` as
`containedFolders` takes it (WP-460). Its log is its own, removed as it ends. A secret value is given as to `servers/add`, or
`{"secret": true}` for one the server of `id` keeps, sent only while the test is of that server's own command and
arguments, or address. Nothing is kept of the test but its list, in memory, for `servers/accept` to take:
**accepting** (`servers/accept`) a test's list keeps it as the server's own and accepts every tool of it, only for the
server tested (`id`) and while it is still what was tested (`_tried`: how it is reached, in which sandbox, with what, and
with which values, a secret one by its name alone); accepting tools by name accepts them as last read. Accepting leaves each
tool's switch as it is; turning a tool on (`servers/setTool`) accepts it. **A tool trusted for chats** (`servers/trustTool`,
the window's; WP-463) is one its server says nothing of and the person knows to change nothing: the call takes the
fingerprint of what the person looked at, and accepts nothing. **The log** (`servers/log`, the window's)
gives the end of a server's standard-error log as text, never its path (no call takes or returns a file path)."""
import hashlib
import json
import logging
import os
import threading
import uuid
from collections import OrderedDict
from gettext import gettext as _
from typing import Any, Callable, NamedTuple, Optional

from .. import attached_text
from ..cli.output import clean
from ..credentials import SERVER_PARTS, SIGN_IN, CredentialError
from ..mcp import client as mcp_client
from ..knowledge import image_mime
from ..flatpak import in_flatpak, stdio_refused
from ..mcp_servers import (CLIENT, NAME, NAME_LENGTH, PROGRAM, RESERVED, SECRET, TOKENS, ServerNotFound, ServerRefused,
                           TrustRefused, check, secret_names)
from ..mcp import addresses
from ..sent_files import PDF, is_pdf
from ..tools import contain
from ..tools.paths import home_folder, own_folders
from ..tools.types import UNACCEPTED, chat_use, kept_chat_use
from . import own
from . import records as rec
from .errors import (CredentialRefusedError, ServerNotFoundError, ServerReadError, SignInRefusedError,
                     ToolTrustRefusedError, invalid)
from .jobs import JobFailed

log = logging.getLogger(__name__)

# A server's fields as a call names them, and as its row does.
FIELDS = {'name': 'name', 'transport': 'transport', 'command': 'command', 'arguments': 'arguments',
          'workingFolder': 'working_folder', 'environment': 'environment', 'url': 'url', 'headers': 'headers',
          'isEnabled': 'is_enabled', 'isRequired': 'is_required', 'modelAnswers': 'model_answers', 'trust': 'trust',
          'startSeconds': 'start_seconds', 'callSeconds': 'call_seconds', 'contained': 'contained',
          'containedFolders': 'contained_folders', 'containedNetwork': 'contained_network', 'roots': 'roots',
          'resources': 'resources',
          'clientId': 'client_id', 'clientSecret': 'client_secret'}
CALLED = {column: name for name, column in FIELDS.items()}
# What a running connection was made with: a change of any ends it, and the next call starts it as the row then is.
# `roots` among them: the client declares it as the connection opens (WP-232); and `resources`, which the connection
# reads the same way (WP-366).
REACHED = ('transport', 'command', 'arguments', 'working_folder', 'environment', 'url', 'headers', 'contained',
           'contained_folders', 'contained_network', 'roots', 'resources')
# What a test of a saved server that does not give it takes from the server as it is kept.
SANDBOX = ('contained', 'contained_folders', 'contained_network')
# What makes a server the program a test tried, with what it is given (`_tried`), and the part of it that a
# secret kept for a server is sent to in a test (S21's fields, and how it is reached).
TRIED = ('transport', 'command', 'arguments', 'working_folder', 'url')
REACHED_AS = ('transport', *PROGRAM)
# The job a test is, the tests' lists kept for `servers/accept` at most, and the most of a log `servers/log` gives.
TEST_JOB = 'serverTest'
TESTS_KEPT = 16
LOG_BYTES = 64 * 1024
# A name for a server tried before it has one.
UNNAMED = 'server'


def server(row: dict, state: tuple = (mcp_client.NOT_STARTED, None), counts: tuple = (0, 0),
           suggested: Any = (), sign_in: Optional[dict] = None) -> dict:
    """A server's record from its row, how it is (`state`, as `Servers.state` gives it, unless the row is off), how
    many of its tools are accepted and how many new or changed (`counts`, `McpServerDatabase.tool_counts`), and the
    folders `suggested` for its sandbox: a secret value is only `{"secret": true}`, as the row has it. `sign_in` is how
    the sign-in to it is, None for a server that is never signed in to."""
    made = {name: row[column] for name, column in FIELDS.items()}
    made['suggestedFolders'] = list(suggested)
    made['toolCounts'] = {'accepted': counts[0], 'marked': counts[1]}
    found, message = ('off', None) if not row['is_enabled'] else state
    made['state'] = {'state': found, **({'message': message} if message else {})}
    probed = row['protocol_probed_at']
    made.update({'id': row['id'], 'protocolForm': row['protocol_form'],
                 'protocolProbedAt': None if probed is None else rec.timestamp(probed),
                 'addedBy': row['added_by'], 'addedRef': row['added_ref'], 'addedAt': rec.timestamp(row['added_at']),
                 'updatedAt': rec.timestamp(row['updated_at'])})
    if sign_in is not None:
        made['signIn'] = sign_in
    return made


def _said(value) -> str:
    return clean(value) if isinstance(value, str) else ''


def described(definition: Any) -> dict:
    """What a window shows of a tool's definition: its title and description, cleaned as outside text, and whether
    the server marks it read-only."""
    definition = definition if isinstance(definition, dict) else {}
    found = definition.get('annotations')
    annotations: dict = found if isinstance(found, dict) else {}
    return {'title': _said(definition.get('title')) or _said(annotations.get('title')) or _said(definition.get('name')),
            'description': _said(definition.get('description')), 'readOnly': annotations.get('readOnlyHint') is True}


def _changes(kept: dict) -> list:
    """What of a changed tool's definition differs from the one accepted (`client.FINGERPRINTED`, by name)."""
    now, then = kept['definition'], kept.get('accepted_definition')
    if kept['mark'] != 'changed' or not isinstance(now, dict) or not isinstance(then, dict):
        return []
    return [field for field in mcp_client.FINGERPRINTED if now.get(field) != then.get(field)]


def tools(listed: list, switches: list) -> list:
    """A server's tools as last read, and any the user set apart that the list no longer has, by name: each with its
    mark (`new`, `changed` or null), why the registry left it out (a code of `tools.mcp.LEFT_OUT`, or null), the
    user's switch and trust level for it (null where the server's apply), what it says (`described`), whether a chat may
    use it, and why (`chat`, `tools.types.chat_use`), the `fingerprint` accepted, or null, and for a changed one what
    changed (`changes`) and the description accepted (`acceptedDescription`)."""
    own_settings = {row['tool']: row for row in switches}
    found = {row['tool']: row for row in listed}
    made = []
    for name in sorted(set(found) | set(own_settings)):
        kept, setting = found.get(name), own_settings.get(name)
        one = {'name': name, 'mark': kept['mark'] if kept else None,
               'leftOut': kept['left_out'] if kept else None,
               'isEnabled': setting['is_enabled'] if setting else None,
               'trust': setting['trust'] if setting else None,
               'chat': kept_chat_use(kept) if kept else UNACCEPTED,
               'fingerprint': kept['accepted'] if kept else None}
        one.update(described(kept['definition'] if kept else {'name': name}))
        changes = _changes(kept) if kept is not None else []
        if kept is not None and changes:
            one['changes'] = changes
            one['acceptedDescription'] = described(kept['accepted_definition'])['description']
        made.append(one)
    return made


def _tried(row: dict) -> dict:
    """What a test tried, as `servers/accept` compares it with the server (D2): how the server is reached, its sandbox,
    whose folders and network count only while it is on, and with what, each environment value and header by its name, and by whether it is secret or else its value's SHA-256; a
    secret value is never in it."""
    made = {field: row.get(field) for field in TRIED}
    made.update({field: row.get(field) if row.get('contained') else None for field in SANDBOX})
    for part in SERVER_PARTS:
        made[part] = {name: 'secret' if value == SECRET
                      else hashlib.sha256(str(value).encode('utf-8', 'surrogatepass')).hexdigest()
                      for name, value in (row.get(part) or {}).items()}
    return made


def _barred(row: dict) -> bool:
    """Whether the server is one over stdio in the Flatpak, which is not started there (CF4)."""
    return row.get('transport') != 'http' and in_flatpak()


class _Secrets:
    """The secret values a test reads: those the call gave, else those the server of `kept_id` keeps."""

    def __init__(self, credentials, kept_id: Optional[str], given: dict):
        self.credentials, self.kept_id, self.given = credentials, kept_id, given

    def server_secret(self, _server_id: str, part: str, name: str) -> Optional[str]:
        if (part, name) in self.given:
            return self.given[(part, name)]
        if self.kept_id is None or self.credentials is None:
            return None
        return self.credentials.server_secret(self.kept_id, part, name)


class Attachable(NamedTuple):
    """A part of a resource that can be attached to a message: its kind, its bytes and their media type."""
    kind: str
    data: bytes
    media: str


def _attachable(part: dict) -> Any:
    """A part of a resource as it can be attached (`Attachable`), or why it cannot, in words."""
    from ..tools.mcp import _text
    from ..tools.resources import body_of
    if isinstance(part.get('text'), str):
        data = _text(part['text']).encode('utf-8')
        if len(data) > attached_text.TEXT_MOST:
            return attached_text.too_large(len(data))
        return Attachable('text', data, attached_text.MEDIA) if data else _('This resource holds nothing.')
    body = body_of(part)
    image = image_mime(body) if body else None
    if body and image is not None:
        return Attachable('image', body, image)
    if body and is_pdf(body):
        return Attachable('pdf', body, PDF)
    media = ' '.join(_text(part.get('mimeType')).split())
    return _('This resource is {type}, which cannot be attached.').format(type=media or _('of an unknown type'))


def _refused(exc: ServerRefused):
    return invalid(str(exc), (CALLED.get(exc.field, exc.field),))


class ServerCalls(own.Part):
    """The engine's calls on outside MCP servers (`Engine` is made of this). Its state: the lists the last tests
    found, by job."""
    start_job: Callable[..., str]
    _begin_search: Callable[..., Any]
    _end_search: Callable[..., None]
    _for_a_reader: Callable[..., str]

    def _init_servers(self):
        self._tested: OrderedDict = OrderedDict()  # a test's job -> (what it tried, the list it found)

    def _holder(self) -> Optional[mcp_client.Servers]:
        """The daemon's holder of connections; None in an engine that has none."""
        outside = getattr(self.context, 'outside_tools', None) if self.context is not None else None
        return getattr(outside, 'servers', None)

    def _state(self, row: dict) -> tuple:
        if row['is_enabled'] and _barred(row):
            return mcp_client.FAILED, stdio_refused()
        holder = self._holder()
        return holder.state(row['id']) if holder is not None else (mcp_client.NOT_STARTED, None)

    def _record(self, row: dict, counts: Optional[dict] = None) -> dict:
        counts = self.server_store.tool_counts() if counts is None else counts
        holder = self._holder()
        return server(row, self._state(row), counts.get(row['id'], (0, 0)), self._suggested(row),
                      holder.sign_ins.state(row) if holder is not None else None)

    def _places(self) -> tuple:
        """(the home folder, Tureen's own folders), as the granted folders' store sees them."""
        store = getattr(self, 'folder_store', None)
        environ = getattr(store, 'environ', None)
        own = store.own() if store is not None else own_folders(environ)
        return home_folder(environ), own

    def _suggested(self, row: dict) -> list:
        """The folders Tureen suggests for a stdio server's sandbox (see the module); none for one over HTTP, or in
        the Flatpak, where none is started."""
        if row['transport'] != 'stdio' or not row['command'] or in_flatpak():
            return []
        search = row['environment'].get('PATH')
        search = search if isinstance(search, str) else os.environ.get('PATH', os.defpath)
        shown = [item['path'] for item in row['contained_folders']] + ([row['working_folder']]
                                                                     if row['working_folder'] else [])
        try:
            home, own = self._places()
            return contain.server_suggestions(row['command'], search, home, shown, own=own)
        except OSError:
            log.exception('The folders to suggest for the server %s could not be found', row['id'])
            return []

    def _sandbox_folders(self, fields: dict) -> None:
        """A sandbox's further folders as given, each resolved; refused, in words, where it may not be shown."""
        folders = fields.get('contained_folders')
        if not isinstance(folders, list):
            return
        home, own = self._places()
        made = []
        for item in folders:
            path = item.get('path') if isinstance(item, dict) else None
            if not isinstance(path, str) or not os.path.isabs(path) or '\0' in path:
                return  # the store refuses it, in words
            found = os.path.realpath(path)
            fault = contain.server_folder_fault(found, home, own)
            if fault is not None:
                raise invalid(fault, ('containedFolders',))
            made.append(dict(item, path=found))
        fields['contained_folders'] = made

    # Told by the daemon.

    def server_moved(self, server_id: str) -> None:
        """How a server is changed (started, failed, ended): told to the listeners."""
        self._changed(own.SERVERS_CHANGED, {'serverIds': [server_id]})

    def keep_server_tools(self, server_id: str, tools: dict) -> None:
        """Keep a server's tool list as the daemon read it, on the writer, register its tools again and tell the
        change; a server removed meanwhile has none to keep."""
        store = self.server_store
        try:
            self.write(lambda: store.keep_tool_list(server_id, tools))
        except ServerNotFound:
            log.info('The MCP server %s was removed before its tool list was kept', server_id)
            return
        self._server_told(server_id)

    def _server_told(self, server_id: str, end: bool = False) -> None:
        """Tell the change, and register the server's tools again (`tools.mcp`); with `end`, its connection is ended
        first, on a thread of its own so that this call answers at once, the calls waiting on it failing. Where what
        `tools/list` gives of the server changed, that is told too (`notifications/tools/list_changed`)."""
        outside = getattr(self.context, 'outside_tools', None) if self.context is not None else None
        moved = False
        if outside is not None:
            try:
                before = outside.shown(server_id)
                outside.changed(server_id, end)
                moved = outside.shown(server_id) != before
            except Exception:
                log.exception('The tools of the MCP server %s could not be registered again', server_id)
        self._changed(own.SERVERS_CHANGED, {'serverIds': [server_id]})
        if moved:  # what `tools/list` gives changed: the windows read it again
            self._changed(own.TOOLS_CHANGED, {'serverIds': [server_id]})

    def _server_row(self, server_id: str) -> dict:
        row = self.server_store.get(server_id)
        if row is None:
            raise ServerNotFoundError(_('This server was removed.'), {'id': server_id})
        return row

    @staticmethod
    def _secrets_given(params: dict, old: Optional[dict]) -> tuple:
        """The fields of a call as a row keeps them, and the secret values given to keep, by (part, name). A value
        `{"secret": true}` keeps the one kept, and is refused where none is."""
        fields = {column: params[name] for name, column in FIELDS.items() if name in params}
        given: dict = {}
        for part in SERVER_PARTS:
            if part not in fields:
                continue
            kept = secret_names(old, part) if old is not None else set()
            values = {}
            for name, value in fields[part].items():
                if isinstance(value, dict) and value.get('secret') is True:
                    if name not in kept:
                        raise invalid(_('No secret is kept for {name}; enter its value.').format(name=name),
                                      (part, name))
                    values[name] = SECRET
                elif isinstance(value, dict):
                    values[name], given[(part, name)] = SECRET, value['secret']
                else:
                    values[name] = value
            fields[part] = values
        secret = fields.get('client_secret')
        if secret is not None:
            if secret['secret'] is not True:
                client_id = fields.get('client_id', old['client_id'] if old is not None else None)
                given[(SIGN_IN, CLIENT)] = json.dumps({'id': client_id, 'secret': secret['secret']})
                fields['client_secret'] = SECRET
            elif old is None or old['client_secret'] is None or \
                    fields.get('client_id', old['client_id']) != old['client_id']:
                raise invalid(_('No secret is kept for this client id; enter it.'), ('clientSecret',))
        elif old is not None and 'client_secret' not in fields and \
                fields.get('client_id', old['client_id']) != old['client_id']:
            fields['client_secret'] = None  # it was the other id's
        if old is not None and fields.get('transport', old['transport']) != 'http':
            for column in ('client_id', 'client_secret'):
                fields.setdefault(column, None)
        return fields, given

    def _keep_secrets(self, server_id: str, given: dict) -> None:
        """Keep the secret values given, in the keyring; refused, those kept here are removed again."""
        credentials = self.storage.credentials
        kept = []
        try:
            for (part, name), value in given.items():
                credentials.save_server_secret(server_id, part, name, value)
                kept.append((part, name))
        except CredentialError:
            self._drop_secrets(server_id, kept)
            raise CredentialRefusedError(_('Could not keep the server’s secret values in the keyring. Unlock the '
                                           'keyring and retry.')) from None

    def _drop_secrets(self, server_id: str, names) -> None:
        """Remove these secret values from the keyring; one it will not remove is logged by its name, and left."""
        for part, name in names:
            try:
                self.storage.credentials.clear_server_secrets(server_id, part, name)
            except CredentialError:
                log.warning('The keyring kept the secret %s of %s of the MCP server %s', name, part, server_id)

    # Reading.

    def list_servers(self, params: Any = None) -> dict:
        """`servers/list`: every outside MCP server, by name, case aside."""
        own.params('servers/list', self._in(params or {}))
        counts = self.server_store.tool_counts()
        why = contain.server_sandbox_words(self.server_containment)
        return self._out({'servers': [self._record(row, counts) for row in self.server_store.servers()],
                          'sandbox': {'available': why is None, **({'why': why} if why is not None else {})}})

    def get_server(self, params: Any) -> Optional[dict]:
        """`servers/get`: the server of `id`, or of `name` (case aside), with its `tools`; null where there is none."""
        params = own.params('servers/get', self._in(params))
        store = self.server_store
        row = store.get(params['id']) if 'id' in params else store.named(params['name'])
        if row is None:
            return self._out(None)
        return self._out(dict(self._record(row),
                              tools=tools(store.tool_list(row['id']), store.tool_switches(row['id']))))

    # Writing: the keyring on the calling thread, as it may ask to be unlocked; the row on the writer.

    def add_server(self, params: Any) -> dict:
        """`servers/add`: keep a new server, its secret values in the keyring; the server. With `importedFrom` (a
        file's name), it is kept off, added by `import` with that name (WP-157)."""
        params = own.params('servers/add', self._in(params))
        fields, given = self._secrets_given(params, None)
        imported = params.get('importedFrom')
        if imported is not None:
            fields['is_enabled'] = False
        self._sandbox_folders(fields)
        try:
            made = self.server_store.check(fields)
        except ServerRefused as exc:
            raise _refused(exc) from None
        if made['is_enabled'] and _barred(made):
            raise invalid(stdio_refused(), ('transport',))
        server_id = str(uuid.uuid4())
        self._keep_secrets(server_id, given)
        try:
            row = self.write(lambda: self.server_store.add(fields, server_id,
                                                           added_by='preferences' if imported is None else 'import',
                                                           added_ref=imported))
        except ServerRefused as exc:
            self._drop_secrets(server_id, given)
            raise _refused(exc) from None
        except BaseException:
            self._drop_secrets(server_id, given)
            raise
        self._server_told(server_id)
        return self._out(self._record(row))

    def update_server(self, params: Any) -> dict:
        """`servers/update`: change what is given of a server; `{server, reset}`, `reset` true when its command,
        arguments or address changed and what it had earned was removed (S21). Environment values and headers, when
        given, are given whole: a secret no longer there, or no longer secret, leaves the keyring."""
        params = own.params('servers/update', self._in(params))
        server_id = params['id']
        old = self._server_row(server_id)
        fields, given = self._secrets_given(params, old)
        self._sandbox_folders(fields)
        store = self.server_store
        try:
            made = store.check(dict({column: old[column] for column in FIELDS.values()}, **fields), server_id)
        except ServerRefused as exc:
            raise _refused(exc) from None
        if made['is_enabled'] and _barred(made):
            raise invalid(stdio_refused(), ('isEnabled' if 'is_enabled' in fields else 'transport',))
        self._keep_secrets(server_id, given)
        # Refused, the values kept for names that had none are removed again; one that replaced a value kept stays.
        new = [(part, name) for part, name in given if name not in secret_names(old, part)]
        try:
            row, reset = self.write(lambda: store.update(server_id, fields))
        except ServerNotFound:
            self._drop_secrets(server_id, new)
            raise ServerNotFoundError(_('This server was removed.'), {'id': server_id}) from None
        except ServerRefused as exc:
            self._drop_secrets(server_id, new)
            raise _refused(exc) from None
        except BaseException:
            self._drop_secrets(server_id, new)
            raise
        self._drop_secrets(server_id, [(part, name) for part in (*SERVER_PARTS, SIGN_IN)
                                       for name in secret_names(old, part) - secret_names(row, part)])
        if row['url'] != old['url']:
            self._forget_sign_in(server_id, old['sign_in'] is not None)
        if old['client_id'] is not None and row['client_id'] != old['client_id'] and row['client_secret'] is None:
            self._drop_secrets(server_id, [(SIGN_IN, CLIENT)])  # the sign-in server the other id was used with
        self._server_told(server_id, not row['is_enabled'] or bool(given)
                          or any(row[column] != old[column] for column in REACHED))
        return self._out({'server': self._record(row), 'reset': reset})

    def _forget_sign_in(self, server_id: str, kept: bool) -> None:
        """The server is at another address, or over stdio: the tokens of its sign-in are used no more, and leave the
        keyring where any were `kept`. A registration stays, as it is the sign-in server's."""
        holder = self._holder()
        if holder is not None:
            holder.sign_ins.forget(server_id)
        if kept:
            self._drop_secrets(server_id, [(SIGN_IN, TOKENS)])

    def remove_server(self, params: Any) -> dict:
        """`servers/remove`: forget a server, with its secret values, its sign-in, its rules and its tools; whether there
        was one. A secret the keyring will not remove keeps the server. The keyring is asked whatever the row says; where
        the row says it has nothing there, a keyring that cannot be asked does not keep the server."""
        params = own.params('servers/remove', self._in(params))
        server_id = params['id']
        row = self.server_store.get(server_id)
        if row is None:
            return self._out({'removed': False})
        holder = self._holder()
        if holder is not None:
            holder.sign_ins.forget(server_id)
        try:
            self.storage.credentials.clear_server_secrets(server_id)
        except CredentialError:
            if row['sign_in'] is not None or any(secret_names(row, part) for part in (*SERVER_PARTS, SIGN_IN)):
                raise CredentialRefusedError(_('Could not remove the server’s secret values from the keyring. Unlock '
                                               'the keyring and retry.')) from None
        removed = bool(self.write(lambda: self.server_store.remove(server_id)))
        if removed:
            self._server_told(server_id, True)
        return self._out({'removed': removed})

    # A test, accepting, a tool's own settings, and the log.

    def test_server(self, params: Any) -> dict:
        """`servers/test`: try the server as given, as a job; its id at once. With `id`, a secret given as
        `{"secret": true}` is the one that server keeps, refused for a test of another command, arguments or
        address than the server's own."""
        params = own.params('servers/test', self._in(params))
        kept_id = params.get('id')
        old = self._server_row(kept_id) if kept_id is not None else None
        given_fields = {name: value for name, value in params.items() if name != 'id'}
        name = given_fields.get('name')
        if not isinstance(name, str) or len(name) > NAME_LENGTH or not NAME.fullmatch(name) or name.lower() == RESERVED:
            given_fields['name'] = old['name'] if old is not None else UNNAMED  # a test needs no name of its own
        fields, given = self._secrets_given(given_fields, old)
        if old is not None and fields.get('transport', old['transport']) == old['transport']:
            fields = dict({column: old[column] for column in SANDBOX}, **fields)  # run as it is kept
        self._sandbox_folders(fields)
        try:
            made = check(dict(fields, is_enabled=True))
        except ServerRefused as exc:
            raise _refused(exc) from None
        if _barred(made):
            raise invalid(stdio_refused(), ('transport',))
        same = old is not None and all(old[field] == made[field] for field in REACHED_AS)
        if old is not None and not same:
            for part in SERVER_PARTS:
                for name, value in made[part].items():
                    if value == SECRET and (part, name) not in given:
                        raise invalid(_('The secret {name} is kept for the server as it was saved, not for another '
                                        'command or address; enter its value to test this one.').format(name=name),
                                      (part, name))
        holder = self._holder()
        trial_id = f'{uuid.uuid4()}.test'  # its own log: never the held connection's, nor another trial's
        row = dict(made, id=trial_id, protocol_form=None, protocol_probed_at=None)
        secrets = _Secrets(self.storage.credentials, kept_id if same else None, given)
        tried = _tried(made)
        tests = self._tested

        def work(job):
            if holder is None:
                raise mcp_client.ClientError(_('Only Tureen’s daemon starts MCP servers; this one was not started.'))
            connection = holder.trial(row, secrets, signs_as=old if same else None)
            stopping = threading.Event()

            def stop(*_args):
                if not stopping.is_set():
                    stopping.set()
                    threading.Thread(target=connection.close, name='TureenMcpTestEnding', daemon=True).start()
            handler = job.cancel.connect(stop)
            try:
                job.progress(status='starting')
                connection.start()
                job.progress(status='listing')
                found = {name: (definition, mcp_client.fingerprint(definition))
                         for name, definition in connection.tools().items()}
                revision = connection.revision if connection.probed else None
            except mcp_client.SignInNeeded as error:
                from ..mcp.sign_in import header_words, signable
                if signable(made):
                    raise JobFailed(str(error), {'code': 'signIn'}) from None
                raise JobFailed(header_words(made['name']), {'code': 'header'}) from None
            except mcp_client.StartFailed as error:
                if not error.folders:
                    raise
                raise JobFailed(str(error), {'code': 'folders', 'folders': error.folders}) from None
            finally:
                if handler:
                    job.cancel.disconnect(handler)
                connection.close()
                holder.let_go(connection)
                _forget_log(holder.folder, trial_id)
            if job.cancel.is_cancelled():
                return None
            with self._lock:
                tests[job.id] = (kept_id, tried, found, revision)
                while len(tests) > TESTS_KEPT:
                    tests.popitem(last=False)
            return {'tools': [dict(described(definition), name=name, chat=chat_use(definition, mark, mark, None))
                              for name, (definition, mark) in sorted(found.items())]}
        title = _('Testing the server {name}').format(name=made['name'])
        return self._out({'jobId': self.start_job(TEST_JOB, title, work)})

    def accept_server_tools(self, params: Any) -> dict:
        """`servers/accept`: accept the tools named as last read, or every tool a test (`jobId`) found, its list
        kept as the server's own with the protocol form the test found; how many. Each tool's switch is left as it
        is."""
        params = own.params('servers/accept', self._in(params))
        server_id = params['id']
        row = self._server_row(server_id)
        store = self.server_store
        if 'jobId' in params:
            with self._lock:
                tested = self._tested.get(params['jobId'])
            if tested is None:
                raise invalid(_('That test is no longer known; test the server again.'), ('jobId',))
            tested_id, tried, found, revision = tested
            if (tested_id is not None and tested_id != server_id) or _tried(row) != tried:
                raise invalid(_('The server was tested as another program; test it again to accept its tools.'),
                              ('jobId',))
            listed: Optional[dict] = dict(found)
            names = list(found)
        else:
            listed, names, revision = None, params['tools'], None

        def accept() -> int:
            count = store.accept(server_id, names, listed=listed)
            if revision is not None:
                store.remember_form(server_id, revision)
            return count
        try:
            count = self.write(accept)
        except ServerNotFound:
            raise ServerNotFoundError(_('This server was removed.'), {'id': server_id}) from None
        self._server_told(server_id)
        return self._out({'accepted': count})

    def set_server_tool(self, params: Any) -> dict:
        """`servers/setTool`: a tool's own switch and trust level (null: its server's); both as its server's
        forgets the tool's own. Turned on, a tool is accepted as last read (decision 3)."""
        params = own.params('servers/setTool', self._in(params))
        server_id, tool = params['id'], params['tool']
        self._server_row(server_id)
        store = self.server_store
        on, trust = params['isEnabled'], params.get('trust')

        def change():
            if on:
                store.accept(server_id, [tool])
            if on and trust is None:
                store.clear_tool(server_id, tool)
            else:
                store.set_tool(server_id, tool, on, trust)
        try:
            self.write(change)
        except ServerNotFound:
            raise ServerNotFoundError(_('This server was removed.'), {'id': server_id}) from None
        self._server_told(server_id)
        return self._out({})

    def trust_server_tool(self, params: Any) -> dict:
        """`servers/trustTool`: trust a tool as read-only in chats, or no longer (`trusted`; WP-463), where its server says
        nothing of it. `fingerprint` is that of the definition the person looked at, as `servers/get` gave it. It accepts
        nothing and changes neither the tool's switch nor its trust level. ToolTrustRefusedError, in words, for one that cannot
        be trusted; to take the trust back is never refused."""
        params = own.params('servers/trustTool', self._in(params))
        server_id = params['id']
        store = self.server_store
        try:
            self.write(lambda: store.trust_for_chats(server_id, params['tool'], params['fingerprint'], params['trusted']))
        except ServerNotFound:
            raise ServerNotFoundError(_('This server was removed.'), {'id': server_id}) from None
        except TrustRefused as refused:
            raise ToolTrustRefusedError(str(refused), {'id': server_id, 'code': refused.code}) from None
        self._server_told(server_id)
        return self._out({})

    def server_log(self, params: Any) -> dict:
        """`servers/log`: the end of the server's standard-error log, as text (at most `LOG_BYTES`), and whether
        more came before it (`cut`): from its first whole line, or, where there is no line's end, from its first
        whole character; empty where there is none."""
        params = own.params('servers/log', self._in(params))
        self._server_row(params['id'])
        holder = self._holder()
        text, cut = '', False
        if holder is not None:
            try:
                with open(mcp_client.log_path(holder.folder, params['id']), 'rb') as file:
                    file.seek(0, os.SEEK_END)
                    size = file.tell()
                    cut = size > LOG_BYTES
                    file.seek(max(0, size - LOG_BYTES))
                    data = file.read(LOG_BYTES)
                if cut:  # from the first whole character
                    skip = 0
                    while skip < min(3, len(data)) and 0x80 <= data[skip] < 0xC0:
                        skip += 1
                    data = data[skip:]
                text = data.decode('utf-8', 'replace')
                if cut and '\n' in text[:-1]:  # from the first whole line, where one ends before the last
                    text = text.partition('\n')[2]
            except FileNotFoundError:
                pass
            except OSError as exc:
                log.warning('The log of the MCP server %s could not be read: %s', params['id'], exc)
        return self._out({'text': text, 'cut': cut})

    # What servers offer to read, for a person (see the module), off the writer.

    def list_server_resources(self, params: Any = None) -> dict:
        """`servers/resources`: without `id`, the `servers` that can be read from, by id and name; none of them is asked. With
        it, what that server offers: its `resources` and after them its templates, those that hold each word of `query`,
        at most `tools.resources.LISTED_MOST` from `offset`, how many there are (`count`), and whether its list was cut
        (`cut`). ServerReadError, in words, where it cannot be asked."""
        return self._list_resources(params, None)

    def _list_resources(self, params: Any, owner) -> dict:
        from ..tools.resources import LISTED_MOST, entries_of
        params = own.params('servers/resources', self._in(params or {}))
        outside = self._needs_context().outside_tools
        if 'id' not in params:
            return self._out({'servers': [{'id': row['id'], 'name': row['name']} for row in outside.readable()]})
        offset = params.get('offset', 0)

        def listed(row, stop):
            found, templates = outside.resources(row, stop), outside.resource_templates(row, stop)
            entries = entries_of(found, templates, params.get('query', '').split())
            return self._out({'resources': [
                {'name': entry.name, 'address': entry.address, 'isTemplate': entry.template, 'isHidden': entry.hidden,
                 'mediaType': entry.media, 'description': entry.description, 'blanks': entry.blanks}
                for entry in entries[offset:offset + LISTED_MOST]],
                'count': len(entries), 'offset': offset, 'cut': found.cut or templates.cut})
        return self._asked_server(params, owner, listed)

    def read_server_resource(self, params: Any) -> dict:
        """`servers/readResource`: one resource of a server by its `address` as shown. Of its parts the first that can be
        attached to a message, stored as an artifact (`artifactId`) that is let go once it is read to its end
        (`artifacts/read`), with its `kind` (`text`, `image`, `pdf`), `mediaType` and `size`; or `kind` `none` and `why`.
        `left`: how many other parts there are. ServerReadError, in words, where it cannot be read."""
        return self._read_resource(params, None)

    def _read_resource(self, params: Any, owner) -> dict:
        from ..tools.mcp import _text, scrubbed
        from ..tools.resources import listed_address
        params = own.params('servers/readResource', self._in(params))
        outside, address = self._needs_context().outside_tools, params['address']

        def read(row, stop):
            whole = listed_address(outside, row, address, stop)
            if whole is None:
                raise ServerReadError(_('The server {name} does not offer {address}.').format(
                    name=row['name'], address=_text(addresses.split(address).shown)), {'id': row['id'], 'code': 'notListed'})
            try:
                return scrubbed(outside.read_resource(row, whole, stop))
            except mcp_client.RemoteError as error:
                raise self._server_said(row, addresses.split(whole).out_of(str(error))) from None
        parts = self._asked_server(params, owner, read)
        looked = [_attachable(part) for part in parts]
        found = next((each for each in looked if isinstance(each, Attachable)), None)
        left = max(0, len(parts) - 1)
        if found is None:
            return self._out({'kind': 'none', 'why': looked[0] if looked else _('This resource holds nothing.'),
                              'left': left})
        return self._out({'kind': found.kind, 'artifactId': self._for_a_reader(found.data, found.media),
                          'mediaType': found.media, 'size': len(found.data), 'left': left})

    def list_server_prompts(self, params: Any = None) -> dict:
        """`servers/prompts`: the `prompts` of the server `id`, or without it of every server that can be read from, one after
        another, one that cannot be asked passed over; and whether a list was cut (`cut`). ServerReadError, in words, where
        the server named cannot be asked."""
        return self._list_prompts(params, None)

    def _list_prompts(self, params: Any, owner) -> dict:
        from ..tools.prompts import offered
        params = own.params('servers/prompts', self._in(params or {}))
        outside = self._needs_context().outside_tools

        def listed(row, stop):
            found = outside.prompts(row, stop)
            return offered(row, found), found.cut
        if 'id' in params:
            lists = [self._asked_server(params, owner, listed)]
        else:
            lists = []
            for row in outside.readable():
                try:
                    lists.append(self._asked_server(dict(params, id=row['id']), owner, listed))
                except ServerNotFoundError:
                    pass
                except ServerReadError as error:
                    if (error.data or {}).get('code') == 'stopped':
                        raise
        return self._out({'prompts': [prompt for prompts, _cut in lists for prompt in prompts],
                          'cut': any(cut for _prompts, cut in lists)})

    def get_server_prompt(self, params: Any) -> dict:
        """`servers/getPrompt`: what a server's prompt `name`, one of its list, puts into a message with its `arguments`: the
        `text`; with `attach`, the `attachments` that go beside it, each kept as `servers/readResource` keeps one, at most
        `attached_text.SERVED_MOST`; and what is `leftOut`, named. ServerReadError, in words, where it cannot be taken."""
        return self._get_prompt(params, None)

    def _get_prompt(self, params: Any, owner) -> dict:
        from ..tools.mcp import _text
        from ..tools.prompts import named, taken
        params = own.params('servers/getPrompt', self._in(params))
        outside, name = self._needs_context().outside_tools, params['name']

        def got(row, stop):
            prompt = named(outside.prompts(row, stop).entries, name)
            if prompt is None:
                raise ServerReadError(_('The server {name} offers no prompt {prompt}.').format(
                    name=row['name'], prompt=_text(name)), {'id': row['id'], 'code': 'notListed'})
            given = {(named(prompt.get('arguments'), key) or {'name': key})['name']: value
                     for key, value in params.get('arguments', {}).items()}
            return taken(outside.get_prompt(row, prompt['name'], given, stop), prompt['name'], row['name'])
        text, parts, left = self._asked_server(params, owner, got)
        attached: list = []
        for part in parts:
            found = _attachable(part.contents) if params.get('attach') and len(attached) < attached_text.SERVED_MOST else None
            if isinstance(found, Attachable) and (part.address or found.kind == 'image'):
                attached.append({'kind': found.kind, 'artifactId': self._for_a_reader(found.data, found.media),
                                 'mediaType': found.media, 'size': len(found.data), 'name': part.name,
                                 'address': part.address})
            else:
                left.append(part.name)
        return self._out({'text': text, 'attachments': attached, 'leftOut': list(dict.fromkeys(left))})

    def complete_server_prompt(self, params: Any) -> dict:
        """`servers/completePrompt`: the `values` a server suggests for the `argument` of its prompt `name`, begun with
        `value`; none where it cannot be asked, or says nothing in time."""
        return self._complete_prompt(params, None)

    def _complete_prompt(self, params: Any, owner) -> dict:
        from ..tools.prompts import named, suggested
        params = own.params('servers/completePrompt', self._in(params))
        outside = self._needs_context().outside_tools

        def completed(row, stop):
            prompt = named(outside.prompts(row, stop).entries, params['name'])
            argument = named(prompt.get('arguments'), params['argument']) if prompt is not None else None
            if prompt is None or argument is None:
                return []
            return suggested(outside.complete(row, prompt['name'], argument['name'], params['value'], stop))
        try:
            values = self._asked_server(params, owner, completed)
        except (ServerReadError, ServerNotFoundError):
            values = []
        return self._out({'values': values})

    def _asked_server(self, params: dict, owner, asked: Callable) -> Any:
        """`asked(row, stop)` of the server the call names, `stop` set as its `searchId` is cancelled; what fails as an
        error for a person."""
        from ..tools.mcp import _linked, _text
        row = self._server_row(params['id'])
        for on, said in ((row['is_enabled'], _('The server {name} is switched off.')),
                         (row['resources'], _('The switch Resources and Prompts of the server {name} is off.'))):
            if not on:
                raise ServerReadError(said.format(name=row['name']), {'id': row['id'], 'code': 'off'})
        cancel, stop = self._begin_search(owner, params.get('searchId')), threading.Event()
        unhook = _linked(cancel, stop)
        try:
            return asked(row, stop)
        except mcp_client.RemoteError as error:
            raise self._server_said(row, str(error)) from None
        except mcp_client.ClientError as error:
            code = ('stopped' if isinstance(error, mcp_client.RequestCancelled) else
                    'signIn' if isinstance(error, mcp_client.SignInNeeded) else
                    'notOffered' if isinstance(error, mcp_client.NotOffered) else 'failed')
            words = _('Operation stopped') if code == 'stopped' else _text(str(error))
            raise ServerReadError(words, {'id': row['id'], 'code': code}) from None
        finally:
            unhook()
            self._end_search(owner, params.get('searchId'), cancel)

    @staticmethod
    def _server_said(row: dict, words: str) -> ServerReadError:
        from ..tools.mcp import _said, _text
        return ServerReadError(_said(_text(words)), {'id': row['id'], 'code': 'refused'})

    # Signing in and out (see the module), off the writer.

    def _signing(self, server_id: str) -> tuple:
        """(the server's row, the daemon's sign-ins)."""
        row, holder = self._server_row(server_id), self._holder()
        if holder is None:
            raise SignInRefusedError(_('Only Tureen’s daemon signs in to MCP servers.'), {'id': server_id})
        return row, holder.sign_ins

    def sign_in_server(self, params: Any) -> dict:
        """`servers/signIn`: begin a sign-in to the server, for the person who asked: the sign-in server's `site`, and
        the address the browser `opens`, for that person's window alone."""
        from ..mcp.oauth_http import SignInFailed
        server_id = own.params('servers/signIn', self._in(params))['id']
        row, sign_ins = self._signing(server_id)
        try:
            begun = sign_ins.start(row)
        except SignInFailed as failed:
            data = {'id': server_id, 'code': failed.code}
            if failed.other is not None:
                data['server'] = failed.other
            raise SignInRefusedError(str(failed), data) from None
        return self._out({'site': begun.site, 'opens': begun.address})

    def give_up_sign_in(self, params: Any) -> dict:
        """`servers/giveUpSignIn`: end the sign-in under way for the server; nothing where there is none."""
        server_id = own.params('servers/giveUpSignIn', self._in(params))['id']
        holder = self._holder()
        if holder is not None:
            holder.sign_ins.give_up(server_id)
        return self._out({})

    def sign_out_server(self, params: Any) -> dict:
        """`servers/signOut`: forget the sign-in to the server; `revoked`, whether its sign-in server confirmed that it
        took the tokens back."""
        from ..mcp.oauth_http import SignInFailed
        server_id = own.params('servers/signOut', self._in(params))['id']
        row, sign_ins = self._signing(server_id)
        try:
            revoked = sign_ins.sign_out(row)
        except SignInFailed as failed:
            raise SignInRefusedError(str(failed), {'id': server_id, 'code': failed.code}) from None
        return self._out({'revoked': revoked})


def _forget_log(folder: str, server_id: str) -> None:
    """Remove the log a test wrote."""
    for path in (mcp_client.log_path(folder, server_id), mcp_client.log_path(folder, server_id) + '.1'):
        try:
            os.remove(path)
        except OSError:
            pass
