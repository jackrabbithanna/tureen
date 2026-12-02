"""What a command prints: the answer on standard output and everything else on standard error, so that a pipe gets
only the answer. A table is fitted to a terminal's width, or printed plain, a row a line and its cells parted by tabs,
when the output is not a terminal; `--json` prints one JSON document."""
import json
import os
import sys
import unicodedata
from typing import Any, Optional, Sequence, TextIO

PROGRAM = 'tureen'
# The narrowest a table's last column is before the table is printed a row a block instead.
NARROWEST = 20
# The widest a column other than the last is, as a share of the width.
SHARE = 3
GAP = '  '
INDENT = '  '


def width_of(text: str) -> int:
    """How many cells of a terminal `text` takes: a wide character two, a combining one none."""
    return sum(0 if unicodedata.combining(character) else
               2 if unicodedata.east_asian_width(character) in ('W', 'F') else 1 for character in text)


def flat(text: Any) -> str:
    """A cell's text on one line: every run of white space, line breaks among it, as one space."""
    return ' '.join(str(text if text is not None else '').split())


def cut(text: str, width: int) -> str:
    """`text` in at most `width` cells, ending with an ellipsis where it was cut."""
    if width_of(text) <= width:
        return text
    kept, used = [], 0
    for character in text:
        size = width_of(character)
        if used + size > width - 1:
            break
        kept.append(character)
        used += size
    return ''.join(kept).rstrip() + '…'


def wrap(text: str, width: int) -> list:
    """`text` in lines of at most `width` cells, broken at spaces, and inside a word only when the word is longer."""
    width = max(1, width)
    lines: list = []
    line, used = '', 0
    for word in text.split(' '):
        size = width_of(word)
        if line and used + 1 + size <= width:
            line, used = line + ' ' + word, used + 1 + size
            continue
        if line:
            lines.append(line)
        line, used = '', 0
        for character in word:
            step = width_of(character)
            if used + step > width and line:
                lines.append(line)
                line, used = '', 0
            line, used = line + character, used + step
    if line or not lines:
        lines.append(line)
    return lines


def _is_terminal(stream) -> bool:
    try:
        return stream.isatty()
    except (AttributeError, ValueError):
        return False


def pad(text: str, width: int) -> str:
    return text + ' ' * max(0, width - width_of(text))


class Output:
    """A command's two streams (this process's by default, read when made, so that a test's capture holds)."""

    def __init__(self, out: Optional[TextIO] = None, err: Optional[TextIO] = None):
        self.out = out if out is not None else sys.stdout
        self.err = err if err is not None else sys.stderr

    @property
    def terminal(self) -> bool:
        """Whether standard output is a terminal."""
        return _is_terminal(self.out)

    @property
    def person(self) -> bool:
        """Whether standard error is a terminal: a person reads what is said there as it happens."""
        return _is_terminal(self.err)

    def width(self) -> int:
        """The terminal's width: `COLUMNS` when it is set, as the shell does, else what the terminal says, else 80."""
        try:
            columns = int(os.environ.get('COLUMNS', ''))
        except ValueError:
            columns = 0
        if columns > 0:
            return columns
        try:
            return os.get_terminal_size(self.out.fileno()).columns or 80
        except (AttributeError, ValueError, OSError):
            return 80

    def answer(self, text: str = ''):
        """A line of the answer, on standard output."""
        self.out.write(text + '\n')

    def say(self, text: str):
        """A line for the person, on standard error, after the program's name."""
        self.err.write(f'{PROGRAM}: {text}\n')

    def json(self, document: Any):
        """One JSON document on standard output, on a line of its own."""
        self.out.write(json.dumps(document, ensure_ascii=False) + '\n')

    def flush(self):
        for stream in (self.out, self.err):
            stream.flush()

    def table(self, headings: Sequence[str], rows: Sequence[Sequence[Any]]):
        """`rows` under `headings`. To a terminal: in columns, the last wrapped to the width, or, when the terminal is
        too narrow for that, each row a block with its other cells indented under its first. Otherwise plain: no
        headings, a row a line, its cells parted by tabs and never cut."""
        cells = [[flat(cell) for cell in row] for row in rows]
        if not self.terminal:
            for row in cells:
                self.answer('\t'.join(row))
            return
        width = self.width()
        headings = [flat(heading) for heading in headings]
        widest = max(8, width // SHARE)
        fixed = [min(widest, max(width_of(row[column]) for row in [headings, *cells]))
                 for column in range(len(headings) - 1)]
        start = sum(fixed) + len(GAP) * len(fixed)
        if width - start < NARROWEST:
            for number, row in enumerate(cells):
                if number:
                    self.answer()
                for line in wrap(row[0], width):
                    self.answer(line)
                for cell in row[1:]:
                    for line in wrap(cell, width - len(INDENT)):
                        self.answer(INDENT + line)
            return
        for row in [headings, *cells]:
            lines = wrap(row[-1], width - start)
            first = ''.join(pad(cut(cell, size), size) + GAP for cell, size in zip(row, fixed))
            self.answer((first + lines[0]).rstrip())
            for line in lines[1:]:
                self.answer(' ' * start + line)
