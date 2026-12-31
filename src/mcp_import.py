"""Import and export of outside MCP servers in the forms other programs write (step 6, WP-157). Headless: the page
(`widgets.mcp_servers`) asks for the file, reads or writes its bytes, and adds each server through the engine; no
engine call takes or gives a file's path.

**Read** (`read`): the `mcpServers` object Claude Desktop and Claude Code write (`command`, `args`, `env`, `cwd`, or
`url` with `headers`; Claude Code's `type` `stdio`, `http` or `sse`), VS Code's `servers` (at the top of its
`mcp.json`, or under `mcp` in its settings) with its `type` and `inputs`, and goose's `extensions` (`cmd`, `args`,
`envs`, `env_keys`, `uri`, `headers`, `timeout`, `type` `stdio`, `streamable_http` or `sse`). goose writes YAML:
Tureen reads the part of YAML goose's file uses (`Yaml`: block mappings and sequences, quoted and plain scalars,
literal blocks, flow collections on one line), without a YAML library; anchors, tags and other forms are refused,
with the line.

Each entry becomes the fields `servers/add` takes, off: an imported server arrives off (S21) and with no tool
accepted. A server with `sse` is kept as one reached over HTTP, since Tureen speaks Streamable HTTP alone, and says so.
A name that is taken or does not fit the name rule is offered another (`offered_name`). An environment value or a
header that looks secret (`looks_secret`: `Authorization`, or a name ending in `KEY`, `TOKEN` or `SECRET`) is offered
as secret, for the person to confirm. A variable of the program that wrote the file (`${...}`: VS Code's inputs, its
`${env:...}` and folders, Claude Code's `${VAR}`) is not filled: a value of the environment or a header that holds one
is left out, and one in the command, its arguments, folder or address is kept as written; each is said. An entry that
cannot be read is said, by its name, and the others still arrive.

**Written** (`export`): Claude Desktop's `mcpServers`, with `type` and `url` for a server reached over HTTP as Claude
Code writes it; a secret value is left out, `SECRET_PLACEHOLDER` in its place, which `read` leaves out in turn.
"""
import json
import re
from dataclasses import dataclass, field
from gettext import gettext as _
from typing import Any, Iterable, Optional

# A server's name: at most 32 characters, which leaves the tool's part 30 of the 64 a provider takes, and never
# Tureen's own, which its tools carry with no prefix (`mcp_servers` keeps the rule; the window reads it here, with no
# store).
NAME = re.compile(r'[A-Za-z0-9]+(?:[-_][A-Za-z0-9]+)*')
NAME_LENGTH = 32
RESERVED = 'tureen'

# The most a file may hold.
MOST_BYTES = 1024 * 1024
# What an export writes in place of a secret value; read back, the value is left out.
SECRET_PLACEHOLDER = '<secret: not exported>'
SECRET_ENDINGS = ('KEY', 'TOKEN', 'SECRET')
VARIABLE = re.compile(r'\$\{([^}]*)\}')
# The types that mean Streamable HTTP, as the programs that write these files spell it.
HTTP_TYPES = ('http', 'streamable-http', 'streamableHttp', 'streamable_http')
SSE = 'sse'
# Keys an entry may have that Tureen reads, or knows and passes over without a word.
READ = {'type', 'command', 'args', 'env', 'cwd', 'url', 'headers'}
PASSED = {'disabled', 'enabled', 'description', 'name', 'display_name', 'bundled'}
GOOSE_READ = {'type', 'cmd', 'args', 'envs', 'env_keys', 'uri', 'headers', 'timeout', 'cwd'}
GOOSE_OWN = ('builtin', 'platform', 'frontend', 'inline_python')
UNNAMED = 'server'


class ImportRefused(ValueError):
    """A file that cannot be read at all, in words."""


@dataclass
class Entry:
    """A server as the file has it: its name there (`source`), the name offered (`name`), the fields as `servers/add`
    takes them but the name (secret values in plain text), the values offered as secret, by (part, name), and what
    the person should know of it, in words."""
    source: str
    name: str
    fields: dict
    secrets: list = field(default_factory=list)
    notes: list = field(default_factory=list)


@dataclass
class Unread:
    """An entry that cannot be imported: its name in the file, and why, in words."""
    source: str
    words: str


class _Skip(Exception):
    def __init__(self, words: str):
        super().__init__(words)
        self.words = words


def looks_secret(name: str) -> bool:
    """Whether an environment value's or a header's name looks like a secret's."""
    upper = name.upper()
    return upper == 'AUTHORIZATION' or upper.endswith(SECRET_ENDINGS)


def offered_name(name: str, taken: Iterable[str]) -> str:
    """A name that fits the name rule (`mcp_servers.NAME`) and no other server has (case aside): `name` itself where it
    can be, else made to fit, and numbered (`-2`, `-3`, ...) where it is taken or is Tureen's own."""
    taken = {other.lower() for other in taken}
    fitted = re.sub(r'[^A-Za-z0-9_-]+', '-', name)
    fitted = re.sub(r'[-_]+', lambda found: found.group(0)[0], fitted).strip('-_')
    fitted = fitted[:NAME_LENGTH].rstrip('-_') or UNNAMED
    found, number = fitted, 2
    while found.lower() in taken or found.lower() == RESERVED:
        suffix = f'-{number}'
        found = fitted[:NAME_LENGTH - len(suffix)].rstrip('-_') + suffix
        number += 1
    return found


def read(data: bytes, taken: Iterable[str] = (), flatpak: bool = False) -> tuple:
    """The servers a file holds: (the entries that can be imported, those that cannot), in the file's order. `taken`:
    the names servers already have. ImportRefused, in words, for a file that cannot be read at all."""
    if len(data) > MOST_BYTES:
        raise ImportRefused(_('This file is larger than {0} KiB: it cannot be a list of servers.')
                            .format(MOST_BYTES // 1024))
    try:
        text = data.decode('utf-8-sig')
    except UnicodeDecodeError:
        raise ImportRefused(_('This file is not text in UTF-8.')) from None
    found = _document(text)
    if not isinstance(found, dict):
        raise ImportRefused(_('This file lists no MCP servers: Tureen reads mcpServers (Claude Desktop, Claude Code), '
                              'servers (VS Code) and extensions (goose).'))
    sources: list = []
    if isinstance(found.get('mcpServers'), dict):
        sources += [(name, entry, _entry) for name, entry in found['mcpServers'].items()]
    vscode = found if isinstance(found.get('servers'), dict) else found.get('mcp')
    if isinstance(vscode, dict) and isinstance(vscode.get('servers'), dict):
        sources += [(name, entry, _entry) for name, entry in vscode['servers'].items()]
    if isinstance(found.get('extensions'), dict):
        sources += [(name, entry, _goose) for name, entry in found['extensions'].items()]
    if not sources:
        raise ImportRefused(_('This file lists no MCP servers: Tureen reads mcpServers (Claude Desktop, Claude Code), '
                              'servers (VS Code) and extensions (goose).'))
    names = set(taken)
    entries, unread = [], []
    for source, value, reader in sources:
        source = str(source)
        if not isinstance(value, dict):
            unread.append(Unread(source, _('This entry is not a server’s settings.')))
            continue
        notes: list = []
        try:
            fields = reader(value, notes)
        except _Skip as exc:
            unread.append(Unread(source, exc.words))
            continue
        name = offered_name(source, names)
        names.add(name)
        if name != source:
            notes.insert(0, _('Imported as {0}: its own name is taken, or is not one Tureen can use.').format(name))
        if flatpak and fields['transport'] == 'stdio':
            notes.append(_('Off: the Flatpak does not start servers over stdio.'))
        fields['isEnabled'] = False
        secrets = [(part, key) for part in ('environment', 'headers') for key, kept in fields.get(part, {}).items()
                   if kept and looks_secret(key)]
        entries.append(Entry(source, name, fields, secrets, notes))
    return entries, unread


def _document(text: str) -> Any:
    if text.lstrip().startswith(('{', '[')):
        try:
            return json.loads(text)
        except json.JSONDecodeError as exc:
            raise ImportRefused(_('This file is not JSON: line {0}, column {1}.').format(exc.lineno, exc.colno)) \
                from None
        except (ValueError, RecursionError):
            raise ImportRefused(_('This file is not JSON.')) from None
    try:
        return Yaml(text).document()
    except YamlError as exc:
        raise ImportRefused(_('This file is neither JSON nor YAML as goose writes it: line {0}.')
                            .format(exc.line)) from None


def _text(value: Any, key: str) -> str:
    if isinstance(value, bool) or not isinstance(value, (str, int, float)):
        raise _Skip(_('Its {0} could not be read.').format(key))
    return value if isinstance(value, str) else json.dumps(value)


def _kept(value: Any, key: str, notes: list) -> str:
    """A text Tureen keeps as written, said where it holds a variable Tureen does not fill."""
    value = _text(value, key)
    if VARIABLE.search(value):
        notes.append(_('{0} names a variable of the program that wrote this file, which Tureen does not fill: edit '
                       'it before turning the server on.').format(key))
    return value


def _values(values: Any, key: str, notes: list) -> dict:
    """Environment values or headers as text; one that holds a variable, or the placeholder of a secret left out of
    an export, is left out and said."""
    if values is None:
        return {}
    if not isinstance(values, dict):
        raise _Skip(_('Its {0} could not be read.').format(key))
    made = {}
    for name, value in values.items():
        value = _text(value, key)
        if value == SECRET_PLACEHOLDER:
            notes.append(_('The secret value of {0} was not in the file: enter it in the server’s editor.')
                         .format(name))
        elif any(found.startswith('input:') for found in VARIABLE.findall(value)):
            notes.append(_('VS Code asks for the value of {0} as the server starts; Tureen cannot, so it was left '
                           'out: enter it in the server’s editor.').format(name))
        elif VARIABLE.search(value):
            notes.append(_('The value of {0} names a variable of the program that wrote this file, which Tureen does '
                           'not fill, so it was left out: enter it in the server’s editor.').format(name))
        else:
            made[str(name)] = value
    return made


def _unknown(value: dict, read_here: set, notes: list) -> None:
    unknown = sorted(str(key) for key in value if key not in read_here and key not in PASSED)
    if unknown:
        notes.append(_('Not read, as Tureen has no such setting: {0}.').format(', '.join(unknown)))


def _sse(notes: list) -> None:
    notes.append(_('It uses HTTP with server-sent events, an older transport Tureen does not speak; it is kept as an '
                   'HTTP server: test it before turning it on.'))


def _arguments(value: Any, key: str, notes: list) -> list:
    if value is None:
        return []
    if not isinstance(value, list):
        raise _Skip(_('Its {0} could not be read.').format(key))
    made = [_text(word, key) for word in value]
    if any(VARIABLE.search(word) for word in made):
        notes.append(_('{0} names a variable of the program that wrote this file, which Tureen does not fill: edit '
                       'it before turning the server on.').format(key))
    return made


def _stdio(command: Any, arguments: Any, environment: Any, folder: Any, keys: tuple, notes: list) -> dict:
    if command is None:
        raise _Skip(_('It has neither a command nor an address.'))
    return {'transport': 'stdio', 'command': _kept(command, keys[0], notes),
            'arguments': _arguments(arguments, keys[1], notes),
            'environment': _values(environment, keys[2], notes),
            'workingFolder': None if folder is None else _kept(folder, keys[3], notes)}


def _http(url: Any, headers: Any, keys: tuple, notes: list) -> dict:
    if url is None:
        raise _Skip(_('It has neither a command nor an address.'))
    return {'transport': 'http', 'url': _kept(url, keys[0], notes), 'headers': _values(headers, keys[1], notes)}


def _entry(value: dict, notes: list) -> dict:
    """An entry of `mcpServers` (Claude Desktop, Claude Code) or of VS Code's `servers`."""
    kind = value.get('type')
    if kind is None:
        kind = 'stdio' if 'command' in value else 'http' if 'url' in value else None
    if kind is None:
        raise _Skip(_('It has neither a command nor an address.'))
    if kind == 'stdio':
        made = _stdio(value.get('command'), value.get('args'), value.get('env'), value.get('cwd'),
                      ('command', 'args', 'env', 'cwd'), notes)
        _unknown(value, READ - {'url', 'headers'}, notes)
        return made
    if kind in HTTP_TYPES or kind == SSE:
        if kind == SSE:
            _sse(notes)
        made = _http(value.get('url'), value.get('headers'), ('url', 'headers'), notes)
        _unknown(value, READ - {'command', 'args', 'env', 'cwd'}, notes)
        return made
    raise _Skip(_('Its type {0} is not one Tureen can use.').format(_said(kind)))


def _goose(value: dict, notes: list) -> dict:
    """An extension of goose's configuration."""
    kind = value.get('type')
    if kind is None:
        kind = 'stdio' if 'cmd' in value else 'streamable_http' if 'uri' in value else None
    if kind is None:
        raise _Skip(_('It has neither a command nor an address.'))
    if kind in GOOSE_OWN:
        raise _Skip(_('This is one of goose’s own extensions, which only goose runs.'))
    if kind == 'stdio':
        made = _stdio(value.get('cmd'), value.get('args'), value.get('envs'), value.get('cwd'),
                      ('cmd', 'args', 'envs', 'cwd'), notes)
    elif kind in HTTP_TYPES or kind == SSE:
        if kind == SSE:
            _sse(notes)
        made = _http(value.get('uri'), value.get('headers'), ('uri', 'headers'), notes)
        if value.get('envs'):
            notes.append(_('Not read, as Tureen has no such setting: {0}.').format('envs'))
    else:
        raise _Skip(_('Its type {0} is not one Tureen can use.').format(_said(kind)))
    keys = value.get('env_keys')
    if isinstance(keys, list) and keys:
        notes.append(_('goose keeps {0} in its own keyring, so the file does not hold it: enter it in the server’s '
                       'editor.').format(', '.join(str(key) for key in keys)))
    timeout = value.get('timeout')
    if isinstance(timeout, (int, float)) and not isinstance(timeout, bool) and 0 < timeout < float('inf'):
        made['callSeconds'] = timeout
    _unknown(value, GOOSE_READ - ({'cmd', 'args', 'cwd'} if made['transport'] == 'http' else {'uri', 'headers'}),
             notes)
    return made


def _said(value: Any) -> str:
    return value if isinstance(value, str) else json.dumps(value)


def params(entry: Entry, name: str, secret: Iterable[tuple], file_name: Optional[str]) -> dict:
    """`servers/add`'s params for an entry under `name`, off and marked imported from `file_name` (its name alone,
    not a path); the values of `secret` (by (part, name)) sent as secret."""
    secret = set(secret)
    made = dict(entry.fields, name=name)
    for part in ('environment', 'headers'):
        if part in made:
            made[part] = {key: {'secret': value} if (part, key) in secret and value else value
                          for key, value in made[part].items()}
    if file_name:
        made['importedFrom'] = file_name
    made['isEnabled'] = False
    return made


def export(servers: list) -> str:
    """The servers (as `servers/list` gives them) in Claude Desktop's `mcpServers`, a secret value left out with
    `SECRET_PLACEHOLDER` in its place."""
    made: dict = {}
    for server in servers:
        if server['transport'] == 'stdio':
            one: dict = {'command': server['command'], 'args': list(server.get('arguments') or [])}
            values = _exported(server.get('environment'))
            if values:
                one['env'] = values
            if server.get('workingFolder'):
                one['cwd'] = server['workingFolder']
        else:
            one = {'type': 'http', 'url': server['url']}
            values = _exported(server.get('headers'))
            if values:
                one['headers'] = values
        made[server['name']] = one
    return json.dumps({'mcpServers': made}, ensure_ascii=False, indent=2) + '\n'


def _exported(values: Optional[dict]) -> dict:
    return {name: SECRET_PLACEHOLDER if isinstance(value, dict) else value for name, value in (values or {}).items()}


class YamlError(ValueError):
    """YAML Tureen does not read, at a line (from 1)."""

    def __init__(self, line: int):
        super().__init__(f'line {line}')
        self.line = line


_INDICATORS = ('&', '*', '!', '%', '@', '`', '?')
_ESCAPES = {'0': '\0', 'a': '\a', 'b': '\b', 't': '\t', '\t': '\t', 'n': '\n', 'v': '\v', 'f': '\f', 'r': '\r',
            'e': '\x1b', ' ': ' ', '"': '"', '/': '/', '\\': '\\', 'N': '\x85', '_': '\xa0', 'L': ' ',
            'P': ' '}
_HEX = {'x': 2, 'u': 4, 'U': 8}


class Yaml:
    """The part of YAML that goose's configuration uses: one document of block mappings and sequences (a sequence
    beside its key or under it), plain, single- and double-quoted scalars on one line, literal and folded blocks,
    flow sequences and mappings on one line, and comments. Anything else is a YamlError with its line."""

    def __init__(self, text: str):
        self.lines = text.split('\n')
        self.at = 0
        self.moved: dict = {}  # a line's index -> (indent, content) where a sequence's item began a mapping

    def document(self) -> Any:
        self._skip()
        if self.at < len(self.lines) and self.lines[self.at].rstrip() == '---':
            self.at += 1
            self._skip()
        if self.at >= len(self.lines):
            return None
        indent, _content = self._line()
        value = self._node(indent)
        self._skip()
        if self.at < len(self.lines) and self.lines[self.at].rstrip() not in ('...', '---'):
            raise YamlError(self.at + 1)
        return value

    def _line(self) -> tuple:
        if self.at in self.moved:
            return self.moved[self.at]
        line = self.lines[self.at].rstrip('\r')
        content = line.lstrip(' ')
        if content.startswith('\t'):
            raise YamlError(self.at + 1)
        return len(line) - len(content), content.rstrip()

    def _skip(self) -> None:
        """Pass blank lines and comments."""
        while self.at < len(self.lines):
            if self.at not in self.moved:
                content = self.lines[self.at].strip()
                if not content or content.startswith('#'):
                    self.at += 1
                    continue
            return

    def _node(self, indent: int) -> Any:
        _indent, content = self._line()
        if content == '-' or content.startswith('- '):
            return self._sequence(indent)
        return self._mapping(indent)

    def _mapping(self, indent: int) -> dict:
        made: dict = {}
        while True:
            self._skip()
            if self.at >= len(self.lines):
                return made
            found, content = self._line()
            if found < indent or content in ('---', '...'):
                return made
            if found > indent or content == '-' or content.startswith('- '):
                if found == indent:
                    return made
                raise YamlError(self.at + 1)
            key, rest = self._key(content, self.at)
            if key in made:
                raise YamlError(self.at + 1)
            line = self.at
            self.at += 1
            made[key] = self._value(rest, indent, line, True)

    def _sequence(self, indent: int) -> list:
        made: list = []
        while True:
            self._skip()
            if self.at >= len(self.lines):
                return made
            found, content = self._line()
            if found < indent or not (content == '-' or content.startswith('- ')):
                if found > indent:
                    raise YamlError(self.at + 1)
                return made
            if found > indent:
                raise YamlError(self.at + 1)
            rest = content[1:]
            inner = rest.lstrip(' ')
            line = self.at
            if inner and not inner.startswith('#') and self._is_entry(inner):
                self.moved[line] = (found + 1 + len(rest) - len(inner), inner)
                made.append(self._mapping(found + 1 + len(rest) - len(inner)))
                continue
            self.at += 1
            made.append(self._value(inner, indent, line, False))

    @staticmethod
    def _is_entry(content: str) -> bool:
        """Whether a sequence item's text begins a mapping (`key: value`)."""
        if content[0] in '\'"':
            try:
                Yaml._key(content, -1)
            except YamlError:
                return False
            return True
        return content[0] not in '[{|>' and (': ' in content or content.endswith(':'))

    @staticmethod
    def _key(content: str, line: int) -> tuple:
        """A mapping's key and what follows it on its line (`line`, from 0)."""
        if content[0] in '\'"':
            key, end = Yaml._quoted(content, 0, line)
            rest = content[end:]
            if not rest.startswith(':') or (len(rest) > 1 and rest[1] != ' '):
                raise YamlError(line + 1)
            return key, rest[1:]
        if content.endswith(':'):
            key, rest = content[:-1], ''
        elif ': ' in content:
            key, rest = content.split(': ', 1)
        else:
            raise YamlError(line + 1)
        key = key.rstrip()
        if not key or key[0] in _INDICATORS or key.startswith(('[', '{', '#')) or ' #' in key:
            raise YamlError(line + 1)
        return key, rest

    def _value(self, rest: str, indent: int, line: int, in_mapping: bool) -> Any:
        """What follows a key (`in_mapping`) or a sequence's dash on line `line`, the node at `indent`."""
        rest = rest.strip()
        if not rest or rest.startswith('#'):
            self._skip()
            if self.at >= len(self.lines):
                return None
            found, content = self._line()
            if found > indent:
                return self._node(found)
            if in_mapping and found == indent and (content == '-' or content.startswith('- ')):
                return self._sequence(indent)
            return None
        if rest[0] in '|>':
            return self._block(rest, indent, line)
        if rest[0] in '[{':
            value, end = self._flow(rest, 0, line)
            self._end(rest, end, line)
            return value
        return self._scalar(rest, line)

    def _block(self, rest: str, indent: int, line: int) -> str:
        style, chomp = rest[0], rest[1:].split('#', 1)[0].strip()
        if chomp not in ('', '-', '+'):
            raise YamlError(line + 1)
        lines, inner = [], None
        while self.at < len(self.lines):
            text = self.lines[self.at].rstrip('\r')
            if text.strip():
                found = len(text) - len(text.lstrip(' '))
                if inner is None:
                    if found <= indent:
                        break
                    inner = found
                if found < inner:
                    break
                lines.append(text[inner:])
            else:
                lines.append('')
            self.at += 1
        while chomp != '+' and lines and not lines[-1]:
            lines.pop()
        if style == '|':
            text = '\n'.join(lines)
        else:
            text = ''
            for piece in lines:
                text += ('\n' if not piece else (' ' if text and not text.endswith('\n') else '') + piece)
        return text if chomp == '-' or not text else text + '\n'

    def _scalar(self, rest: str, line: int) -> Any:
        if rest[0] in '\'"':
            value, end = self._quoted(rest, 0, line)
            self._end(rest, end, line)
            return value
        if rest[0] in _INDICATORS or rest.startswith(('- ', '#')) or rest in ('-',):
            raise YamlError(line + 1)
        text = rest.split(' #', 1)[0].rstrip()
        if ': ' in text or text.endswith(':'):
            raise YamlError(line + 1)
        return self._plain(text)

    @staticmethod
    def _plain(text: str) -> Any:
        if text in ('~', 'null', 'Null', 'NULL'):
            return None
        if text in ('true', 'True', 'TRUE'):
            return True
        if text in ('false', 'False', 'FALSE'):
            return False
        if re.fullmatch(r'[-+]?[0-9]+', text):
            return int(text)
        if re.fullmatch(r'[-+]?(\.[0-9]+|[0-9]+(\.[0-9]*)?)([eE][-+]?[0-9]+)?', text):
            return float(text)
        return text

    @staticmethod
    def _end(rest: str, end: int, line: int) -> None:
        after = rest[end:].strip()
        if after and not after.startswith('#'):
            raise YamlError(line + 1)
        if after and rest[end:end + 1] not in (' ', '\t'):
            raise YamlError(line + 1)

    @staticmethod
    def _quoted(text: str, start: int, line: int) -> tuple:
        """A quoted scalar beginning at `start`: (its value, the index after its closing quote)."""
        quote, index, made = text[start], start + 1, []
        while index < len(text):
            character = text[index]
            if quote == "'" and character == "'":
                if text[index + 1:index + 2] == "'":
                    made.append("'")
                    index += 2
                    continue
                return ''.join(made), index + 1
            if quote == '"' and character == '"':
                return ''.join(made), index + 1
            if quote == '"' and character == '\\':
                code = text[index + 1:index + 2]
                if code in _ESCAPES:
                    made.append(_ESCAPES[code])
                    index += 2
                    continue
                if code in _HEX:
                    digits = text[index + 2:index + 2 + _HEX[code]]
                    if len(digits) != _HEX[code] or not re.fullmatch(r'[0-9A-Fa-f]+', digits):
                        raise YamlError(line + 1)
                    made.append(chr(int(digits, 16)))
                    index += 2 + _HEX[code]
                    continue
                raise YamlError(line + 1)
            made.append(character)
            index += 1
        raise YamlError(line + 1)

    def _flow(self, text: str, index: int, line: int) -> tuple:
        """A flow sequence or mapping beginning at `index`, on one line: (its value, the index after it)."""
        opening = text[index]
        closing = ']' if opening == '[' else '}'
        made: Any = [] if opening == '[' else {}
        index += 1
        while True:
            index = self._space(text, index)
            if index >= len(text):
                raise YamlError(line + 1)
            if text[index] == closing:
                return made, index + 1
            if opening == '[':
                value, index = self._flow_item(text, index, line, ',]')
                made.append(value)
            else:
                key, index = self._flow_item(text, index, line, ':,}')
                index = self._space(text, index)
                if index >= len(text) or text[index] != ':' or not isinstance(key, str) or key in made:
                    raise YamlError(line + 1)
                value, index = self._flow_item(text, self._space(text, index + 1), line, ',}')
                made[key] = value
            index = self._space(text, index)
            if index < len(text) and text[index] == ',':
                index += 1
            elif index >= len(text) or text[index] != closing:
                raise YamlError(line + 1)

    def _flow_item(self, text: str, index: int, line: int, stops: str) -> tuple:
        if index >= len(text):
            raise YamlError(line + 1)
        if text[index] in '[{':
            return self._flow(text, index, line)
        if text[index] in '\'"':
            return self._quoted(text, index, line)
        if text[index] in _INDICATORS:
            raise YamlError(line + 1)
        end = index
        while end < len(text):
            character = text[end]
            if character in stops and (character != ':' or text[end + 1:end + 2] in ('', ' ', ',', '}')):
                break
            end += 1
        word = text[index:end].strip()
        if not word:
            raise YamlError(line + 1)
        return self._plain(word), end

    @staticmethod
    def _space(text: str, index: int) -> int:
        while index < len(text) and text[index] == ' ':
            index += 1
        return index
