"""Reading a skill (step 13, WP-295): a folder's `SKILL.md`, by the Agent Skills standard and leniently, as its guide
for clients says, into a plain record (`Skill`), or why the folder holds no skill (`NoSkill`), each with its warnings
(`Note`, a code of `REASONS` or `WARNINGS` and its facts; `skills.words` says them). It finds, lists and offers
nothing, and opens no file of a skill but its `SKILL.md`. No widgets.

**The file** (`read_skill`) is `SKILL.md` in the folder, or `skill.md` where there is none, with a warning. It is a
regular file: a folder, a device, a pipe or a socket of that name is a reason, found from its kind before it is opened
and again once it is (`O_NONBLOCK`, then `fstat`), so that nothing blocks on it. A `SKILL.md` that is a link is read
only where it ends inside the skill's folder, both made real. At most `MOST_BYTES` of it are read, whatever its size
(one byte more tells that it is longer), cut at a whole character. Its text is UTF-8: a byte-order mark is dropped,
`\\r\\n` and `\\r` become `\\n`, and a byte that is no UTF-8 is replaced, with a warning.

**The header** is YAML between a first line `---` and the next line `---`; the body is the text after that line, as
written. The header is read with `yaml.safe_load`'s loader alone (`LOADER`), so nothing of the file is ever made but
plain values, and every way it can fail is a reason: a header longer than `HEADER_MOST` characters or nested deeper
than `NESTING_MOST` before it is parsed (a parse of either is slow, or deep in the loader's own recursion), a YAML
error, recursion too deep, a value that cannot be made (and whatever else the loader raises), a header that is no
map. A header that is not valid YAML is tried once more with the common fault mended (`_mend`): a top-level field
whose plain value holds a colon is given quotes, with a warning. A metadata value that is a number, a date or a yes
or no is made text with no warning, as the standard's own reader makes it; a list or a map there is a warning.

**The description** is required, and given as one line: each run of white space made one space, and every control,
invisible and direction-changing character (`_hidden`) taken out, with a warning. **The name** that holds such a
character, or an angle bracket, is refused, and the folder's own name is held to the same; a `name` valid by the
standard (`_standard_name`) is the skill's, else the folder's name stands in for it (`_usable_folder`), with a
warning. **Every other field** is kept as text or as a plain JSON value (`_plain`), bounded (`VALUE_MOST`,
`VALUES_MOST`). Nothing here acts on any field: `allowed-tools`, a hook, a model, a sub-agent are kept to be shown."""
import base64
import codecs
import datetime
import json
import math
import os
import re
import stat
import unicodedata
from dataclasses import dataclass, field
from typing import Any, Optional, Union

import yaml

FILE, LOWER_FILE = 'SKILL.md', 'skill.md'
# The most of `SKILL.md` read, in bytes.
MOST_BYTES = 256 * 1024
# The most of a header parsed, in characters, and how deep its flow collections (`[`, `{`) may nest. Measured on
# 2026-12-21: 256 KiB of nested brackets took safe_load 1.5 s with the C loader and 1.7 s with the Python one, 16 KiB
# of them 0.9 s and 1.7 s; within these two bounds the slowest header found is read in 0.08 s and 0.17 s.
HEADER_MOST = 8 * 1024
NESTING_MOST = 32
# The standard's bounds: a name, a description, a compatibility line, in characters.
NAME_MOST, DESCRIPTION_MOST, COMPATIBILITY_MOST = 64, 1024, 500
# A kept value (an unused field's, a metadata value made text): the most of one, the most of all of them together, as
# characters of their JSON text, and how deep one may nest. One past a bound is `TOO_LONG` in their place.
VALUE_MOST, VALUES_MOST, DEPTH_MOST = 16 * 1024, 256 * 1024, 32
TOO_LONG = '(too long to keep)'
# The standard's fields; the first five are read into the record, the rest are kept with the fields it lacks.
STANDARD = ('name', 'description', 'license', 'compatibility', 'metadata', 'allowed-tools')
READ = STANDARD[:5]
# `yaml.safe_load`'s loader, the C one where the build has it: the only loader that reads a skill's file.
LOADER = getattr(yaml, 'CSafeLoader', yaml.SafeLoader)

# Why a folder holds no skill.
REASONS = ('no_folder', 'not_a_folder', 'no_file', 'file_is_folder', 'file_is_special', 'link_out', 'unreadable',
           'no_header', 'header_unclosed', 'header_too_long', 'header_too_deep', 'yaml_error', 'header_value',
           'header_not_map', 'no_description', 'description_empty', 'description_not_text', 'name_refused',
           'folder_name_refused', 'no_usable_name')
# What a skill read carries.
WARNINGS = ('lowercase_file', 'not_utf8', 'file_too_long', 'header_mended', 'description_made_text',
            'description_hidden', 'description_too_long', 'name_missing', 'name_not_text', 'name_empty',
            'name_too_long', 'name_uppercase', 'name_characters', 'name_hyphen_end', 'name_double_hyphen',
            'name_not_folder', 'compatibility_not_text', 'compatibility_too_long', 'license_not_text',
            'metadata_not_map', 'metadata_not_text', 'unknown_fields', 'field_too_long')

# Characters that show nothing and are no control or format character: Hangul fillers, the combining grapheme joiner,
# Khmer's inherent vowels, Mongolian's variation selectors, the blank Braille pattern; and the variation selectors.
_INVISIBLE = frozenset('\u115f\u1160\u3164\uffa0\u034f\u17b4\u17b5\u180b\u180c\u180d\u180f\u2800')
_CLOSING = re.compile(r'^---[ \t]*$', re.M)
_FIELD = re.compile(r'^([A-Za-z0-9_][A-Za-z0-9_.-]*):[ \t]+(\S.*?)[ \t]*$')
_BREAKS = re.compile(r':(\s|$)')


@dataclass(frozen=True)
class Note:
    """A warning, or why a folder holds no skill: its code (`REASONS`, `WARNINGS`) and its facts, plain values."""
    code: str
    facts: dict = field(default_factory=dict)


@dataclass(frozen=True)
class Skill:
    """A skill read: the name Tureen goes by, the description on one line, the body as written; the folder as given and
    the file read; `license`, `compatibility`, `metadata` (text to text) and its `version`, each empty where not
    given; the fields Tureen does not act on (`allowed-tools` and every field the standard lacks), as plain JSON
    values in the file's order; the warnings; whether the file was longer than what was read, and its size in bytes."""
    name: str
    description: str
    body: str
    folder: str
    file: str
    license: str
    compatibility: str
    metadata: dict
    version: str
    unused: dict
    warnings: tuple
    longer: bool
    size: int


@dataclass(frozen=True)
class NoSkill:
    """A folder that holds no skill: why (`reason`), the warnings found before it, and the file read, empty where
    none was found."""
    folder: str
    file: str
    reason: Note
    warnings: tuple


class _Refused(Exception):
    def __init__(self, code: str, **facts):
        super().__init__(code)
        self.note = Note(code, facts)


class _Spent(Exception):
    """A kept value past its bound."""


def read_skill(folder: Union[str, 'os.PathLike[str]']) -> Union[Skill, NoSkill]:
    """The skill in `folder`, or why there is none; never a fault, whatever the folder holds."""
    folder = os.fspath(folder)
    warnings: list = []
    file = ''
    try:
        file = _find(folder, warnings)
        data, size = _read(folder, file)
        return _skill(folder, file, data, size, warnings)
    except _Refused as refused:
        return NoSkill(folder, file, refused.note, tuple(warnings))


def skill_text(skill: Skill) -> str:
    """The whole text of a skill's `SKILL.md`, its header as written, to `MOST_BYTES`: read again, and empty where it no
    longer can be."""
    try:
        data, _size = _read(skill.folder, skill.file)
    except _Refused:
        return ''
    return _text(data[:MOST_BYTES], len(data) > MOST_BYTES, [])


# The file.

def _error(error: OSError) -> str:
    return error.strerror or str(error)


def _find(folder: str, warnings: list) -> str:
    """The path of the folder's `SKILL.md`, or of its `skill.md` with a warning."""
    try:
        if not stat.S_ISDIR(os.stat(folder).st_mode):
            raise _Refused('not_a_folder')
    except (FileNotFoundError, NotADirectoryError):
        raise _Refused('no_folder')
    except OSError as error:
        raise _Refused('unreadable', error=_error(error))
    for name in (FILE, LOWER_FILE):
        path = os.path.join(folder, name)
        try:
            os.lstat(path)
        except FileNotFoundError:
            continue
        except OSError as error:
            raise _Refused('unreadable', error=_error(error))
        if name == LOWER_FILE:
            warnings.append(Note('lowercase_file'))
        return path
    raise _Refused('no_file')


def _regular(mode: int) -> None:
    """Nothing for a regular file; else the reason for what it is."""
    if stat.S_ISDIR(mode):
        raise _Refused('file_is_folder')
    if not stat.S_ISREG(mode):
        kind = ('pipe' if stat.S_ISFIFO(mode) else 'socket' if stat.S_ISSOCK(mode)
                else 'device' if stat.S_ISCHR(mode) or stat.S_ISBLK(mode) else 'other')
        raise _Refused('file_is_special', kind=kind)


def _read(folder: str, path: str) -> tuple:
    """The first `MOST_BYTES` and one more of the file at `path`, and its size; a link only where it ends inside the
    folder."""
    try:
        info = os.lstat(path)
        target = path
        if stat.S_ISLNK(info.st_mode):
            home = os.path.realpath(folder, strict=True)
            target = os.path.realpath(path, strict=True)
            if target == home or os.path.commonpath([home, target]) != home:
                raise _Refused('link_out', target=target)
            info = os.lstat(target)
        _regular(info.st_mode)
        fd = os.open(target, os.O_RDONLY | os.O_NONBLOCK | os.O_NOFOLLOW | os.O_CLOEXEC)
        try:
            info = os.fstat(fd)
            _regular(info.st_mode)
            chunks, total = [], 0
            while total <= MOST_BYTES:
                chunk = os.read(fd, MOST_BYTES + 1 - total)
                if not chunk:
                    break
                chunks.append(chunk)
                total += len(chunk)
        finally:
            os.close(fd)
    except OSError as error:
        raise _Refused('unreadable', error=_error(error))
    return b''.join(chunks), info.st_size


def _text(data: bytes, longer: bool, warnings: list) -> str:
    """The bytes read as text: cut at a whole character where the file is longer, no UTF-8 replaced with a warning,
    no byte-order mark, every line ending `\\n`."""
    try:
        text = codecs.getincrementaldecoder('utf-8')('strict').decode(data, final=not longer)
    except UnicodeDecodeError:
        text = codecs.getincrementaldecoder('utf-8')('replace').decode(data, final=not longer)
        warnings.append(Note('not_utf8'))
    return text.removeprefix('\ufeff').replace('\r\n', '\n').replace('\r', '\n')


# The header.

def _split(text: str) -> tuple:
    """The header's text and the body."""
    first, _, rest = text.partition('\n')
    if first.rstrip(' \t') != '---':
        raise _Refused('no_header')
    closing = _CLOSING.search(rest)
    if closing is None:
        raise _Refused('header_unclosed')
    return rest[:closing.start()], rest[closing.end() + 1:]


def _nesting(header: str) -> int:
    """How deep the header's brackets and braces nest, counted with no regard to quotes: more than it can be."""
    depth = most = 0
    for character in header:
        if character in '[{':
            depth += 1
            most = max(most, depth)
        elif character in ']}' and depth:
            depth -= 1
    return most


def _mend(header: str) -> tuple:
    """The header with each top-level field whose plain value holds a colon that breaks YAML put in quotes, and the
    lines of the file so mended."""
    lines, mended = header.split('\n'), []
    for number, line in enumerate(lines):
        found = _FIELD.match(line)
        if found and found.group(2)[0] not in '\'"[{|>&*!%@`#' and _BREAKS.search(found.group(2)):
            lines[number] = f'{found.group(1)}: {json.dumps(found.group(2), ensure_ascii=False)}'
            mended.append(number + 2)
    return '\n'.join(lines), mended


def _yaml_error(error: yaml.YAMLError) -> _Refused:
    mark = getattr(error, 'problem_mark', None)
    problem = getattr(error, 'problem', None) or str(error)
    return _Refused('yaml_error', line=mark.line + 2 if mark is not None else None, problem=problem[:200])


def _load(header: str, warnings: list) -> Any:
    """The header parsed by `LOADER` alone, or mended once (`_mend`) where it is not valid YAML."""
    if len(header) > HEADER_MOST:
        raise _Refused('header_too_long', length=len(header), most=HEADER_MOST)
    if _nesting(header) > NESTING_MOST:
        raise _Refused('header_too_deep')
    try:
        return yaml.load(header, Loader=LOADER)
    except yaml.YAMLError as error:
        mended, lines = _mend(header)
        if not lines:
            raise _yaml_error(error)
        try:
            value = yaml.load(mended, Loader=LOADER)
        except Exception:
            raise _yaml_error(error)
        warnings.append(Note('header_mended', {'lines': lines}))
        return value
    except RecursionError:
        raise _Refused('header_too_deep')
    except Exception as error:
        # Another's parser on another's text: whatever it raises is a reason, never a fault of the walk that asked.
        raise _Refused('header_value', problem=str(error)[:200])


# Values.

def _what(value: Any) -> str:
    """What a value is, as a fact."""
    if value is None:
        return 'nothing'
    if isinstance(value, bool):
        return 'yes or no'
    if isinstance(value, (int, float)):
        return 'number'
    if isinstance(value, (datetime.date, datetime.datetime)):
        return 'date'
    if isinstance(value, str):
        return 'text'
    if isinstance(value, dict):
        return 'map'
    if isinstance(value, (list, tuple, set, frozenset)):
        return 'list'
    return 'other'


def _scalar(value: Any) -> Optional[str]:
    """A value that is no collection as text (a date as ISO 8601, a number as YAML writes it, true or false); None
    for a collection."""
    if isinstance(value, str):
        return value
    if value is None:
        return ''
    if isinstance(value, bool):
        return 'true' if value else 'false'
    if isinstance(value, int):
        return str(value) if value.bit_length() < 10000 else hex(value)
    if isinstance(value, float):
        return repr(value)
    if isinstance(value, (datetime.date, datetime.datetime)):
        return value.isoformat()
    if isinstance(value, bytes):
        return base64.b64encode(value).decode('ascii')
    return None


def _key(value: Any) -> str:
    """A map's key as text: `null` for none."""
    if value is None:
        return 'null'
    text = _scalar(value)
    return text if text is not None else str(value)


def _plain(value: Any, room: list, depth: int = 0) -> Any:
    """`value` as a plain JSON value: text, a number, true, false, null, a list, a map with text keys, and anything
    else as text. `room[0]` is the characters it may still take, spent as it goes; past it, or deeper than
    `DEPTH_MOST`, `_Spent` (an alias's value is walked again at each alias, and may hold itself)."""
    if depth > DEPTH_MOST:
        raise _Spent
    made: Any
    if value is None or isinstance(value, bool):
        made, cost = value, 5
    elif isinstance(value, int) and abs(value) < 2 ** 53:
        made, cost = value, len(str(value))
    elif isinstance(value, float) and math.isfinite(value):
        made, cost = value, len(repr(value))
    elif isinstance(value, dict):
        made, cost = {}, 2
        for key, item in value.items():
            text = _key(key)
            room[0] -= len(text) + 4
            if room[0] < 0:
                raise _Spent
            made[text] = _plain(item, room, depth + 1)
    elif isinstance(value, (list, tuple, set, frozenset)):
        items = sorted(value, key=_key) if isinstance(value, (set, frozenset)) else value
        made, cost = [], 2
        for item in items:
            room[0] -= 1
            if room[0] < 0:
                raise _Spent
            made.append(_plain(item, room, depth + 1))
    else:
        scalar = _scalar(value)
        made = scalar if scalar is not None else str(value)
        cost = len(made) + 2
    room[0] -= cost
    if room[0] < 0:
        raise _Spent
    return made


def _kept(value: Any, room: list) -> tuple:
    """A value kept within its bound and what is left of all of them (`room`): the plain value, or `TOO_LONG`; and
    whether it was too long."""
    mine = [min(VALUE_MOST, room[0])]
    start = mine[0]
    try:
        made, long = _plain(value, mine), False
    except _Spent:
        made, long = TOO_LONG, True
    room[0] -= start - max(mine[0], 0)
    return made, long


def _hidden(character: str) -> bool:
    """A control, an invisible or a direction-changing character (and their kin: zero-width, tag, soft hyphen,
    variation selectors)."""
    return (unicodedata.category(character) in ('Cc', 'Cf', 'Zl', 'Zp') or character in _INVISIBLE
            or '\ufe00' <= character <= '\ufe0f' or '\U000e0100' <= character <= '\U000e01ef')


def _point(character: str) -> str:
    return f'U+{ord(character):04X}'


def _refused(character: str) -> bool:
    return character in '<>' or _hidden(character)


def _refused_character(text: str) -> Optional[str]:
    """The first character of a name that a name may not hold, as written or once normalised (a full-width bracket
    is a bracket), as `U+XXXX`."""
    for character in text:
        if any(_refused(each) for each in character + unicodedata.normalize('NFKC', character)):
            return _point(character)
    return next((_point(each) for each in unicodedata.normalize('NFKC', text) if _refused(each)), None)


def _one_line(text: str) -> tuple:
    """The text on one line, every run of white space one space, and the hidden characters taken out of it (each once,
    in the order met)."""
    kept, hidden = [], []
    for character in text:
        if character.isspace():
            kept.append(' ')
        elif _hidden(character):
            point = _point(character)
            if point not in hidden:
                hidden.append(point)
        else:
            kept.append(character)
    return ' '.join(''.join(kept).split()), hidden


# The fields.

def _standard_name(text: str) -> tuple:
    """A `name` normalised as the standard's reader does (NFKC, white space at its ends taken off), and the first rule
    of the standard it breaks, None for none."""
    name = unicodedata.normalize('NFKC', text.strip())
    if not name:
        return name, 'name_empty'
    if len(name) > NAME_MOST:
        return name, 'name_too_long'
    if name != name.lower():
        return name, 'name_uppercase'
    if not all(character.isalnum() or character == '-' for character in name):
        return name, 'name_characters'
    if name.startswith('-') or name.endswith('-'):
        return name, 'name_hyphen_end'
    if '--' in name:
        return name, 'name_double_hyphen'
    return name, None


def _usable_folder(name: str) -> bool:
    """Whether a folder's name can stand in for a skill's: 1 to 64 letters, digits, hyphens, underscores and dots,
    not beginning with a dot."""
    return (0 < len(name) <= NAME_MOST and not name.startswith('.')
            and all(character.isalnum() or character in '-_.' for character in name))


def _description(fields: dict, warnings: list) -> str:
    if 'description' not in fields:
        raise _Refused('no_description')
    given = fields['description']
    if given is None:
        raise _Refused('description_empty')
    if not isinstance(given, str):
        text = _scalar(given) if not isinstance(given, bytes) else None
        if text is None:
            raise _Refused('description_not_text', kind=_what(given))
        warnings.append(Note('description_made_text', {'kind': _what(given)}))
        given = text
    description, hidden = _one_line(given)
    if hidden:
        warnings.append(Note('description_hidden', {'characters': hidden[:16]}))
    if not description:
        raise _Refused('description_empty')
    if len(description) > DESCRIPTION_MOST:
        warnings.append(Note('description_too_long', {'length': len(description), 'most': DESCRIPTION_MOST}))
    return description


def _name(fields: dict, folder: str, warnings: list) -> str:
    folder_name = os.path.basename(os.path.normpath(os.path.abspath(folder)))
    given = fields.get('name')
    if isinstance(given, str):
        character = _refused_character(given)
        if character is not None:
            raise _Refused('name_refused', name=given, character=character)
    character = _refused_character(folder_name)
    if character is not None:
        raise _Refused('folder_name_refused', folder=folder_name, character=character)
    stand_in = unicodedata.normalize('NFKC', folder_name)
    if 'name' not in fields:
        name, broken = '', 'name_missing'
    elif given is None:
        name, broken = '', 'name_empty'
    elif not isinstance(given, str):
        name, broken = '', 'name_not_text'
    else:
        name, broken = _standard_name(given)
    if broken is None:
        if name != stand_in:
            warnings.append(Note('name_not_folder', {'name': name, 'folder': folder_name}))
        return name
    if not _usable_folder(stand_in):
        raise _Refused('no_usable_name', folder=folder_name, name=given if isinstance(given, str) else None)
    facts = {'used': stand_in}
    if isinstance(given, str):
        facts['name'] = given
    elif 'name' in fields:
        facts['kind'] = _what(given)
    warnings.append(Note(broken, facts))
    return stand_in


def _plain_text(fields: dict, key: str, warnings: list) -> str:
    """A field the standard has as text (`license`, `compatibility`): a value that is not made text where it is no
    collection, with a warning; nothing given is empty."""
    given = fields.get(key)
    if given is None:
        return ''
    if isinstance(given, str):
        return given
    warnings.append(Note(f'{key}_not_text', {'kind': _what(given)}))
    text = _scalar(given) if not isinstance(given, bytes) else None
    return text if text is not None else ''


def _metadata(fields: dict, room: list, warnings: list, long: list) -> dict:
    given = fields.get('metadata')
    if given is None:
        return {}
    if not isinstance(given, dict):
        warnings.append(Note('metadata_not_map', {'kind': _what(given)}))
        return {}
    metadata, made = {}, []
    for key, value in given.items():
        name = _key(key)
        if isinstance(value, str):
            metadata[name] = value
            continue
        text = _scalar(value)
        if text is None:
            made.append(name)
            plain, too_long = _kept(value, room)
            text = plain if too_long else json.dumps(plain, ensure_ascii=False)
            if too_long:
                long.append(f'metadata.{name}')
        metadata[name] = text
    if made:
        warnings.append(Note('metadata_not_text', {'keys': made}))
    return metadata


def _skill(folder: str, file: str, data: bytes, size: int, warnings: list) -> Skill:
    longer = len(data) > MOST_BYTES
    if longer:
        warnings.append(Note('file_too_long', {'size': size, 'most': MOST_BYTES}))
    header, body = _split(_text(data[:MOST_BYTES], longer, warnings))
    value = _load(header, warnings)
    if not isinstance(value, dict):
        raise _Refused('header_not_map', kind=_what(value))
    fields = {_key(key): item for key, item in value.items()}
    name = _name(fields, folder, warnings)
    description = _description(fields, warnings)
    license = _plain_text(fields, 'license', warnings)
    compatibility = _plain_text(fields, 'compatibility', warnings)
    if len(compatibility) > COMPATIBILITY_MOST:
        warnings.append(Note('compatibility_too_long', {'length': len(compatibility), 'most': COMPATIBILITY_MOST}))
    room: list = [VALUES_MOST]
    long: list = []
    metadata = _metadata(fields, room, warnings, long)
    unused = {}
    for key, item in fields.items():
        if key not in READ:
            unused[key], too_long = _kept(item, room)
            if too_long:
                long.append(key)
    unknown = [key for key in fields if key not in STANDARD]
    if unknown:
        warnings.append(Note('unknown_fields', {'fields': unknown}))
    if long:
        warnings.append(Note('field_too_long', {'fields': long, 'most': VALUE_MOST}))
    return Skill(name=name, description=description, body=body, folder=folder, file=file, license=license,
                 compatibility=compatibility, metadata=metadata, version=metadata.get('version', ''), unused=unused,
                 warnings=tuple(warnings), longer=longer, size=size)
