"""A skill made of a tool's arguments (`agent.create_skill`, step 13, WP-312): a name, a description, a body and text files
beside it, checked and packed as the zip the engine's import takes. Pure: nothing is written anywhere.

**`checked`** gives a `Made`, or raises `NotMade` in words a model reads and can act on. The bounds are what a card can show
whole, within the import's own: `FILES_MOST` files beside `SKILL.md`, `FILE_MOST` bytes in one, `SKILL.md` among them, and
`BYTES_MOST` in all, each UTF-8 text; a path is plain and at most `LEVELS` folders deep. The name has the standard's form as it
stands, and neither it nor the description holds a character that is not seen, so that what is asked about is what the reader
then reads.

**`skill_text`** is `SKILL.md` whole: a header of the name and the description and nothing else, then the body. Whoever shows the
skill makes it of the same arguments with this, and so shows what is installed.

**The same arguments make the same bytes** (`packing.entry_of`): the zip is made once for the question and once for the
install, and the files' hash is the same."""
import io
import stat
import zipfile
from dataclasses import dataclass
from typing import Any, Mapping

import yaml

from ..hidden_text import hidden_character, visible_line
from .packing import entry_of
from .places import RESERVED
from .reading import DESCRIPTION_MOST, FILE, standard_name
from .unpacking import left_out, name_fault

FILES_MOST = 32
FILE_MOST = 256 * 1024
BYTES_MOST = 1024 * 1024
LEVELS = 4
# The kind of `source` a skill made so has, which is made in a session.
SESSION = 'session'
# Why one a person said yes to is not installed after all.
NOT_AS_SHOWN = ('What was approved is not what would be installed, so nothing was installed: the skill or the one it replaces has '
                'changed since the question was asked.')
# The most of a path, in bytes, and of what is quoted of one.
PATH_MOST = 1000
QUOTED = 120

NAME_RULES = {
    'name_empty': 'it is empty', 'name_too_long': 'it is longer than 64 characters', 'name_uppercase': 'it has capital letters',
    'name_characters': 'it holds characters other than letters, digits and hyphens',
    'name_hyphen_end': 'it begins or ends with a hyphen', 'name_double_hyphen': 'it has two hyphens in a row'}
PATH_RULES = {
    'entry_absolute': 'is a full path; give one inside the skill\'s folder',
    'entry_leads_out': 'has ".." in it; give one inside the skill\'s folder', 'entry_backslash': 'has a backslash in it',
    'entry_control': 'has a control character in it'}


class NotMade(ValueError):
    """Arguments no skill is made of, in words a model reads."""


@dataclass(frozen=True)
class Made:
    """A skill as it is to be installed: its name, its description and its zip."""
    name: str
    description: str
    data: bytes


def quoted(text: str) -> str:
    line = visible_line(text)
    return f'"{line if len(line) <= QUOTED else line[:QUOTED - 1] + "…"}"'


def _name(given: Any) -> str:
    name, broken = standard_name(given) if isinstance(given, str) else ('', 'name_empty')
    if broken is None and name != given:
        raise NotMade(f'The name {quoted(given)} is not in its plain form. Write it {quoted(name)}.')
    if broken is not None:
        raise NotMade(f'{quoted(str(given))} cannot be a skill\'s name: {NAME_RULES[broken]}. Use lowercase letters, digits and '
                      'hyphens, as in tidy-notes.')
    if name.startswith(RESERVED):
        raise NotMade(f'Names that begin with {RESERVED} are kept for Tureen\'s own skills. Choose another name.')
    return name


def one_line(description: Any) -> str:
    """The description as the header has it: each run of white space one space."""
    return ' '.join(description.split()) if isinstance(description, str) else ''


def _description(given: Any) -> str:
    said = one_line(given)
    if not said:
        raise NotMade('The skill has no description. Say what it does and when to use it.')
    if len(said) > DESCRIPTION_MOST:
        raise NotMade(f'The description is {len(said):,} characters long; it may have at most {DESCRIPTION_MOST:,}.')
    hidden = next((character for character in said if hidden_character(character)), None)
    if hidden is not None:
        raise NotMade(f'The description holds a character that is not seen, U+{ord(hidden):04X}. Leave it out.')
    return said


def _path(given: Any) -> str:
    if not isinstance(given, str) or not given:
        raise NotMade('A file has no path. Give each file the path it has inside the skill\'s folder, as in scripts/check.py.')
    fault = name_fault(given)
    if fault is not None:
        raise NotMade(f'The path {quoted(given)} {PATH_RULES[fault]}.')
    parts = given.split('/')
    if any(part in ('', '.') for part in parts):
        raise NotMade(f'The path {quoted(given)} is not plain: write it with one slash between names, and no ".".')
    if len(parts) - 1 > LEVELS:
        raise NotMade(f'The path {quoted(given)} is {len(parts) - 1} folders deep; it may be at most {LEVELS}.')
    if parts[-1].casefold() == FILE.casefold():
        raise NotMade(f'{quoted(given)} cannot be among the files: Tureen makes {FILE} itself, of the name, the description and '
                      'the body.')
    if left_out(tuple(parts)) is not None:
        raise NotMade(f'The path {quoted(given)} has a name that no skill is installed with. Choose another.')
    if len(_bytes(given, 'The path of a file')) > PATH_MOST:
        raise NotMade(f'The path {quoted(given)} is too long.')
    return given


def _bytes(text: Any, what: str) -> bytes:
    try:
        data = text.encode('utf-8') if isinstance(text, str) else None
    except UnicodeEncodeError:
        data = None
    if data is None or b'\0' in data:
        raise NotMade(f'{what} is not text. A skill made here holds UTF-8 text alone.')
    return data


def skill_text(name: str, description: str, body: str) -> str:
    """`SKILL.md` whole (see the module)."""
    header = yaml.safe_dump({'name': name, 'description': one_line(description)}, sort_keys=False, allow_unicode=True,
                            width=2 ** 31)
    return f'---\n{header}---\n\n{body}' + ('' if body.endswith('\n') else '\n')


def runs(file: Mapping) -> bool:
    """Whether a file of the arguments is one that may be executed."""
    return file.get('executable') is True


def checked(args: Mapping) -> Made:
    """The skill the arguments make; `NotMade` for what is not one (see the module)."""
    name, description = _name(args.get('name')), _description(args.get('description'))
    body = args.get('body')
    _bytes(body, 'The body')
    made = [(FILE, _bytes(skill_text(name, description, str(body)), FILE), False)]
    given = args.get('files') or []
    if len(given) > FILES_MOST:
        raise NotMade(f'There are {len(given)} files; a skill made here has at most {FILES_MOST} beside {FILE}.')
    taken: set = set()
    for file in given:
        path = _path(file.get('path'))
        if path in taken:
            raise NotMade(f'Two files have the path {quoted(path)}.')
        taken.add(path)
        made.append((path, _bytes(file.get('text'), f'The file {quoted(path)}'), runs(file)))
    for path, data, _runs in made:
        if len(data) > FILE_MOST:
            raise NotMade(f'{path if path == FILE else quoted(path)} is {len(data):,} bytes; a file may have at most '
                          f'{FILE_MOST:,}.')
    size = sum(len(data) for _path_, data, _runs in made)
    if size > BYTES_MOST:
        raise NotMade(f'The files are {size:,} bytes in all, {FILE} among them; they may have at most {BYTES_MOST:,}.')
    return Made(name, description, _zip(name, made))


def _zip(name: str, files: list) -> bytes:
    held = io.BytesIO()
    with zipfile.ZipFile(held, 'w') as writer:
        for path, data, may_run in sorted(files):
            writer.writestr(entry_of(f'{name}/{path}', stat.S_IFREG | (0o755 if may_run else 0o644)), data)
    return held.getvalue()
