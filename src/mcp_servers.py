"""The outside MCP servers Tureen may use (step 6): each server's row (`mcp_servers`), the user's switch and trust level
for each of its tools (`mcp_server_tools`), and its tool list as last read, with the fingerprint the user accepted
for each tool (`mcp_server_tool_list`).

A server's row says whether it is required (a run fails when it does not start) and whether the agent's model may
answer its questions (off). Each tool in the list has the part of the name it is registered under (`registered`, see
below), and the definition the user accepted beside its fingerprint (`accepted_definition`), so that what changed since
can be shown. A server started over stdio may have a sandbox (step 7, WP-188): whether it runs contained (`contained`, off) and the further folders its sandbox shows (`contained_folders`, a
list of `{"path", "write"}`, read-only unless `write`); a server reached over HTTP has neither. Each folder is a full
path, given once, at most `MOST_CONTAINED`; whether it exists and may be given (`tools.contain.server_folder_fault`)
is the engine's to ask as it is given, since that reads the file system. That sandbox has a switch for the network
(step 9, WP-224): `contained_network`, on for a new server; off, a contained
server's sandbox has no network. A server over HTTP keeps the switch but nothing reads it, so that one moved from stdio
to HTTP is not refused for a switch the window no longer shows. Every server has a switch for telling it
the folders of an agent's run that asks while one of its calls waits (step 9, WP-232): `roots`, off for a new
server; read as a connection opens, where the client declares it (`mcp.client`). It is
not part of what makes a server another program. Nor is the switch for what a server offers to read and its prompts
(step 17, WP-366): `resources`, off for a new server of either transport; off, none of them is ever asked for.

**Signing in** (step 16, WP-357) to a server over HTTP. `client_id` is the id the person was given for Tureen by the
server's sign-in server, None for none; it is no secret. Its secret is one, and the row holds `SECRET` for it
(`client_secret`) or None. How the sign-in is (`sign_in`, what `mcp.sign_in` keeps: no token, no secret) is Tureen's own to
write (`keep_sign_in`), and goes with the address it was made for.

**Registered names.** A tool is registered as `server__part` (`tools.mcp`). Its part is given when the tool is first
kept in the list and stays with it while its row lives, so a tool listed later never takes an earlier one's name:
the tool's own name, each character outside `[A-Za-z0-9_-]` written `_`, cut to fit 64 in all, and made unique within
the server by a number at its end (`_2`, `_3`, ...); of the tools first kept together, those whose own name needs no
change are given theirs first. A part goes with its row (the tool no longer listed, S21, the server removed), and only
then may another tool be given it. Renaming the server keeps every part that still fits the new prefix; one too long
for it is given another, as a new tool would be.

A server's name is the prefix of its tools' names (`server__tool`, at most 64 characters in all): letters and digits,
with single hyphens or underscores between them, never `tureen`, and no other server's, case aside. A secret
environment value or header is `{"secret": true}` in its row; its value is in the keyring (`credentials`), never here. An
environment value that changes which program runs (`DENIED`: `LD_PRELOAD`, `PYTHONPATH` and their like) is refused;
`PATH` is not.
Changing a server's command, arguments or address makes it another program (S21): its rules, its tools' rows and its
tool list with the accepted fingerprints are removed, and its protocol form is forgotten, in the same transaction.

A tool in the list is new while the user has accepted none of it, and changed while what was read differs from what
was accepted. Accepting a tool leaves its switch as the user set it: a tool switched off stays off, and one with no
switch of its own is on once accepted. Turning a tool on accepts it (decision 3), which is the engine's to do.

**Trusted for chats** (step 24, WP-463): the fingerprint of a tool the person trusts as read-only in chats (`trusted`, None for
none; `trust_for_chats`), where its server says nothing of it (`tools.types.chat_use`). It is not the tool's trust level, which
says when to ask. It holds for the one definition the person accepted and looked at: the first list that gives another takes
it away, in the same transaction, so that the old definition come back is not trusted, nor the new one accepted. It goes with
the tool's row, and neither the servers' export nor the settings file has it.

**In the Flatpak** (CF4) no server is started over stdio (`flatpak`). Callers write on the writer thread. A rule
removed with a server is told through the settings store, as `rule_store` tells its own.
"""
import copy
import json
import posixpath
import re
import sqlite3
import time
import uuid
from gettext import gettext as _
from typing import Iterable, Optional
from urllib.parse import urlsplit

from .mcp_import import NAME, NAME_LENGTH, RESERVED
from .settings_store import SET_BY, SettingsChange
from .store_common import Repository
from .tools.types import TRUSTED, UNMARKED, kept_chat_use

TRANSPORTS = ('stdio', 'http')
TRUST = ('ask', 'ask_writes', 'never_ask')
# A name: letters and digits, with single hyphens or underscores between them, so that `__` in `server__tool` is
# always the join (`mcp_import.NAME`). At most 32 characters, which leaves the tool's part 30 of the 64 a provider takes.
SECRET = {'secret': True}
# Why a tool was not trusted for chats: it cannot be used now (not listed, not accepted, not readable, or it or its server is
# off); it is not the definition the person looked at; its server does say whether it is read-only.
UNAVAILABLE, STALE, INELIGIBLE = TRUST_REFUSED = ('unavailable', 'stale', 'ineligible')
# The environment values a stdio server's row may not set, since each changes which program runs, or what it loads
# into itself, rather than what the server does (C19). From goose (block/goose v1.1.0,
# crates/goose/src/agents/extension.rs, `DISALLOWED_KEYS`), its names for Linux and macOS: the dynamic linker's, and
# Python's, Node's, Ruby's, Java's and Go's. Its `PATH` is left out: decision 7 lets a row set it. Its Windows names
# (`PATHEXT`, `SystemRoot`, `windir`, `APPINIT_DLLS`, `SESSIONNAME`, `ComSpec`, `TEMP`, `TMP`, `LOCALAPPDATA`,
# `USERPROFILE`, `HOMEDRIVE`, `HOMEPATH`) name nothing that changes a program here and are left out too.
DENIED_GOOSE = ('LD_LIBRARY_PATH', 'LD_PRELOAD', 'LD_AUDIT', 'LD_DEBUG', 'LD_BIND_NOW', 'LD_ASSUME_KERNEL',
                'DYLD_LIBRARY_PATH', 'DYLD_INSERT_LIBRARIES', 'DYLD_FRAMEWORK_PATH',
                'PYTHONPATH', 'PYTHONHOME', 'NODE_OPTIONS', 'RUBYOPT', 'GEM_PATH', 'GEM_HOME', 'CLASSPATH',
                'GO111MODULE', 'GOROOT')
# Added here, of the same kind: a script every non-interactive bash or sh runs first (`BASH_ENV`, `ENV`); Python's
# startup code beside its path (`PYTHONSTARTUP` runs only interactively, `PYTHONUSERBASE` adds a folder of modules);
# Node's and Perl's folders of modules and Perl's options; the options every Java program reads; glibc's character
# conversion modules, which it loads as code.
DENIED_HERE = ('BASH_ENV', 'ENV', 'PYTHONUSERBASE', 'NODE_PATH', 'PERL5LIB', 'PERL5OPT', 'PERLLIB',
               'JAVA_TOOL_OPTIONS', '_JAVA_OPTIONS', 'GCONV_PATH')
DENIED = frozenset(DENIED_GOOSE + DENIED_HERE)
ENVIRONMENT_NAME = re.compile(r'[A-Za-z_][A-Za-z0-9_]*')
HEADER_NAME = re.compile(r"[!#$%&'*+.^_`|~0-9A-Za-z-]+")
# What a server's row holds that a caller gives, and those of them that belong to one transport alone.
FIELDS = ('name', 'transport', 'command', 'arguments', 'working_folder', 'environment', 'url', 'headers', 'is_enabled',
          'is_required', 'model_answers', 'trust', 'start_seconds', 'call_seconds', 'contained', 'contained_folders',
          'contained_network', 'roots', 'resources', 'client_id', 'client_secret')
STDIO_ONLY = ('command', 'arguments', 'working_folder', 'environment')
HTTP_ONLY = ('url', 'headers', 'client_id', 'client_secret')
FLAGS = ('is_enabled', 'is_required', 'model_answers', 'contained', 'contained_network', 'roots',
         'resources')
DEFAULTS: dict = {'command': None, 'arguments': [], 'working_folder': None, 'environment': {}, 'url': None, 'headers': {},
            'is_enabled': True, 'is_required': False, 'model_answers': False, 'trust': 'ask', 'start_seconds': None,
            'call_seconds': None, 'contained': False, 'contained_folders': [], 'contained_network': True,
            'roots': False, 'resources': False, 'client_id': None, 'client_secret': None}
# What a row keeps as JSON text.
JSON_FIELDS = ('arguments', 'environment', 'headers', 'contained_folders')
# A client id: printable ASCII (RFC 6749's VSCHAR), with no space at either end.
CLIENT_ID = re.compile(r'[\x21-\x7e](?:[\x20-\x7e]{0,2046}[\x21-\x7e])?')
# The part of a server's secrets its sign-in's are, and the names there of the client secret and of the tokens
# (`credentials.SIGN_IN`, and `mcp.sign_in`'s own; a test holds them together).
SIGN_IN, CLIENT, TOKENS = 'signIn', 'client', 'tokens'
# The most further folders a server's sandbox shows.
MOST_CONTAINED = 16
# A change of these makes the server another program (S21).
PROGRAM = ('command', 'arguments', 'url')

# `registered` is the part of its registered name each tool keeps, unique within its server; `accepted_definition` the
# definition the user accepted, beside its fingerprint. Version 47 makes the table so; `TRUSTED_MIGRATION` adds the last column.
TOOL_LIST = '''CREATE TABLE mcp_server_tool_list(
    server_id TEXT NOT NULL REFERENCES mcp_servers(id) ON DELETE CASCADE,
    tool TEXT NOT NULL,
    definition TEXT NOT NULL,
    fingerprint TEXT NOT NULL,
    accepted TEXT,
    left_out TEXT,
    read_at REAL NOT NULL,
    accepted_at REAL,
    registered TEXT,
    accepted_definition TEXT,
    PRIMARY KEY(server_id, tool)) WITHOUT ROWID'''
# Version 64: the fingerprint of a tool the person trusts as read-only in chats; none for those there are.
TRUSTED_MIGRATION = 'ALTER TABLE mcp_server_tool_list ADD COLUMN trusted TEXT;'
TOOL_LIST_INDEX = ('CREATE UNIQUE INDEX mcp_server_tool_list_registered '
                   'ON mcp_server_tool_list(server_id, registered)')
# A registered name's length at most, and the join of its server's name and its part.
REGISTERED_LENGTH = 64
JOIN = '__'
_OUTSIDE_CHARACTER = re.compile(r'[^A-Za-z0-9_-]')


def outside_part(tool: str) -> str:
    """A tool's own name as its registered name holds it, before it is cut to fit: each character a tool's name may
    not have written `_`."""
    return _OUTSIDE_CHARACTER.sub('_', tool)


def _fit_names(conn, server_id: str, server_name: str) -> None:
    """Give a part to each of a server's kept tools that has none, or one too long for `server_name` (see the
    module); a part that fits is never changed."""
    room = REGISTERED_LENGTH - len(server_name) - len(JOIN)
    rows = conn.execute('SELECT tool, registered FROM mcp_server_tool_list WHERE server_id=? ORDER BY tool',
                        (server_id,)).fetchall()
    taken = {part for _tool, part in rows if part is not None and len(part) <= room}
    wanting = [tool for tool, part in rows if part is None or len(part) > room]
    wanting.sort(key=lambda tool: (not (outside_part(tool) == tool and len(tool) <= room), tool))
    for tool in wanting:
        part = outside_part(tool)[:room] or '_'
        found, number = part, 2
        while found in taken:
            suffix = f'_{number}'
            found = part[:room - len(suffix)] + suffix
            number += 1
        taken.add(found)
        conn.execute('UPDATE mcp_server_tool_list SET registered=? WHERE server_id=? AND tool=?',
                     (found, server_id, tool))


class ServerRefused(ValueError):
    """A server that cannot be kept as given: the words say why, `field` names what (a column's name)."""

    def __init__(self, message: str, field: str):
        super().__init__(message)
        self.field = field


class ServerNotFound(KeyError):
    """No server of that id."""


class TrustRefused(ValueError):
    """A tool that cannot be trusted for chats as asked: the words say why, `code` is one of `TRUST_REFUSED`."""

    def __init__(self, message: str, code: str):
        super().__init__(message)
        self.code = code


def _name(name) -> str:
    if not isinstance(name, str) or len(name) > NAME_LENGTH or not NAME.fullmatch(name):
        raise ServerRefused(_('A server’s name may hold letters and digits, with single hyphens or underscores '
                              'between them, up to {count} characters.').format(count=NAME_LENGTH), 'name')
    if name.lower() == RESERVED:
        raise ServerRefused(_('The name tureen is Tureen’s own; choose another name for this server.'), 'name')
    return name


def _values(values, field: str, names: re.Pattern) -> dict:
    """Environment values or headers: each name to its text, or `SECRET`."""
    if not isinstance(values, dict):
        raise ServerRefused(f'{field} is an object', field)
    for name, value in values.items():
        if not isinstance(name, str) or not names.fullmatch(name):
            raise ServerRefused((_('{name} is not a valid name for an environment value.') if field == 'environment'
                                 else _('{name} is not a valid name for a header.')).format(name=name), field)
        if value != SECRET and not isinstance(value, str) or isinstance(value, str) and '\0' in value:
            raise ServerRefused(_('The value of {name} is text, or marked secret.').format(name=name), field)
        if field == 'environment' and name in DENIED:
            raise ServerRefused(_('{name} changes which program a server runs, so a server may not be given it.')
                                .format(name=name), field)
        if field == 'headers' and isinstance(value, str) and ('\r' in value or '\n' in value):
            raise ServerRefused(_('The value of the header {name} is on one line.').format(name=name), field)
    return dict(values)


def _port_fits(parts) -> bool:
    try:
        port = parts.port
    except ValueError:
        return False
    return port is None or 1 <= port <= 65535


def check(server: dict) -> dict:
    """A server's fields as a row keeps them, every one of `FIELDS` filled (`DEFAULTS` for those not given), checked
    against one another and against the table's own check: ServerRefused, in words, for the first that does not
    fit. Whether another server has its name is the repository's to say."""
    unknown = set(server) - set(FIELDS)
    if unknown:
        raise ServerRefused(f'No field {sorted(unknown)[0]}', sorted(unknown)[0])
    made = dict(copy.deepcopy(DEFAULTS), **server)
    _name(made['name'])
    transport = made['transport']
    if transport not in TRANSPORTS:
        raise ServerRefused(_('A server is started over stdio or reached over HTTP.'), 'transport')
    others = HTTP_ONLY if transport == 'stdio' else STDIO_ONLY
    for field in others:
        if made[field] != DEFAULTS[field]:
            raise ServerRefused(_('A server started over stdio has a command, arguments, a working folder and '
                                  'environment values; one reached over HTTP has an address and headers.'), field)
    if transport == 'stdio':
        if not isinstance(made['command'], str) or not made['command'].strip() or '\0' in made['command']:
            raise ServerRefused(_('A server started over stdio needs a command.'), 'command')
    else:
        url = made['url']
        try:
            parts = urlsplit(url) if isinstance(url, str) and not any(c.isspace() for c in url) else None
        except ValueError:  # a bracket not closed
            parts = None
        if parts is None or parts.scheme not in ('http', 'https') or not parts.hostname:
            raise ServerRefused(_('A server reached over HTTP needs an address that begins with http:// or '
                                  'https://.'), 'url')
        if any(ord(character) < 32 or ord(character) == 127 for character in url) or not _port_fits(parts):
            raise ServerRefused(_('An address holds no control characters, and a port it names is a number from 1 '
                                  'to 65535.'), 'url')
    arguments = made['arguments']
    if not isinstance(arguments, list) or not all(isinstance(word, str) and '\0' not in word for word in arguments):
        raise ServerRefused(_('Each argument is text.'), 'arguments')
    folder = made['working_folder']
    if folder is not None and (not isinstance(folder, str) or not posixpath.isabs(folder) or '\0' in folder):
        raise ServerRefused(_('The working folder is a full path, beginning with /.'), 'working_folder')
    made['environment'] = _values(made['environment'], 'environment', ENVIRONMENT_NAME)
    made['headers'] = _values(made['headers'], 'headers', HEADER_NAME)
    if made['client_id'] is not None and not (isinstance(made['client_id'], str)
                                              and CLIENT_ID.fullmatch(made['client_id'])):
        raise ServerRefused(_('A client id is letters, digits and signs on one line, with no space at either end.'),
                            'client_id')
    if made['client_secret'] is not None and (made['client_secret'] != SECRET or made['client_id'] is None):
        raise ServerRefused(_('A client secret goes with a client id.'), 'client_secret')
    for field in FLAGS:
        if not isinstance(made[field], bool):
            raise ServerRefused(f'{field} is true or false', field)
    if made['trust'] not in TRUST:
        raise ServerRefused(_('The trust level is one of ask, ask_writes and never_ask.'), 'trust')
    for field in ('start_seconds', 'call_seconds'):
        seconds = made[field]
        if seconds is not None and (isinstance(seconds, bool) or not isinstance(seconds, (int, float))
                                    or not 0 < seconds < float('inf')):
            raise ServerRefused(_('A time limit is a number of seconds above 0.'), field)
    made['contained_folders'] = _contained_folders(made['contained_folders'])
    if transport != 'stdio' and (made['contained'] or made['contained_folders']):
        raise ServerRefused(_('Only a server started over stdio can run in a sandbox.'),
                            'contained' if made['contained'] else 'contained_folders')
    return made


def _contained_folders(folders) -> list:
    """A sandbox's further folders as a row keeps them: each `{"path", "write"}`, a full path as `normpath` leaves
    it, given once, at most `MOST_CONTAINED`."""
    field = 'contained_folders'
    if not isinstance(folders, list) or not all(isinstance(item, dict) and set(item) == {'path', 'write'}
                                                 for item in folders):
        raise ServerRefused('Each folder of a sandbox is an object with path and write.', field)
    for item in folders:
        path = item['path']
        if not isinstance(path, str) or '\0' in path or not posixpath.isabs(path) or posixpath.normpath(path) != path:
            raise ServerRefused(_('A folder is a full path, beginning with /.'), field)
        if not isinstance(item['write'], bool):
            raise ServerRefused('A folder’s write is true or false.', field)
    if len({item['path'] for item in folders}) != len(folders):
        raise ServerRefused('A sandbox names a folder twice.', field)
    if len(folders) > MOST_CONTAINED:
        raise ServerRefused(_('A server’s sandbox has at most {count} further folders.').format(count=MOST_CONTAINED),
                            field)
    return [{'path': item['path'], 'write': item['write']} for item in folders]


def resets(old: dict, made: dict) -> bool:
    """Whether a server whose row is `old`, changed to `made` (as `check` makes it), becomes another program (S21):
    `update` then removes what it earned. Asked beforehand by an import of the settings file, which says so."""
    return any(made[field] != old[field] for field in PROGRAM)


def secret_names(row: dict, part: str) -> set:
    """The names of a row's environment values or headers (`part`) whose value is in the keyring; of `SIGN_IN`, the
    client secret's where it has one."""
    if part == SIGN_IN:
        return {CLIENT} if row['client_secret'] is not None else set()
    return {name for name, value in row[part].items() if value == SECRET}


def _row(row) -> dict:
    found = dict(row)
    for field in JSON_FIELDS:
        found[field] = json.loads(found[field])
    for field in FLAGS:
        found[field] = bool(found[field])
    found['client_secret'] = dict(SECRET) if found['client_secret'] else None
    found['sign_in'] = json.loads(found['sign_in']) if found['sign_in'] else None
    return found


def _tool(row) -> dict:
    found = dict(row)
    found['definition'] = json.loads(found['definition'])
    accepted = found.get('accepted_definition')
    found['accepted_definition'] = json.loads(accepted) if accepted is not None else None
    found['mark'] = ('new' if found['accepted'] is None else
                     'changed' if found['accepted'] != found['fingerprint'] else None)
    return found


def _text(value) -> str:
    return json.dumps(value, ensure_ascii=False, separators=(',', ':'))


def _columns(made: dict) -> list:
    """A checked server's `FIELDS` as the table keeps them."""
    return [_text(made[field]) if field in JSON_FIELDS else
            int(made[field] is not None) if field == 'client_secret' else made[field] for field in FIELDS]


class McpServerDatabase(Repository):
    """The server tables over the shared connections; a rule removed with a server is told through `settings` (a
    `SettingsDatabase`)."""

    def __init__(self, connections, settings):
        super().__init__(connections)
        self.settings = settings

    # Reading.

    def servers(self) -> list:
        """Every server, by name, case aside."""
        with self._get_conn() as conn:
            rows = conn.execute('SELECT * FROM mcp_servers ORDER BY lower(name), name').fetchall()
        return [_row(row) for row in rows]

    def get(self, server_id: str) -> Optional[dict]:
        with self._get_conn() as conn:
            row = conn.execute('SELECT * FROM mcp_servers WHERE id=?', (server_id,)).fetchone()
        return None if row is None else _row(row)

    def named(self, name: str) -> Optional[dict]:
        """The server of this name, case aside."""
        with self._get_conn() as conn:
            row = conn.execute('SELECT * FROM mcp_servers WHERE lower(name)=lower(?)', (name,)).fetchone()
        return None if row is None else _row(row)

    def check(self, server: dict, server_id: Optional[str] = None) -> dict:
        """`check(server)`, and that no server but `server_id` has its name."""
        made = check(server)
        holder = self.named(made['name'])
        if holder is not None and holder['id'] != server_id:
            raise ServerRefused(_('Another server is already named {name}.').format(name=holder['name']), 'name')
        return made

    # Writing.

    def add(self, server: dict, server_id: Optional[str] = None, added_by: str = 'preferences',
            added_ref: Optional[str] = None, at: Optional[float] = None) -> dict:
        """Keep a new server (`FIELDS`, `DEFAULTS` for those not given), under `server_id` (a new one when None);
        its row. ServerRefused, in words, for one that does not fit or a name another server has."""
        if added_by not in SET_BY:
            raise ValueError(f'Unknown origin {added_by!r}')
        server_id = server_id or str(uuid.uuid4())
        at = time.time() if at is None else at
        with self._get_conn() as conn:
            conn.execute('BEGIN IMMEDIATE')
            made = self.check(server)
            names = ', '.join(FIELDS)
            try:
                conn.execute(f'''INSERT INTO mcp_servers(id, {names}, added_by, added_ref, added_at, updated_at)
                                 VALUES (?, {', '.join('?' * len(FIELDS))}, ?, ?, ?, ?)''',
                             (server_id, *_columns(made), added_by, added_ref, at, at))
            except sqlite3.IntegrityError as exc:
                raise self._refused(exc) from None
            row = conn.execute('SELECT * FROM mcp_servers WHERE id=?', (server_id,)).fetchone()
            conn.commit()
        return _row(row)

    def update(self, server_id: str, changes: dict, at: Optional[float] = None) -> tuple:
        """Change what `changes` gives of a server (`FIELDS`); (its row, whether it became another program). When
        its command, arguments or address change (S21), its rules, its tools' rows and its tool list go, and its
        protocol form and its sign-in are forgotten, in the same transaction. ServerNotFound for an id no server has; ServerRefused
        as `add`."""
        at = time.time() if at is None else at
        with self._get_conn() as conn:
            conn.execute('BEGIN IMMEDIATE')
            old = conn.execute('SELECT * FROM mcp_servers WHERE id=?', (server_id,)).fetchone()
            if old is None:
                raise ServerNotFound(server_id)
            old = _row(old)
            made = self.check(dict({field: old[field] for field in FIELDS}, **changes), server_id)
            reset = resets(old, made)
            assignments = ', '.join(f'{field}=?' for field in FIELDS)
            try:
                conn.execute(f'UPDATE mcp_servers SET {assignments}, updated_at=? WHERE id=?',
                             (*_columns(made), at, server_id))
            except sqlite3.IntegrityError as exc:
                raise self._refused(exc) from None
            rules = self._forget(conn, server_id) if reset else []
            if made['name'] != old['name']:
                _fit_names(conn, server_id, made['name'])
            row = conn.execute('SELECT * FROM mcp_servers WHERE id=?', (server_id,)).fetchone()
            conn.commit()
        self._told(rules)
        return _row(row), reset

    def remove(self, server_id: str) -> bool:
        """Forget a server, with its rules, its tools' rows and its tool list; whether there was one."""
        with self._get_conn() as conn:
            conn.execute('BEGIN IMMEDIATE')
            rules = [row[0] for row in conn.execute('SELECT id FROM approval_rules WHERE server_id=?', (server_id,))]
            removed = conn.execute('DELETE FROM mcp_servers WHERE id=?', (server_id,)).rowcount > 0
            conn.commit()
        self._told(rules)
        return removed

    def remember_form(self, server_id: str, form: Optional[str], at: Optional[float] = None) -> bool:
        """Keep the protocol form a server answered with, and when (C57); None forgets it. Whether there is one."""
        at = time.time() if at is None else at
        with self._get_conn() as conn:
            changed = conn.execute('UPDATE mcp_servers SET protocol_form=?, protocol_probed_at=? WHERE id=?',
                                   (form, None if form is None else at, server_id)).rowcount > 0
            conn.commit()
        return changed

    def keep_sign_in(self, server_id: str, url: str, state: dict) -> bool:
        """Keep how the sign-in to a server is (`mcp.sign_in`), while its address is still `url`; whether it is."""
        with self._get_conn() as conn:
            kept = conn.execute('UPDATE mcp_servers SET sign_in=? WHERE id=? AND url=?',
                                (_text(state) if state else None, server_id, url)).rowcount > 0
            conn.commit()
        return kept

    @staticmethod
    def _forget(conn, server_id: str) -> list:
        """S21: what the server earned as another program is removed; the ids of its rules that went."""
        rules = [row[0] for row in conn.execute('SELECT id FROM approval_rules WHERE server_id=?', (server_id,))]
        conn.execute('DELETE FROM approval_rules WHERE server_id=?', (server_id,))
        conn.execute('DELETE FROM mcp_server_tools WHERE server_id=?', (server_id,))
        conn.execute('DELETE FROM mcp_server_tool_list WHERE server_id=?', (server_id,))
        conn.execute('UPDATE mcp_servers SET protocol_form=NULL, protocol_probed_at=NULL, sign_in=NULL WHERE id=?',
                     (server_id,))
        return rules

    def _told(self, rules: list) -> None:
        for rule_id in rules:
            self.settings.tell(SettingsChange('approval_rules', row=rule_id))

    @staticmethod
    def _refused(exc: sqlite3.IntegrityError) -> ServerRefused:
        """The table's own refusal, in words: what `check` lets through is never refused, but for a name another
        server took between the look and the write."""
        if 'UNIQUE' in str(exc):
            return ServerRefused(_('Another server already has this name.'), 'name')
        return ServerRefused(_('A server started over stdio has a command, arguments, a working folder and '
                               'environment values; one reached over HTTP has an address and headers.'), 'transport')

    def tool_counts(self) -> dict:
        """Each server's id with tools kept to (how many are accepted as they are now, how many are new or
        changed)."""
        with self._get_conn() as conn:
            rows = conn.execute('''SELECT server_id, SUM(accepted IS NOT NULL AND accepted = fingerprint),
                                   SUM(accepted IS NULL OR accepted != fingerprint) FROM mcp_server_tool_list
                                   GROUP BY server_id''').fetchall()
        return {row[0]: (row[1] or 0, row[2] or 0) for row in rows}

    # Each tool's switch and trust level: a row only for a tool the user changed.

    def tool_switches(self, server_id: str) -> list:
        with self._get_conn() as conn:
            rows = conn.execute('SELECT * FROM mcp_server_tools WHERE server_id=? ORDER BY tool',
                                (server_id,)).fetchall()
        return [dict(row, is_enabled=bool(row['is_enabled'])) for row in rows]

    def set_tool(self, server_id: str, tool: str, is_enabled: bool = True, trust: Optional[str] = None) -> None:
        """A tool's switch and its own trust level (None: its server's). ServerNotFound for no such server."""
        if not isinstance(tool, str) or not tool:
            raise ValueError('A tool has a name')
        if trust is not None and trust not in TRUST:
            raise ValueError(f'Unknown trust level {trust!r}')
        with self._get_conn() as conn:
            conn.execute('BEGIN IMMEDIATE')
            if not conn.execute('SELECT 1 FROM mcp_servers WHERE id=?', (server_id,)).fetchone():
                raise ServerNotFound(server_id)
            conn.execute('INSERT OR REPLACE INTO mcp_server_tools(server_id, tool, is_enabled, trust) VALUES (?, ?, ?, ?)',
                         (server_id, tool, int(bool(is_enabled)), trust))
            conn.commit()

    def clear_tool(self, server_id: str, tool: str) -> bool:
        """A tool back to its server's switch and trust level; whether it had its own."""
        with self._get_conn() as conn:
            cleared = conn.execute('DELETE FROM mcp_server_tools WHERE server_id=? AND tool=?',
                                   (server_id, tool)).rowcount > 0
            conn.commit()
        return cleared

    # The tool list as last read, and what the user accepted of it.

    def tool_list(self, server_id: str) -> list:
        """The server's tools as last read, by name: each with its `definition`, `fingerprint`, the `accepted`
        fingerprint (None for none), `left_out` (why the registry left it out, a code of `tools.mcp.LEFT_OUT`, or
        None), `registered` (the part of its registered name, see the module), `read_at`, `accepted_at` and its
        `mark`: `new`, `changed`, or None once what was read is what was accepted; and `trusted`, the fingerprint the
        person trusts for chats, or None."""
        with self._get_conn() as conn:
            rows = conn.execute('SELECT * FROM mcp_server_tool_list WHERE server_id=? ORDER BY tool',
                                (server_id,)).fetchall()
        return [_tool(row) for row in rows]

    def kept_tool(self, server_id: str, tool: str) -> Optional[dict]:
        """One tool of `tool_list`; None where the server's list has none of that name."""
        with self._get_conn() as conn:
            row = conn.execute('SELECT * FROM mcp_server_tool_list WHERE server_id=? AND tool=?',
                               (server_id, tool)).fetchone()
        return _tool(row) if row is not None else None

    def trust_for_chats(self, server_id: str, tool: str, fingerprint: str, trusted: bool) -> None:
        """Trust the tool, whose definition of that `fingerprint` the person looked at, as read-only in chats, or no longer
        (see the module). To trust, checked in the write's own transaction, TrustRefused where it cannot be; to take it back is
        never refused, whatever the tool is by now. ServerNotFound for no such server."""
        with self._get_conn() as conn:
            conn.execute('BEGIN IMMEDIATE')
            server = conn.execute('SELECT is_enabled FROM mcp_servers WHERE id=?', (server_id,)).fetchone()
            if server is None:
                raise ServerNotFound(server_id)
            if trusted:
                self._may_trust(conn, server_id, bool(server[0]), tool, fingerprint)
            conn.execute('UPDATE mcp_server_tool_list SET trusted=? WHERE server_id=? AND tool=?',
                         (fingerprint if trusted else None, server_id, tool))
            conn.commit()

    @staticmethod
    def _may_trust(conn, server_id: str, on: bool, tool: str, fingerprint: str) -> None:
        row = conn.execute('SELECT * FROM mcp_server_tool_list WHERE server_id=? AND tool=?', (server_id, tool)).fetchone()
        kept = _tool(row) if row is not None else None
        if kept is not None and (kept['fingerprint'] != fingerprint or kept['accepted'] not in (None, fingerprint)):
            raise TrustRefused(_('This tool changed since the page showed it. Look at it again before you trust it for '
                                 'chats.'), STALE)
        off = conn.execute('SELECT 1 FROM mcp_server_tools WHERE server_id=? AND tool=? AND is_enabled=0',
                           (server_id, tool)).fetchone() is not None
        if kept is None or kept['accepted'] is None or kept['left_out'] is not None or off or not on:
            raise TrustRefused(_('This tool cannot be trusted for chats now: it or its server is off, it is not accepted, or '
                                 'Tureen cannot use it.'), UNAVAILABLE)
        if kept_chat_use(kept) not in (UNMARKED, TRUSTED):
            raise TrustRefused(_('This tool cannot be trusted for chats: its server says that it may change things, or says '
                                 'it in a way Tureen can’t read.'), INELIGIBLE)

    def keep_tool_list(self, server_id: str, tools: dict, at: Optional[float] = None) -> None:
        """Keep the list a server gave, in place of the one before: `tools` from each tool's name to (its definition,
        its fingerprint). A tool kept before keeps what was accepted of it and its registered name, and is no longer
        left out; one whose fingerprint is another is no longer trusted for chats; a new one is given its name (see the
        module); a tool no longer listed is dropped. ServerNotFound for no such server."""
        at = time.time() if at is None else at
        with self._get_conn() as conn:
            conn.execute('BEGIN IMMEDIATE')
            self._keep(conn, server_id, tools, at)
            conn.commit()

    @staticmethod
    def _keep(conn, server_id: str, tools: dict, at: float) -> None:
        server = conn.execute('SELECT name FROM mcp_servers WHERE id=?', (server_id,)).fetchone()
        if not server:
            raise ServerNotFound(server_id)
        listed = list(tools)
        conn.execute(f'''DELETE FROM mcp_server_tool_list WHERE server_id=?
                         AND tool NOT IN ({', '.join('?' * len(listed))})''', (server_id, *listed))
        for tool, (definition, fingerprint) in tools.items():
            conn.execute('''INSERT INTO mcp_server_tool_list(server_id, tool, definition, fingerprint, read_at)
                            VALUES (?, ?, ?, ?, ?) ON CONFLICT(server_id, tool) DO UPDATE SET
                            definition=excluded.definition, fingerprint=excluded.fingerprint, left_out=NULL,
                            read_at=excluded.read_at, trusted=CASE WHEN mcp_server_tool_list.fingerprint=excluded.fingerprint
                            THEN mcp_server_tool_list.trusted END''',
                         (server_id, tool, _text(definition), fingerprint, at))
        _fit_names(conn, server_id, server[0])

    def accept(self, server_id: str, tools: Iterable[str], at: Optional[float] = None,
               listed: Optional[dict] = None) -> int:
        """Accept these tools as they were last read, each one's switch left as the user set it (see the module);
        how many there were. With `listed` (as `keep_tool_list` takes it), that list is kept first, in the same
        transaction."""
        at = time.time() if at is None else at
        with self._get_conn() as conn:
            conn.execute('BEGIN IMMEDIATE')
            if listed is not None:
                self._keep(conn, server_id, listed, at)
            count = 0
            for tool in tools:
                count += conn.execute('''UPDATE mcp_server_tool_list SET accepted=fingerprint,
                                         accepted_definition=definition, accepted_at=?
                                         WHERE server_id=? AND tool=?''', (at, server_id, tool)).rowcount
            conn.commit()
        return count

    def leave_out(self, server_id: str, tool: str, reason: Optional[str]) -> bool:
        """Mark a kept tool left out of the registry, with why (a code of `tools.mcp.LEFT_OUT`; None: taken in
        again); whether it is kept."""
        with self._get_conn() as conn:
            marked = conn.execute('UPDATE mcp_server_tool_list SET left_out=? WHERE server_id=? AND tool=?',
                                  (reason, server_id, tool)).rowcount > 0
            conn.commit()
        return marked
