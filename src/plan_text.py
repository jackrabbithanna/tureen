"""The text of a plan's document as a person writes it (step 25, WP-471a): what the editor reads of it, and a link to a plan as it is put into it. Pure: no widgets, no store and nothing of the
engine.

**What is read of it** (`measured`): how many bytes a version of it would have, cleaned as the engine cleans what it writes, and its headings with where each stands, by which the place is kept between the
text and its preview (`above`). **Its diagrams** (`diagrams`): each with its source, or the name it stands for, and where.

**A link** (`link`) has the words that were selected, which are Markdown already, or else names, which are not: `named` writes those so that they are drawn as they are."""
import re
from typing import List, NamedTuple, Optional

from .markdown_syntax import diagram_blocks, named_blocks
from .plan_sections import Sections, code_spans

# Every pattern is tried at the beginning of a run alone, so that a text of one character over and over takes no longer than another.
_BRACKET = re.compile(r'(?<!\\)(\\*)([\[\]])')
_LAST = re.compile(r'(?<!\\)(\\+)$')
_MARK = re.compile(r'[`*_~]|[\\\[\]$<]|&(?=#?[0-9A-Za-z]{1,32};)')
# What is written as its number, since a backslash before a bracket begins a formula where a reply or a plan is drawn, as a dollar does.
_NUMBERS = {each: f'&#{ord(each)};' for each in '\\[]$<&'}


class Placed(NamedTuple):
    """A heading of the text: its `level` (1 to 6), its `words`, its `name` as a link has it, and where it begins."""
    level: int
    words: str
    name: str
    start: int


class Measured(NamedTuple):
    """`size`, in bytes, and the `headings`, in their order."""
    size: int
    headings: List[Placed]


class Diagram(NamedTuple):
    """A diagram of the text: its `source`, or, where `named`, the name of the project's that stands there; where its block begins, and in which line, from 1."""
    source: str
    named: bool
    start: int
    line: int


def headings(text: str) -> List[Placed]:
    return [Placed(each.level, each.words, each.name, each.start) for each in Sections(text).all if each.level]


def measured(text: str, cleaned: str) -> Measured:
    """What is said of `text`, of which a version would have the text `cleaned`."""
    return Measured(len(cleaned.encode('utf-8')), headings(text))


def above(places: List[Placed], at: int) -> Optional[int]:
    """Which heading the place `at` of the text is under: its index, None before the first."""
    found = None
    for index, each in enumerate(places):
        if each.start > at:
            break
        found = index
    return found


def diagrams(text: str) -> List[Diagram]:
    """The diagrams of the text, in their order."""
    found = [(block, named) for blocks, named in ((diagram_blocks(text), False), (named_blocks(text), True)) for block in blocks]
    if not found:
        return []
    starts, at = [], 0
    for line in text.split('\n'):
        starts.append(at)
        at += len(line) + 1
    return [Diagram(block.source, named, starts[block.start], block.start + 1) for block, named in sorted(found, key=lambda each: each[0].start)]


def named(words: str) -> str:
    """A name, or a heading's words, as Markdown that is drawn as it is."""
    return _MARK.sub(lambda found: _NUMBERS.get(found[0]) or '\\' + found[0], words)


def link(words: str, number: int, section: Optional[str]) -> str:
    """A link to the plan of this number, and to the section of this name, None for the whole plan. `words` are Markdown, on one line then; a bracket in them that is not in code and has no backslash is
    written as its number."""
    line = ' '.join(words.split())
    pieces, at = [], 0
    for begin, end, _ticks in [*code_spans(line), (len(line), len(line), 0)]:
        pieces += [_BRACKET.sub(lambda found: found[0] if len(found[1]) % 2 else found[1] + _NUMBERS[found[2]], line[at:begin]), line[begin:end]]
        at = end
    line = _LAST.sub(lambda found: '\\' * ((len(found[1]) - 1) // 2 * 2) + _NUMBERS['\\'], ''.join(pieces))  # the last one would take the bracket after it
    return f'[{line}](plan:{number}{f"#{section}" if section else ""})'


__all__ = ['Diagram', 'Measured', 'Placed', 'above', 'diagrams', 'headings', 'link', 'measured', 'named']
