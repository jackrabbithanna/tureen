"""What a reply cites of the documents and passages its request held (WP-351): what the engine keeps on the reply's end,
and the numbered marks its text is shown with, in the window, an export and `tureen history` alike. Headless.

The record is a list, `citations` under Tureen's key on the reply's end, in the order of their places. An entry has

- `start` and `end`: the characters of the reply's text the citation stands for;
- `text`: the words quoted, and `cut` where they were cut (`QUOTE_MOST`);
- of a hosted web search, `web`, `url` and `title` (no quoted text);
- of a document, `artifact` (the attachment's id), `name` (its file's, where the message that held it gave one) and
  `pages`, the first and the last cited, counted from 1, or `characters` for a document of plain text;
- of a passage of a knowledge search, `passage` (its number in the list of sources, the 2 of S2), `title`, and `url` where it
  came from the web.

`citationsDropped` beside it says that more was cited than is kept. Nothing of it is ever sent to a model."""
import re
from dataclasses import dataclass, field
from gettext import gettext as _
from typing import Any, Callable, List, NamedTuple, Optional

from .artifact_ids import URL_PREFIX
from .markdown_syntax import DISPLAY_MATH, FENCE_CLOSE, FENCE_OPEN, INLINE_MATH, is_bare_equation, is_money, table_start

# The names of the record and of its mark on a reply's end.
CITATIONS, DROPPED = 'citations', 'citationsDropped'
# The most kept of one reply: its citations, the characters quoted of each, and the bytes quoted in all.
MOST = 200
QUOTE_MOST = 2000
QUOTED_BYTES = 64 * 1024
# The most of a file's name or a passage's title, and of an address, an entry holds.
NAME_MOST = 300
URL_MOST = 2048


@dataclass
class Citable:
    """What a request holds that its reply may cite, in the order the host counts them: `documents`, the attachments' ids,
    and `passages`, each its `passage`, `title` and `url` as an entry has them. Filled as the request is built
    (`chat_run.prepare`)."""
    documents: List[str] = field(default_factory=list)
    passages: List[dict] = field(default_factory=list)


def _pair(value, least=0) -> Optional[list]:
    """Two whole numbers in order, from `least` on, or None."""
    if isinstance(value, (list, tuple)) and len(value) == 2 and all(type(each) is int for each in value) \
            and least <= value[0] <= value[1]:
        return list(value)
    return None


def _at(items, index):
    return items[index] if type(index) is int and 0 <= index < len(items) else None


def record(given: Any, citable: Citable, names: Callable[[list], dict], text: str) -> dict:
    """What a reply's end keeps of its citations as its provider gave them (`given`: each with `start`, `end` and `quoted`,
    and `document` with `pages` or `characters`, or `passage`, by its place in the request, or `web` with `url` and
    `title` and an empty quote for a web annotation): `CITATIONS` and `DROPPED`, each
    None for none. `text` is the reply's as kept; `names` gives the file names of attachments by their ids. One that names
    nothing the request held, or whose place is not in the text, is left out."""
    found = []
    for each in given if isinstance(given, list) else ():
        place = _pair((each.get('start'), each.get('end'))) if isinstance(each, dict) else None
        if place is None or place[1] > len(text):
            continue
        if web_link(each):
            title = each.get('title')
            found.append(dict(start=place[0], end=place[1], web=True, url=each['url'], text='',
                              title=title[:NAME_MOST] if isinstance(title, str) else ''))
            continue
        if place[0] == place[1] or not isinstance(each.get('quoted'), str):
            continue
        entry = {'start': place[0], 'end': place[1], 'text': each['quoted'][:QUOTE_MOST]}
        if len(each['quoted']) > QUOTE_MOST:
            entry['cut'] = True
        artifact, passage = _at(citable.documents, each.get('document')), _at(citable.passages, each.get('passage'))
        if artifact is not None:
            entry['artifact'] = artifact
            pages, characters = _pair(each.get('pages'), 1), _pair(each.get('characters'))
            entry.update({'pages': pages} if pages else {'characters': characters} if characters else {})
        elif passage is not None:
            entry.update(passage)
        else:
            continue
        found.append(entry)
    found.sort(key=lambda entry: (entry['start'], entry['end']))
    kept, size = [], 0
    for entry in found[:MOST]:
        size += len(entry['text'].encode('utf-8', 'surrogatepass'))
        if size > QUOTED_BYTES:
            break
        kept.append(entry)
    ids = sorted({entry['artifact'] for entry in kept if 'artifact' in entry})
    known = names(ids) if ids else {}
    for entry in kept:
        if known.get(entry.get('artifact')):
            entry['name'] = known[entry['artifact']][:NAME_MOST]
    return {CITATIONS: kept or None, DROPPED: True if len(kept) < len(found) else None}


def passage(number: int, hit: dict) -> dict:
    """What an entry says of the passage `number` of a search (`hit`, `knowledge_service.retrieve`)."""
    url = (hit.get('web_source') or {}).get('final_url')
    return {'passage': number, 'title': str(hit.get('title') or '')[:NAME_MOST],
            **({'url': url} if isinstance(url, str) and 0 < len(url) <= URL_MOST else {})}


def file_names(parts: Any) -> dict:
    """The names of the files the parts of a message name, by their artifacts' ids (`engine.records.agui_part`)."""
    found = {}
    for part in parts if isinstance(parts, list) else ():
        source, said = (part.get('source'), part.get('metadata')) if isinstance(part, dict) else (None, None)
        if isinstance(source, dict) and isinstance(said, dict) and isinstance(said.get('filename'), str) \
                and said['filename'].strip() and str(source.get('value')).startswith(URL_PREFIX):
            found[source['value'][len(URL_PREFIX):]] = said['filename']
    return found


# The marks.

class Mark(NamedTuple):
    """A numbered mark in a reply's text: its number, the character it stands before, whether it takes a paragraph of its
    own (after a block of code, a table, an equation), and the entries of the record it opens."""
    number: int
    at: int
    apart: bool
    entries: tuple


def web_link(entry: dict) -> Optional[str]:
    """A web citation can open only a web address, including when read back from history."""
    url = entry.get('url')
    if (entry.get('web') is True and isinstance(url, str) and len(url) <= URL_MOST
            and re.fullmatch(r'https?://[^\s/][^\s]*', url, re.I) and url.isprintable()):
        return url
    return None


def _what(entry) -> Optional[tuple]:
    """What an entry cites, the same for the same place: pages of a document, or a passage. None for no entry."""
    if web_link(entry):
        return 'web', entry['url']
    if type(entry.get('passage')) is int:
        return 'passage', entry['passage']
    if isinstance(entry.get('artifact'), str):
        return 'document', entry['artifact'], *(tuple(_pair(entry.get(key)) or ()) for key in ('pages', 'characters'))
    return None


def marks(text: str, citations: Any) -> List[Mark]:
    """The marks of a reply's text by its record, in their order: right after the words each stands for, never inside code,
    an equation, a link or a table's bars (`_Shape.after`). The numbers count what is cited, in the order it is first: the
    same pages of a document, or the same passage, have one."""
    placed, shape = [], None
    for order, entry in enumerate(citations if isinstance(citations, list) else ()):
        if not isinstance(entry, dict) or not isinstance(entry.get('text'), str) or _what(entry) is None:
            continue
        place = _pair((entry.get('start'), entry.get('end')))
        if place is None or place[1] > len(text):
            continue
        shape = shape or _Shape(text)
        found = shape.after(place[1])
        if found is not None:
            placed.append((*found, order, entry))
    placed.sort(key=lambda each: each[:3])
    numbers: dict = {}
    made: dict = {}
    for at, apart, _order, entry in placed:
        what = _what(entry)
        number = numbers.setdefault(what, len(numbers) + 1)
        made.setdefault((at, apart, number), []).append(entry)
    return [Mark(number, at, apart, tuple(entries)) for (at, apart, number), entries in made.items()]


def marked(text: str, found: List[Mark], form: Callable[[int, Mark], str]) -> str:
    """A reply's text with its marks put in, each written as `form(its place among them, the mark)` says."""
    pieces, last = [], 0
    for index, mark in enumerate(found):
        if index and (found[index - 1].at, found[index - 1].apart) == (mark.at, mark.apart):
            continue
        words = ''.join(form(index + more, each) for more, each in enumerate(found[index:])
                        if (each.at, each.apart) == (mark.at, mark.apart))
        if mark.apart:
            following = text[mark.at + 1:].split('\n', 1)[0]
            words = '\n\n' + words + ('\n' if following.strip() else '')
        pieces += [text[last:mark.at], words]
        last = mark.at
    return ''.join([*pieces, text[last:]])


def numbered(text: str, found: List[Mark]) -> str:
    """A reply's text with its marks as `[1]`, as an export and `tureen history` write them."""
    def form(index, mark):
        # Before a bracket the mark would begin a link of Markdown's.
        last = index + 1 == len(found) or found[index + 1].at != mark.at
        return f'[{mark.number}]' + ('\\' if last and not mark.apart and text[mark.at:mark.at + 1] == '(' else '')
    return marked(text, found, form)


def drawn(text: str, found: List[Mark], secret: str) -> str:
    """A reply's text with its marks for the Markdown view, as `token(secret)` finds them again: `secret` is the view's own,
    random and drawn nowhere, so that no text of a model's can hold a mark."""
    return marked(text, found, lambda index, mark: f'\ue0f0{secret}:{index}:{mark.number}\ue0f1')


def token(secret: str) -> 're.Pattern':
    """What finds the marks `drawn` puts in: (their place among the marks, their number)."""
    return re.compile(f'\ue0f0{re.escape(secret)}:(\\d+):(\\d+)\ue0f1')


def heading(entry: dict, translated: bool = True) -> str:
    """What an entry cites, in words: a document's name and its pages, or a passage's title and its label."""
    if web_link(entry):
        words = [entry.get('title') or entry['url']]
    elif 'passage' in entry:
        words = [entry.get('title'), f'S{entry["passage"]}']
    else:
        one, several = (_('Page {0}'), _('Pages {0} to {1}')) if translated else ('Page {0}', 'Pages {0} to {1}')
        pages = _pair(entry.get('pages'))
        words = [entry.get('name') or (_('PDF') if translated else 'PDF'),
                 '' if pages is None else (one if pages[0] == pages[1] else several).format(*pages)]
    return ' · '.join(' '.join(str(each).split()) for each in words if each)


def quotes(entries) -> list:
    """The words entries quote, each once, in order: (the words, whether they were cut)."""
    return list(dict.fromkeys((entry['text'], entry.get('cut') is True) for entry in entries if not web_link(entry)))


def listed(found: List[Mark], translated: bool = True) -> list:
    """What the marks stand for, a line for each number in order: (the number, `heading`, the address or None, `quotes`)."""
    by_number: dict = {}
    for mark in found:
        by_number.setdefault(mark.number, []).extend(mark.entries)
    # A record is read as it was kept: an address that is no text is none.
    return [(number, heading(entries[0], translated),
             entries[0]['url'] if isinstance(entries[0].get('url'), str) else None, quotes(entries))
            for number, entries in sorted(by_number.items())]


# Where a mark may stand.

# A list item, for the lines indented under it: they are its text, and no code.
_ITEM = re.compile(r'[ \t]*(?:[-*+]|\d{1,9}[.)])[ \t]')
_INDENTED = re.compile(r'(?:\t| {4})[ \t]*\S')
# What begins a line before its words, and a line that is a rule or the line under a heading.
_BEGINS = re.compile(r'[ \t>]*(?:(?:[-*+]|\d{1,9}[.)]|#{1,6})[ \t]+)*(?:[-*+]|\d{1,9}[.)]|#{1,6})?')
_RULE = re.compile(r'[ \t>]*(?:[-=*_][ \t]*){2,}')
# A link or an image, a tag or an address in angle brackets, and a line that says where a link of the text goes.
_LINK = re.compile(r'(?<!\\)\[(?:[^\[\]]|\[[^\[\]]*\])*\](?:\((?:[^()\n]|\([^()\n]*\))*\)|\[[^\[\]\n]*\])')
_TAG = re.compile(r'<[A-Za-z/!][^<>\n]*>')
_DEFINED = re.compile(r' {0,3}\[[^\]^][^\]]*\]:')
_EMPHASIS = '*_~'


class _Shape:
    """What of a reply's Markdown a mark may not stand in, by its places: `apart`, what it follows in a paragraph of its
    own (code, equations alone on their lines); `within`, what it follows at once (code in a line, equations, links,
    tags); `before`, what never ends, which it goes before; `rows`, a table's rows; `heads`, (the start of a table, the end
    of its head, its end)."""

    def __init__(self, text: str) -> None:
        self.text = self.scanned = text
        self.apart: list = []
        self.within: list = []
        self.before: list = []
        self.rows: list = []
        self.heads: list = []
        lines = text.split('\n')
        starts, at = [], 0
        for line in lines:
            starts.append(at)
            at += len(line) + 1

        def ends(index):
            return starts[index] + len(lines[index])
        index, count, prose, item = 0, len(lines), None, False
        while index < count:
            line = lines[index]
            fence = FENCE_OPEN.match(line)
            code = not item and _INDENTED.match(line) and (prose is None or not lines[index - 1].strip())
            if fence or code or table_start(lines, index):
                if prose is not None:
                    self._prose(starts[prose], ends(index - 1))
                    prose = None
            if fence:
                last = next((each for each in range(index + 1, count) if self._closes(lines[each], fence.group(2))), None)
                if last is None:
                    self.before.append((starts[index], len(text)))
                    return
                self.apart.append((starts[index], ends(last)))
                index = last + 1
            elif code:
                first = last = index
                while index < count and (_INDENTED.match(lines[index]) or not lines[index].strip()):
                    last = index if lines[index].strip() else last
                    index += 1
                self.apart.append((starts[first], ends(last)))
            elif table_start(lines, index):
                last = index + 2
                while last < count and lines[last].strip() and '|' in lines[last] and not FENCE_OPEN.match(lines[last]):
                    self.rows.append((starts[last], ends(last)))
                    self._inline(starts[last], ends(last))
                    last += 1
                self.heads.append((starts[index], ends(index + 1), ends(last - 1)))
                index = last
            else:
                prose = index if prose is None else prose
                if _ITEM.match(line):
                    item = True
                elif line.strip() and not line[0].isspace() and (index == 0 or not lines[index - 1].strip()):
                    item = False
                index += 1
        if prose is not None:
            self._prose(starts[prose], len(text))

    @staticmethod
    def _closes(line, fence) -> bool:
        close = FENCE_CLOSE.match(line)
        return close is not None and close.group(2)[0] == fence[0] and len(close.group(2)) >= len(fence)

    def _prose(self, start, end) -> None:
        """The equations of a run of lines that is no code and no table, then what each of its paragraphs holds."""
        text = self.text[start:end]
        for match in DISPLAY_MATH.finditer(text):
            (self.apart if match.group(3) else self.within).append((start + match.start(), start + match.end()))
        # An equation is drawn apart from the lines about it, so nothing of a paragraph begins or ends in one.
        self.scanned = self.scanned[:start] + DISPLAY_MATH.sub(lambda match: ' ' * len(match[0]), text) + self.scanned[end:]
        at, first = start, None
        for line in [*text.split('\n'), '']:
            if line.strip():
                first = at if first is None else first
                if is_bare_equation(line) or _DEFINED.match(line):
                    self.apart.append((at, at + len(line)))
            elif first is not None:
                self._inline(first, at - 1)
                first = None
            at += len(line) + 1

    def _inline(self, start, end) -> None:
        text = self.scanned[start:end]
        for match in INLINE_MATH.finditer(text):
            if match['dollar'] and is_money(match['dollar']):
                continue
            (self.before if match['open'] else self.within).append((start + match.start(), start + match.end()))
        for pattern in (_LINK, _TAG):
            self.within += [(start + match.start(), start + match.end()) for match in pattern.finditer(text)]

    def after(self, end: int) -> Optional[tuple]:
        """Where the mark of words that end at `end` stands: (the place, whether in a paragraph of its own), or None where
        nothing said is before it."""
        at = end
        for _round in range(100):  # each round moves it, and none back and forth; the bound is for a text not foreseen
            was = at
            at = self._trimmed(at)
            if at <= 0:
                return None
            for first, head, last in self.heads:
                if first < at <= head:
                    return last, True
            for first, last in self.apart:
                if first < at <= last:
                    return last, True
            at = next((first for first, last in self.before if first < at <= last), at)
            at = self._in_cell(at)
            at = max((last for first, last in self.within if first < at < last), default=at)
            at = self._past_emphasis(at)
            if at == was:
                break
        return (at, False) if at > 0 else None

    def _trimmed(self, at) -> int:
        """`at` without the space before it, and without what only begins a line, or rules one off."""
        text = self.text
        while at > 0:
            while at > 0 and text[at - 1].isspace():
                at -= 1
            start = text.rfind('\n', 0, at) + 1
            following = text[at:].split('\n', 1)[0] if at < len(text) else ''
            if at == start or not (_BEGINS if following.strip() else _RULE).fullmatch(text, start, at):
                return at
            at = start
        return at

    def _in_cell(self, at) -> int:
        """`at` before the bar that ends a table's cell, where it is after one."""
        for start, end in self.rows:
            if start < at <= end:
                while at > start and self.text[at - 1] in ' \t|' and self.text[at - 2:at] != '\\|':
                    at -= 1
        return at

    def _past_emphasis(self, at) -> int:
        """`at` after the stars that end what is bold, and before those that begin it."""
        text, start, end = self.text, at, at
        while start > 0 and text[start - 1] in _EMPHASIS:
            start -= 1
        while end < len(text) and text[end] in _EMPHASIS:
            end += 1
        if start == end:
            return at
        before, following = text[start - 1:start], text[end:end + 1]
        if not before.strip() or following.isalnum() and not before.isalnum():
            return start
        if following.isalnum():
            return end if start < at < end else at  # within a word
        return end
