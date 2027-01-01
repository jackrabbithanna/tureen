"""How a model names a section of a text that has headings, and how the list of them is given to it: one way for every tool (step 25, WP-466 and WP-477). `project_plans` and the tools that
change a plan have it for a plan's document, `read_result` for any stored text. Pure: no store.

**A section is named** by its heading's words, by those with the headings above it (`A > B`), by its link's name (`#the-store`), the opening by `#`; one that can be named by none of these
in a few bytes by its place in the text, with a hash of its heading (`@12-k7fq`), so that such a name never leads to another section.

**What is in it** is an outside party's: a heading is quoted wherever it is given, and its name with it where a call with its words alone would not find it.

Words a model reads are English and not translated."""
import base64
import hashlib
import json
import re
from bisect import bisect_left
from collections import Counter
from functools import cached_property
from typing import Any, Callable, Iterable, List, Optional, Tuple

from ..hidden_text import quoted, visible_line
from ..plan_sections import Section, Sections, drawn
from .plan_sight import opening_of
from .types import PLAN_GIVEN

_PLACED = re.compile(r'@(\d{1,6})-([a-z2-7]{4})', re.A)


class Refused(Exception):
    """A call that is not answered, in words a model reads; `facts`, what these gave of a plan, as a result's (`types.PLAN_GIVEN`)."""

    def __init__(self, words: str, facts: Optional[dict] = None):
        super().__init__(words)
        self.facts = None if facts is None else {PLAN_GIVEN: facts}


def size(text: str) -> int:
    return len(text.encode('utf-8', 'replace'))


def hashed(*parts: Any) -> str:
    """Four characters that stand for the parts."""
    said = json.dumps(parts, ensure_ascii=False).encode('utf-8', 'surrogatepass')
    return base64.b32encode(hashlib.sha256(said).digest())[:4].decode().lower()


def filled(count: int, row: Callable[[int], str], at: int, room: int) -> Tuple[List[str], int]:
    """The lines of a list of `count` from `at` on that fit `room` bytes, and where they end."""
    lines: List[str] = []
    while at < count:
        line = row(at)
        room -= size(line) + 1
        if room < 0:
            break
        lines.append(line)
        at += 1
    return lines, at


class Outline:
    """The sections of one text, as a call names them and as a list gives them, in an answer of at most `most` bytes. `subject` is what the text is called in words, `listing` the call that
    lists its sections, written out, and `within` what stands after "it has no such section"."""
    most: int

    @property
    def sections(self) -> Sections:
        raise NotImplementedError

    @property
    def subject(self) -> str:
        raise NotImplementedError

    @property
    def listing(self) -> str:
        raise NotImplementedError

    @property
    def within(self) -> str:
        return ''

    @cached_property
    def all(self) -> List[Section]:
        return self.sections.all

    @cached_property
    def begins(self) -> List[int]:
        return [section.start for section in self.all]

    @cached_property
    def twins(self) -> Counter:
        return Counter(section.words for section in self.all if section.level)

    @cached_property
    def alike(self) -> Counter:
        """How many sections have the same words under the same headings, by both."""
        return Counter((section.words, section.above) for section in self.all)

    @cached_property
    def opening(self) -> Tuple[int, int]:
        """Where the opening begins and ends: the text under the title, where the first heading holds all the others, with what stands before it; else
        the text before the first heading."""
        return opening_of(self.sections)

    def inside(self, index: int) -> int:
        """Where the sections in this one end, in the list."""
        return max(index + 1, bisect_left(self.begins, self.all[index].end))

    def ref(self, index: int, most: int = 60) -> str:
        """How a call names a section that its words do not name by themselves, in some `most` bytes."""
        section = self.all[index]
        if size(section.name) <= min(60, most) and visible_line(section.name) == section.name:
            return f'#{section.name}'
        return f'@{index}-{hashed(section.words, section.above)}'

    def named(self, index: int, whole: bool = True) -> bool:
        """Whether a call with a section's words as they are shown would not find it: they are cut (`whole` is false), another has the same, or a character of them is shown as its code point."""
        words = self.all[index].words
        return not whole or self.twins[words] > 1 or not words or words[:1] in '#@' or visible_line(words) != words

    def label(self, index: int, most: int, above: bool = False) -> str:
        """A section by its words, with the headings above it where asked for, and by its name where these do not lead to it (`named`)."""
        section = self.all[index]
        if not section.level:
            return 'the text before the first heading, section "#"'
        said, whole = quoted(' > '.join([*section.above, section.words]) if above else section.words, most)
        return f'{said} {self.ref(index, most)}' if self.named(index, whole) else said

    def found(self, given: str) -> Optional[int]:
        """The place of the section a call names, None for the opening. `Refused` for none, and for one of several."""
        said = ' '.join(given.split())
        if not said:
            raise Refused(f'Say which section. {self.listing} lists them.')
        if said == '#':
            if self.opening[0] == self.opening[1]:
                raise Refused(f'{self.subject} has no text before its first heading. {self.listing} lists its sections.')
            return None
        placed = _PLACED.fullmatch(said)
        if placed is not None and int(placed[1]) < len(self.all) and self.all[int(placed[1])].level \
                and hashed(self.all[int(placed[1])].words, self.all[int(placed[1])].above) == placed[2]:
            return int(placed[1])
        if said[0] == '#':
            section = self.sections.named(said[1:])
            if section is not None:
                return bisect_left(self.begins, section.start)
            said = said.lstrip('#').strip() if re.match(r'#{1,6} ', said) else said
        found = self.by_words(said)
        if not found:
            section = self.sections.named(said)
            found = [bisect_left(self.begins, section.start)] if section is not None else []
        if len(found) == 1:
            return found[0]
        words = quoted(given, 160)[0]
        if not found:
            raise Refused(f'{self.subject} has no section {words}{self.within}. {self.listing} lists its sections.')
        head = f'{self.subject} has {len(found)} sections {words}. Name one of them by what stands after its headings:'
        text = self.sections.text

        def row(index: int) -> str:
            section = self.all[found[index]]
            line = text.count('\n', 0, section.start) + 1
            return f'- line {line}: {quoted(" > ".join([*section.above, section.words]), 200)[0]} {self.ref(found[index])}'
        lines, to = filled(len(found), row, 0, self.most - size(head) - 120)
        more = [f'And {len(found) - to} more: {self.listing} lists the sections.'] if to < len(found) else []
        raise Refused('\n'.join([head, *lines, *more]))

    def by_words(self, said: str) -> List[int]:
        """The sections with these words, as written, else case aside; with ` > ` in them those under the headings before it."""
        plain = drawn(said)
        for alike in (lambda words: words in (said, plain), lambda words: words.casefold() in (said.casefold(), plain.casefold())):
            found = [index for index, section in enumerate(self.all) if section.level and alike(section.words)]
            if found:
                return found
        path = said.casefold()
        if ' > ' not in path:
            return []
        return [index for index, section in enumerate(self.all) if section.level and section.above
                and path.endswith(f' > {section.words.casefold()}')
                and f' > {" > ".join([*section.above, section.words]).casefold()}'.endswith(f' > {path}')]

    # The list of them.

    def rows(self, parent: Optional[int]) -> List[Tuple[int, int]]:
        """The largest sections in one, or in the text: each its place in the list and how far it is set in. Where there is but one
        with smaller ones in it, as a title, those too."""
        made: List[Tuple[int, int]] = []
        depth = 0
        if parent is not None:
            under = list(self.all[parent].below)
        else:
            under = [index for index, section in enumerate(self.all) if not section.above]
            if under and not self.all[0].level:
                made.append((under.pop(0), 0))
        while len(under) == 1:
            made.append((under[0], depth))
            under = list(self.all[under[0]].below)
            depth += 1
        return made + [(index, depth) for index in under]

    def told(self, index: int, hides: bool) -> Iterable[str]:
        """What a section's line says of it; `hides` says that the smaller ones in it are not listed."""
        inside = self.inside(index)
        return f'~{self.all[index].tokens:,} tokens', *([f'{inside - index - 1:,} smaller in it'] if hides and inside - index > 1 else [])

    def row(self, index: int, depth: int, most: int, hides: bool) -> str:
        """A section's line."""
        return f'{"  " * min(depth, 6)}- {self.label(index, most)}: {"; ".join(self.told(index, hides))}'

    def rows_of(self, base: List[Tuple[int, int]], most: int) -> Callable[[int], str]:
        """What gives the line of each of the rows `base`."""
        def row(index: int) -> str:
            section, depth = base[index]
            return self.row(section, depth, most, index + 1 == len(base) or base[index + 1][1] <= depth)
        return row

    def deep(self, parent: Optional[int], base: List[Tuple[int, int]], most: int, room: int) -> Optional[List[str]]:
        """The lines of the sections with as many sizes of smaller ones as fit; None where the largest alone do not."""
        if not base:
            return []
        first, last = base[0][0], self.inside(parent) if parent is not None else len(self.all)
        shallow = base[-1][1]
        least = self.all[base[-1][0]].above
        found = None
        for more in range(0, 6):
            lines: List[str] = []
            left, deepest, index = room, True, first
            while index < last:
                section = self.all[index]
                depth = len(section.above) - len(least) + shallow if section.level else 0
                under = self.inside(index)
                hides = depth >= shallow + more and under - index > 1
                deepest = deepest and not hides
                line = self.row(index, depth, most, hides)
                left -= size(line) + 1
                if left < 0:
                    return found
                lines.append(line)
                index = under if hides else index + 1
            found = lines
            if deepest:
                break
        return found


class TextOutline(Outline):
    """The sections of a text by itself."""

    def __init__(self, sections: Sections, subject: str, listing: str, most: int):
        self._sections, self._subject, self._listing, self.most = sections, subject, listing, most

    @property
    def sections(self) -> Sections:
        return self._sections

    @property
    def subject(self) -> str:
        return self._subject

    @property
    def listing(self) -> str:
        return self._listing

    def listed(self, parent: Optional[int], at: int, room: int) -> Tuple[List[str], Optional[int]]:
        """The lines of the sections in one, or in the text, that fit `room` bytes, one at least: as many sizes of them as fit, the largest first; where these alone are too many, or for
        those that begin at the character `at` or after it, the largest in their order, and the character the next begins at. None where there is no more."""
        base = self.rows(parent)
        most = max(40, min(300, room // 4))
        if not at:
            deepest = self.deep(parent, base, most, room)
            if deepest is not None:
                return deepest, None
        row = self.rows_of(base, most)
        first = bisect_left([self.all[index].start for index, _depth in base], at)
        lines, to = filled(len(base), row, first, room)
        if to == first < len(base):
            lines, to = [row(first)], first + 1
        return lines, self.all[base[to][0]].start if to < len(base) else None


__all__ = ['Outline', 'Refused', 'TextOutline', 'filled', 'hashed', 'size']
