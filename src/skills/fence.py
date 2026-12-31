"""The fence round a skill's text, which others wrote, wherever a model is given it (step 13, WP-299; step 24, WP-455): a
load and a page of a file (`agent.skill_tools`), and a page `read_result` gives of a skill's file kept under a handle
(`tools.tureen`). The text stands between two lines of Tureen's (`begins`, `ends`), cleaned (`given`), and a line of it
that reads as one of them is given a space before it (`safe`), so that nothing in a skill ends its fence. No widgets."""
import re
import unicodedata

from ..cli.output import clean
from ..hidden_text import hidden_character

# A line, as `squeezed` gives it, that reads as a line of the fence of any skill or of any stored file.
_ANY = re.compile(r'-----(?:endof)?skill.+-----')


def given(text: str) -> str:
    """A file's text as a model is given it: no byte-order mark, every line ending `\\n`, cleaned."""
    return clean(text.removeprefix('\ufeff').replace('\r\n', '\n').replace('\r', '\n'))


def begins(name: str) -> str:
    """The line before a skill's text."""
    return f'----- skill {name} -----'


def ends(name: str) -> str:
    """The line after a skill's text."""
    return f'----- end of skill {name} -----'


def size_of(text: str) -> int:
    return len(text.encode('utf-8', 'replace'))


def squeezed(line: str) -> str:
    """A line as a reader takes it: without case, white space, marks and characters that show nothing, each character in
    its plain form and every dash a hyphen."""
    if line.isascii():
        return ''.join(line.split()).casefold()
    made: list = []
    for character in unicodedata.normalize('NFKD', line):
        category = unicodedata.category(character)
        if category == 'Pd' or character == '\u2212':
            made.append('-')
        elif category not in ('Mn', 'Me') and not character.isspace() and not hidden_character(character):
            made.append(character)
    return ''.join(made).casefold()


def safe(text: str, name: str, every: bool = False) -> str:
    """A skill's text with a space before each line that reads as a line of its fence, or, with `every`, of any skill's."""
    fence = {squeezed(begins(name)), squeezed(ends(name))}

    def reads_so(line: str) -> bool:
        found = squeezed(line)
        return found in fence or every and _ANY.fullmatch(found) is not None
    return '\n'.join(' ' + line if reads_so(line) else line for line in text.split('\n'))


def fitted(text: str, offset: int, room: int, name: str, every: bool = False) -> tuple:
    """As much of `text` from the character `offset` as fits `room` bytes, made safe (`safe`), ended at a line break in
    its last half where the text goes on; and the offset it ends at, past `offset` where there is more."""
    piece = text[offset:offset + room].encode('utf-8', 'replace')[:room].decode('utf-8', 'ignore')
    while True:
        if offset + len(piece) < len(text):
            line = piece.rfind('\n', len(piece) // 2)
            piece = piece[:line + 1] if line >= 0 else piece
        shown = safe(piece, name, every)
        size = size_of(shown)
        if size <= room or len(piece) <= 1:
            return shown, offset + len(piece)
        piece = piece[:max(1, len(piece) * room // size - 1)]


def fenced(shown: str, name: str) -> str:
    return f'{begins(name)}\n{shown}{"" if not shown or shown.endswith(chr(10)) else chr(10)}{ends(name)}'
