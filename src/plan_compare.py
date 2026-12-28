"""What changed between two versions of a plan document (step 14, WP-332), block by block, for the plan's window
(`widgets.plan_window`). Pure: no widgets, no store.

**A block** (`blocks`) is a heading's line (or a line underlined with `=` or `-`), a list whole (its items' further
paragraphs and code too), a table, a fenced block of code with the blank lines in it, a rule, or a paragraph: the lines up
to a blank one. An indented block goes on over a blank line while the next line is indented. Blank lines between blocks are
no part of any, so that their number is no change. The fences and tables are told as the drawing of a reply tells them
(`markdown_view`).

**Comparing** (`compare`) finds the blocks that are the same, character for character, with `line_diff`'s matcher. In a
stretch that is not, a block of the one text and one of the other are the same block **changed** where they are of one kind
and share at least `LEAST` of their words, in order; and where what is then left between two such has as many blocks before
as after, they are paired in turn, those of one kind. Two diagrams of one type (`markdown_syntax.diagram_type`) are one
changed however few words they share, where neither is more like another block. Every other block was added or removed. Each entry is what a person is
shown: a stretch that is the same (joined in one), or a block added, removed or changed, with its text of before. Past `MOST`
entries, blocks beside each other with one mark are joined too, so that a text of thousands of short blocks can still be
drawn, and where that leaves too many, all from the first to the last is one entry changed; the counts are of the blocks. A
comparing that takes longer than `SECONDS` is given up, and what it had left to compare stands as one stretch that is not the
same."""
from collections import Counter
import re
import time
from typing import List, NamedTuple, Optional, Tuple

from . import line_diff
from .markdown_syntax import FENCE_OPEN, diagram_type, diagrams, is_diagram

SAME, ADDED, REMOVED, CHANGED = 'same', 'added', 'removed', 'changed'
HEADING, LIST, TABLE, CODE, RULE, TEXT = 'heading', 'list', 'table', 'code', 'rule', 'text'
# The least two blocks share of their words, counted over both, to be one block changed.
LEAST = 0.4
# What two diagrams of one type that share fewer count for: so little that however many are paired, none is in place of two
# blocks that are alike.
OF_ONE_TYPE = 1e-5
# The most pairs of blocks of one stretch whose words are compared.
MOST_PAIRS = 2500
# The most entries before those with one mark are joined, and the longest the comparing goes on, in seconds.
MOST = 400
SECONDS = 1.5

_FENCE = re.compile(r'^(\s*)(`{3,}|~{3,})')
_FENCE_END = re.compile(r'^\s*(`{3,}|~{3,})\s*$')
_HEADING = re.compile(r'^ {0,3}#{1,6}([ \t]|$)')
_UNDERLINE = re.compile(r'^ {0,3}(=+|-+)\s*$')
_RULE = re.compile(r'^ {0,3}([-*_])[ \t]*(\1[ \t]*){2,}$')
_ITEM = re.compile(r'^ {0,3}([-*+]|\d+[.)])[ \t]')
_INDENTED = re.compile(r'^(\t| {2,})\s*\S')
_CODE = re.compile(r'^(\t| {4})')
_DELIMITER = re.compile(r'^ {0,3}\|?(\s*:?-+:?\s*\|)+(\s*:?-+:?\s*)?$')
_REFERENCE = re.compile(r'^ {0,3}\[(?!\^)[^\]]+\]:\s*\S')


class Block(NamedTuple):
    """A block: its kind and its source."""
    kind: str
    text: str


class Entry(NamedTuple):
    """What is drawn in turn: its mark, the source, and for one changed the source it had before."""
    mark: str
    text: str
    before: Optional[str] = None


class Comparison(NamedTuple):
    """The entries, and how many blocks were added, removed and changed."""
    entries: List[Entry]
    added: int
    removed: int
    changed: int


def _fence_end(lines: List[str], start: int) -> int:
    """The line after a fenced block that opens at `start`: past its close, or the end of the text."""
    opening = _FENCE.match(lines[start])
    assert opening is not None
    fence = opening.group(2)
    for index in range(start + 1, len(lines)):
        close = _FENCE_END.match(lines[index])
        if close and close.group(1)[0] == fence[0] and len(close.group(1)) >= len(fence):
            return index + 1
    return len(lines)


def _table(lines: List[str], index: int) -> bool:
    return ('|' in lines[index] and index + 1 < len(lines) and not _CODE.match(lines[index])
            and _DELIMITER.match(lines[index + 1].rstrip()) is not None)


def _begins(lines: List[str], index: int) -> bool:
    """Whether a line begins a block of its own, with no blank line before it."""
    line = lines[index]
    return bool(_FENCE.match(line) or _HEADING.match(line) or _table(lines, index))


def _next_said(lines: List[str], index: int) -> int:
    while index < len(lines) and not lines[index].strip():
        index += 1
    return index


def _list_end(lines: List[str], start: int) -> int:
    def ordered(line: str) -> Optional[bool]:
        item = _ITEM.match(line)
        return None if item is None else item.group(1)[0].isdigit()
    kind, index = ordered(lines[start]), start + 1
    while index < len(lines):
        line = lines[index]
        if not line.strip():
            following = _next_said(lines, index)
            if following == len(lines) or not (_INDENTED.match(lines[following]) or ordered(lines[following]) == kind
                                               and not _RULE.match(lines[following])):
                return index
            index = following
        elif _FENCE.match(line) and _INDENTED.match(line):
            index = _fence_end(lines, index)
        elif _begins(lines, index):
            return index
        else:
            index += 1
    return index


def _text_end(lines: List[str], start: int) -> int:
    index, code = start + 1, bool(_CODE.match(lines[start]))
    while index < len(lines):
        if not lines[index].strip():
            following = _next_said(lines, index)
            if not code or following == len(lines) or not _CODE.match(lines[following]):
                return index
            index = following
        elif _begins(lines, index):
            return index
        else:
            index += 1
    return index


def blocks(text: str) -> List[Block]:
    """The blocks of a Markdown source, in order."""
    lines, index = text.split('\n'), 0
    found: List[Block] = []
    while True:
        index = start = _next_said(lines, index)
        if index == len(lines):
            return found
        line = lines[index]
        if _FENCE.match(line):
            kind, index = CODE, _fence_end(lines, index)
        elif _HEADING.match(line):
            kind, index = HEADING, index + 1
        elif _table(lines, index):
            kind, index = TABLE, index + 2
            while index < len(lines) and '|' in lines[index] and not _FENCE.match(lines[index]):
                index += 1
        elif _RULE.match(line):
            kind, index = RULE, index + 1
        elif _ITEM.match(line):
            kind, index = LIST, _list_end(lines, index)
        elif index + 1 < len(lines) and _UNDERLINE.match(lines[index + 1]):
            kind, index = HEADING, index + 2
        else:
            kind, index = TEXT, _text_end(lines, index)
        found.append(Block(kind, '\n'.join(lines[start:index])))


def references(text: str) -> str:
    """The lines of a source that say where its links by name lead (`[name]: address`), outside code: what a block drawn by
    itself needs to draw such a link as the whole text does."""
    return '\n'.join(line for block in blocks(text) if block.kind != CODE for line in block.text.split('\n')
                     if _REFERENCE.match(line))


def drawable(text: str, links: str) -> str:
    """The source to draw of a part of a document, whose links by name are `links` (`references`). A part that is nothing
    but such lines, which draw as nothing, is drawn as it is written."""
    lines = [line for line in text.split('\n') if line.strip()]
    if lines and all(_REFERENCE.match(line) for line in lines):
        return '```\n' + text + '\n```'
    return f'{text}\n\n{links}' if links and '[' in text else text


def _drawn_as(block: Block) -> Optional[str]:
    """The type of the diagram a block is; None for any other block."""
    opening = FENCE_OPEN.match(block.text.split('\n', 1)[0]) if block.kind == CODE else None
    return diagram_type(diagrams(block.text)[0]) if opening is not None and is_diagram(opening[3]) else None


def _pairs(old: List[Block], new: List[Block]) -> List[Tuple[Optional[Block], Optional[Block]]]:
    """The blocks of a stretch that is not the same, in order: (before, after) for one changed, one of them None for one
    removed or added."""
    found: List[Tuple[Optional[Block], Optional[Block]]] = []

    def left(before: List[Block], after: List[Block]) -> None:
        paired = len(before) == len(after)
        if paired:
            for one, other in zip(before, after):
                found.extend([(one, other)] if one.kind == other.kind else [(one, None), (None, other)])
        else:
            found.extend((one, None) for one in before)
            found.extend((None, other) for other in after)
    if not old or not new or len(old) * len(new) > MOST_PAIRS:
        left(old, new)
        return found
    words = [[Counter(block.text.split()) for block in side] for side in (old, new)]
    sizes = [[sum(counted.values()) for counted in side] for side in words]
    types = [[_drawn_as(block) for block in side] for side in (old, new)]

    def alike(i: int, j: int) -> float:
        total = sizes[0][i] + sizes[1][j]
        if old[i].kind != new[j].kind or not total:
            return 0.0
        share = 2 * sum((words[0][i] & words[1][j]).values()) / total
        return share if share >= LEAST else OF_ONE_TYPE if types[0][i] is not None and types[0][i] == types[1][j] else 0.0
    # The best of what follows each pair, the most alike in order.
    shares = [[alike(i, j) for j in range(len(new))] for i in range(len(old))]
    best = [[0.0] * (len(new) + 1) for _row in range(len(old) + 1)]
    for i in range(len(old) - 1, -1, -1):
        for j in range(len(new) - 1, -1, -1):
            both = shares[i][j] + best[i + 1][j + 1] if shares[i][j] else 0.0
            best[i][j] = max(best[i + 1][j], best[i][j + 1], both)
    i = j = from_old = from_new = 0
    while i < len(old) and j < len(new):
        if shares[i][j] and best[i][j] == shares[i][j] + best[i + 1][j + 1]:
            left(old[from_old:i], new[from_new:j])
            found.append((old[i], new[j]))
            i, j = i + 1, j + 1
            from_old, from_new = i, j
        elif best[i][j] == best[i + 1][j]:
            i += 1
        else:
            j += 1
    left(old[from_old:], new[from_new:])
    return found


def _joined(entries: List[Entry], marks: Tuple[str, ...]) -> List[Entry]:
    """The entries, those beside each other with one of `marks` as one."""
    groups: List[List[Entry]] = []
    for entry in entries:
        if groups and groups[-1][0].mark == entry.mark and entry.mark in marks:
            groups[-1].append(entry)
        else:
            groups.append([entry])
    return [group[0] if len(group) == 1 else
            Entry(group[0].mark, '\n\n'.join(entry.text for entry in group),
                  None if group[0].before is None else '\n\n'.join(entry.before or '' for entry in group))
            for group in groups]


def compare(old: str, new: str) -> Comparison:
    """What `new`, the version shown, has that `old` has not, and the other way round: see the module."""
    before, after = blocks(old), blocks(new)
    # What both begin and end with is found at once, whatever the size.
    head = 0
    while head < min(len(before), len(after)) and before[head] == after[head]:
        head += 1
    tail = 0
    while tail < min(len(before), len(after)) - head and before[-1 - tail] == after[-1 - tail]:
        tail += 1
    middle_old, middle_new = before[head:len(before) - tail], after[head:len(after) - tail]
    try:
        codes = line_diff.opcodes([block.text for block in middle_old], [block.text for block in middle_new],
                                  time.monotonic() + SECONDS)
    except line_diff.Late:
        codes = [('replace', 0, len(middle_old), 0, len(middle_new))]
    entries = [Entry(SAME, block.text) for block in after[:head]]
    for tag, old_from, old_to, new_from, new_to in codes:
        if tag == 'equal':
            entries += [Entry(SAME, block.text) for block in middle_new[new_from:new_to]]
            continue
        for one, other in _pairs(middle_old[old_from:old_to], middle_new[new_from:new_to]):
            if one is None:
                assert other is not None
                entries.append(Entry(ADDED, other.text))
            else:
                entries.append(Entry(REMOVED, one.text) if other is None else Entry(CHANGED, other.text, one.text))
    entries += [Entry(SAME, block.text) for block in after[len(after) - tail:]]
    counted = Counter(entry.mark for entry in entries)
    entries = _joined(entries, (SAME,))
    if len(entries) > MOST:
        entries = _joined(entries, (SAME, ADDED, REMOVED, CHANGED))
    if len(entries) > 2 * MOST:  # they stand apart from each other: all from the first to the last as one
        whole = [Entry(SAME, block.text) for block in after[:head]]
        whole.append(Entry(CHANGED, *('\n\n'.join(block.text for block in side) for side in (middle_new, middle_old))))
        whole += [Entry(SAME, block.text) for block in after[len(after) - tail:]]
        entries = _joined(whole, (SAME,))
    return Comparison(entries, counted[ADDED], counted[REMOVED], counted[CHANGED])
