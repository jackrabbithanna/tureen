"""The sections of a plan's document (step 25, WP-465), or of any Markdown text: the list of them, the texts of each, a section kept
by its heading and found again in another text, and the plans a text links to. Pure: no widgets, no store and nothing of the engine.

**Headings** are those of `plan_compare.blocks`, so that nothing inside a fenced block is one, and a line underlined with `=` or `-` is.
`words` are a heading's as they are drawn: without the marks of emphasis, code and links, and otherwise as written, hidden
characters and `<b>` among them.

**Each section has two texts,** both from the one reading (`Sections`): `own`, up to the next heading of any size, which says what
changed; and `whole`, with the smaller sections in it, to be read, replaced, and looked at for a change. So a word changed in a small
section changes its own text and the whole of each larger one above it, and the own text of none of those. Both begin with
the heading and end with their last line that is not blank, so that a section added after one is no change of it.

**The text before the first heading** is there as a section of level 0, with no words and no name (the opening); a text with no heading
is that one section, and a text of nothing has none.

**A name** is the heading's as a link has it (`the-store` of `plan:3#the-store`), made as GitHub makes one. Of two with one name the later is
`tests-1`, in the order of the text. It holds for the text it was listed in, and for no other.

**A section is kept by its heading** (`keep`, a JSON object: the sections marked for every agent, and what a task belongs to): its
`words`, and those of the headings `above` it. `alike` says that another heading had the same words then; where one had the same above it as
well, `place` and `of` say which of how many it was, and `text` is its whole text's hash. `find` looks for it in another text, and says one of three:

- `FOUND`: the one heading with these words; of several, or where there were several then, the one with the same headings above it.
- `GONE`: no heading has these words, or none under the same headings where there were several then.
- `LOST`: it can no longer be told apart. So it is of two with the same words and the same headings above unless there are as many
  of them as there were and the one in its place has the text it had: where two changed places, one was taken out or one
  was reworded, the heading alone does not say which is which, and a wrong section would be worse than none.

**Links** (`links`): `plan:3` and `plan:3#the-store`, as the target of a link in Markdown, mean the plan of that number in the same
project. Nothing inside a block of code or a code span is one. `place` reads the address of one alone, that of a heading of the same text (`#the-store`) too.

**The headings as they are drawn** (`markdown_view.MarkdownView.headings`) are another reading of the text: one in a quotation or an item of a list is drawn as one
and is no section, and a formula in one is a picture. `paired` says which section each of those drawn is of, in order and by their words, and none where that is not plain."""
import hashlib
import html
import re
import time
import unicodedata
from collections import Counter
from typing import Callable, Dict, Iterable, Iterator, List, NamedTuple, Optional, Sequence, Tuple

from . import line_diff
from .context import estimate_tokens
from .markdown_syntax import FENCE_CLOSE, FENCE_OPEN
from .plan_compare import CODE, HEADING, TABLE, TEXT, blocks

FOUND, GONE, LOST = 'found', 'gone', 'lost'
# The name of a heading of whose words a link's name keeps nothing.
NAMELESS = 'section'

_ATX = re.compile(r'^ {0,3}(#{1,6})(?=[ \t]|$)')
_INDENTED = re.compile(r'^(\t| {4})')
_TICKS = re.compile(r'`+')
# What stands for a code span while a heading's other marks are taken out: its place among them, between two of this character.
_HELD = '\ue000'
_NUMBERED = re.compile(rf'{_HELD}([0-9]+){_HELD}')
# Every pattern here is tried once at a place and gives back what it took once, so that a text of one character over and over takes
# no longer than another: no two runs of the same characters stand beside each other, and a run is tried from its start alone.
_LINK = re.compile(r'!?\[([^\[\]]*)\](?:\([^()\n]*(?:\([^()\n]*\)[^()\n]*)*\)|\[[^\[\]]*\])')
_PUNCTUATION = r'[!-/:-@\[-`{-~]'
_MARKS = re.compile(rf'\\({_PUNCTUATION})|\*+|~~+|_+')
_WORD = re.compile(r'\w')
_PLAN = r'plan:([0-9]{1,9})(?:#([^\s()<>]*))?'
_LINKS = re.compile(rf'<{_PLAN}>'  # an address between angle brackets, by itself or as a target
                    rf'|(?<!\\)\]\([ \t]*(?:\n[ \t]*)?{_PLAN}(?=[\s)])'
                    rf'|^ {{0,3}}\[(?!\^)[^\]\n]+\]:[ \t]*{_PLAN}(?=\s|$)', re.M)
_PLACE = re.compile(rf'(?:{_PLAN}|#([^\s()<>]+))')
# What a heading's words are compared by as they are drawn and as they are listed: without tags, and of the rest the letters and the digits.
_TAG = re.compile(r'<[^<>]*>')
_SIGNS = re.compile(r'[\W_]+')
# How long the headings drawn are compared with the sections, in seconds; past it none is paired.
PAIRING_SECONDS = 0.5
# A line that ends the paragraph before it, in a list or a quotation too: a blank one, or one that begins an item.
_PARTS = re.compile(r'^[ \t>]*(?:$|(?:[-*+]|[0-9]{1,9}[.)])(?:[ \t]|$))')


class Section(NamedTuple):
    """A section: its heading's `level` (1 to 6, 0 for the opening), its `words`, the words of the headings `above` it, the largest first,
    and its `name`; about how many `tokens` it has with all that is in it; `below`, the smaller sections right under it, by their places in
    the list; and where it is in the text: from `start` to `own_end`, or with all that is in it to `end`."""
    level: int
    words: str
    above: Tuple[str, ...]
    name: str
    tokens: int
    below: Tuple[int, ...]
    start: int
    own_end: int
    end: int


class Link(NamedTuple):
    """A link to a plan: its number, and the name of a section of it, None for none."""
    number: int
    section: Optional[str]


def code_spans(text: str) -> List[Tuple[int, int, int]]:
    """The code spans of a text of one block: where each begins and ends, and how many backticks enclose it."""
    runs = [(found.start(), found.end()) for found in _TICKS.finditer(text)]
    after: Dict[int, int] = {}
    closing: List[Optional[int]] = [None] * len(runs)
    for index in range(len(runs) - 1, -1, -1):
        length = runs[index][1] - runs[index][0]
        closing[index] = after.get(length)
        after[length] = index
    spans, index = [], 0
    while index < len(runs):
        begin, end = runs[index]
        close = closing[index]
        if close is None or end - begin == 1 and text[begin - 1:begin] == '\\':
            index += 1
            continue
        spans.append((begin, runs[close][1], end - begin))
        index = close + 1
    return spans


def _unmarked(found: re.Match) -> str:
    """What is drawn of what `_MARKS` found: of a character behind a backslash, it; of a run of marks that touches a word, as emphasis does,
    nothing; and one within a word of underscores, or with a space on both sides, as it is written."""
    if found[1]:
        return found[1]
    text, begin, end = found.string, found.start(), found.end()
    before, after = text[begin - 1:begin].strip(), text[end:end + 1].strip()
    if found[0][0] == '_':
        goes = bool(after and not _WORD.match(before) or before and not _WORD.match(after))
    else:
        goes = bool(before or after)
    return '' if goes else found[0]


def place(address: str) -> Optional[Tuple[Optional[int], Optional[str]]]:
    """What the address of a link names: (the number of a plan, None for the one it stands in; the name of a section, None for none); None for any other address."""
    found = _PLACE.fullmatch(address)
    if found is None:
        return None
    return (int(found[1]), found[2] or None) if found[1] is not None else (None, found[3])


def _heard(words: str) -> str:
    said = html.unescape(_TAG.sub('', words))
    return _SIGNS.sub('', said) or ''.join(said.split())


def paired(headings: Sequence[Tuple[int, str, bool]], sections: Sequence[Tuple[int, str]]) -> List[Optional[int]]:
    """Which of the `sections` of a text, each its level and its words (the opening at level 0), each of its `headings` as they are drawn is of: its place among them, None for none.
    A heading drawn is given by its size, 0 for the two largest levels, 1 for the third and 2 for the rest, its words, and whether it stands in a quotation or an item, where it is of none."""
    found: List[Optional[int]] = [None] * len(headings)
    listed = [index for index, (level, _words) in enumerate(sections) if level]
    drawn = ['' if nested else f'{size} {_heard(words)}' for size, words, nested in headings]
    levels = [f'{max(min(sections[index][0], 4) - 2, 0)} {_heard(sections[index][1])}' for index in listed]
    try:
        for kind, start, end, other, _end in line_diff.opcodes(drawn, levels, time.monotonic() + PAIRING_SECONDS):
            if kind == 'equal':
                found[start:end] = listed[other:other + end - start]
    except line_diff.Late:
        return [None] * len(headings)
    return found


def drawn(text: str) -> str:
    """The words of a heading as they are drawn, on one line."""
    held: List[str] = []
    pieces, at = [], 0

    def hold(content: str) -> str:
        held.append(content)
        return f'{_HELD}{len(held) - 1}{_HELD}'

    def outside(piece: str) -> str:
        return re.sub(_HELD, lambda _found: hold(_HELD), piece)  # one that is written there stands for itself
    for begin, end, ticks in code_spans(text):
        pieces += [outside(text[at:begin]), hold(text[begin + ticks:end - ticks].strip())]
        at = end
    said = ''.join([*pieces, outside(text[at:])])
    for _ in range(2):  # an image in a link
        said = _LINK.sub(r'\1', said)
    said = _MARKS.sub(_unmarked, said)
    return ' '.join(_NUMBERED.sub(lambda found: held[int(found[1])], said).split())


def _heading(text: str) -> Tuple[int, str]:
    """The level and the words of a heading's block."""
    line, _newline, under = text.partition('\n')
    marks = _ATX.match(line)
    if marks is None:
        return (1 if under.strip()[:1] == '=' else 2), drawn(line)
    said = line[marks.end():].strip()
    bare = said.rstrip('#')
    return len(marks[1]), drawn(said if bare and not bare[-1].isspace() else bare)


def _name(words: str) -> str:
    return ''.join(each for each in words.lower() if each in '- ' or unicodedata.category(each)[0] in 'LMN'
                   or unicodedata.category(each) == 'Pc').strip().replace(' ', '-') or NAMELESS


def _namer() -> Callable[[str], str]:
    """What gives each heading's words, in turn, a name no heading before it has."""
    times: Dict[str, int] = {}

    def name(words: str) -> str:
        first = made = _name(words)
        while made in times:
            times[first] += 1
            made = f'{first}-{times[first]}'
        times[made] = 0
        return made
    return name


def _placed(text: str) -> List[Tuple[str, str, int, int]]:
    """The blocks of a text (`plan_compare.blocks`), each its kind, its source, and where that begins and ends."""
    lines = text.split('\n')
    starts, at = [], 0
    for line in lines:
        starts.append(at)
        at += len(line) + 1
    found, index = [], 0
    for block in blocks(text):
        while not lines[index].strip():
            index += 1
        found.append((block.kind, block.text, starts[index], starts[index] + len(block.text)))
        index += block.text.count('\n') + 1
    return found


def outer_tokens(sections: Sequence[dict], names: Iterable[str]) -> int:
    """About how many tokens the sections of these names take together, those inside another of them not counted again. `sections` are all of a text, as `projectPlans/version` lists them."""
    marked, total, inside = set(names), 0, 0  # `inside`: the level of the one the next may be in, 0 for none
    for each in sections:
        if inside and each['level'] > inside:
            continue
        inside = 0
        if each['level'] and each['name'] in marked:
            inside = each['level']
            total += each['tokens']
    return total


def titles(sections: Sequence[dict]) -> List[Tuple[str, str]]:
    """The sections that have a heading, listed so, each (its name, its words): of several with the same words with those of the headings above it, and where these are the same too, with
    which of them it is."""
    found: List[Tuple[str, str, str]] = []
    above: List[Tuple[int, str]] = []
    for each in sections:
        if each['level']:
            while above and above[-1][0] >= each['level']:
                above.pop()
            above.append((each['level'], each['words']))
            found.append((each['name'], each['words'], ' › '.join(words for _level, words in above)))
    words, paths, times = Counter(each[1] for each in found), Counter(each[2] for each in found), Counter[str]()
    made = []
    for name, said, path in found:
        times[path] += 1
        made.append((name, said if words[said] == 1 else path if paths[path] == 1 else f'{path} ({times[path]})'))
    return made


class Sections:
    """The sections of `text`, in its order (`all`)."""

    def __init__(self, text: str):
        self.text = text
        self.starts: List[int] = []  # where each block begins, for who cuts the text between two
        self.all: List[Section] = []
        self._words: Dict[str, List[Section]] = {}
        self._near: Dict[Tuple[str, Tuple[str, ...]], List[Section]] = {}  # by the headings above too
        self._names: Dict[str, Section] = {}
        name = _namer()
        # Of each: the level, the words, those above, the name, where it begins, and where its own text and all of it end.
        found: List[list] = []
        below: List[List[int]] = []
        above: List[int] = []  # the sections the next block is in
        for kind, source, start, end in _placed(text):
            self.starts.append(start)
            if kind == HEADING:
                level, words = _heading(source)
                while above and found[above[-1]][0] >= level:
                    above.pop()
                if above:
                    below[above[-1]].append(len(found))
                found.append([level, words, tuple(found[index][1] for index in above), name(words), start, end, end])
                below.append([])
                above.append(len(found) - 1)
            elif not found:
                found.append([0, '', (), '', start, end, end])
                below.append([])
            else:
                found[-1][5] = end
            for index in above or (0,):
                found[index][6] = end
        for (level, words, over, named, start, own_end, end), under in zip(found, below):
            section = Section(level, words, over, named, estimate_tokens(text[start:end]), tuple(under), start, own_end, end)
            self.all.append(section)
            if level:
                self._words.setdefault(words, []).append(section)
                self._near.setdefault((words, over), []).append(section)
                self._names[named] = section

    @property
    def opening(self) -> Optional[Section]:
        """What stands before the first heading; None for nothing."""
        return self.all[0] if self.all and not self.all[0].level else None

    def own(self, section: Section) -> str:
        """The section up to the next heading of any size."""
        return self.text[section.start:section.own_end]

    def whole(self, section: Section) -> str:
        """The section with the smaller ones in it."""
        return self.text[section.start:section.end]

    def fingerprint(self, section: Section) -> str:
        """The hash of all of the section, by which it is told whether it changed."""
        return _hash(self.whole(section))

    def named(self, name: str) -> Optional[Section]:
        """The section of a name of this list; None for none, and for the opening, which has no name."""
        return self._names.get(name)

    def _twins(self, words: str, above: Tuple[str, ...]) -> List[Section]:
        return self._near.get((words, above), [])

    def keep(self, section: Section) -> dict:
        """What `find` finds a section of this list by, in this text or another. ValueError for the opening."""
        if not section.level:
            raise ValueError('A section is kept by its heading, and the opening has none')
        kept: dict = {'words': section.words, 'above': list(section.above)}
        if len(self._words[section.words]) > 1:
            kept['alike'] = True
            twins = self._twins(section.words, section.above)
            if len(twins) > 1:
                kept.update({'place': twins.index(section), 'of': len(twins), 'text': self.fingerprint(section)})
        return kept

    def find(self, kept: dict) -> Tuple[str, Optional[Section]]:
        """(`FOUND`, the section) that was kept so (`keep`); (`GONE`, None) or (`LOST`, None)."""
        same = self._words.get(kept['words'], [])
        if not same:
            return GONE, None
        if len(same) == 1 and not kept.get('alike'):
            return FOUND, same[0]
        near = self._twins(kept['words'], tuple(kept['above']))
        if not near:
            return (GONE if kept.get('alike') else LOST), None
        if 'of' in kept:
            one = near[kept['place']] if len(near) == kept['of'] else None
            return (FOUND, one) if one is not None and self.fingerprint(one) == kept['text'] else (LOST, None)
        return (FOUND, near[0]) if len(near) == 1 else (LOST, None)


def _hash(text: str) -> str:
    return hashlib.sha256(text.encode('utf-8', 'surrogatepass')).hexdigest()


def _said(text: str, table: bool) -> Iterator[str]:
    """The source of a block without the fenced blocks and the code spans in it, in parts, since a code span does not go on from one
    into the next: a paragraph, an item of a list, a row of a `table`."""
    parts: List[List[str]] = [[]]
    fence = ''
    for line in text.split('\n'):
        if fence:
            close = FENCE_CLOSE.match(line)
            if close is not None and close[2][0] == fence[0] and len(close[2]) >= len(fence):
                fence = ''
            continue
        opening = FENCE_OPEN.match(line)
        if opening is not None:
            fence = opening[2]
            parts.append([])
            continue
        if table or _PARTS.match(line):
            parts.append([])
        parts[-1].append(line)
    for lines in parts:
        said, pieces, at = '\n'.join(lines), [], 0
        for begin, end, _ticks in code_spans(said):
            pieces += [said[at:begin], '`']
            at = end
        yield ''.join([*pieces, said[at:]])


def links(text: str) -> List[Link]:
    """The plans a text links to, and the section of each it names, in its order, each link once."""
    found: Dict[Link, None] = {}
    for block in blocks(text) if 'plan:' in text else ():
        if block.kind == CODE or block.kind == TEXT and _INDENTED.match(block.text):
            continue
        for said in _said(block.text, block.kind == TABLE):
            for match in _LINKS.finditer(said):
                number, section = next((match[index], match[index + 1]) for index in (1, 3, 5) if match[index] is not None)
                found.setdefault(Link(int(number), section or None))
    return list(found)


__all__ = ['FOUND', 'GONE', 'LOST', 'Link', 'Section', 'Sections', 'code_spans', 'drawn', 'links', 'outer_tokens', 'paired', 'place', 'titles']
