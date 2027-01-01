"""How an agent is given its own plan (step 25, WP-477): what the note of a later run, a sub-agent's and a summary's have of the session's plan document (`agent.plan_document`) and of the
list of steps (`agent.plan`). Pure: no store, no engine and no settings. Who reads the stores, reckons the room, keeps the note and sends it is `agent.loop`; what was seen of the plan, and the
handles its texts are kept under, is `agent.own_plan`'s.

**The document is sent once** (`document`). What gives it is the first of these that holds:

- **A line,** where its text stands in the request (`standing`): the version itself, or an older one and after it the passages the agent changed since, fewer than `PASSAGES` of them. It is no
  text, so it says in its facts nothing that was given, and the event names what it rests on (`restsOn`).
- **The whole,** where that is no longer than what the model reads of one result and there is room for it.
- **A line again,** where its beginning and the list of its sections stand there, by the same rule.
- **Its beginning** (`plan_sight.opening_of`) **and the list of its sections,** with its handle and the calls that read one of them, or the whole.
- **One sentence** in its place where not even that has room (`no_room`).

**The steps** are given whole, or that sentence stands in their place: there is no part of them.

**The room** (`Room`) is what the request leaves of the model's context, measured as the request is. Nothing is held back where that is not known.

**A line holds only while what it rests on is in the request** (`fallen`): one that a summary took the text from, and that the summary does not give in its place, is sent no more.

Words a model reads are English and not translated."""
import json
from typing import Any, Callable, Iterable, List, NamedTuple, Optional, Tuple

from ..context import estimate_tokens
from ..engine import events as ev
from ..hidden_text import quoted
from ..plan_sections import Sections
from ..run_words import PLAN_LEFT_OUT as NONE, PLAN_PART as PART, PLAN_PART_LINE as PART_LINE
from ..tools.plan_looks import ALL, SESSION, PlanLooks
from ..tools.plan_sight import opening_of
from ..tools.project_plans import _cut
from ..tools.section_names import Refused, TextOutline, size
from ..tools.types import READ_RESULT, ToolError

# After how many changed passages the newest text, which stands nowhere whole then, is given once more. Measured on 2027-01-01 (step-25.md, WP-477): with up to five named in the line, a medium
# and a frontier model went by each of them as surely as by the text given again, for two thirds of the tokens.
PASSAGES = 6
# How a note has the document, in its event (`sent`): not said where it is whole, or the line of a finished plan. `PART`, its beginning and the list of its sections; `NONE`, the one sentence;
# `PART_LINE`, that its beginning and that list stand above; the others, that the text does, or that a sub-agent is handed one section.
LINE, SECTION = 'line', 'section'
# In the facts of a beginning, whether the list of the sections came with it.
LISTED = 'listed'
# What a beginning takes at the least, in bytes; and what the list of the sections in a refusal at the most.
BEGINNING_LEAST = 128
ROWS_MOST = 2048

STANDS = 'The plan document, version {0}{1}, stands above{2}{3}.'
AS_WRITTEN = ' as you wrote it'
ONE_PASSAGE = ', with the passage you changed since'
PASSAGES_SINCE = ', with the {0} passages you changed since'
PART_STANDS = 'The plan document, version {0}{1}, is ~{2:,} tokens long, and you were not given all of it: {3} above{4}. {5}'
ITS_PARTS, ITS_BEGINNING = 'its beginning and the list of its sections stand', 'its beginning stands'
IS_LONG = '{0}, is ~{1:,} tokens long, so you are given its beginning{2}:'
AND_LIST = ' and the list of its sections'
SECTIONS = 'Its sections, each with about how long it is with all that is in it:'
GOES_ON = '[It goes on: {0}]'
MORE, MORE_ALONE = '[More sections: {0}]', '[It has more sections.]'
TO_READ = 'To read a section: {0}. To read the whole, a page at a time: {1}.'
TO_READ_ON = 'To read on: {0}.'
NOT_READ = 'This run cannot read the rest of it: if you need it, say so to the user.'
NO_ROOM = '{0}, is ~{1:,} tokens long and does not fit this model\'s context: {2}.'
READ_IT = 'read what you need of it with {0}'
CANNOT = 'this run cannot read it, so if you need it, say so to the user'
# What a `plan_section` that names no one section reads (`section_of`).
BELOW = 'What follows'
NO_HEADINGS = 'The plan document has no headings, so it has no sections: give plan_document alone.'


class Room(NamedTuple):
    """What there is for the note: `most`, the bytes the model reads of one result, or what the request leaves where that is less; `holds`, whether the request has room for a text."""
    most: int
    holds: Callable[[str], bool]

    def after(self, text: str) -> 'Room':
        """The room once `text` is there."""
        return self._replace(holds=lambda more: self.holds(f'{text}\n\n{more}')) if text else self


class Document(NamedTuple):
    """The document a note is to give: its `version` and `text`; `approved`, what is said of its approval; `head`, the words before the whole, and `name`, those before how long it is;
    `held`, which keeps the text under a handle, once it is asked for, and gives what `own_plan.held` does, None where the run has nothing to read it with."""
    version: int
    text: str
    approved: str
    head: str
    name: str
    held: Callable[[], Optional[dict]]


class Given(NamedTuple):
    """What a note has of the document: the `words`; `sent`, how (`LINE`, `PART_LINE`, `PART`, `SECTION`, `NONE`), None for whole; the `facts` of what it gives, None for nothing; `rests`, what a line
    rests on; `held`, the handle it names."""
    words: str
    sent: Optional[str] = None
    facts: Optional[dict] = None
    rests: Tuple[str, ...] = ()
    held: Optional[dict] = None


class Stands(NamedTuple):
    """Where the text stands in a request: how many `passages` were changed since, what it `rests` on, and whether the agent wrote it so (`written`)."""
    passages: int
    rests: Tuple[str, ...]
    written: bool


Gave = Iterable[Tuple[dict, str]]


def _source(facts: dict, source: str) -> str:
    """What gave something, by a name that holds as long as it gives that: a summary's record is another after the next summary, which may have the beginning alone of what this had whole."""
    return f'{source}:{facts.get("version")}{":part" if LISTED in facts else ""}' if source == ev.SUMMARY else source


def _ours(gave: Gave) -> List[Tuple[dict, str]]:
    return [(facts, source) for facts, source in gave if facts.get('plan') == SESSION]


def standing(gave: Gave, version: int, text_of: Callable[[int], Optional[str]], answers: Iterable[str] = (), part: bool = False) -> Optional[Stands]:
    """Where the text of `version` stands in a request that `gave` this (`loop._Request.gave`), or with `part` its beginning and the list of its sections: in that version, or in an older one
    from which the agent made it, a passage at a time. None for nowhere. `text_of` gives a version's text, None for one no longer kept; `answers` are the replies that were kept as the
    document."""
    ours, at = _ours(gave), version
    rests: List[str] = []
    for passages in range(PASSAGES):
        here = [(facts, source) for facts, source in ours if facts.get('version') == at and facts.get('document') is not None and (not part or LISTED in facts)]
        found = here[-1:] if part else _whole(here, text_of(at)) if here else []
        if found:
            return Stands(passages, tuple(dict.fromkeys([*(_source(*each) for each in found), *reversed(rests)])),
                          all((facts.get('wrote') or {}).get('form') == 'whole' or source in answers for facts, source in found))
        by = next(((facts['wrote'].get('before'), source) for facts, source in reversed(ours)
                   if facts.get('version') == at and (facts.get('wrote') or {}).get('form') == 'passage'), None)
        if by is None or type(by[0]) is not int:
            return None
        at = by[0]
        rests.append(by[1])
    return None


def _whole(here: List[Tuple[dict, str]], text: Optional[str]) -> List[Tuple[dict, str]]:
    """Those of what gave a piece of one version that are all of it together: one alone where there is such, the last."""
    alone = [each for each in here if each[0]['document'].get('from') == 0 and each[0]['document'].get('to') == each[0]['document'].get('of')]
    if alone or text is None:
        return alone[-1:]
    version = here[0][0]['version']
    looks = PlanLooks({'plan': SESSION, 'version': version, 'document': facts['document']} for facts, _source_ in here)
    return here if looks.part(SESSION, version, text, 0, len(text)) == ALL else []


def fallen(value: dict, gave: Gave) -> bool:
    """Whether the note `value` says that something stands above which the request that `gave` this has not: neither what it rests on, nor a summary's record of that version in its place."""
    document = value.get('document')
    if not isinstance(document, dict) or document.get('sent') not in (LINE, PART_LINE):
        return False
    ours = _ours(gave)
    if set(document.get('restsOn') or ()) <= {_source(*each) for each in ours}:
        return False
    return not any(source == ev.SUMMARY and facts.get('version') == document.get('version') and facts.get('document') is not None
                   and (LISTED in facts) == (document['sent'] == PART_LINE) for facts, source in ours)


def without_document(value: dict) -> str:
    """The words of the note `value` but those on the document."""
    document = value['document']
    return '\n\n'.join(part for part in (value['content'][:document['start']].strip('\n'), value['content'][document.get('end', len(value['content'])):].strip('\n')) if part)


def document(given: Document, room: Room, gave: Gave = (), text_of: Callable[[int], Optional[str]] = lambda _version: None, answers: Iterable[str] = ()) -> Given:
    """What a note has of the document `given` (see the module), beside a request that `gave` this."""
    gave = list(gave)
    stands = standing(gave, given.version, text_of, answers)
    if stands is not None:
        return Given(STANDS.format(given.version, given.approved, AS_WRITTEN if stands.written else '', _since(stands.passages)), LINE, rests=stands.rests)
    whole = f'{given.head}\n{given.text}'
    if size(given.text) <= room.most and room.holds(whole):
        return Given(whole, facts=facts_of(given.version, given.text, 0, len(given.text)))
    held = given.held()
    begins = standing(gave, given.version, text_of, part=True)
    if begins is not None:
        listed = next(facts[LISTED] for facts, source in reversed(_ours(gave)) if LISTED in facts and _source(facts, source) == begins.rests[0])
        words = PART_STANDS.format(given.version, given.approved, estimate_tokens(given.text), ITS_PARTS if listed else ITS_BEGINNING, _since(begins.passages), _reading(held, listed))
        return Given(words, PART_LINE, rests=begins.rests, held=held)
    return _begun(given, room, held) or Given(no_room(given.name, given.text, held), NONE, held=held)


def _since(passages: int) -> str:
    return '' if not passages else ONE_PASSAGE if passages == 1 else PASSAGES_SINCE.format(passages)


def facts_of(version: int, text: str, start: int, to: int) -> dict:
    """What gave the characters from `start` to `to` of a version, in the form of `own_plan.whole`."""
    return {'plan': SESSION, 'version': version, 'document': {'from': start, 'to': to, 'of': len(text)}}


def call(held: dict, **more: Any) -> str:
    """The call that reads a text under its handle, with `more`, written out."""
    return f'{READ_RESULT} {json.dumps({"result": {"ref": held["handle"]}, **more}, ensure_ascii=False)}'


def _reading(held: Optional[dict], listed: bool, at: int = 0) -> str:
    """How the rest of the document is read: by its sections, or from the character `at` on."""
    if held is None:
        return NOT_READ
    return TO_READ.format(call(held, section='…'), call(held)) if listed else TO_READ_ON.format(call(held, **({'offset': at} if at else {})))


def no_room(name: str, text: str, held: Optional[dict], **more: Any) -> str:
    """The one sentence in the place of a text that has no room: what it is (`name`), how long, and how to read it, or that this run cannot."""
    return NO_ROOM.format(name, estimate_tokens(text), CANNOT if held is None else READ_IT.format(call(held, **more)))


def _tried(room: Room, make: Callable[[int], Optional[Given]]) -> Optional[Given]:
    """The first of what `make` gives for fewer and fewer bytes that there is room for; None where there is not for any."""
    most = room.most
    while most >= BEGINNING_LEAST:
        made = make(most)
        if made is None or room.holds(made.words):
            return made
        most = most * 7 // 8
    return None


def _rows(sections: Sections, held: Optional[dict], most: int) -> List[str]:
    """The list of the sections in at most `most` bytes, under its heading: none where not one fits."""
    outline = TextOutline(sections, '', '', most)

    def goes_on(at: int) -> str:
        return MORE.format(call(held, sections=True, offset=at)) if held is not None else MORE_ALONE
    rows, more = outline.listed(None, 0, most - size(SECTIONS) - 1)
    if more is not None:
        rows, more = outline.listed(None, 0, most - size(SECTIONS) - size(goes_on(len(sections.text))) - 2)
    made = [SECTIONS, *rows, *([goes_on(more)] if more is not None else [])]
    return made if size('\n'.join(made)) <= most else []


def _begun(given: Document, room: Room, held: Optional[dict]) -> Optional[Given]:
    """The beginning of the document and the list of its sections, which takes half of what there is at the most; None where there is no room for some of both."""
    text, sections = given.text, Sections(given.text)
    listed = any(section.level for section in sections.all)
    start, end = opening_of(sections)
    if not text[start:end].strip():  # its first heading comes first, with others after it
        start, end = sections.all[0].start, sections.all[0].own_end
    head = IS_LONG.format(given.name, estimate_tokens(text), AND_LIST if listed else '')

    def make(most: int) -> Optional[Given]:
        rows = _rows(sections, held, most // 2) if listed else []
        beside = ['', *rows, ''] if rows else ['']
        on = '' if held is None else GOES_ON.format(call(held, offset=len(text)))
        left = most - size('\n'.join([head, *beside, _reading(held, listed, len(text)), on])) - 2
        if left < BEGINNING_LEAST or listed and not rows:
            return None
        to = _cut(text, sections.starts, start, end, left, lambda said: said)
        goes_on = [GOES_ON.format(call(held, offset=to))] if to < end and listed and held is not None else []
        words = '\n'.join([head, text[start:to].rstrip('\n'), *goes_on, *beside, _reading(held, listed, to)])
        return Given(words, PART, {**facts_of(given.version, text, start, to), LISTED: listed}, held=held)
    return _tried(room, make)


def section(given: Document, index: Optional[int], name: str, room: Room) -> Given:
    """One section of the document, whole, and the list of them all after it (`Document.head` and `Document.name` are of the section here): `index`, its place in the list, None for the
    opening, and `name`, by which a call names it. Where the section has no room, the one sentence of it."""
    sections = Sections(given.text)
    start, end = opening_of(sections) if index is None else (sections.all[index].start, sections.all[index].end)
    said, held = given.text[start:end].rstrip('\n'), given.held()
    alone = f'{given.head}\n{said}'
    if size(said) > room.most or not room.holds(alone):
        return Given(no_room(given.name, said, held, section=name), NONE, held=held)
    facts = facts_of(given.version, given.text, start, end)

    def make(most: int) -> Optional[Given]:
        rows = _rows(sections, held, most // 2)
        return Given('\n'.join([alone, '', *rows, '', _reading(held, True)]), SECTION, facts, held=held) if rows else None
    return _tried(room, make) or Given(alone, SECTION, facts, held=held)


def section_of(text: str, heading: str) -> Tuple[Optional[int], str, str]:
    """(The place of the section of `text` that a call names, None for the opening; the name that leads to it; its words, quoted.) ToolError, in words a model reads, for none and for one of
    several."""
    sections = Sections(text)
    if not any(each.level for each in sections.all):
        raise ToolError(NO_HEADINGS)
    outline = TextOutline(sections, 'The plan document', BELOW, ROWS_MOST)
    try:
        index = outline.found(heading)
    except Refused as exc:
        words = str(exc)
        raise ToolError('\n'.join([words, *outline.listed(None, 0, ROWS_MOST)[0]]) if BELOW in words else words)
    return (None, '#', '"#", the text before its first heading,') if index is None else (index, outline.ref(index), quoted(outline.all[index].words, 200)[0])


__all__ = ['Document', 'Given', 'LINE', 'LISTED', 'NONE', 'PART', 'PART_LINE', 'PASSAGES', 'Room', 'SECTION', 'Stands', 'call', 'document', 'facts_of', 'fallen', 'no_room', 'section', 'section_of', 'standing',
           'without_document']
