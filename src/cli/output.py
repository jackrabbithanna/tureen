"""What a command prints: the answer on standard output and everything else on standard error, so that a pipe gets
only the answer. A table is fitted to a terminal's width, or printed plain, a row a line and its cells parted by tabs,
when the output is not a terminal; `--json` prints one JSON document.

**Text from outside** (a model's, a tool's, a host's, the daemon's) is printed so that it cannot work the terminal:
`clean` replaces each control character but the line break and the tab (escape, carriage return, backspace, the bell),
DEL, the C1 controls, the line and paragraph separators and the marks that turn text's direction with `MARK`, U+FFFD,
the character a reader knows as "something was here that could not be shown". What a run would run or change (a
command, a path, a diff: the OS tools' questions and steps) is shown with each such character as its code point
instead (`visible`, and `visible_line` for one line, which shows the line break and the tab so too), as the window
shows it. Standard error is for people and their
logs, and is cleaned always; what is said there is one item, its later lines indented, so that no line of it starts
as the program's own (`tureen: …`). The answer on standard output is cleaned only for a terminal: a pipe gets what
the model wrote, byte for byte. A JSON line (`json_line`) holds no raw control character: JSON escapes those below
U+0020, and the line escapes DEL, the C1 controls, the line and paragraph separators, the direction marks and a lone surrogate too, the same
for a terminal and a pipe.

**Encoding.** `prepare` makes a stream write what its encoding cannot hold as a backslash escape (`→` on a
terminal that is ISO-8859-1) rather than fail: a character never ends a command.

Writes from two threads never interleave: each is whole, under the output's lock."""
import contextlib
import json
import os
import re
import sys
import threading
import unicodedata
from gettext import gettext as _
from typing import Any, Optional, Sequence, TextIO

PROGRAM = 'tureen'
# The narrowest a table's last column is before the table is printed a row a block instead.
NARROWEST = 20
# The widest a column other than the last is, as a share of the width.
SHARE = 3
GAP = '  '
INDENT = '  '
# What replaces a character `clean` takes out.
MARK = '�'
# The controls but the line break and the tab, DEL and the C1 controls, the line and paragraph separators (which some
# terminals and every JSON reader take as a line break), and the marks that embed, override or isolate a direction.
_UNSAFE = re.compile('[\x00-\x08\x0b-\x1f\x7f-\x9f\u2028-\u202e\u2066-\u2069]')
# What a JSON line escapes beyond what `json.dumps` does: DEL, the C1 controls, the line and paragraph separators, the
# direction marks and lone surrogates. Each can only be inside a string, where a `\uXXXX` escape stands for it.
_JSON_UNSAFE = re.compile('[\x7f-\x9f  ‪-‮⁦-⁩\ud800-\udfff]')
# What a stream does with a character its encoding cannot hold.
ERRORS = 'backslashreplace'


def clean(text: str) -> str:
    """`text` with nothing in it that works a terminal: see the module."""
    return _UNSAFE.sub(MARK, text.replace('\r\n', '\n'))


# What `visible` shows by its code point (`⟨U+202E⟩`), as the window's `timeline.visible` does: the controls but the
# line break and the tab, DEL and the C1 controls, the line and paragraph separators, and every mark that turns or
# embeds a direction (the Arabic letter mark and the left-to-right and right-to-left marks among them).
_SHOWN = {code: f'⟨U+{code:04X}⟩' for code in (*range(0x00, 0x09), 0x0b, 0x0c, *range(0x0e, 0x20), *range(0x7f, 0xa0),
                                              0x061c, 0x200e, 0x200f, 0x2028, 0x2029, *range(0x202a, 0x202f),
                                              *range(0x2066, 0x206a))}
# What `visible_line` shows besides: the line break, the carriage return and the tab.
_SHOWN_LINE = {**_SHOWN, **{code: f'⟨U+{code:04X}⟩' for code in (0x09, 0x0a, 0x0d)}}


def visible(text: Any) -> str:
    """Text from a run that a question or a step shows as what will run or what changed (a command, a diff, an
    output, an edit's text): every character `clean` takes out shown as its code point instead, never dropped, so that
    what is shown can be told from what is there; a carriage return before a line break is taken out with it. Its
    lines are the caller's to indent."""
    return str(text if text is not None else '').replace('\r\n', '\n').translate(_SHOWN)


def visible_line(text: Any) -> str:
    """`visible` for what is one line (a path, a folder, a command's words in a sentence): the line break, the carriage
    return and the tab shown as their code points too, so that one value cannot look like two."""
    return str(text if text is not None else '').translate(_SHOWN_LINE)


def json_line(document: Any) -> str:
    """`document` as one line of JSON, ending with a line break, with no raw control character: see the module."""
    text = json.dumps(document, ensure_ascii=False)
    return _JSON_UNSAFE.sub(lambda found: '\\u%04x' % ord(found.group()), text) + '\n'


def prepare(stream):
    """Make `stream` write a character its encoding cannot hold as an escape (`ERRORS`), where it can be told to."""
    reconfigure = getattr(stream, 'reconfigure', None)
    if reconfigure is not None and getattr(stream, 'errors', ERRORS) not in (ERRORS, 'surrogateescape'):
        try:
            reconfigure(errors=ERRORS)
        except (ValueError, OSError):
            pass  # closed, or not a text file's


def width_of(text: str) -> int:
    """How many cells of a terminal `text` takes: a wide character two, a combining one none."""
    return sum(0 if unicodedata.combining(character) else
               2 if unicodedata.east_asian_width(character) in ('W', 'F') else 1 for character in text)


def flat(text: Any) -> str:
    """A cell's text on one line: every run of white space, line breaks among it, as one space."""
    return ' '.join(str(text if text is not None else '').split())


def cell_text(text: Any) -> str:
    """A table's cell: cleaned (`clean`), on one line (`flat`)."""
    return flat(clean(str(text if text is not None else '')))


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


def wrap(text: str, width: int, later: Optional[int] = None) -> list:
    """`text` in lines of at most `width` cells (`later` for each line after the first, when given), broken at
    spaces, and inside a word only when the word is longer."""
    first, later = max(1, width), max(1, later if later is not None else width)
    lines: list = []
    line, used = '', 0
    for word in text.split(' '):
        width = later if lines else first
        size = width_of(word)
        if line and used + 1 + size <= width:
            line, used = line + ' ' + word, used + 1 + size
            continue
        if line:
            lines.append(line)
        line, used = '', 0
        for character in word:
            width = later if lines else first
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
        self.lock = threading.RLock()
        # How long the main thread waits for the lock (None: as long as it takes): a command that is stopping does
        # not wait on a thread stuck writing to an output nobody reads (`held`).
        self.wait: Optional[float] = None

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
        """A line of the answer, on standard output: cleaned for a terminal."""
        self.put(text + '\n', flush=False)

    def put(self, text: str, flush: bool = True, terminal: Optional[bool] = None):
        """`text` on standard output: as it is, or cleaned when standard output is a terminal (`terminal`, when the
        caller knows already); in one write, under the lock."""
        if terminal if terminal is not None else self.terminal:
            text = clean(text)
        with self.held():
            self.out.write(text)
            if flush:
                self.out.flush()

    def say(self, text: str):
        """A line for the person, on standard error, after the program's name: cleaned, its later lines indented."""
        self.tell(f'{PROGRAM}: ' + clean(text).replace('\n', '\n' + INDENT) + '\n')

    def tell(self, text: str):
        """`text` on standard error as it is (the caller cleaned it), flushed; in one write, under the lock."""
        with self.held():
            self.err.write(text)
            self.err.flush()

    def unexpected(self, error: BaseException):
        """Say that `error`, which nothing had caught, ended the command: its class and its message; its traceback
        too when `TUREEN_DEBUG` is set in the environment."""
        self.say(_('Something went wrong that Tureen did not expect: {0}').format(
            f'{type(error).__name__}: {error}' if str(error) else type(error).__name__))
        if os.environ.get('TUREEN_DEBUG'):
            import traceback
            self.tell(clean(''.join(traceback.format_exception(error))))

    def json(self, document: Any):
        """One JSON document on standard output, on a line of its own (`json_line`)."""
        self.put(json_line(document), flush=False, terminal=False)

    @contextlib.contextmanager
    def held(self):
        """The lock, for one whole write; on the main thread for `wait` seconds at most, after which TimeoutError
        (an OSError) is raised and nothing is written."""
        bound = self.wait if threading.current_thread() is threading.main_thread() else None
        if not self.lock.acquire(timeout=-1 if bound is None else bound):
            raise TimeoutError('The output is held by another thread')
        try:
            yield
        finally:
            self.lock.release()

    def flush(self):
        with self.held():
            for stream in (self.out, self.err):
                stream.flush()

    def table(self, headings: Sequence[str], rows: Sequence[Sequence[Any]]):
        """`rows` under `headings`, on standard output (`table_lines`)."""
        for line in self.table_lines(headings, rows):
            self.answer(line)

    def table_lines(self, headings: Sequence[str], rows: Sequence[Sequence[Any]]) -> list:
        """The lines of `rows` under `headings`. Each cell is cleaned (`clean`) and on one line (`flat`), so that
        nothing a cell holds (a host's or a model's name) works a terminal or starts a line. For a terminal: in
        columns, the last wrapped to the width, or, when the terminal is too narrow for that, each row a block with its
        other cells indented under its first. Otherwise plain: no headings, a row a line, its cells parted by tabs and
        never cut."""
        cells = [[cell_text(cell) for cell in row] for row in rows]
        if not self.terminal:
            return ['\t'.join(row) for row in cells]
        lines: list = []
        width = self.width()
        headings = [cell_text(heading) for heading in headings]
        widest = max(8, width // SHARE)
        fixed = [min(widest, max(width_of(row[column]) for row in [headings, *cells]))
                 for column in range(len(headings) - 1)]
        start = sum(fixed) + len(GAP) * len(fixed)
        if width - start < NARROWEST:
            for number, row in enumerate(cells):
                if number:
                    lines.append('')
                lines.extend(wrap(row[0], width))
                for cell in row[1:]:
                    lines.extend(INDENT + line for line in wrap(cell, width - len(INDENT)))
            return lines
        for row in [headings, *cells]:
            wrapped = wrap(row[-1], width - start)
            first = ''.join(pad(cut(cell, size), size) + GAP for cell, size in zip(row, fixed))
            lines.append((first + wrapped[0]).rstrip())
            lines.extend(' ' * start + line for line in wrapped[1:])
        return lines
