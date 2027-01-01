"""The note by which a run that works on a project's plan is given it as it begins (step 25, WP-467): its text, put together from what was read of the plan, for the room
there is. Pure: no store, no engine, no settings and no clock. Who reads the stores, reckons the room, keeps the note and sends it is `agent.loop`.

**What it is given** is a `Given`: the plan, as `ProjectPlanDatabase.get` gives it; its tasks and its newest document, as `ProjectTaskDatabase.reading` does; how many tasks of each other
plan are done; what the run is for, the tasks it holds or reviews, and one this session did that is marked done; **Is Sent**; the person's message; and the most the model can rewrite. With it
a `Room`, in tokens, and `measure`, which counts a text as it is counted in the request. **Every length here is measured by that, and none by the bytes of a text.**

**What it gives** is a `Note`: `content`, the exact text a model reads, None where there is no room for one; its `facts`, in the form of `tools.project_plans`, so that what the text gives
whole counts as seen (`tools.plan_looks`); the `rows` it has, by their numbers below; the sections it has by their text and those it names as to be read; what it `left` out for want of room.

**How long it is** (`make`). The smallest of `Room`'s first three figures says how long it should be.

- **In full** where that holds rows 1 and 2, the beginning of row 3 (the heading and the first `BEGINNING` tokens of its own text) and the sections for every agent by name.
- **In short** where it does not and `Room.short` holds rows 1 and 2 and the shortest sentence on the sections for every agent, which is always there where there are any: those, the
  sections by name as far as there is room, and of row 3 what fits, no more than the note's own share.
- **Not at all** where not even that holds them; but where the context is only assumed, or not known, it is in short all the same.

**The rows,** in the order of the text:

1. the plan, its version, who wrote it, whether it is approved and whether its tasks changed since; what the run is to do; and last in the note what was left out and how to read the rest.
2. the task, whole, or its number where the message has its words.
3. the task's section: whole, else its own text, else the beginning of that with the call that leads on.
4. of a task that is reviewed: by which version it was done, whether its section changed since, and its result.
5. the sections for every agent, and by name those to be read for which there is no room.
6. the whole document, in the place of 3, 5, 7 and 9.
7. the opening. 8. the next tasks that are not done. 9. that the document is too long to rewrite, where it is, and the list of the sections. 10. what other sessions are at work on.
11. how many tasks of each other plan are done.

Of what rows 1 and 2 leave, and the words that the document is too long, three quarters are for row 3 and a quarter for row 5; what one does not need the other may take. Then come the
others, those that a run of this kind is always to have before those it has where there is room.

**What a plan holds is an outside party's text,** quoted or fenced as `tools.project_plans` does it, by its own functions: the calls, the cursors and the names of sections here are that tool's.

Words a model reads are English and not translated."""
import json
from typing import Any, Callable, Dict, List, NamedTuple, Optional, Sequence, Tuple

from ..plan_sections import FOUND, GONE, LOST, links
from ..project_store import DO_TASK, REVIEW, SECTIONS, WHOLE
from ..project_store import AUTOMATIC
from ..project_task_store import CHANGED, DONE, NEVER, SAME
from ..tools.plan_rewrite import TOO_LONG, too_long
from ..tools.project_plans import FACTS_MOST, OUTSIDE, Answer, _cut, _safe, fenced, quoted, reading_call, shown_words, size
from ..tools.types import ToolContext
from . import context as contexts

# The least of the task's section a note in full has: the heading and so many tokens of the section's own text. Where no figure is known, the most of it a note in short has.
BEGINNING = 256
# The rows of tasks: how many at most, and the bytes of the words of each.
TASKS_MOST, TASK_BYTES = 20, 200
# The most the line on the other plans takes, in bytes.
OTHERS_BYTES = 1024
# The bytes of a section's name in a sentence.
NAME_BYTES = 120
# Below so many tokens no text of a section is begun: its name and the call are given.
PAGE_LEAST = 32

WROTE = {'agent': 'written by sessions of this project', 'person': 'written by the user', 'copied': "copied from a session's plan", 'file': 'brought in from a file'}
HOLDS = 'This note says how the plan stood as this run began. It takes the place of what was said of the plan before.'
# model-updates: plan-note
# What the run is to do, by what it is for.
ON_PLAN_WORDS = ('This run works on the plan. Do what the user asks. Where that is to go on with the plan, take a free task, do it as its section says, and mark it done with a result '
                 'once it is checked.')
TASK_WORDS = ('This run does one task of the plan. Do the task you hold, as its section says. Once it is checked, mark it done, with a short result: what was done, what came out otherwise '
              'than planned, and what the next one should know. Take no other task.')
REVIEW_WORDS = ('This run reviews one task of the plan. Look at what was done for it, by its section and its result. Say what is right and what is missing, and change nothing you review. You '
                'may add tasks for what you find. Take no task and mark none.')
NO_FILE, FILES = 'This run changes no file.', 'The user lets this run change files.'
DONE_TASK = 'Task {0}, which this session worked on, is marked done. This run works on the plan as a whole and holds no task.'
# The same for a run that is told nothing of the plan, as Project Plans is off: no name and no text of it.
DONE_TASK_ALONE = 'Task {0} of a plan of this project, which this session worked on, is marked done. This run holds no task.'
NOT_WHOLE = 'The user chose to send the whole document. It is longer than the room there is, so this note has parts of it.'
SHORT = 'There is little room, so this note is short.'


class Room(NamedTuple):
    """The room for a note, in tokens, each None where it is not known: `own`, its own share; `both`, what the session's own plan leaves of the share of both; `left`, what is left of the
    context up to the mark at which a compact begins; and `short`, what the whole context has beside the cap, everything else and 256 tokens for a result. `sure`: whether the
    context is known, and not assumed."""
    own: Optional[int] = None
    both: Optional[int] = None
    left: Optional[int] = None
    short: Optional[int] = None
    sure: bool = True

    @property
    def full(self) -> Optional[int]:
        return min((each for each in (self.own, self.both, self.left) if each is not None), default=None)


class Given(NamedTuple):
    """What a note is made of (see the module). `others`: of each other plan that is not finished (its number, how many of its tasks are done, how many it has)."""
    plan: dict
    reading: Any
    purpose: str
    tasks: Sequence[int] = ()
    others: Sequence[Tuple[int, int, int]] = ()
    may_change: bool = False
    done_task: Optional[int] = None
    sent: str = AUTOMATIC
    message: str = ''
    rewrites: Optional[int] = None
    run_id: Optional[str] = None


class Note(NamedTuple):
    """A note (see the module). `tokens` is its measured size, or what one in short needs where there is none; `sent` how the document was really sent."""
    content: Optional[str]
    tokens: int
    short: bool = False
    sent: str = AUTOMATIC
    facts: Optional[dict] = None
    rows: Tuple[int, ...] = ()
    sections: Tuple[str, ...] = ()
    named: Tuple[str, ...] = ()
    left: Tuple[str, ...] = ()


def done_alone(number: int) -> str:
    return DONE_TASK_ALONE.format(number)


def _and(said: Sequence[str]) -> str:
    return said[0] if len(said) == 1 else f'{", ".join(said[:-1])} and {said[-1]}'


def _stands_in(words: str, message: str) -> bool:
    """Whether a message has a task's words as they are: to the end of a line, and from the beginning of one or after a colon, as "Do task 5: …" does."""
    at = message.find(words) if words else -1
    while at >= 0:
        before, after = message[:at].rstrip(' \t'), message[at + len(words):].lstrip(' \t')
        if before[-1:] in ('', '\n', ':') and after[:1] in ('', '\n', '\r'):
            return True
        at = message.find(words, at + 1)
    return False


class _Plan(Answer):
    """`project_plans`' answer over a plan that was read already: its calls, its cursors, its names of sections and its lines. It reads no store."""

    def __init__(self, given: Given, most: int):
        self.stores, self.ctx, self.project = None, ToolContext(run_id=given.run_id), {'id': given.plan['project_id']}
        self.most, self.plan, self.reading = most, given.plan, given.reading
        self.version, self.given, self.read, self._news = None, {}, None, {}


class _Rules(NamedTuple):
    """Row 5 as it was made: its text, the tokens it `takes`, the sections it has by their text and those it names as to be read, and whether any is to be read."""
    said: str
    takes: int
    given: List[int]
    named: List[int]
    unread: bool


class _Maker:
    def __init__(self, given: Given, room: Room, measure: Callable[[str], int]):
        self.given, self.room, self.measure = given, room, measure
        self.plan = _Plan(given, (room.own or contexts.UNKNOWN_RESULT) * contexts.RESULT_BYTES_PER_TOKEN)
        self.number, self.sections = self.plan.number, given.reading.sections
        every = {task['number']: task for task in (*given.reading.tasks, *given.reading.out)}
        self.held = [every[number] for number in given.tasks if number in every]
        self.task = self.held[0] if self.held else None
        self.empty = measure('')
        self.margin = measure('word') - self.empty + 1  # by what the measures of parts may fall short of the whole's, for each of them
        self.rows: Dict[int, str] = {}
        self.entries: List[dict] = []
        self.seen: Dict[int, List[dict]] = {}  # the tasks, by the row they stand in
        self.document: Optional[dict] = None
        self.gave: List[int] = []  # the sections whose text is there, by their places
        self.named: List[int] = []
        self.names: List[int] = []  # those the last `shared` named
        self.left: List[str] = []
        self.asked_whole = given.sent == WHOLE and bool(self.sections.text.strip())
        self.find_sections()

    # Measuring.

    def size(self, text: str) -> int:
        return self.measure(text) - self.empty

    def cost(self, text: str) -> int:
        """What a row adds to the note, no less than it does."""
        return self.size(f'\n\n{text}') + self.margin

    def fitted(self, make: Callable[[int], str], room: int, most: int) -> Optional[str]:
        """The longest of what `make` gives for a number of bytes, up to `most`, that takes `room` tokens; None where the shortest takes more."""
        low, high = 16, max(32, room * contexts.RESULT_BYTES_PER_TOKEN)
        found = make(low)
        if self.cost(found) > room:
            return None
        while high < most:  # a measure may count less than a token for so many bytes
            said = make(high)
            if self.cost(said) > room:
                break
            low, found, high = high, said, high * 2
        high = min(high, most)
        while high - low > 8:
            middle = (low + high + 1) // 2
            said = make(middle)
            if self.cost(said) <= room:
                low, found = middle, said
            else:
                high = middle
        said = make(high)
        return said if self.cost(said) <= room else found

    # The sections.

    def find_sections(self) -> None:
        places = {section.start: index for index, section in enumerate(self.plan.all) if section.level}
        self.own: Optional[int] = None
        kept = (self.task or {}).get('section')
        if kept is not None and 'name' in kept:
            section = self.sections.named(kept['name'])
            self.own = places[section.start] if section is not None else None
        self.every: List[int] = []
        self.gone: Dict[str, List[str]] = {GONE: [], LOST: []}
        for each in self.given.plan['marked']:
            state, section = self.sections.find(each)
            if state != FOUND or section is None:
                self.gone[state].append(quoted(each['words'], NAME_BYTES)[0])
            elif places[section.start] not in self.every:
                self.every.append(places[section.start])
        self.inner = [index for index in self.every if self.within(index, self.own)]  # those whose text stands in that of the task's section

    def no_more(self) -> str:
        """What is said of the sections for every agent that are not found in the document."""
        gone, lost = self.gone[GONE], self.gone[LOST]
        said = [f'{_and(gone)}, which held for every agent, {"is" if len(gone) == 1 else "are"} not in the document any more.'] if gone else []
        if lost:
            said.append(f'{_and(lost)}, which held for every agent, can no longer be told from others of {"its name" if len(lost) == 1 else "their names"} in the document.')
        return ' '.join(said)

    def within(self, index: int, outer: Optional[int]) -> bool:
        return outer is not None and self.plan.all[outer].start <= self.plan.all[index].start and self.plan.all[index].end <= self.plan.all[outer].end

    def label(self, index: int, above: bool = False) -> str:
        return self.plan.label(index, NAME_BYTES * (2 if above else 1), above=above)

    def saw(self, start: int, to: int, end: int, index: Optional[int], own: bool = False) -> None:
        """Note what was given of the document, as `project_plans` notes it in its facts."""
        if index is None:
            self.document = {'from': start, 'to': to, 'of': len(self.sections.text)}
            return
        section = self.plan.all[index]
        self.entries.append({'kept': self.sections.keep(section), 'text': self.sections.fingerprint(section), 'own': own, 'at': start, 'from': 0, 'to': to - start, 'of': end - start})

    def piece(self, start: int, to: int) -> str:
        return fenced(_safe(self.sections.text[start:to]), self.number)

    # Row 1.

    def head(self, parts: bool = False) -> str:
        """Row 1 but for its last line; `parts`, that the whole document was asked for and is not sent."""
        given, plan = self.given, self.given.plan
        said = [f'This run is given a plan of this project: {self.plan.name()}{", which is marked finished" if plan["finished_at"] is not None else ""}. {self.stands()}', OUTSIDE, HOLDS]
        if given.purpose == DO_TASK:
            said.append(TASK_WORDS)
        elif given.purpose == REVIEW:
            said.append(f'{REVIEW_WORDS} {FILES if given.may_change else NO_FILE}')
        else:
            said.append(ON_PLAN_WORDS)
            if given.done_task is not None:
                said.append(DONE_TASK.format(given.done_task))
        return '\n'.join([*said, *([NOT_WHOLE] if parts else [])])

    def stands(self) -> str:
        """The document's version, who wrote it, and how the approval stands."""
        version, approved = self.given.reading.version, self.given.plan['approved']
        if version is None:
            return 'It has no document yet.'
        author = next((each['author'] for each in self.given.plan['versions'] if each['version'] == version), 'agent')
        said = f'Version {version} of its document, the newest, was {WROTE[author]}'
        if approved is None:
            return f'{said}; no version is approved by the user yet, which does not stop this run.'
        since = approved['since']
        changes = [f'{since[key]} {words}' for key, words in (('added', 'added'), ('out', 'taken out'), ('reworded', 'reworded'), ('elsewhere', 'given another section')) if since[key]]
        tasks = f'Its tasks changed since that approval: {_and(changes)}.' if changes else 'Its tasks are as they were at that approval.'
        if approved['version'] == version:
            return f'{said}, and approved by the user. {tasks}'
        return f'{said}; version {approved["version"]} was approved by the user and version {version} is not yet, which does not stop this run. {tasks}'

    def last(self, short: bool, left: Sequence[str]) -> str:
        """The last line of row 1: what was left out, and how to read the rest."""
        said = f'{SHORT} ' if short else f'Left out for want of room: {_and(left)}. ' if left else ''
        return f'{said}To read more of the plan: {reading_call(plan=self.number)}'

    # Row 2.

    def tasks(self) -> str:
        task, said = self.task, []
        if task is None:
            return ''
        number, does = task['number'], {DO_TASK: 'does', REVIEW: 'reviews'}.get(self.given.purpose, 'holds')
        gone = ' It was taken out of the plan.' if task['out_at'] is not None else ''
        if _stands_in(task['text'], self.given.message):
            said.append(f'Task {number} is the one in the message.{gone}')
        else:
            said.append(f'Task {number}, which this run {does}, as the plan has it now:{gone}\n{fenced(shown_words(task["text"]), self.number)}')
        self.seen[2] = [{**{key: task[key] for key in ('number', 'revision', 'state')}, 'whole': True}]
        if len(self.held) > 1:
            others = [str(each['number']) for each in self.held[1:]]
            said.append(f'This run holds {"tasks" if len(others) > 1 else "task"} {_and(others)} too.')
        return '\n'.join(said)

    # Row 3.

    def no_section(self) -> str:
        """What is said of a task whose section is not there."""
        kept = (self.task or {}).get('section')
        if kept is None:
            return 'The task has no section of its own.'
        said = quoted(kept['section']['words'], NAME_BYTES)[0]
        if self.given.reading.version is None:
            return f'Its section is {said}, and the plan has no document.'
        why = 'is no longer in the document' if kept['state'] == GONE else 'can no longer be told from others of that name in the document'
        return f'Its section was {said}, which {why}.'

    def section(self, room: int, note: bool = False) -> str:
        """The task's section in `room` tokens, as much of it as fits, by its name and the call at the least. `note`: put down what was given."""
        index = self.own
        if index is None:
            return self.no_section()
        section, named = self.plan.all[index], f'Its section is {self.label(index, above=True)}'
        smaller = self.plan.inside(index) - index - 1
        whole = f'{named}:\n{self.piece(section.start, section.end)}'
        if self.cost(whole) <= room:
            if note:
                self.saw(section.start, section.end, section.end, index)
                self.gave.append(index)
            return whole
        if note:
            self.left.append('the rest of the section')
        then = f'\nIt has {smaller} smaller {"section" if smaller == 1 else "sections"} in it: {self.plan.cursor("h", index, 0, 1)}' if smaller else ''
        own = f'{named}. Its own text, before the smaller ones in it:\n{self.piece(section.start, section.own_end)}{then}'
        if smaller and self.cost(own) <= room:
            if note:
                self.saw(section.start, section.own_end, section.own_end, index, own=True)
            return own
        begun = self.begun(f'{named}. It begins:', 'o', index, section.start, section.own_end, room, then)
        if begun is None:
            return f'{named}. Read it: {reading_call(plan=self.number, section=self.plan.ref(index))}'
        said, to = begun
        if note:
            self.saw(section.start, to, section.own_end, index, own=bool(smaller))
        return said

    def begun(self, title: str, what: str, index: Optional[int], start: int, end: int, room: int, then: str = '') -> Optional[Tuple[str, int]]:
        """The beginning of a text of the document in `room` tokens, with the call that leads on, or `then` where nothing of it is left, and where it ends; None where too little of it
        fits."""
        ends: Dict[str, int] = {}

        def make(most: int) -> str:
            to = _cut(self.sections.text, self.sections.starts, start, end, most)
            tokens = contexts.estimate_tokens(self.sections.text[to:end])
            on = f'\n~{tokens:,} tokens of it are left. For the next page: {self.plan.cursor(what, index, to - start, 2)}' if to < end else then
            said = f'{title}\n{self.piece(start, to)}{on}'
            ends[said] = to
            return said
        said = self.fitted(make, room, size(self.sections.text[start:end]))
        if said is None or ends[said] < end and self.size(self.sections.text[start:ends[said]]) < PAGE_LEAST:
            return None
        return said, ends[said]

    def beginning(self) -> int:
        """The tokens of the least a note in full has of row 3."""
        if self.own is None:
            return self.cost(self.no_section()) if self.task is not None else 0
        section = self.plan.all[self.own]
        heading = self.sections.text[section.start:section.own_end].split('\n', 1)[0]
        text = self.sections.text[section.start:section.own_end]
        room = self.size(heading) + BEGINNING
        most = size(heading) + BEGINNING * contexts.RESULT_BYTES_PER_TOKEN
        while most > 64 and self.size(text.encode('utf-8', 'replace')[:most].decode('utf-8', 'ignore')) > room:
            most = most * 15 // 16
        to = _cut(self.sections.text, self.sections.starts, section.start, section.own_end, most)
        call = self.plan.cursor('o', self.own, to - section.start, 2) if to < section.own_end or self.plan.all[self.own].below else ''
        return min(self.cost(f'Its section is {self.label(self.own, above=True)}. It begins:\n{self.piece(section.start, to)}\n~99,999 tokens of it are left. For the next page: {call}'),
                   self.cost(self.section_whole()))

    def section_needs(self) -> int:
        """The tokens of row 3 with all there is to give of the section."""
        return self.cost(self.section_whole() if self.own is not None else self.no_section()) if self.task is not None else 0

    def section_whole(self) -> str:
        assert self.own is not None
        section = self.plan.all[self.own]
        return f'Its section is {self.label(self.own, above=True)}:\n{self.piece(section.start, section.end)}'

    # Row 4.

    def done_by(self) -> str:
        """By which version the task that is reviewed was done, whether its section changed since, and how its result is read where that is not here."""
        task = self.task
        if task is None:
            return ''
        done, number = task['done'], task['number']
        if task['status'] != DONE or done is None:
            said = f'Task {number} is not marked done.'
        else:
            by = f' by version {done["version"]} of the document' if done['version'] is not None else ''
            section = {SAME: 'Its section is the same since.', CHANGED: 'Its section changed since.', NEVER: 'It had no section then.',
                       LOST: 'Its section can no longer be told from others of its name in the document.'}.get(
                done['section'], 'Its section is not in the document any more.' if done['section'] is not None else '')
            said = f'Task {number} was marked done{by}. {section}'.rstrip()
        return said if task['result'] else f'{said} It has no result.'

    def result(self, whole: bool) -> str:
        task = self.task
        if task is None or not task['result']:
            return ''
        if not whole:
            return f'Read its result: {reading_call(plan=self.number, task=task["number"])}'
        who = 'the user' if task['result']['by'] == 'person' else f'the session that did task {task["number"]}'
        before = ', before the task was changed or opened again' if task['result']['before'] else ''
        return f'Its result, written by {who}{before}:\n{fenced(shown_words(task["result"]["text"]), self.number)}'

    # Row 5.

    def shared(self, given: Sequence[int], above: Sequence[int], names: int, document: bool = False) -> str:
        """The sections for every agent: those `given` by their text, those `above`, in a text that is there already, and the others as to be read, their names in `names` tokens."""
        self.names = []
        every = self.every
        if not every:
            return ''
        read = [index for index in every if index not in given and index not in above]
        said = [f'This run is subject to {len(every)} {"section" if len(every) == 1 else "sections"} of the plan that {"holds" if len(every) == 1 else "hold"} for every agent.']
        for where, which in (('in the document above' if document else 'above', above), ('below', given)):
            if which:
                said.append(f'{_and([self.label(index) for index in which])} {"is" if len(which) == 1 else "are"} {where}.')
        if read:
            said.append(self.to_read(read, names))
        return '\n'.join([' '.join(said), *(self.piece(self.plan.all[index].start, self.plan.all[index].end) for index in given)])

    def to_read(self, read: Sequence[int], names: int) -> str:
        """The sentence on the sections to be read, which are named as far as `names` tokens go."""
        def made(count: int) -> str:
            more = len(read) - count
            if not count:
                return f'Before you begin, read {"it" if more == 1 else "them"}: {reading_call(plan=self.number)} marks {"it" if more == 1 else "them"} in its list of sections.'
            said = [self.label(index) for index in read[:count]]
            call = reading_call(plan=self.number, section=self.plan.ref(read[0]))
            if more:
                return f'Before you begin, read {", ".join(said)} and {more} more, which the list of the sections marks. The first: {call}'
            return f'Before you begin, read {_and(said)}{", each by its name" if count > 1 else ""}: {call}'
        count = 0
        while count < len(read) and self.size(made(count + 1)) <= names:
            count += 1
        self.names = list(read[:count])
        return made(count)

    def rules(self, above: Sequence[int], most: int, names: int) -> _Rules:
        """Row 5 in `most` tokens, as many of the sections as fit by their text; `above` are those that stand in the task's section, which is there whole."""
        given: List[int] = []
        for index in self.every:
            inside = any(self.within(index, other) for other in given)
            if index not in above and not inside and index != self.own and self.cost(self.shared([*given, index], above, names)) <= most:
                given.append(index)
        above = [*above, *(index for index in self.every if index not in above and index not in given and any(self.within(index, other) for other in given))]
        said = self.shared(given, above, names)
        return _Rules(said, self.cost(said) if said else 0, given, list(self.names), len(given) + len(above) < len(self.every))

    # The others.

    def opening(self, room: int, always: bool) -> Optional[str]:
        """Row 7: all of the opening, or for a run that is always to have it its beginning, in half of the room."""
        start, end = self.plan.opening
        if start == end or not self.sections.text[start:end].strip() or any(
                self.plan.all[index].start <= start and end <= self.plan.all[index].own_end for index in self.gave):
            return ''
        whole = f'How its document begins:\n{self.piece(start, end)}'
        if self.cost(whole) <= room:
            self.saw(start, end, end, None)
            return whole
        begun = self.begun('How its document begins, in part:', 'b', None, start, end, room // 2) if always else None
        if begun is None:
            return None
        self.saw(start, begun[1], end, None)
        return begun[0]

    def listed(self, number: int, title: str, tasks: List[dict], row: Callable[[dict], Tuple[str, bool]], room: int) -> Optional[str]:
        """Lines of tasks in `room` tokens, `TASKS_MOST` at most; None where not one fits."""
        lines: List[str] = []
        entries: List[dict] = []

        def made(rows: List[str]) -> str:
            more = len(tasks) - len(rows)
            return '\n'.join([title, *rows, *([f'{more} more: {reading_call(plan=self.number)}'] if more else [])])
        for task in tasks[:TASKS_MOST]:
            line, whole = row(task)
            if self.cost(made([*lines, line])) > room:
                break
            lines.append(line)
            entries.append({**{key: task[key] for key in ('number', 'revision', 'state')}, 'whole': whole})
        if not lines:
            return None
        self.seen[number] = entries
        return made(lines)

    def next_tasks(self, room: int) -> Optional[str]:
        """Row 8."""
        tasks = self.given.reading.tasks
        mine = {task['number'] for task in self.held}
        free = [task for task in tasks if task['status'] != DONE and task['holder'] is None and task['number'] not in mine]
        done = f'{sum(task["status"] == DONE for task in tasks)} of {len(tasks)} tasks are done' if tasks else ''
        if not free:
            said = f'{done}, and none is free.' if tasks else 'The plan has no tasks yet.'
            return said if self.cost(said) <= room else None
        return self.listed(8, f'{done}. The next that are free:', free, lambda task: self.plan._task_row(task, TASK_BYTES), room)

    def at_work(self, room: int) -> Optional[str]:
        """Row 10."""
        tasks = [task for task in self.given.reading.tasks if task['holder'] is not None and task['holder']['run_id'] != self.given.run_id]
        if not tasks:
            return ''

        def row(task: dict) -> Tuple[str, bool]:
            words, whole = quoted(task['text'], TASK_BYTES)
            return f'- {task["number"]} {words}', whole
        return self.listed(10, 'Other sessions are at work on these tasks:', tasks, row, room)

    def contents(self, room: int) -> Optional[str]:
        """Row 9: the list of the sections, those first that the task's own section links to."""
        if not self.plan.all:
            return ''
        places = {section.name: index for index, section in enumerate(self.plan.all) if section.level}
        own = self.sections.own(self.plan.all[self.own]) if self.own is not None else ''
        linked = list(dict.fromkeys(places[link.section] for link in links(own) if link.number == self.number and link.section in places))
        first = [f'The task\'s section links to {"this one" if len(linked) == 1 else "these"}:', *(self.plan.row(index, 0, NAME_BYTES * 2, True) for index in linked)] if linked else []
        before = ''.join(f'{line}\n' for line in first)
        most = room * contexts.RESULT_BYTES_PER_TOKEN - size(before)
        for _try in range(6):
            if most < 120:
                break
            said = before + self.plan.headings(None, most)
            took = self.cost(said)
            if took <= room:
                return said
            most = min(most - 64, most * room // took)
        alone = before.rstrip('\n')
        if not alone or self.cost(alone) > room:
            return None
        self.left.append('the list of its sections')
        return alone

    def other_plans(self, room: int) -> Optional[str]:
        """Row 11."""
        others = self.given.others
        if not others:
            return ''

        def made(count: int) -> str:
            more = len(others) - count
            said = '; '.join(f'plan {number}: {done} of {of}' for number, done, of in others[:count])
            return f'How many tasks of the other plans are done: {said}{f"; and {more} more plans: {reading_call()}" if more else "."}'
        count = len(others)
        while count and (size(made(count)) > OTHERS_BYTES or self.cost(made(count)) > room):
            count -= 1
        return made(count) if count else None

    def is_too_long(self) -> bool:
        return too_long(self.sections.text, self.given.rewrites, plan=self.number)

    # The note.

    def joined(self, last: str) -> str:
        """The rows in their order, the whole document in the place of the task's section."""
        order = sorted(self.rows, key=lambda row: 3 if row == 6 else row)
        return '\n\n'.join([*(self.rows[row] for row in order if self.rows[row]), last])

    def whole_document(self, room: int) -> Optional[str]:
        """Row 6, where it is to be sent and there is room."""
        text, sent = self.sections.text, self.given.sent
        if sent == SECTIONS or not text.strip() or sent == AUTOMATIC and self.given.purpose in (DO_TASK, REVIEW):
            return None
        said = ['Its document, whole:\n' + self.piece(0, len(text))]
        if self.is_too_long():
            said.insert(0, TOO_LONG)
        if self.task is not None:
            said.append(f'The section of task {self.task["number"]} is {self.label(self.own, above=True)}, in the document above.' if self.own is not None else self.no_section())
        said.append(self.shared((), self.every, 0, document=True))
        made = '\n'.join(each for each in said if each)
        if self.cost(made) > room or sent == AUTOMATIC and self.size(text) > (self.room.own if self.room.own is not None else self.room.full or 0) // 2:
            return None
        return made

    def full(self, most: int) -> Optional[Note]:
        review = self.given.purpose == REVIEW
        names = most // 4
        # What is set aside: rows 1 and 2, what is said of the work that is reviewed, and the longest the last line can be.
        for parts in (False, True) if self.asked_whole else (False,):
            self.rows = {1: self.head(parts), 2: self.tasks()}
            last = self.last(False, ['the whole document', 'the rest of the section', 'its result', 'the opening', 'the next tasks', 'the list of its sections',
                                     'what other sessions are at work on', 'the other plans'])
            if review:
                self.rows[4] = '\n'.join(each for each in (self.done_by(), self.result(False)) if each)
            left = most - self.measure(self.joined(last)) - self.margin
            document = None if parts else self.whole_document(left)
            if document is not None:
                break
        everyone = self.shared((), (), names)
        gone = self.no_more()
        least = (self.cost(everyone) if everyone else 0) + (self.cost(gone) if gone else 0)
        warned = document is None and self.is_too_long()  # said whatever room row 9 has, so it is set aside too
        if document is not None:
            self.rows[6] = document
            self.saw(0, len(self.sections.text), 0, None)
            self.gave = [index for index in range(len(self.plan.all)) if index == self.own or index in self.every]
            left -= self.cost(document)
        else:
            left -= self.cost(TOO_LONG) if warned else 0
            if left < least + self.beginning():
                return None
            left -= self.parts(left - (self.cost(gone) if gone else 0), least - (self.cost(gone) if gone else 0), names) + (self.cost(gone) if gone else 0)
            if gone:
                self.rows[5] = '\n'.join(each for each in (self.rows.get(5), gone) if each)
        if review and self.result(True):
            more = self.cost(self.result(True)) - self.cost(self.result(False))
            if more <= left:
                self.rows[4] = f'{self.done_by()}\n{self.result(True)}'
                left -= more
            else:
                self.left.append('its result')
        self.others(left, most, document is not None)
        if warned:
            self.rows[9] = '\n'.join(each for each in (TOO_LONG, self.rows.get(9)) if each)
        return self.note(most, False)

    def parts(self, room: int, least: int, names: int) -> int:
        """Rows 3 and 5 in `room` tokens, by their shares; what they take. `least` is what row 5 takes where it names every section.

        A section for every agent that is the task's own, or stands in it, is above where that is there whole, and is neither given again nor said to be read."""
        share, needs = max(room // 4, least), self.section_needs()
        rules = self.rules(self.inner, max(share, room - needs), names)
        whole = needs + rules.takes <= room
        if not whole:
            rules = self.rules((), share, names)
            again = self.rules(self.inner, room - needs, names) if needs + rules.takes <= room else None  # they leave the room for it after all
            if again is not None and needs + again.takes <= room:
                whole, rules = True, again
        if rules.unread:
            self.left.append('sections for every agent')
        took = rules.takes
        if self.task is not None:
            self.rows[3] = self.section(needs if whole else min(room - took, needs - 1), note=True)
            took += self.cost(self.rows[3])
        self.rows[5], self.named = rules.said, rules.named
        for index in rules.given:
            section = self.plan.all[index]
            self.saw(section.start, section.end, section.end, index)
            self.gave.append(index)
        return took

    def others(self, left: int, most: int, whole: bool) -> None:
        """Rows 7 to 11: those a run of this kind is always to have, then those it has where there is room."""
        on_plan = self.given.purpose not in (DO_TASK, REVIEW)
        makes: Dict[int, Tuple[Callable[[int], Optional[str]], str]] = {
            7: (lambda room: self.opening(room, on_plan), 'the opening'),
            8: (lambda room: self.next_tasks(min(room, most // 4)), 'the next tasks'),
            9: (self.contents, 'the list of its sections'),
            10: (self.at_work, 'what other sessions are at work on'),
            11: (self.other_plans, 'the other plans')}
        order = (7, 8, 9, 10, 11) if on_plan else (9, 7, 10, 11) if self.given.purpose == REVIEW else (9, 10, 7, 11)
        for row in order:
            if whole and row in (7, 9):
                continue
            make, name = makes[row]
            said = make(left)
            if said is None:
                self.left.append(name)
            elif said:
                self.rows[row] = said
                left -= self.cost(said)

    def short(self, most: Optional[int]) -> Note:
        """A note in short where `most` tokens hold one, or the context is not known for certain; else one with no text."""
        self.rows = {1: self.head(self.asked_whole), 2: self.tasks()}
        last = self.last(True, ())
        alone = self.measure(self.joined(last))
        self.rows[5] = self.shared((), (), 0)
        needs = self.measure(self.joined(last))
        fits = most is not None and needs <= most
        if most is not None and not fits and self.room.sure:
            return Note(None, needs, True)
        names = BEGINNING if most is None else max(most // 4, BEGINNING // 4)
        beside = most - alone if most is not None and fits else None  # for rows 3 and 5; None where nothing holds them

        def beside_it(above: Sequence[int]) -> Tuple[_Rules, int]:
            """Row 5 with no section by its text, as far as the names go, and the tokens it leaves for row 3."""
            for each in (names, 0):
                said = self.shared((), above, each)
                if beside is None or self.cost(said) <= beside:
                    break
            rules = _Rules(said, self.cost(said) if said else 0, [], list(self.names), len(above) < len(self.every))
            if most is None:
                return rules, BEGINNING
            # Never more than a note should have: what the context holds beyond that is for the work.
            return rules, min(beside, max(0, (self.room.own if self.room.own is not None else most) - alone)) - rules.takes if beside is not None else 0
        rules, room = beside_it(self.inner)
        needed = self.section_needs()
        if self.inner and needed > room:
            rules, room = beside_it(())
            room = min(room, needed - 1)  # it is said to be read, so it is not there whole
        self.rows[5], self.named, took = rules.said, rules.named, rules.takes
        if rules.unread:
            self.left.append('sections for every agent')
        if self.task is not None:
            said = self.section(room)
            if beside is None or self.cost(said) <= beside - took:
                self.rows[3] = self.section(room, note=True)
                took += self.cost(said)
            else:
                self.left.append('the section')
        if beside is not None and self.is_too_long() and self.cost(TOO_LONG) <= beside - took:
            self.rows[9] = TOO_LONG
        return self.note(most if fits else None, True)

    def note(self, most: Optional[int], short: bool) -> Note:
        def last() -> str:
            return self.last(short, list(dict.fromkeys(self.left)))
        for row in (11, 10, 9, 8, 7):  # where a row took more than it was counted for
            if most is None or row not in self.rows or self.measure(self.joined(last())) <= most:
                continue
            del self.rows[row]
            if row == 9 and not short and self.is_too_long():
                self.rows[row] = TOO_LONG
            self.seen.pop(row, None)
            self.left.append({11: 'the other plans', 10: 'what other sessions are at work on', 9: 'the list of its sections', 8: 'the next tasks', 7: 'the opening'}[row])
            if row == 7:
                self.document = None
        content = self.joined(last())
        sent = WHOLE if self.given.sent == WHOLE and 6 in self.rows else AUTOMATIC if self.given.sent == WHOLE else self.given.sent
        words = [self.plan.all[index].words for index in dict.fromkeys(self.gave)]
        return Note(content, self.measure(content), short, sent, self.facts(), tuple(sorted(row for row, said in self.rows.items() if said)),
                    tuple(words), tuple(self.plan.all[index].words for index in self.named), tuple(dict.fromkeys(self.left)))

    def facts(self) -> dict:
        """What the text gives, in the form of `tools.project_plans`, in `FACTS_MOST` bytes: what does not fit is no look."""
        made: dict = {'plan': self.given.plan['id'], 'project': self.given.plan['project_id']}
        if self.given.reading.version is not None:
            made['version'] = self.given.reading.version
        if self.document is not None:
            made['document'] = self.document
        for key, entries in (('tasks', [each for row in sorted(self.seen) for each in self.seen[row]]), ('sections', self.entries)):
            for each in entries:
                more = {**made, key: [*made.get(key, ()), each]}
                if size(json.dumps(more, ensure_ascii=False)) <= FACTS_MOST:
                    made = more
        return made


def make(given: Given, room: Room, measure: Callable[[str], int]) -> Note:
    """The note of a plan for this run and this room (see the module). The same input gives the same text."""
    if room.full is not None:
        found = _Maker(given, room, measure).full(room.full)
        if found is not None:
            return found
    return _Maker(given, room, measure).short(room.short)


__all__ = ['BEGINNING', 'DONE_TASK', 'DONE_TASK_ALONE', 'Given', 'NOT_WHOLE', 'Note', 'Room', 'WROTE', 'done_alone', 'make']
