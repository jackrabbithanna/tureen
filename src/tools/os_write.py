"""Tureen's tools that change the user's files (step 7, WP-174): `write` and `edit`, and `export_diagram` (step 20, WP-399),
of the source `os` beside the reading tools (`tools.os`), each of the `write` class. Headless; no process. Registered with the reading tools, listed
only for a run with a working folder, never offered to an outside MCP client: a typed call reaches them, and tests.

**Where and who asks.** A call's risk is `Risk(WRITE, where=…)`, the path taken against the run's working folder and
resolved, a link at its end followed to where it ends; the policy decides by it: `.git` and Tureen's own folders
refused, a `read_only` folder refused, an `ask` folder asked once a run, a `trusted` one unasked, a path outside
asked every time; a typed call is not asked, and none of the refusals is lifted for it. A path inside the folders
that is, or goes through, a link leading out of them is refused, typed or not: only that path named itself is asked
about as any path outside. A file whose name matches a pattern of files that hold secrets (`tools.os.secret`, with the
user's patterns, resolved or as asked) is asked about every time, as `read` asks, and none of its lines reaches the
model or a question: counts alone, no diff kept, and an edit that does not match names none of its lines. **A path in a
folder of skills** (step 13, WP-301: `.agents/skills`, `.claude/skills` or `.codex/skills` at any depth, as given or as
it ends, or a place skills are kept in besides, `ToolContext.skill_places`) is asked about every time too, in words of
its own (`in_skills_words`), since a later run may read what is written there as instructions: its change is shown as any, and
one that is also a secret file's is a secret file's. Such a folder that is itself a link is known by its real path as
well, the home folder's and those at the top of each granted folder; a single skill that is a link to a folder elsewhere
is not: a write that names that folder by its own path is any write. A question
about a call carries what it would change (`preview`, kept under `change` in the question's facts), and nothing of it
is stored: the diff cut at `DIFF_LINES` lines or `DIFF_BYTES` (`diff`, `cut`, `lines`, the whole diff's length), its
counts (`added`, `removed`), `hidden` (`secret`, `picture`, or `tooLarge` past `DIFF_MOST_LINES` lines or `DIFF_MOST_BYTES`,
when no lines are shown), whether the file is `created`, the `warnings` (`shrinks`: a `write` leaving an existing file of `SHRINK_LINES` lines or more with under
half its lines or bytes; `onlyDeletes`: an `edit` that removes lines and adds none; `hardLinks`: the file has other
names, which keep the old content; `binary`: what it replaces is not text), `hardLinks` (how many other names), and
`failed`, the words of an edit that would not match the file as it is then; the question's message says the warnings.

**Writing** (`tools.files`): one change of a path at a time, across runs (`files.held`); the folder reached part by part
and never through a link, the file read and replaced the same way (a temporary file beside it, synced and renamed, the
old permission bits kept); a path that changed since its check is not written. `write` makes the folders on the way
only inside a granted folder that is there. A hard-linked file is replaced by the rename, so its other names, inside the
folders or out, keep the old content, and the result says so. Calls of one reply that name the same file run one after
another in their order (`executor`), so a second edit sees the first's result; so do the calls of the agents of one
run (WP-260).

**A file that changed since it was read** (step 23, WP-440; between the agents of one run since step 10, WP-260). `edit`
needs nothing more: its `old_text` is matched against the file as it is under the lock, so a passage that changed is not
found, in words that say to read the file again; it is never refused for a change elsewhere in the file, but where it began
from something else than the agent last saw, its result keeps no look, so that the next `write` is refused until a `read`.
`write` and `export_diagram` compare, under the lock and just before the
file is replaced, what the path holds with what the agent whose call it is last saw there (`ToolContext.seen`: its latest
`read`, `edit`, `write` or `export_diagram` of it, a `read` of the same reply not counted, since the model wrote the call
before it had that result), by the hash of the whole content alone, never by a time, so that a file
changed and changed back is written. Where the two differ nothing is written, kept or made, and the words tell the model to
read the file again (`STALE_WORDS`): the file changed, by another agent of the run (`AGENT`), by another session
(`SESSION`) or by nobody known (`CHANGED`); it was deleted (`DELETED`); or one was made where there was none (`MADE`).
Whoever changed it: another session's tools or commands, the person's editor, a formatter, a checkout, and the agent's own
command, which costs one more `read`. Who it was is known from the changes the file tools keep (`file_changes`), and the
other session is named to a person alone: its id and its run's are in the error's facts (`types.STALE`), and no word the
model reads says more than that there is one. Not caught: a file this agent never looked at, which is replaced as before (the
words to a child say to read a file before changing it); a link pointed at another file since it was read, since a look is
kept by the resolved path, so that the other file is one never looked at; and a program outside Tureen that writes between
the comparison and the replacement. Each other call that ended well keeps what it left in the file as seen (`types.SAW`).

**Kept** (`file_changes`): before a file is replaced, what it held (or that it did not exist) is kept with the run and
the call, with a hash of what is written, so that the change can be put back: an artifact with no handle, which no
tool can name; and what is written is kept as that is, so that a run's changes can be compared later (step 17,
WP-376). A sub-agent's change is the run's, kept under the run with its call as any (step 10, WP-260):
whose it was is that call's owner in the run's log (`agent.owner`), and Revert puts it back with the run's others, in
the order they were made. The store's writes go through the storage writer guarded (`writer.write_guarded`), waiting at most
`KEEP_SECONDS` while the file's lock is held. Where nothing can be kept (no store, no run, a writer that does not take
it) nothing is written.

**Edit** matches by D1's fixed ladder (`matched`): `old_text`
exactly (as whole lines for a search/replace block's call, `ToolContext.whole_lines`, WP-181); then with the blank lines at its ends left out; then as whole lines with a uniform shift of indentation, which
`new_text` takes too. The first rung that finds it once wins; found more than once stops, as does not found at all,
each in words that say how to fix it, the nearest lines of the file given for one not found. The file is matched as
its real text: it must be UTF-8 (strictly; one that is not, or binary, is refused, since what `read` shows of it is not
what it holds), and everything outside the match is kept byte for byte. `read` shows control characters as U+FFFD:
`old_text` holding one does not match them, and the failure says so. A file whose every line ends in CRLF is matched
and changed with LF taken as CRLF, so it keeps its line endings; `write` over such a file writes CRLF where its content
has no CR. Three edits of one path in a row whose old_text did not match (not found, or found more than once) stop the
run, which asks to allow more (`policy.edit_limit`); an edit of it that is made starts the count again. The matching
looks at bounded windows and stops when the call is stopped (`Stopped`).

**Diagrams** (step 20, WP-399). A Markdown file (`MARKDOWN`) that `write` or `edit` changed has the Mermaid diagrams it did
not hold before checked, once the file's lock is let go, and the result names those that are faulty, in the words
`write_plan` has (`agent.diagram_faults`); the file is written either way. Nothing is checked of a file that holds secrets,
nor where the context gives no way to (`ToolContext.check_diagram`: a typed call's), and nothing is said where no diagram is
drawn on this computer. **`export_diagram`** writes one as an SVG or a PNG file (`diagrams.files`) by everything above that
`write` goes by. It is drawn before the lock is taken, and before the call is checked (`before_check`), so that a faulty one is
answered with what is wrong and nobody is asked about it. A question about it, and its result, show no line of the file
(`hidden`: `picture`): an SVG gives its counts, a PNG none, and the question shows the source in their place.

**The result** says what changed in counts of lines, then the diff (unified, three lines of context), or past its
bounds the counts alone; the whole diff is kept as `text#n` (the result's artifact). A shrink or a delete-only edit is
said in the result too. Its facts (`ToolResult.facts`, never a model's) give the file resolved and the counts, for a
person's view of the step, and what the file holds now (`types.SAW`). Words a model reads are English and not translated."""
import difflib
import logging
import os
import posixpath
import stat
from dataclasses import dataclass
from gettext import gettext as _
from typing import Any, Callable, Optional

from .. import line_diff
from ..cli.output import MARK, clean
from ..knowledge import image_mime
from . import files, paths
from . import os as reading
from .policy import EDIT_NO_MATCH, EDIT_TOOL
from .types import READ_FILE, STALE, WRITE, Look, Preview, Risk, Tool, ToolContext, ToolError, ToolResult, how_to_read, saw

log = logging.getLogger(__name__)

# The largest file `write` replaces or writes and `edit` changes: what it held is kept whole (`files.FILE_BYTES`).
FILE_BYTES = files.FILE_BYTES
# How long a call waits for the storage writer to keep what a file held, holding the file's lock.
KEEP_SECONDS = 30.0
# The diff a result shows, and a question: lines and bytes; past them a result gives its counts, a question its start.
DIFF_LINES = 120
DIFF_BYTES = 8 * 1024
# Past these, before or after, no diff is made line by line: the counts alone, and words that say it is too large.
DIFF_MOST_LINES = 20_000
DIFF_MOST_BYTES = 2 * 1024 * 1024
# A `write` shrinks a file sharply when the file had this many lines or more and is left with under half of them, or
# of its bytes.
SHRINK_LINES = 20
# The rungs of the ladder, in order.
EXACT, BLANK_ENDS, INDENT = 'exact', 'blank_ends', 'indent'
RUNGS = (EXACT, BLANK_ENDS, INDENT)
# Why an edit does not match: not found, found more than once, nothing to find, nothing to change.
MISSING, TWICE, EMPTY, SAME = 'missing', 'twice', 'empty', 'same'
# The most places a failure names, the most lines it shows, and the longest file searched for the nearest lines.
NAMED_PLACES = 10
NEAREST_SHOWN = 12
NEAREST_LINES = 20_000
NEAREST_CHARS = 400
SHOWN_CHARS = 200
# Why `write` or `export_diagram` replaces nothing where the path does not hold what this agent last saw there, and what the
# model reads of each (WP-260, WP-440; see the module).
AGENT, SESSION, CHANGED, DELETED, MADE = 'agent', 'session', 'changed', 'deleted', 'made'
_AGAIN = f'so nothing was written. Call {READ_FILE} on {{path}} now'
_THEN = f'{_AGAIN}, then make your change to what it holds.'
OTHERS_CHANGED = '{path} was changed by another agent of this run since you last read it, ' + _THEN
STALE_WORDS = {
    AGENT: OTHERS_CHANGED,
    SESSION: '{path} was changed by another session since you last read it, ' + _THEN,
    CHANGED: '{path} has changed since you last read it, ' + _THEN,
    DELETED: '{path} was deleted since you last read it, ' + _AGAIN + ' to see that it is gone, then write the whole file '
             'again if it is still needed.',
    MADE: '{path} did not exist when you last looked and a file is there now, ' + _THEN,
}
# The warnings a change may carry (see the module).
SHRINKS, ONLY_DELETES, HARD_LINKS, BINARY = 'shrinks', 'onlyDeletes', 'hardLinks', 'binary'
# Why a change's lines are not shown: a file that holds secrets; a change too large to diff; a picture.
SECRET, TOO_LARGE, PICTURE = 'secret', 'tooLarge', 'picture'
# The ends of the names of the files whose diagrams are checked, and what tells the model to mend them.
MARKDOWN = ('.md', '.markdown')
MEND_DIAGRAMS = 'The file was written all the same. Mend each in it with edit.'
# What `export_diagram` says where it draws nothing.
FAULTY = 'The diagram is faulty, so nothing was written:\n{0}\nMend source and call export_diagram again.'
NOT_DRAWN = 'The diagram could not be drawn, so nothing was written: {0}'
NONE_HERE = ('Diagrams cannot be drawn on this computer, so nothing was written. Put the source in a Markdown file in its '
             'place, in a fenced block whose language is mermaid.')
_CRLF, _LF, _MIXED = 'crlf', 'lf', 'mixed'


class Stopped(Exception):
    """The call was stopped while an edit was being matched."""


class EditFailed(ValueError):
    """An edit that does not match: the words, for the model, say why and how to fix it; `kind` is one of `MISSING`,
    `TWICE`, `EMPTY`, `SAME`."""

    def __init__(self, words: str, kind: str):
        super().__init__(words)
        self.kind = kind


@dataclass(frozen=True)
class Edited:
    """A matched edit: the file's whole new `text`, the `rung` that matched (`RUNGS`), and the `line` its match began
    on, from 1."""
    text: str
    rung: str
    line: int


def _endings(text: str) -> str:
    crlf, lf = text.count('\r\n'), text.count('\n')
    return _CRLF if crlf and crlf == lf else _MIXED if crlf else _LF


def _stop(cancel: Any) -> None:
    if cancel is not None and cancel.is_cancelled():
        raise Stopped()


def _spots(text: str, part: str, lines: bool = False) -> list:
    """Where `part` begins in `text`, overlapping places too, up to one more than `NAMED_PLACES`; with `lines`, only
    where it begins at the start of a line and ends at the end of one (or with its line break)."""
    found: list = []
    at = text.find(part)
    while at != -1 and len(found) <= NAMED_PLACES:
        end = at + len(part)
        if not lines or ((at == 0 or text[at - 1] == '\n')
                         and (end == len(text) or text[end] == '\n' or part.endswith('\n'))):
            found.append(at)
        at = text.find(part, at + 1)
    return found


def _line_of(text: str, at: int) -> int:
    return text.count('\n', 0, at) + 1


def _blank(line: str) -> bool:
    return not line.strip(' \t')


def _core(text: str) -> list:
    """The lines of `text` without the blank lines at its start and end (a last line break left out): [] when it is
    blank throughout."""
    lines = (text[:-1] if text.endswith('\n') else text).split('\n')
    while lines and _blank(lines[0]):
        lines.pop(0)
    while lines and _blank(lines[-1]):
        lines.pop()
    return lines


def _indent(line: str) -> str:
    return line[:len(line) - len(line.lstrip(' \t'))]


def _shared(lines: list) -> str:
    """The indentation every line that is not blank begins with."""
    return os.path.commonprefix([_indent(line) for line in lines if not _blank(line)])


def _whole_lines(text: str, start: int, end: int, replacement: str) -> tuple:
    """(start, end, replacement) of whole lines `text[start:end]` replaced; a replacement of nothing takes the line
    break after them (or, at the end, before them) too, so no blank line is left in their place."""
    if replacement:
        return start, end, replacement
    if end < len(text):
        return start, end + 1, ''
    return max(start - 1, 0), end, ''


def _shifted(text: str, old: list, new: list, cancel: Any = None) -> list:
    """Where `old`'s lines are `text`'s with their indentation changed uniformly (a blank line matching a blank one):
    [(start, end, the replacement)], `new` changed the same way, keeping its depths against `old`'s. The file's
    indentation at the match and `old`'s own must be one a prefix of the other (no tabs against spaces), and taking
    it off may not leave a line of `new` short of it; else that place is not a match."""
    theirs = _shared(old)
    wanted = [line[len(theirs):] if not _blank(line) else '' for line in old]
    first = next((index for index, line in enumerate(wanted) if line), None)
    if first is None:
        return []
    lines = text.split('\n')
    starts = [0]
    for line in lines:
        starts.append(starts[-1] + len(line) + 1)
    found: list = []
    head = wanted[first]
    for index in range(len(lines) - len(wanted) + 1):
        if not index % 4096:
            _stop(cancel)
        have = lines[index + first]
        if not have.endswith(head):
            continue
        ours = have[:len(have) - len(head)]
        if ours.strip(' \t') or not all(
                (not line and _blank(lines[index + at])) or (line and lines[index + at] == ours + line)
                for at, line in enumerate(wanted)):
            continue
        replacement = _reindented(new, theirs, ours)
        if replacement is None:
            continue
        found.append((starts[index], starts[index + len(wanted) - 1] + len(lines[index + len(wanted) - 1]),
                      replacement))
        if len(found) > NAMED_PLACES:
            break
    return found


def _reindented(new: list, theirs: str, ours: str) -> Optional[str]:
    """`new`'s lines moved from `old`'s indentation (`theirs`) to the file's (`ours`); None where that cannot be done
    by one prefix added or taken off every line."""
    if ours.startswith(theirs):
        added = ours[len(theirs):]
        return '\n'.join(added + line if not _blank(line) else '' for line in new)
    if theirs.startswith(ours):
        taken = theirs[len(ours):]
        if any(not _blank(line) and not line.startswith(taken) for line in new):
            return None
        return '\n'.join(line[len(taken):] if not _blank(line) else '' for line in new)
    return None


def _nearest(text: str, old: str, cancel: Any = None) -> str:
    """The lines of `text` most like `old`'s first line that is not blank, as many as `old` has (at most
    `NEAREST_SHOWN`), numbered; '' where none is close. In a file of more than `NEAREST_LINES` lines only the lines
    holding the longest word of that line are weighed, `NEAREST_LINES` of them at most; each is weighed by its first
    `NEAREST_CHARS` characters."""
    lines = text.split('\n')
    wanted = [line.strip() for line in old.split('\n') if line.strip()]
    if not wanted:
        return ''
    target = wanted[0][:NEAREST_CHARS]
    candidates: Any = range(len(lines))
    if len(lines) > NEAREST_LINES:
        word = max(target.split(), key=len)
        candidates = [index for index, line in enumerate(lines) if word in line][:NEAREST_LINES]
    matcher = difflib.SequenceMatcher(None, '', target)
    best, at = 0.0, -1
    for count, index in enumerate(candidates):
        if not count % 4096:
            _stop(cancel)
        stripped = lines[index].strip()[:NEAREST_CHARS]
        if not stripped:
            continue
        matcher.set_seq1(stripped)
        if matcher.real_quick_ratio() <= best or matcher.quick_ratio() <= best:
            continue
        ratio = matcher.ratio()
        if ratio > best:
            best, at = ratio, index
    if best < 0.6:
        return ''
    count = min(max(len(old.rstrip('\n').split('\n')), 1), NEAREST_SHOWN)
    shown = [f'{number}: {clean(line)[:SHOWN_CHARS]}'
             for number, line in enumerate(lines[at:at + count], start=at + 1)]
    return 'The nearest lines in the file are these, numbered:\n' + '\n'.join(shown)


def _twice(text: str, spots: list, how: str = '') -> EditFailed:
    places = ', '.join(str(_line_of(text, at)) for at in spots[:NAMED_PLACES])
    count = f'more than {NAMED_PLACES}' if len(spots) > NAMED_PLACES else str(len(spots))
    return EditFailed(f'old_text appears {count} times in the file{how} (at lines {places}), and it must appear '
                      'exactly once. Add lines from around the place to change to old_text so that it is found once, '
                      'and put the same lines in new_text as well: lines left out of new_text are deleted.', TWICE)


def _missing(text: str, old: str, new: str, endings: str, shown: bool, cancel: Any) -> EditFailed:
    said = ['old_text was not found in the file.']
    if not shown:
        said.append('Its name matches a pattern of files that hold secrets, so no line of it is shown or compared '
                    'with new_text here.')
    else:
        nearest = _nearest(text, old, cancel)
        if nearest:
            said.append(nearest)
        if new and new in text:
            said.append('new_text is already in the file: the edit may have been made already. Read the file to '
                        'see.')
        if MARK in old and clean(text).count(MARK) > text.count(MARK):
            said.append(f'The file has characters that read shows as {MARK}, which old_text cannot stand for: choose '
                        'old_text from lines without them, or replace the file whole with write.')
    if endings == _MIXED and '\n' in old:
        said.append('The file ends some lines with CRLF and others with LF, so old_text over several lines may not '
                    'match: use a single line.')
    said.append('Read the file again and copy old_text from it exactly, every space and tab included, or use fewer '
                'lines.')
    return EditFailed('\n'.join(said), MISSING)


def matched(text: str, old_text: str, new_text: str, shown: bool = True, cancel: Any = None,
            whole_lines: bool = False) -> Edited:
    """`text`, a file's whole text, with `old_text` replaced by `new_text` by D1's ladder (see the module); EditFailed
    in words when it does not match, Stopped when `cancel` (anything with `is_cancelled()`) is set meanwhile. A file
    whose every line ends in CRLF is matched with LF read as CRLF and keeps CRLF; everything outside the match is kept
    as it was. `shown` False (a secret file): a failure's words hold nothing of the file's lines. `whole_lines` (a
    search/replace block's, WP-181): the exact rung too matches whole lines only, as D1 matched blocks."""
    if not old_text:
        raise EditFailed('old_text is empty: give the exact text to replace, copied from the file. To create a file '
                         'or replace it whole, use write.', EMPTY)
    if old_text == new_text:
        raise EditFailed('old_text and new_text are the same, so nothing would change.', SAME)
    endings = _endings(text)
    crlf = endings == _CRLF
    work = text.replace('\r\n', '\n') if crlf else text
    old, new = (old_text.replace('\r\n', '\n'), new_text.replace('\r\n', '\n')) if crlf else (old_text, new_text)
    start, end, replacement, rung = _ladder(work, old, new, endings, shown, cancel, whole_lines)
    edited = work[:start] + replacement + work[end:]
    return Edited(edited.replace('\n', '\r\n') if crlf else edited, rung, _line_of(work, start))


def _ladder(work: str, old: str, new: str, endings: str, shown: bool, cancel: Any, whole_lines: bool = False) -> tuple:
    """(start, end, replacement, rung) of the one place `old` matches in `work`. The second and third rungs match
    whole lines: `old`'s lines without the blank ones at its ends, replaced by `new`'s the same way (nothing, when
    `new` is blank throughout, its lines' break taken with them); the first too with `whole_lines`."""
    spots = _spots(work, old, whole_lines)
    if len(spots) == 1:
        return spots[0], spots[0] + len(old), new, EXACT
    if spots:
        raise _twice(work, spots)
    _stop(cancel)
    core, made = _core(old), '\n'.join(_core(new))
    if core and '\n'.join(core) != old:
        spots = _spots(work, '\n'.join(core), lines=True)
        if len(spots) == 1:
            return (*_whole_lines(work, spots[0], spots[0] + len('\n'.join(core)), made), BLANK_ENDS)
        if spots:
            raise _twice(work, spots, ' once the blank lines at the ends of old_text are left out')
    found = _shifted(work, core, _core(new), cancel) if core else []
    if len(found) == 1:
        return (*_whole_lines(work, *found[0]), INDENT)
    if found:
        raise _twice(work, [start for start, _end, _made in found], ' with its indentation shifted')
    raise _missing(work, old, new, endings, shown, cancel)


# What a change is: the diff, its counts and its warnings.

def _text_of(data: Optional[bytes]) -> Optional[str]:
    """`data` as text, when it is: UTF-8, no NUL nor known binary kind in its start, not an image; else None."""
    if data is None:
        return ''
    head = data[:reading.SNIFF]
    if image_mime(head) or reading._binary(head):
        return None
    try:
        return data.decode('utf-8')
    except UnicodeDecodeError:
        return None


def _plural(count: int, word: str) -> str:
    return f'{count} {word if count == 1 else word + "s"}'


def _counts(old: list, new: list) -> tuple:
    """(lines added, lines removed) between two lists of lines, by what they share at their start and their end: no
    line-by-line diff."""
    same = 0
    most = min(len(old), len(new))
    while same < most and old[same] == new[same]:
        same += 1
    tail = 0
    while tail < most - same and old[-1 - tail] == new[-1 - tail]:
        tail += 1
    return len(new) - same - tail, len(old) - same - tail


@dataclass
class _Change:
    """What one call would do to a file: its bytes after, whether it is made, the diff's lines (none when it is not
    shown: `hidden` says why, `SECRET`, `TOO_LARGE` or `PICTURE`), its counts (`counted` False for a file that is not
    text), its warnings (codes) and the sentences the model reads beside them."""
    after: bytes
    created: bool
    diff: list
    added: int
    removed: int
    warnings: list
    said: list
    before_lines: int = 0
    after_lines: int = 0
    links: int = 0
    hidden: Optional[str] = None
    counted: bool = True


def diff_counts(diff: list) -> tuple:
    """(lines added, lines removed) of a unified diff of one file: its first two lines are its headings (`---`,
    `+++`) and a line starting `@@` a range's, so a removed line that begins `--` or an added one that begins `++` (an
    SQL comment, a YAML document marker) is counted as one."""
    body = [line for line in diff[2:] if not line.startswith('@@')]
    return sum(1 for line in body if line.startswith('+')), sum(1 for line in body if line.startswith('-'))


def header(path: str, working: Optional[str]) -> str:
    """The name a diff's `a/` and `b/` lines give a file: its path from the working folder where it lies inside it,
    else its whole path without the leading slash, so that either reads with one slash after `a`."""
    if working is not None and path != working and paths.within(path, working):
        path = posixpath.relpath(path, working)
    return reading._name(path.lstrip('/'))


def _changed(before: Optional[bytes], after: bytes, shown: str, links: int, said: list, deletes: bool,
             secret: bool, named: Optional[str] = None, picture: bool = False) -> _Change:
    """The `_Change` from `before` (None: no file) to `after`. `deletes`: an edit's, flagged when it only deletes.
    `secret`: a file that holds secrets, whose lines are neither shown nor kept. Past `DIFF_MOST_LINES` lines or
    `DIFF_MOST_BYTES`, no diff is made: only its counts; nor of a `picture`. `named`: the diff's name for the file
    (`header`), else `shown`."""
    old, new = _text_of(before), _text_of(after) if picture else after.decode('utf-8', 'replace')
    warnings: list = []
    if old is None:
        warnings.append(BINARY)
        said.append(f'What {shown} held was not text ({_plural(len(before or b""), "byte")}); it is replaced whole.')
        old_lines: list = []
    else:
        old_lines = clean(old).splitlines()
    new_lines = clean(new or '').splitlines()
    large = (max(len(before or b''), len(after)) > DIFF_MOST_BYTES
             or max(len(old_lines), len(new_lines)) > DIFF_MOST_LINES)
    hidden = SECRET if secret else PICTURE if picture else TOO_LARGE if large else None
    if hidden is not None:
        diff: list = []
        added, removed = _counts(old_lines, new_lines)
    else:
        named = shown if named is None else named
        diff = line_diff.unified(old_lines, new_lines, f'a/{named}' if before is not None else '/dev/null', f'b/{named}')
        added, removed = diff_counts(diff)
    if hidden == SECRET:
        said.append('Its name matches a pattern of files that hold secrets, so no line of it is shown or kept.')
    elif hidden == TOO_LARGE:
        said.append(f'The change is too large to show line by line (over {DIFF_MOST_LINES} lines or '
                    f'{DIFF_MOST_BYTES // 1024 // 1024} MiB), so only its counts are given.')
    if before is not None and old is not None and len(old_lines) >= SHRINK_LINES and not deletes and not picture and (
            2 * len(new_lines) < len(old_lines) or 2 * len(after) < len(before)):
        warnings.append(SHRINKS)
        said.append(f'The file shrinks sharply: from {_plural(len(old_lines), "line")} to {len(new_lines)}. If that '
                    'was not meant, write it again whole: lines left out of content are deleted.')
    if deletes and removed and not added:
        warnings.append(ONLY_DELETES)
        said.append(f'This edit only deletes lines: {removed} removed, none added. If lines of old_text were there '
                    'only to find the place, put them in new_text as well.')
    if links:
        warnings.append(HARD_LINKS)
        said.append(f'{shown} had {_plural(links, "other name")} (hard links), which keep the old content: the file '
                    'was replaced, not written through.')
    if before is not None and hidden is None and not diff and before != after:
        said.append('Only line endings, or the last line break, differ.')
    return _Change(after, before is None, diff, added, removed, warnings, said, len(old_lines), len(new_lines), links,
                   hidden, new is not None)


def _cut(lines: list) -> tuple:
    """(the diff's lines within `DIFF_LINES` and `DIFF_BYTES`, whether some were left out)."""
    shown: list = []
    size = 0
    for line in lines[:DIFF_LINES]:
        cost = len(line.encode('utf-8')) + 1
        if shown and size + cost > DIFF_BYTES:
            break
        shown.append(line)
        size += cost
    return shown, len(shown) < len(lines)


def _store(ctx: ToolContext, lines: list) -> Optional[str]:
    if not lines or ctx.store_artifact is None:
        return None
    try:
        return ctx.store_artifact('text', text='\n'.join(lines) + '\n')
    except Exception:
        return None


class _Failed(Exception):
    """A call that cannot go on, in words a model reads; `code` marks an edit that did not match
    (`policy.EDIT_NO_MATCH`), which the run counts."""

    def __init__(self, words: str, code: Optional[str] = None):
        super().__init__(words)
        self.code = code


class _Stale(_Failed):
    """A file that is not what the agent last saw of it, so that it is not replaced; `facts` as `types.STALE` keeps them."""

    def __init__(self, words: str, facts: dict):
        super().__init__(words)
        self.facts = facts


class _FileTool(Tool):
    """What `write` and `edit` share: the risk on one path, the question's preview, and the change, kept first.
    `changes` is the store that keeps what a file held (`file_changes.FileChangeDatabase`), `submit(job)` runs one of
    its writes on the storage writer, guarded and bounded (`writer.write_guarded`), and gives its value (None: in
    place)."""
    makes = False  # whether folders on the way are made
    picture = False  # whether what it writes is a picture, whose lines are never shown

    def __init__(self, changes: Any = None, submit: Optional[Callable] = None):
        self.changes = changes
        self.submit = submit or (lambda job: job())

    def risk(self, args, ctx):
        where = reading._where(args['path'], ctx)
        given = reading._given(args['path'], ctx)
        if where.path != given and not where.inside and any(
                paths.within(given, grant.path) for grant in reading._folders(ctx).granted):
            raise ToolError(f'{reading._name(given)} is a link, or goes through one, that leads to '
                            f'{reading._name(where.path)}, outside the folders this run may use, so {self.name} does '
                            f'not write through it. If {reading._name(where.path)} is meant, name that path itself.')
        secret = _secret(args['path'], where, ctx)
        skills = not secret and where.inside and where.protected is None and _in_skills(given, where, ctx)
        return Risk(WRITE, where=where, ask_every=secret or skills, ask_words=in_skills_words() if skills else None)

    def _plan(self, args: dict, before: Optional[bytes], shown: str, secret: bool, cancel: Any,
              whole_lines: bool = False) -> tuple:
        """(the bytes after, sentences on how) for what the file holds now (`before`, None for no file); _Failed.
        `whole_lines`: the call is a search/replace block's (`ToolContext.whole_lines`)."""
        raise NotImplementedError

    def _ready(self, args: dict, ctx: ToolContext, cancel: Any, asking: bool = False) -> dict:
        """The arguments with what is made of them before the file is read or locked; `asking`: for a question. _Failed."""
        return args

    def _open(self, where: paths.Where) -> tuple:
        """(the folder's descriptor, the name) of a checked path; _Failed in words."""
        shown = reading._name(where.path)
        make = self.makes and where.grant is not None and os.path.isdir(paths.seen(where.grant.path))
        try:
            return paths.open_parent(where.path, make=make)
        except paths.PathChanged:
            raise _Failed(f'{shown} changed after it was checked: a part of its path is now a link, so nothing was '
                          'written. Call again to have it checked anew.') from None
        except FileNotFoundError:
            folder = reading._name(posixpath.dirname(where.path))
            if not self.makes:
                raise _Failed(f'There is no file {shown}.') from None
            raise _Failed(f'The folder {folder} does not exist, and {self.name} makes folders only inside the folders '
                          'this run may use.') from None
        except NotADirectoryError:
            raise _Failed(f'A part of {shown} is a file, not a folder.') from None
        except OSError as exc:
            raise _Failed(f'{shown} cannot be reached: {reading._why(exc)}.') from None

    def _read(self, parent: int, name: str, shown: str) -> tuple:
        """(what the file holds, its stat), both None for no file; _Failed in words."""
        try:
            found = files.read(parent, name, FILE_BYTES)
        except paths.PathChanged:
            raise _Failed(f'{shown} changed after it was checked: it is now a link, so nothing was written. Call '
                          'again to have it checked anew.') from None
        except files.NotAFile as exc:
            raise _Failed(f'{shown} is {exc.kind}, not a file, so {self.name} does not change it.') from None
        except files.TooLarge as exc:
            raise _Failed(f'{shown} is {_plural(exc.size, "byte")}, larger than the '
                          f'{FILE_BYTES // 1024 // 1024} MiB {self.name} changes.') from None
        except OSError as exc:
            raise _Failed(f'{shown} cannot be read: {reading._why(exc)}.') from None
        return found if found is not None else (None, None)

    def preview(self, args, ctx, risk):
        """The change as the file is now, for the question: the bounded diff and its counts (none of a secret file's
        lines), its warnings; nothing is kept for it, so nothing of it is reachable by a handle."""
        where = risk.where
        if where is None or where.protected is not None:
            return None
        shown = reading._name(where.path)
        secret = risk.ask_every and _secret(args['path'], where, ctx)
        try:
            parent, name = paths.open_parent(where.path)
        except (OSError, paths.PathError):
            parent = None
        before = info = None
        try:
            args = self._ready(args, ctx, None, asking=True)
            if parent is not None:
                before, info = self._read(parent, name, shown)
            after, said = self._plan(args, before, shown, secret, None, ctx.whole_lines)
        except _Failed as exc:
            failed = {'failed': str(exc)}
            if self.name == EDIT_TOOL:
                return Preview({'change': failed},
                               (_('The text to replace is not in the file as it is now, so the edit would fail.'),))
            return Preview({'change': failed})
        finally:
            if parent is not None:
                os.close(parent)
        change = _changed(before, after, shown, info.st_nlink - 1 if info is not None else 0, said,
                          self.name == EDIT_TOOL, secret, header(where.path, reading._folders(ctx).working), self.picture)
        shown_lines, cut = _cut(change.diff)
        facts = {'created': change.created, 'diff': '\n'.join(shown_lines), 'cut': cut, 'lines': len(change.diff),
                 'warnings': change.warnings, 'hidden': change.hidden}
        if change.counted:
            facts.update(added=change.added, removed=change.removed)
        if change.links:
            facts['hardLinks'] = change.links
        words = []
        if SHRINKS in change.warnings:
            words.append(_('It would leave the file much smaller: {0} lines in place of {1}.').format(
                change.after_lines, change.before_lines))
        if ONLY_DELETES in change.warnings:
            words.append(_('It only deletes lines: {0} removed, none added.').format(change.removed))
        if change.links:
            words.append(_('The file has other names (hard links): they will keep its old content.'))
        return Preview({'change': facts}, tuple(words))

    def run(self, args, ctx, cancel):
        where = reading._checked(args, ctx)
        shown = reading._name(where.path)
        if where.protected is not None:
            return ToolResult(error=f'{shown} is protected, so {self.name} does not change it.')
        if self.changes is None or ctx.run_id is None:
            return ToolResult(error=f'{shown} cannot be changed here: what it holds now could not be kept first.')
        try:
            where.path.encode('utf-8')
        except UnicodeEncodeError:
            return ToolResult(error=f'{shown} has a name that is not UTF-8, which {self.name} does not change.')
        secret = _secret(args['path'], where, ctx)  # asked again: a folder of skills is asked every time and is none
        try:
            args = self._ready(args, ctx, cancel)
            with files.held(where.path):
                done = self._change(args, ctx, where, shown, cancel, secret)
        except _Failed as exc:
            failed = reading._failed(reading._Failed(str(exc)), where, ctx)
            failed.code = exc.code
            if isinstance(exc, _Stale):
                failed.facts = {STALE: exc.facts}
            return failed
        except Stopped:
            return ToolResult(error=f'The call was stopped before {shown} was written: it is as it was.')
        before, after, info, said, holds = done
        seen = saw(where.path, holds)
        if before == after:
            return ToolResult(summary=f'{shown} already holds this content: nothing was written.', facts=seen or None)
        change = _changed(before, after, shown, info.st_nlink - 1 if info is not None else 0, said,
                          self.name == EDIT_TOOL, secret, header(where.path, reading._folders(ctx).working), self.picture)
        # For a person's view of the step (`tureen history`, a command's run, WP-184): which file, and how much.
        facts = {'path': where.path, 'created': change.created, **seen}
        if change.counted:
            facts.update(added=change.added, removed=change.removed)
        if self.picture:
            return ToolResult(summary=self._pictured(args, where.path, shown, change.said), facts=facts)
        handle = _store(ctx, change.diff)
        shown_lines, cut = _cut(change.diff)
        words = f'{"Wrote" if self.name != EDIT_TOOL else "Edited"} {shown}:'
        head = (f'{words} {_plural(change.added, "line")} added, {change.removed} removed.' if not change.created
                else f'{words} a new file of {_plural(change.after_lines, "line")}.')
        notes = list(change.said)
        if cut:
            notes.append(f'The diff has {_plural(len(change.diff), "line")}, too many to show here'
                         + (f'; the whole is kept as {handle}. {how_to_read(handle, ctx)}' if handle else '.'))
        body = '' if cut or not shown_lines else '\n\n' + '\n'.join(shown_lines)
        faults = '' if secret else _diagram_faults(ctx, where.path, before, after, cancel)
        summary = head + (' ' + ' '.join(notes) if notes else '') + faults + body
        return ToolResult(artifact=handle, summary=summary, facts=facts)

    def _pictured(self, args: dict, path: str, shown: str, said: list) -> str:
        """The result's words for a picture written, `args` as `_ready` gave them."""
        raise NotImplementedError

    def _change(self, args: dict, ctx: ToolContext, where: paths.Where, shown: str, cancel: Any,
                secret: bool) -> tuple:
        """Under the path's lock: read, compare with what the agent last saw, work out, keep, then write. (what the file
        held, what it holds now, the old stat, sentences on how, the hash of what it holds now as the agent's look at it, or
        None for an `edit` that began from something else than it last saw); nothing is written where the first two are
        the same. _Failed, Stopped. The diff is made after, outside the lock."""
        look = ctx.seen(where.path) if ctx.seen is not None else None
        edits = self.name == EDIT_TOOL
        if not edits and look is not None and look.holds != files.NONE and _gone(where.path):  # before its folder is made anew
            raise self._stale(ctx, where.path, files.NONE, look)
        parent, name = self._open(where)
        try:
            before, info = self._read(parent, name, shown)
            as_seen = look is None or files.holds(before) == look.holds
            if not as_seen and look is not None and not edits:
                raise self._stale(ctx, where.path, files.holds(before), look)
            after, said = self._plan(args, before, shown, secret, cancel, ctx.whole_lines)
            holds = files.digest(after)
            if before == after:
                return before, after, info, said, holds if as_seen else None
            _stop(cancel)
            kept = self._keep(ctx, where.path, before, info, after, holds, secret)
            try:
                files.replace(parent, name, after, stat.S_IMODE(info.st_mode) if info is not None else None)
            except BaseException:
                try:
                    self.submit(lambda: self.changes.drop(kept))
                except Exception:
                    log.warning('The change kept for %s could not be dropped', where.path, exc_info=True)
                raise
        except OSError as exc:
            raise _Failed(f'{shown} could not be written: {reading._why(exc)}. It is as it was.') from None
        finally:
            os.close(parent)
        return before, after, info, said, holds if as_seen else None

    def _stale(self, ctx: ToolContext, path: str, now: str, look: Look) -> '_Stale':
        """Why the file at `path`, which holds `now`, is not replaced: it is not what this agent last saw there (`look`).
        Who changed it is known where a file tool did, in another agent's call of the run or in a run of another
        session."""
        by = self.changes.changed_by(path, look.at, look.holds, ctx.run_id, look.mine)
        why = (DELETED if now == files.NONE else MADE if look.holds == files.NONE else CHANGED if by is None
               else SESSION if by['another_session'] else AGENT)
        facts = {'path': path, 'why': why}
        if by is not None and by['another_session'] and why != DELETED:
            facts.update(contextId=by['session_id'], runId=by['run_id'])
        return _Stale(STALE_WORDS[why].format(path=reading._name(path)), facts)

    def _keep(self, ctx: ToolContext, path: str, before: Optional[bytes], info: Any, after: bytes, holds: str,
              secret: bool) -> int:
        """Keep what the file holds and what is to be written (of the hash `holds`), with the run and the call, before it
        is changed; the change's id. _Failed when they cannot be kept: then nothing is written."""
        store = self.changes
        file = None
        try:
            file = store.keep_file(before) if before is not None else None
            written = store.keep_file(after)
        except Exception:
            if file is not None:
                store.discard(file)
            log.warning('What %s held could not be kept', path, exc_info=True)
            raise _Failed(f'{reading._name(path)} was not changed: what it holds now could not be kept first.') \
                from None
        mode = stat.S_IMODE(info.st_mode) if info is not None else None
        try:
            return self.submit(lambda: store.add(ctx.run_id, ctx.call_id, path, file, mode, holds,
                                                 written=written, guarded=secret))
        except Exception:
            log.warning('The change of %s could not be kept', path, exc_info=True)
            for each in (file, written):
                if each is not None:
                    store.discard(each)
            raise _Failed(f'{reading._name(path)} was not changed: what it holds now could not be kept first.') \
                from None


def _gone(path: str) -> bool:
    """Whether nothing is at the resolved `path`, its folder gone with it or not, looked for where Tureen opens it."""
    try:
        os.lstat(paths.seen(path))
    except FileNotFoundError:
        return True
    except OSError:
        pass
    return False


def _secret(path: str, where: paths.Where, ctx: ToolContext) -> bool:
    """Whether a file's name matches a pattern of files that hold secrets, resolved or as asked (`tools.os.secret`,
    with the user's patterns), as `read` asks."""
    extra = reading._added(ctx)
    return reading.secret(where.path, extra) or reading.secret(reading._given(path, ctx), extra)


def _diagram_faults(ctx: ToolContext, path: str, before: Optional[bytes], after: bytes, cancel: Any) -> str:
    """What the result of a change of a Markdown file says of the diagrams it did not hold before, on lines of its own; ''
    for nothing (see the module)."""
    text = _text_of(after) if ctx.check_diagram is not None and path.lower().endswith(MARKDOWN) else None
    if text is None or ctx.check_diagram is None:
        return ''
    from ..agent import diagram_faults  # here: Quick Ask loads this module, and no agent's
    old = _text_of(before) or ''
    said = diagram_faults.words(text.replace('\r\n', '\n'), old.replace('\r\n', '\n'), ctx.check_diagram, MEND_DIAGRAMS,
                                cancel, undrawn='')
    return '\n' + said.replace('\n\n', '\n') if said else ''  # an empty line begins the diff, for who draws the step


def in_skills_words() -> str:
    """Why a change in a folder of skills is asked about every time, for a person."""
    return _('It is inside a folder of skills, which a later run may read as instructions.')


def _in_skills(given: str, where: paths.Where, ctx: ToolContext) -> bool:
    """Whether a path, as given or as it ends, is in a folder of skills (see the module)."""
    places = ctx.skill_places() if ctx.skill_places is not None else ()
    return paths.in_skills(given, places) or paths.in_skills(where.path, places)


class Write(_FileTool):
    """`write`: a file made, or replaced whole."""
    name = 'write'
    description = ('Create a file, or replace a file whole, with content. Folders on the way are made inside the '
                   'folders you may use. content is every line of the file: lines left out are deleted, so never give a '
                   'shortened file. End it with a newline. To change part of a file, use edit.')
    input_schema = {
        'type': 'object',
        'properties': {
            'path': {'type': 'string', 'minLength': 1, 'description': 'The file to create or replace.'},
            'content': {'type': 'string', 'description': 'The whole content of the file.'},
        },
        'required': ['path', 'content'],
        'additionalProperties': False,
    }
    kind = 'text'
    makes = True

    def __init__(self, changes: Any = None, submit: Optional[Callable] = None):
        super().__init__(changes, submit)
        self.title = _('Write File')

    def _plan(self, args, before, shown, secret, cancel, whole_lines=False):
        content = args['content']
        said = []
        text = _text_of(before) if before is not None else None
        if text and _endings(text) == _CRLF and '\r' not in content:
            content = content.replace('\n', '\r\n')
            said.append('Its lines end with CRLF, as the file’s did.')
        try:
            data = content.encode('utf-8')
        except UnicodeEncodeError:
            raise _Failed('content holds characters that cannot be written as UTF-8 (a lone surrogate), so nothing '
                          'was written.') from None
        if len(data) > FILE_BYTES:
            raise _Failed(f'content is {_plural(len(data), "byte")}, larger than the {FILE_BYTES // 1024 // 1024} MiB '
                          'write writes, so nothing was written.')
        return data, said


class Edit(_FileTool):
    """`edit`: one piece of a text file replaced (see the module's ladder)."""
    name = EDIT_TOOL
    description = ('Replace one piece of a text file: old_text, copied exactly from the file (every space and tab), '
                   'must appear in it exactly once; it is replaced by new_text. Lines of old_text left out of new_text '
                   'are deleted. If old_text appears more than once, add the lines around it to both old_text and '
                   'new_text. Read the file first. To create a file or replace it whole, use write.')
    input_schema = {
        'type': 'object',
        'properties': {
            'path': {'type': 'string', 'minLength': 1, 'description': 'The file to change.'},
            'old_text': {'type': 'string', 'minLength': 1, 'description': 'The exact text to replace.'},
            'new_text': {'type': 'string', 'description': 'The text to put in its place.'},
        },
        'required': ['path', 'old_text', 'new_text'],
        'additionalProperties': False,
    }
    kind = 'text'

    def __init__(self, changes: Any = None, submit: Optional[Callable] = None):
        super().__init__(changes, submit)
        self.title = _('Edit File')

    def _plan(self, args, before, shown, secret, cancel, whole_lines=False):
        if before is None:
            raise _Failed(f'There is no file {shown}. To create one, use write.')
        head = before[:reading.SNIFF]
        kind = 'an image' if image_mime(head) else reading._binary(head)
        if kind is not None:
            raise _Failed(f'{shown} is not text ({kind}), so edit does not change it.')
        try:
            text = before.decode('utf-8')
        except UnicodeDecodeError as exc:
            raise _Failed(f'{shown} is not UTF-8 text (byte {exc.start + 1} is not), so edit does not change it: what '
                          'read shows of it is not what it holds. Replace it whole with write if that is meant.') \
                from None
        try:
            edited = matched(text, args['old_text'], args['new_text'], not secret, cancel, whole_lines)
        except EditFailed as exc:
            raise _Failed(f'{shown}: {exc}', EDIT_NO_MATCH if exc.kind in (MISSING, TWICE) else None) from None
        said = {BLANK_ENDS: ['It matched once the blank lines at the ends of old_text were left out.'],
                INDENT: ['It matched with its indentation shifted, and new_text was indented the same way.']}
        return edited.text.encode('utf-8'), list(said.get(edited.rung, []))


class ExportDiagram(_FileTool):
    """`export_diagram`: a Mermaid diagram drawn into a picture's file (see the module)."""
    name = 'export_diagram'
    description = ('Draw a Mermaid diagram into a picture file, SVG or PNG by the ending of path, or replace that file. The '
                   'result gives the line of Markdown that shows it. A Markdown file takes a diagram as it is, in a fenced '
                   'block whose language is mermaid: use this tool only where a picture is wanted. Choose SVG for an '
                   'AgentFlow diagram, since a site with an older Mermaid may not draw that type from its source. A faulty '
                   'diagram writes nothing, and the result says what to mend.')
    input_schema = {
        'type': 'object',
        'properties': {
            'source': {'type': 'string', 'minLength': 1, 'description': 'The Mermaid text, without a fence.'},
            'path': {'type': 'string', 'minLength': 1, 'description': 'The file to write; it ends in .svg or .png.'},
            'scheme': {'type': 'string', 'enum': ['light', 'dark'],
                       'description': 'The colours, with a background of their own. Default: light.'},
        },
        'required': ['source', 'path'],
        'additionalProperties': False,
    }
    kind = 'text'
    makes = True
    picture = True
    as_written = True  # `{{…}}` is a shape of Mermaid's

    def __init__(self, changes: Any = None, submit: Optional[Callable] = None):
        super().__init__(changes, submit)
        self.title = _('Export Diagram')

    @staticmethod
    def _kind(path: str) -> Optional[str]:
        ending = posixpath.splitext(path)[1].lower()
        return ending[1:] if ending in ('.svg', '.png') else None

    def _ending(self, path: str) -> str:
        return (f'{reading._name(path)} ends in neither .svg nor .png, and {self.name} writes these two alone: give path one '
                'of these endings.')

    def before_check(self, args, ctx, cancel):
        if self._kind(args['path']) is None or ctx.shared is None:
            return
        try:
            self._drawn(args, ctx, cancel)
        except _Failed as exc:
            ctx.shared[self.name, ctx.call_id] = str(exc)
        except Stopped:
            pass  # the run ends

    def risk(self, args, ctx):
        if self._kind(args['path']) is None:
            raise ToolError(self._ending(args['path']))
        failed = (ctx.shared or {}).get((self.name, ctx.call_id))
        if failed is not None:
            raise ToolError(failed)
        return super().risk(args, ctx)

    @staticmethod
    def _drawn(args: dict, ctx: ToolContext, cancel: Any) -> dict:
        """The diagram drawn, as `diagrams/draw` answers; _Failed for one that is not, Stopped."""
        from ..agent import diagram_faults
        draw = ctx.draw_diagram
        if draw is None:
            raise _Failed(NONE_HERE)
        scheme = args.get('scheme', 'light')
        found = diagram_faults.drawn(args['source'], lambda source: draw(source, scheme), cancel)
        _stop(cancel)
        if found is None:
            raise _Failed(NOT_DRAWN.format('it took too long, or the process that draws did not answer.'))
        error = found.get('error')
        if error is None:
            return found
        if error['reason'] == 'unavailable':
            raise _Failed(NONE_HERE)
        raise _Failed((NOT_DRAWN if error['reason'] == 'failed' else FAULTY).format(diagram_faults.fault(error)))

    def _ready(self, args, ctx, cancel, asking=False):
        from ..diagrams import files as pictures
        from ..diagrams import raster
        kind = self._kind(args['path'])
        if kind is None:
            raise _Failed(self._ending(args['path']))
        result = self._drawn(args, ctx, cancel)
        if asking and kind == pictures.PNG:  # a question shows nothing of it: it is not made, and is told from text
            return {**args, 'drawn': result, 'file': pictures.File(b'\x89PNG\r\n\x1a\n', 0, 0)}
        try:
            return {**args, 'drawn': result, 'file': pictures.made(result, kind, args.get('scheme', 'light'))}
        except raster.Unavailable:
            raise _Failed(NONE_HERE) from None
        except Exception as exc:
            log.warning('A diagram could not be made a file', exc_info=True)
            raise _Failed(NOT_DRAWN.format(f'{str(exc) or type(exc).__name__}.')) from None

    def _plan(self, args, before, shown, secret, cancel, whole_lines=False):
        data = args['file'].data
        if len(data) > FILE_BYTES:
            raise _Failed(f'The picture is {_plural(len(data), "byte")}, larger than the {FILE_BYTES // 1024 // 1024} MiB '
                          f'{self.name} writes, so nothing was written.')
        return data, []

    def _pictured(self, args, path, shown, said):
        from ..diagrams.files import SVG, picture_line, type_word
        found, file = args['drawn'], args['file']
        kind = 'an SVG' if self._kind(args['path']) == SVG else 'a PNG'
        line = picture_line(found.get('title') or f'Diagram ({type_word(found)})', posixpath.basename(path))
        return '\n'.join((' '.join((f'Wrote {shown}: {kind} picture of {file.width} by {file.height} pixels.', *said)),
                          'This line shows it in a Markdown file in the same folder:', line))


def write_tools(changes: Any = None, submit: Optional[Callable] = None) -> list:
    """The OS tools that change files, over the store that keeps what they replace (`file_changes`), registered under
    `tools.os.SOURCE` with the reading tools."""
    return [Write(changes, submit), Edit(changes, submit), ExportDiagram(changes, submit)]


__all__ = ['AGENT', 'BINARY', 'BLANK_ENDS', 'CHANGED', 'DELETED', 'DIFF_BYTES', 'DIFF_LINES', 'DIFF_MOST_BYTES', 'DIFF_MOST_LINES', 'EMPTY', 'EXACT',
           'Edit', 'EditFailed', 'Edited', 'ExportDiagram', 'FAULTY', 'FILE_BYTES', 'HARD_LINKS', 'INDENT', 'KEEP_SECONDS', 'MADE', 'MARKDOWN',
           'MEND_DIAGRAMS', 'MISSING', 'NONE_HERE', 'NOT_DRAWN',
           'ONLY_DELETES', 'OTHERS_CHANGED', 'PICTURE', 'RUNGS', 'SAME', 'SECRET', 'SESSION', 'SHRINKS', 'SHRINK_LINES',
           'STALE_WORDS', 'Stopped',
           'TOO_LARGE', 'TWICE', 'Write', 'matched', 'write_tools']
