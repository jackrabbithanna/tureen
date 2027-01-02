"""The note by which a run that works on a project's plan is given it as it begins, and again once its work was summarised (step 25, WP-467): its text, put together from what was read of the
plan, for the room there is. Pure: no store, no engine, no settings and no clock. Who reads the stores, reckons the room, keeps the note and sends it is `agent.loop`.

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

1. the plan, whether it was made of this session's own, its version, who wrote it, whether it is approved and whether its tasks changed since; what the run is to do; and last in the note what was left out and how to read the rest.
2. the task, whole, or its number where the message has its words.
3. the task's section: whole, else its own text, else the beginning of that with the call that leads on; and where the note has no list of the sections, which of them it links to.
4. of a task that is reviewed: by which version it was done, whether its section changed since, and its result.
5. the sections for every agent, and by name those to be read for which there is no room.
6. the whole document, in the place of 3, 5, 7 and 9.
7. the opening. 8. the next tasks that are not done. 9. that the document is too long to rewrite, where it is, and the list of the sections. 10. what other sessions are at work on.
11. how many tasks of each other plan are done.
12. after 2, where the document has another version than the last note spoke of: which sections changed since, are new or were taken out.

Of what rows 1 and 2 leave, and the words that the document is too long, three quarters are for row 3 and a quarter for row 5; what one does not need the other may take. Then come the
others, those that a run of this kind is always to have before those it has where there is room.

**A later note** (`beside`) stands beside earlier ones in the request, and goes by what is there (`Standing`): earlier notes, reads, and what the agent wrote. It is worked out from what a
first note would have now, were the room of the earlier ones free, each section by its **own text**, up to the next heading, in any version whose text of it is the same:

- **Where half of that by its tokens, or more, is not there,** or what is not there is of a document with no sections, it has all a first note has.
- **Else** rows 1, 2, 4, 8, 10, 11 and 12 as a first one, and in the place of 3, 6, 7 and 9 that what was given holds and where the task's section is, with what is missing by its text
  where that takes at most half of the room, else by its names and the call. Row 5 says of each section for every agent whether it stands above, is in this note or is to be read.
- **None** where it would be in short beside them, where nothing would say how the tasks stand or what changed, or where all together would take more than twice a note's own share: the earlier
  ones are then left out. Where no figure is known, each is in short and only the last holds.

What a first note would only name, or would leave out for want of room, is not missing.

**What a plan holds is an outside party's text,** quoted or fenced as `tools.project_plans` does it, by its own functions: the calls, the cursors and the names of sections here are that tool's.

Words a model reads are English and not translated."""
import json
import sys
from bisect import bisect_left
from functools import cached_property
from typing import Any, Callable, Dict, Iterable, List, NamedTuple, Optional, Sequence, Tuple

from ..plan_sections import FOUND, GONE, LOST, Section, Sections, links
from ..project_store import DO_TASK, REVIEW, SECTIONS, WHOLE
from ..project_store import AUTOMATIC
from ..project_task_store import CHANGED, COPIED, DONE, NEVER, SAME
from ..tools.plan_looks import ALL, PlanLooks, _joined
from ..tools.plan_rewrite import TOO_LONG, too_long
from ..tools.plan_sight import Sight
from ..tools.project_plans import FACTS_MOST, OUTSIDE, Answer, _cut, _safe, fenced, quoted, reading_call, shown_words, size
from ..tools.types import UPDATE_PROJECT_TASKS, ToolContext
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
# How the last line names what is left out.
REST_LEFT, EVERY_LEFT, AT_WORK_LEFT, CHANGES_LEFT = 'the rest of the section', 'sections for every agent', 'what other sessions are at work on', 'what changed in the document'
# How many sections that changed since the last note are named, and how many of those the task's section links to where there is no list of them.
CHANGES_MOST, LINKS_MOST = 20, 12

WROTE = {'agent': 'written by sessions of this project', 'person': 'written by the user', 'copied': "copied from a session's plan", 'file': 'brought in from a file'}
# model-updates: plan-note
# What the note says of itself: of a first one, one that goes by text given above, and one made anew in a run's middle.
HOLDS = 'This note says how the plan stood as this run began. It takes the place of what was said of the plan before.'
HOLDS_LATER = ('This note says how the plan stood as this run began. What it says of the tasks, the approval and the work of this run takes the place of what was said of them '
               'before.')
HOLDS_AGAIN = "This note says how the plan stood when this run's earlier work was summarised. It takes the place of what was said of the plan before."
# What the first note that a session's agent is given of a plan says where that was made of the session's own (**Make Project Plan**), and no note after it: nothing else tells the agent.
BEGAN_HERE = "It began as this session's own plan, which stays as it was. Neither follows the other's later changes."
# What a later note says of the document, where nothing of what the run is to have is missing above, or only parts of it are there.
STILL_HOLDS = 'Version {0} of the document, which you were given above, still holds.'
STILL_PARTS = 'Version {0} of the document, of which you were given parts above, still holds.'
STILL_BUT = 'What you were given of the document above still holds, but for what was changed or taken out since.'
NOT_GIVEN = 'Nothing of version {0} of the document was given above.'
NEW_TEXT = 'This of the document was not given to you before, or was changed since:'
NEW_NAMES = 'Not given to you before, or changed since: {0}. Read what you need of it: {1}'
# What the run is to do, by what it is for.
ON_PLAN_WORDS = ('This run works on the plan. Do what the user asks. Where that is to go on with the plan, take a free task, do it as its section says, and mark it done with a result '
                 'once it is checked.')
TASK_WORDS = ('This run does one task of the plan. Do the task you hold, as its section says. Once it is checked, mark it done, with a short result: what was done, what came out otherwise '
              'than planned, and what the next one should know. Take no other task.')
MARKING = 'The call that marks it: {0}'
# How the beginning of a text of the document is followed; of the task's own section in words that a small model does not pass over, and of one that has more than what is given of it.
GOES_ON = '~{0} tokens of it are left. For the next page: {1}'
SECTION_BEGINS, SECTION_GOES_ON = 'This is the beginning of it:', 'That is not all of the section: ~{0} tokens more follow. Before you begin, read them: {1}'
SECTION_HAS_MORE = 'That is not all of the section. Before you begin, read the rest: {0}'
# Where the task's section leads, in a note that has no list of the sections, which says it else.
REFERS = "The task's section refers to {0}. Before you begin, read what it refers to: {1}"
# In the place of the order to do a task that is done by now: marked so by this run, or by another or the user.
THIS_RUN_DID, IS_DONE = 'This run has marked task {0} done.', 'Task {0}, which this run was to do, is marked done by now.'
WHAT_IS_LEFT = 'What is left to do is what the message asks for. Take no other task.'
REVIEW_WORDS = ('This run reviews one task of the plan. Look at what was done for it, by its section and its result. Say what is right and what is missing, and change nothing you review. You '
                'may add tasks for what you find. Take no task and mark none.')
NO_FILE, FILES = 'This run changes no file.', 'The user lets this run change files.'
DONE_TASK = 'Task {0}, which this session worked on, is marked done. This run works on the plan as a whole and holds no task.'
# The same for a run that is told nothing of the plan, as Project Plans is off: no name and no text of it.
DONE_TASK_ALONE = 'Task {0} of a plan of this project, which this session worked on, is marked done. This run holds no task.'
NOT_WHOLE = 'The user chose to send the whole document. It is longer than the room there is, so you are given parts of it.'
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
    """What a note is made of (see the module). `others`: of each other plan that is not finished (its number, how many of its tasks are done, how many it has). `again`: it is made anew in
    the run's middle, after a summary. `before`: the version of the document the last note spoke of, and its text, None where it is no longer kept. `began_here`: the plan
    was made of this session's own, which its agent is not told of yet (`was_made_of`)."""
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
    again: bool = False
    before: Optional[Tuple[int, Optional[str]]] = None
    began_here: bool = False


class Standing(NamedTuple):
    """What of the plan stands in the request already, in earlier notes, reads and what the agent wrote: its `looks`, the `texts` of the older versions they speak of, each piece of them with
    what it came from (`gave`), and the `tokens` the earlier notes take."""
    looks: PlanLooks
    texts: Dict[int, Optional[str]]
    gave: Sequence[Tuple[dict, str]]
    tokens: int


class Note(NamedTuple):
    """A note (see the module). `tokens` is its measured size, or what one in short needs where there is none; `sent` how the document was really sent; `whole`, that it has all a first one
    has, and else what it `rests` on, by what that came from; `task_section`, the hash of the task's section as it is now, None for none; `every`, of the sections for every agent the names
    of those `given`, here or in what it rests on, and of those `named` as to be read, and how many `more` are neither."""
    content: Optional[str]
    tokens: int
    short: bool = False
    sent: str = AUTOMATIC
    facts: Optional[dict] = None
    rows: Tuple[int, ...] = ()
    sections: Tuple[str, ...] = ()
    named: Tuple[str, ...] = ()
    left: Tuple[str, ...] = ()
    whole: bool = True
    rests: Tuple[str, ...] = ()
    task_section: Optional[str] = None
    every: Optional[dict] = None


def was_made_of(given: Given, session_id: Optional[str]) -> bool:
    """Whether the plan was made of that session's own (`ProjectPlanDatabase.copy`): by the first version of its document as long as that is kept, or by a task that came of a step and that
    nobody has changed or marked since."""
    made = [(each['author'], each['session_id']) for each in given.plan['versions'] if each['version'] == 1]
    return session_id is not None and (COPIED, session_id) in [*made, *((task[key]['by'], task[key]['session_id']) for task in (*given.reading.tasks, *given.reading.out) for key in ('marked', 'changed'))]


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


def _differences(was: Sections, now: Sections) -> Tuple[List[int], List[int], List[Section]]:
    """What became of the sections of a document, each by its own text: (the places of those that changed, those of the new ones, the sections taken out). One is found again by its words and
    the headings above it, or, where it was moved, by its words alone; of several alike those with the same text belong together, then the others in their order."""
    old, new, changed = list(range(len(was.all))), list(range(len(now.all))), []

    def kinds(sections: Sections, places: Iterable[int], above: bool) -> Dict[Any, List[int]]:
        made: Dict[Any, List[int]] = {}
        for index in places:
            section = sections.all[index]
            made.setdefault((section.level > 0, section.words, section.above if above else None), []).append(index)
        return made
    for above in (True, False):
        before, after, gone, come = kinds(was, old, above), kinds(now, new, above), set(), set()
        for kind, places in after.items():
            there = before.get(kind, [])
            if not above and (len(places), len(there)) != (1, 1):
                continue
            texts: Dict[str, List[int]] = {}
            for index in reversed(there):  # the first of them is then taken from the end
                texts.setdefault(was.own(was.all[index]).rstrip(), []).append(index)
            for index in places:
                same = texts.get(now.own(now.all[index]).rstrip())
                if same:
                    gone.add(same.pop())
                    come.add(index)
            for one, other in zip([index for index in there if index not in gone], [index for index in places if index not in come]):
                gone.add(one)
                come.add(other)
                changed.append(other)
        old, new = [index for index in old if index not in gone], [index for index in new if index not in come]
    return sorted(changed), new, [was.all[index] for index in old]


class _Plan(Answer):
    """`project_plans`' answer over a plan that was read already: its calls, its cursors, its names of sections and its lines. It reads no store."""

    def __init__(self, given: Given, most: int):
        self.stores, self.ctx, self.project = None, ToolContext(run_id=given.run_id), {'id': given.plan['project_id']}
        self.most, self.plan, self.reading = most, given.plan, given.reading
        self.version, self.given, self.read, self._news = None, {}, None, {}


class _Rules(NamedTuple):
    """Row 5 as it was made: its text, the tokens it `takes`, the sections it has by their text, those that stand `above` or `within` the text of one it has, those it names as to be read
    in `names` tokens, and all that are to be read."""
    said: str
    takes: int
    given: List[int]
    above: List[int]
    within: List[int]
    named: List[int]
    names: int
    unread: List[int]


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
        self.later = False  # it goes by what stands in the request already
        self.standing: Optional['_Above'] = None  # and that
        self.as_whole = False  # a later one, with which all of the document is there
        self.alone = False  # row 3 has the text of the task's section itself, or the beginning of it
        self.rule: Optional[_Rules] = None  # row 5 as it stands in the note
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
        places = self.places
        self.own = self.own_of(self.task)
        self.every: List[int] = []
        self.gone: Dict[str, List[str]] = {GONE: [], LOST: []}
        for each in self.given.plan['marked']:
            state, section = self.sections.find(each)
            if state != FOUND or section is None:
                self.gone[state].append(quoted(each['words'], NAME_BYTES)[0])
            elif places[section.start] not in self.every:
                self.every.append(places[section.start])
        self.inner = [index for index in self.every if self.within(index, self.own)]  # those whose text stands in that of the task's section
        self.holders = [index for index in self.every if self.own is not None and index != self.own and self.within(self.own, index)]  # and those in whose text that stands

    @cached_property
    def places(self) -> Dict[int, int]:
        """The places of the sections by where they begin."""
        return {section.start: index for index, section in enumerate(self.plan.all) if section.level}

    def own_of(self, task: Optional[dict]) -> Optional[int]:
        """The place of a task's section; None for none, and for one that is not in the document."""
        kept = (task or {}).get('section')
        section = self.sections.named(kept['name']) if kept is not None and 'name' in kept else None
        return None if section is None else self.places[section.start]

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
        began = f' {BEGAN_HERE}' if given.began_here else ''
        said = [f'This run is given a plan of this project: {self.plan.name()}{", which is marked finished" if plan["finished_at"] is not None else ""}.{began} {self.stands()}', OUTSIDE,
                HOLDS_AGAIN if given.again else HOLDS_LATER if self.later else HOLDS]
        if given.purpose == DO_TASK:
            said.append(TASK_WORDS if self.task is None else self.is_done(self.task) if self.task['status'] == DONE else
                        f'{TASK_WORDS} {self.marking(self.task)}' if self.task['out_at'] is None else TASK_WORDS)
        elif given.purpose == REVIEW:
            said.append(f'{REVIEW_WORDS} {FILES if given.may_change else NO_FILE}')
        else:
            said.append(ON_PLAN_WORDS)
            if given.done_task is not None:
                said.append(DONE_TASK.format(given.done_task))
        return '\n'.join([*said, *([NOT_WHOLE] if parts else [])])

    def marking(self, task: dict) -> str:
        """The call that marks the task, written out: a small model that is only told to mark it often does not."""
        changes = {'plan': self.number, 'changes': [{'task': task['number'], 'status': 'done', 'result': '…'}]}
        return MARKING.format(f'{UPDATE_PROJECT_TASKS} {json.dumps(changes, ensure_ascii=False)}')

    def is_done(self, task: dict) -> str:
        """What is said in the place of the order to do a task that is done by now, as where the note is made anew once the run has marked it."""
        mine = self.given.run_id is not None and (task.get('marked') or {}).get('run_id') == self.given.run_id
        return f'{(THIS_RUN_DID if mine else IS_DONE).format(task["number"])} {WHAT_IS_LEFT}'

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
            self.left.append(REST_LEFT)
        then = f'\nIt has {smaller} smaller {"section" if smaller == 1 else "sections"} in it: {self.plan.cursor("h", index, 0, 1)}' if smaller else ''
        own = f'{named}. Its own text, before the smaller ones in it:\n{self.piece(section.start, section.own_end)}{then}'
        if smaller and self.cost(own) <= room:
            if note:
                self.saw(section.start, section.own_end, section.own_end, index, own=True)
            return own
        begun = self.begun(f'{named}. {SECTION_BEGINS}', 'o', index, section.start, section.own_end, room, then, SECTION_GOES_ON)
        if begun is None:
            return f'{named}. Read it: {reading_call(plan=self.number, section=self.plan.ref(index))}'
        said, to = begun
        if note:
            self.saw(section.start, to, section.own_end, index, own=bool(smaller))
        return said

    def begun(self, title: str, what: str, index: Optional[int], start: int, end: int, room: int, then: str = '', left: str = GOES_ON) -> Optional[Tuple[str, int]]:
        """The beginning of a text of the document in `room` tokens, with the call that leads on (`left`), or `then` where nothing of it is left, and where it ends; None where too little of
        it fits."""
        ends: Dict[str, int] = {}

        def make(most: int) -> str:
            to = _cut(self.sections.text, self.sections.starts, start, end, most)
            on = f'\n{self.goes(what, index, start, to, end, left)}' if to < end else then
            said = f'{title}\n{self.piece(start, to)}{on}'
            ends[said] = to
            return said
        said = self.fitted(make, room, size(self.sections.text[start:end]))
        if said is None or ends[said] < end and self.size(self.sections.text[start:ends[said]]) < PAGE_LEAST:
            return None
        return said, ends[said]

    def goes(self, what: str, index: Optional[int], start: int, to: int, end: int, left: str) -> str:
        """That a text which was given from `start` to `to` goes on to `end`, with the call for that."""
        return left.format(f'{contexts.estimate_tokens(self.sections.text[to:end]):,}', self.plan.cursor(what, index, to - start, 2))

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
        return min(self.cost(f'Its section is {self.label(self.own, above=True)}. {SECTION_BEGINS}\n{self.piece(section.start, to)}\n{SECTION_GOES_ON.format("99,999", call)}'),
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

    def shared(self, given: Sequence[int], above: Sequence[int], names: int, document: bool = False, within: Sequence[int] = (), pieces: Sequence[int] = ()) -> str:
        """The sections for every agent: those `given` by their text, those `within` the text of one of these, those `above`, in a text that is there already, those that are there in `pieces`,
        and the others as to be read, their names in `names` tokens."""
        below = [index for index in self.every if index in given or index in within]
        said = self.subject([('in the document above' if document else 'above', above), ('below', below), ('in this note, in more than one piece', pieces)],
                            [index for index in self.every if index not in (*below, *above, *pieces)], names)
        return '\n'.join([said, *(self.piece(self.plan.all[index].start, self.plan.all[index].end) for index in given)]) if said else ''

    def subject(self, where: Sequence[Tuple[str, Sequence[int]]], read: Sequence[int], names: int) -> str:
        """That there are sections for every agent, which of them stands where, and which are to be `read`."""
        self.names = []
        every = self.every
        if not every:
            return ''
        said = [f'This run is subject to {len(every)} {"section" if len(every) == 1 else "sections"} of the plan that {"holds" if len(every) == 1 else "hold"} for every agent.']
        said += [f'{_and([self.label(index) for index in which])} {"is" if len(which) == 1 else "are"} {place}.' for place, which in where if which]
        if read:
            said.append(self.to_read(read, names))
        return ' '.join(said)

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

    def rules(self, above: Sequence[int], most: int, names: int, without: Sequence[int] = (), first: Sequence[int] = ()) -> _Rules:
        """Row 5 in `most` tokens, as many of the sections as fit by their text beside the `first`, but for those `without`; `above` are those that stand in the task's section, which is there
        whole."""
        given = list(first)
        for index in self.every:
            if index in (*above, *without, self.own) or any(self.within(index, other) for other in given):
                continue
            wider = [*(other for other in given if not self.within(other, index)), index]
            if self.cost(self.shared(wider, above, names, within=self.nested(wider, above))) <= most:
                given = wider
        return self.ruled(given, above, names)

    def nested(self, given: Sequence[int], above: Sequence[int]) -> List[int]:
        return [index for index in self.every if index not in above and index not in given and any(self.within(index, other) for other in given)]

    def ruled(self, given: List[int], above: Sequence[int], names: int) -> _Rules:
        within = self.nested(given, above)
        said = self.shared(given, above, names, within=within)
        unread = [index for index in self.every if index not in (*given, *above, *within)]
        return _Rules(said, self.cost(said) if said else 0, given, list(above), within, list(self.names), names, unread)

    def in_pieces(self, most: Optional[int], last: Callable[[], str]) -> None:
        """Where all the text of a section stands in the note by now in more than one piece, as the task's own beside a smaller one that is for every agent: say so, and not that it is to
        be read or that the rest is left out."""
        rule, version, plan_id = self.rule, self.given.reading.version, self.given.plan['id']
        if rule is None or version is None or not self.entries:
            return
        looks = PlanLooks([{'plan': plan_id, 'version': version, 'document': self.document, 'sections': self.entries}])

        def there(index: int) -> bool:
            return looks.part(plan_id, version, self.sections.text, self.plan.all[index].start, self.plan.all[index].end) == ALL
        was, pieces = (self.rows.get(5, ''), self.named, self.left), [index for index in rule.unread if there(index)]
        if REST_LEFT in self.left and self.own is not None and there(self.own):
            self.left = [name for name in self.left if name != REST_LEFT]
        if pieces:
            self.rows[5] = was[0].replace(rule.said, self.shared(rule.given, rule.above, rule.names, within=rule.within, pieces=pieces), 1)
            self.named = list(self.names)
            self.left = [name for name in self.left if name != EVERY_LEFT or len(pieces) < len(rule.unread)]
        if most is not None and self.measure(self.joined(last())) > most:
            self.rows[5], self.named, self.left = was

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

    @property
    def changed(self) -> bool:
        """Whether the document has another version than the last note spoke of."""
        before, version = self.given.before, self.given.reading.version
        return before is not None and version is not None and before[0] != version

    @cached_property
    def differences(self) -> Tuple[List[int], List[int], List[Section]]:
        """`_differences` since the last note, taken apart once for a note and the one it is worked out from."""
        return _differences(Sections((self.given.before or (0, None))[1] or ''), self.sections)

    def changes(self, room: int) -> Optional[str]:
        """Row 12."""
        before, version = self.given.before, self.given.reading.version
        if before is None or not self.changed:
            return ''
        said = f'Version {version} of the document is newer than version {before[0]}, of which you were told before.'
        if before[1] is None:
            said = f'{said} That one is no longer kept, so what changed since is not known.'
            return said if self.cost(said) <= room else None
        changed, new, out = self.differences
        kinds = [(words, labels) for words, labels in (
            ('Changed since', [self.label(index) for index in changed[:CHANGES_MOST]] + [''] * (len(changed) - CHANGES_MOST)),
            ('New', [self.label(index) for index in new[:CHANGES_MOST]] + [''] * (len(new) - CHANGES_MOST)),
            ('Taken out', [quoted(each.words, NAME_BYTES)[0] if each.level else 'the text before the first heading' for each in out[:CHANGES_MOST]] + [''] * (len(out) - CHANGES_MOST)))
            if labels]

        def made(most: int) -> str:
            lines = [said] if kinds else [f'{said} No section of it changed since.']
            for words, labels in kinds:
                shown = labels[:most]
                more, most = len(labels) - len(shown), most - len(shown)
                lines.append(f'{words}: {_and(shown)}.' if not more else f'{words}: {", ".join(shown)} and {more} more.' if shown else
                             f'{words}: {more} {"section" if more == 1 else "sections"}.')
            return ' '.join(lines)
        most = min(CHANGES_MOST, sum(len(labels) for _words, labels in kinds))
        while most and self.cost(made(most)) > room:
            most -= 1
        return made(most) if self.cost(made(most)) <= room else None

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
        """The rows in their order, the whole document in the place of the task's section, and what changed in it before that."""
        order = sorted(self.rows, key=lambda row: {6: 3, 12: 2.5}.get(row, row))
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
        names = most // 4
        # What is set aside: rows 1 and 2, what is said of the work that is reviewed, and the longest the last line can be.
        for parts in (False, True) if self.asked_whole else (False,):
            self.rows = {1: self.head(parts), 2: self.tasks()}
            left = self.set_aside(most, ['the whole document', REST_LEFT, 'its result', 'the opening', 'the next tasks', 'the list of its sections',
                                         AT_WORK_LEFT, 'the other plans'])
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
        left -= self.whole_result(left)
        left -= self.told_changes(min(left, names))
        self.others(left, most, document is not None)
        if warned:
            self.rows[9] = '\n'.join(each for each in (TOO_LONG, self.rows.get(9)) if each)
        return self.note(most, False)

    def set_aside(self, most: int, longest: Sequence[str]) -> int:
        """What rows 1 and 2, what is said of the work that is reviewed, and the `longest` the last line can be leave of `most` tokens."""
        longest = [*longest, *([CHANGES_LEFT] if self.changed else [])]
        if self.given.purpose == REVIEW:
            self.rows[4] = '\n'.join(each for each in (self.done_by(), self.result(False)) if each)
        return most - self.measure(self.joined(self.last(False, longest))) - self.margin

    def whole_result(self, room: int) -> int:
        """The result of the work that is reviewed by its text, where there is `room` for that; the tokens it takes more."""
        if self.given.purpose != REVIEW or not self.result(True):
            return 0
        more = self.cost(self.result(True)) - self.cost(self.result(False))
        if more > room:
            self.left.append('its result')
            return 0
        self.rows[4] = f'{self.done_by()}\n{self.result(True)}'
        return more

    def told_changes(self, room: int) -> int:
        """Row 12 in `room` tokens; what it takes."""
        said = self.changes(room)
        if not said:
            self.left += [CHANGES_LEFT] if said is None else []
            return 0
        self.rows[12] = said
        return self.cost(said)

    def parts(self, room: int, least: int, names: int) -> int:
        """Rows 3 and 5 in `room` tokens, by their shares; what they take. `least` is what row 5 takes where it names every section.

        A section for every agent that is the task's own, or stands in it, is above where that is there whole, and is neither given again nor said to be read."""
        share, needs = max(room // 4, least), self.section_needs()
        rules = self.within_rules(room, names) if self.holders else None
        self.alone = rules is None
        if rules is None:
            rules = self.rules(self.inner, max(share, room - needs), names, self.holders)
            whole = needs + rules.takes <= room
            if not whole:
                rules = self.rules((), share, names, self.holders)
                again = self.rules(self.inner, room - needs, names, self.holders) if needs + rules.takes <= room else None  # they leave the room for it after all
                if again is not None and needs + again.takes <= room:
                    whole, rules = True, again
            took = rules.takes
            if self.task is not None:
                self.rows[3] = self.section(needs if whole else min(room - took, needs - 1), note=True)
                took += self.cost(self.rows[3])
        else:
            assert self.own is not None
            self.rows[3] = self.in_rule(rules.given)
            self.gave.append(self.own)
            took = rules.takes + self.cost(self.rows[3])
        if rules.unread:
            self.left.append(EVERY_LEFT)
        self.rows[5], self.named, self.rule = rules.said, rules.named, rules
        for index in rules.given:
            section = self.plan.all[index]
            self.saw(section.start, section.end, section.end, index)
            self.gave.append(index)
        return took

    def in_rule(self, given: Sequence[int]) -> str:
        """Row 3 where the task's section stands in the text of one for every agent that row 5 has: where it is."""
        assert self.own is not None
        outer = next(index for index in given if index in self.holders)
        return f'Its section is {self.label(self.own, above=True)}, in the text below of {self.label(outer)}.'

    def within_rules(self, room: int, names: int) -> Optional[_Rules]:
        """Row 5 with a section for every agent that holds the task's own by its text, in the room of both rows, so that no text stands there twice; None where none fits."""
        pointer = max(self.cost(self.in_rule([index])) for index in self.holders)
        for holder in sorted(self.holders, key=lambda index: self.plan.all[index].start):  # the largest first
            found = self.rules((), room - pointer, names, [index for index in self.holders if index != holder], [holder])
            if found.takes <= room - pointer:
                return found
        return None

    def others(self, left: int, most: int, whole: bool) -> None:
        """Rows 7 to 11: those a run of this kind is always to have, then those it has where there is room."""
        on_plan = self.given.purpose not in (DO_TASK, REVIEW)
        makes: Dict[int, Tuple[Callable[[int], Optional[str]], str]] = {
            7: (lambda room: self.opening(room, on_plan), 'the opening'),
            8: (lambda room: self.next_tasks(min(room, most // 4)), 'the next tasks'),
            9: (self.contents, 'the list of its sections'),
            10: (self.at_work, AT_WORK_LEFT),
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

    # A later note.

    def extents(self) -> Dict[int, int]:
        """Of each section whose own text the note has, or the beginning of it, by its place: to where."""
        spans = [(each['at'] + each['from'], each['at'] + each['to']) for each in self.entries]
        spans += [(self.document['from'], self.document['to'])] if self.document is not None else []
        made: Dict[int, int] = {}
        for start, to in spans:
            for index in range(bisect_left(self.plan.begins, start), len(self.plan.all)):
                section = self.plan.all[index]
                if section.start >= to:
                    break
                made[index] = max(made.get(index, 0), min(to, section.own_end))
        return made

    def followed(self, most: int, first: '_Maker', above: '_Above') -> Optional[Note]:
        """A note beside earlier ones, in `most` tokens: rows 1, 2, 4, 8, 10, 11 and 12 as in a `first` one, what that would have and is missing in the request, by its text where that takes at
        most half of the room, else by its names, and of the sections for every agent where each is. None where there is no room for it, nor for what an earlier note says otherwise by now: how
        the tasks stand, and what changed in the document."""
        self.later, self.standing, names = True, above, most // 4
        brief = self.room.full is None  # no figure is known: as a first one then, it is short
        self.rows = {1: self.head(self.asked_whole and 6 not in first.rows), 2: self.tasks()}
        left = self.set_aside(most, ['its result', EVERY_LEFT, 'the next tasks', AT_WORK_LEFT, 'the other plans'])
        gone = self.no_more()
        ways = [(texts, each) for texts in (True, False) for each in (names, 0) if not texts or above.tokens <= most // 2]
        for texts, each in ways if above.missing else [(True, names), (True, 0)]:
            self.entries, self.document, self.gave, self.named = [], None, [], []
            self.rows[3] = self.goes_on(first, above, texts, each)
            named, self.named = self.named, []
            self.rows[5] = '\n'.join(said for said in (self.where(above, each), gone) if said)
            took = sum(self.cost(self.rows[row]) for row in (3, 5) if self.rows[row])
            if took <= left:
                self.named += [index for index in named if index not in self.named]
                break
        else:
            return None
        self.as_whole = 6 in first.rows and (texts or not above.missing)
        left -= took
        if self.changed:
            self.differences = first.differences
        left -= self.told_changes(min(left, names))
        if not brief:
            left -= self.whole_result(left)
            self.others(left, most, True)
        made = self.note(most, brief)._replace(whole=False, rests=above.rests())
        return made if brief or not ({8, 12} & {row for row, said in first.rows.items() if said}) - set(made.rows) else None

    def goes_on(self, first: '_Maker', above: '_Above', texts: bool, names: int) -> str:
        """Row 3 of a later note: that what was given of the document holds, where the task's section is, and what is missing, by its texts or by its names in `names` tokens."""
        version = self.given.reading.version
        if version is None:
            return self.no_section() if self.task is not None else ''
        same = self.given.before is not None and self.given.before[0] == version
        said = [(STILL_HOLDS if above.all else STILL_PARTS if same else STILL_BUT).format(version) if above.any else NOT_GIVEN.format(version)]
        missing = dict(above.missing)
        inner = range(self.own, self.plan.inside(self.own)) if self.own is not None else range(0)
        if self.task is not None:
            said.append(self.section_on(first, above, missing, inner, texts))
        rest = {index: to for index, to in missing.items() if index not in inner}
        opening = [index for index in rest if self.plan.all[index].start < self.plan.opening[1]]
        begins = [index for index in first.extents() if self.plan.all[index].start < self.plan.opening[1]] if opening else []
        if texts and opening and 7 in first.rows and (len(opening) == len(begins) or any(rest[index] < self.plan.all[index].own_end for index in opening)):  # as a first one has it
            said.append(first.rows[7])
            self.document = first.document
            rest = {index: to for index, to in rest.items() if index not in opening}
        if texts and rest:
            said.append('\n'.join([NEW_TEXT, *self.texts(rest)]))
        elif rest:
            listed = [index for index in rest if not any(self.within(index, other) for other in self.every)]  # row 5 says of those
            if listed:
                said.append(self.new_names(listed, names))
        return '\n'.join(said)

    def section_on(self, first: '_Maker', above: '_Above', missing: Dict[int, int], inner: Sequence[int], texts: bool) -> str:
        """Where the task's section is, with what of it is missing by its text where that is given."""
        if self.own is None:
            return self.no_section()
        named, mine = f'Its section is {self.label(self.own, above=True)}', {index: missing[index] for index in inner if index in missing}
        call = reading_call(plan=self.number, section=self.plan.ref(self.own))
        if all(index in above.here for index in inner):
            return f'{named}, which you were given above.'
        section, had = self.plan.all[self.own], {index: to for index, to in first.extents().items() if index in inner}
        more = SECTION_HAS_MORE.format(call)
        if had and not mine:
            to = section.own_end if self.own in above.here else had.get(self.own, section.own_end)
            return f'{named}, of which you were given the beginning above. {self.goes("o", self.own, section.start, to, section.own_end, SECTION_GOES_ON)}' if to < section.own_end else \
                f'{named}, of which you were given a part above. {more}'
        if not mine or not texts:
            return f'{named}. Read it: {call}'
        alone = [each for each in first.entries if each['at'] == section.start] if first.alone else []
        end = alone[0]['at'] + alone[0]['to'] if alone else 0
        # As a first note has it, with the call that leads on: where nothing of it stands above, and always where its own text is there only in part.
        if self.own in mine and alone and (mine[self.own] < section.own_end or len(mine) == len(had) and all(self.plan.all[index].start < end for index in mine)):
            self.entries += alone
            self.gave += [self.own] if mine[self.own] == section.own_end else []
            rest = {index: to for index, to in mine.items() if self.plan.all[index].start >= end}
            return '\n'.join([first.rows[3], *([NEW_TEXT, *self.texts(rest)] if rest else [])])
        if len(mine) == len(inner):
            return '\n'.join([f'{named}:', *self.texts(mine)])
        if all(index in above.here or index in mine for index in inner):
            return '\n'.join([f'{named}, which you were given above but for this, which is new or was changed since:', *self.texts(mine)])
        return '\n'.join([f'{named}. This of it is new to you, or was changed since you were given it:', *self.texts(mine), more])

    def texts(self, missing: Dict[int, int]) -> List[str]:
        """These sections by their own text, those that follow each other in one piece."""
        runs: List[List[int]] = []
        for index in sorted(missing):
            joins = runs and runs[-1][-1] == index - 1 and missing[index - 1] == self.plan.all[index - 1].own_end
            runs[-1].append(index) if joins else runs.append([index])
        for run in runs:
            index = run[0]
            while index <= run[-1]:
                section, then = self.plan.all[index], self.plan.inside(index)
                whole = then - 1 <= run[-1] and missing[then - 1] == self.plan.all[then - 1].own_end
                self.gave.append(index)
                self.saw_own(index, section.end if whole else missing[index], whole)
                index = then if whole else index + 1
        return [self.piece(self.plan.all[run[0]].start, missing[run[-1]]) for run in runs]

    def saw_own(self, index: int, to: int, whole: bool) -> None:
        section = self.plan.all[index]
        if section.level:
            self.saw(section.start, to, section.end if whole else section.own_end, index, own=not whole)
        else:
            self.saw(section.start, to, section.own_end, None)

    def new_names(self, listed: Sequence[int], names: int) -> str:
        def made(count: int) -> str:
            more, said = len(listed) - count, [self.label(index) for index in listed[:count]]
            shown = f'{", ".join(said)} and {more} more' if said and more else _and(said) if said else f'{more} {"section" if more == 1 else "sections"}'
            return NEW_NAMES.format(shown, reading_call(plan=self.number, section=self.plan.ref(listed[0])) if said else reading_call(plan=self.number))
        count = 0
        while count < len(listed) and self.size(made(count + 1)) <= names:
            count += 1
        self.named += listed[:count]
        return made(count)

    def where(self, above: '_Above', names: int) -> str:
        """Row 5 of a later note: of each section for every agent whether it stands above, in this note, or in both, and which are to be read before the run begins."""
        mine = self.extents()
        here = {index for index, to in mine.items() if to == self.plan.all[index].own_end}
        places: Dict[str, List[int]] = {'above': [], 'in this note': [], 'in part above and in part in this note': []}
        read = []
        for index in self.every:
            inner = range(index, self.plan.inside(index))
            if all(each in above.here for each in inner):
                places['above'].append(index)
            elif all(each in here for each in inner):
                places['in this note'].append(index)
            elif all(each in here or each in above.here for each in inner):
                places['in part above and in part in this note'].append(index)
            else:
                read.append(index)
        said = self.subject(list(places.items()), read, names)
        self.named += self.names
        self.left = [EVERY_LEFT] if read else []
        return said

    def every_told(self) -> dict:
        """What a person is told of the sections for every agent (`Note.every`): one counts as given where all of its text stands in the note, also within another's, or above."""
        mine = self.extents()
        here = {index for index, to in mine.items() if to == self.plan.all[index].own_end} | (self.standing.here if self.standing is not None else set())
        given = [index for index in self.every if all(each in here for each in range(index, self.plan.inside(index)))]
        named = [index for index in self.every if index in self.named and index not in given]
        words = [[self.plan.all[index].words for index in which] for which in (given, named)]
        return {'given': words[0], 'named': words[1], 'more': len(self.every) - len(given) - len(named)}

    def refers(self, room: Optional[int]) -> str:
        """Which sections the task's own links to, in `room` tokens, with the call that reads the first: those whose text is not in the note. '' for none, and where not one fits."""
        given = self.extents()
        if self.own is None or self.own not in given:
            return ''
        mine = self.plan.all[self.own]
        places = {section.name: index for index, section in enumerate(self.plan.all) if section.level}
        linked = [index for index in dict.fromkeys(places[link.section] for link in links(self.sections.own(mine)) if link.number == self.number and link.section in places)
                  if index != self.own and not all(given.get(each) == self.plan.all[each].own_end for each in range(index, self.plan.inside(index)))]
        for count in range(min(len(linked), LINKS_MOST), 0, -1):
            said, more = [self.label(index) for index in linked[:count]], len(linked) - count
            named = f'{", ".join(said)} and {more} more' if more else _and(said)
            line = REFERS.format(named, reading_call(plan=self.number, section=self.plan.ref(linked[0])))
            if room is None or self.cost(line) <= room:
                return line
        return ''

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
            rules = _Rules(said, self.cost(said) if said else 0, [], list(above), [], list(self.names), each, [index for index in self.every if index not in above])
            if most is None:
                return rules, BEGINNING
            # Never more than a note should have: what the context holds beyond that is for the work.
            return rules, min(beside, max(0, (self.room.own if self.room.own is not None else most) - alone)) - rules.takes if beside is not None else 0
        rules, room = beside_it(self.inner)
        needed = self.section_needs()
        if self.inner and needed > room:
            rules, room = beside_it(())
            room = min(room, needed - 1)  # it is said to be read, so it is not there whole
        self.rows[5], self.named, self.rule, took = rules.said, rules.named, rules, rules.takes
        if rules.unread:
            self.left.append(EVERY_LEFT)
        if self.task is not None:
            said = self.section(room)
            if beside is None or self.cost(said) <= beside - took:
                self.rows[3], self.alone = self.section(room, note=True), True
                took += self.cost(said)
                line = self.refers(None if beside is None else beside - took)
                if line:
                    self.rows[3] += f'\n{line}'
                    took += self.cost(line)
            else:
                self.left.append('the section')
        if beside is not None and self.is_too_long() and self.cost(TOO_LONG) <= beside - took:
            self.rows[9] = TOO_LONG
            took += self.cost(TOO_LONG)
        if most is None:
            self.told_changes(BEGINNING)
        elif beside is not None:
            self.told_changes(min(beside - took, names))
        return self.note(most if fits else None, True)

    def note(self, most: Optional[int], short: bool) -> Note:
        def last() -> str:
            return self.last(short, list(dict.fromkeys(self.left)))
        for row in (11, 10, 9, 8, 7, 12):  # where a row took more than it was counted for
            if most is None or row not in self.rows or self.measure(self.joined(last())) <= most:
                continue
            del self.rows[row]
            if row == 9 and not short and self.is_too_long():
                self.rows[row] = TOO_LONG
            self.seen.pop(row, None)
            self.left.append({11: 'the other plans', 10: AT_WORK_LEFT, 9: 'the list of its sections', 8: 'the next tasks', 7: 'the opening',
                              12: CHANGES_LEFT}[row])
            if row == 7:
                self.document = None
        self.in_pieces(most, last)
        if not short and not self.later and 6 not in self.rows and self.rows.get(9, TOO_LONG) == TOO_LONG:  # no list of the sections, which says it else
            line = self.refers(None if most is None else most - self.measure(self.joined(last())))
            self.rows[3] = f'{self.rows[3]}\n{line}' if line else self.rows.get(3, '')
        content = self.joined(last())
        sent = WHOLE if self.given.sent == WHOLE and (6 in self.rows or self.as_whole) else AUTOMATIC if self.given.sent == WHOLE else self.given.sent
        words = [self.plan.all[index].words for index in dict.fromkeys(self.gave)]
        return Note(content, self.measure(content), short, sent, self.facts(), tuple(sorted(row for row, said in self.rows.items() if said)),
                    tuple(words), tuple(self.plan.all[index].words for index in self.named), tuple(dict.fromkeys(self.left)),
                    task_section=self.sections.fingerprint(self.plan.all[self.own]) if self.own is not None else None, every=self.every_told())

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


class _Above:
    """What of the text a `first` note would have stands in the request already (`standing`): `missing`, what does not, by the places of the sections and to where; whether that is most of
    it; the `tokens` it takes; `here`, the sections whose own text is all there; whether `any` of the document is, or `all` of it as it is now."""

    def __init__(self, first: _Maker, standing: Standing):
        self.first, self.standing = first, standing
        sight, sections, before = Sight(first.plan, standing.looks, standing.texts), first.sections, first.given.before
        # A section that changed since the last note and has an older text again: another of it may stand below that one, so only what was given since counts.
        since = dict.fromkeys(first.differences[0], before[0]) if before is not None and first.changed else {}
        self.found: List[Tuple[int, int, int]] = []  # where what the new note goes by stands
        self.missing: Dict[int, int] = {}
        self.tokens, whole = 0, 0
        for index, to in sorted(first.extents().items()):
            section = sections.all[index]
            there, takes = sight.own(index, to - section.start, since.get(index, 0)), first.size(sections.text[section.start:to])
            whole += takes
            if there is not None:
                self.found.append(there)
            else:
                self.missing[index] = to
                self.tokens += takes
        self.most = bool(self.missing) and (self.tokens * 2 >= whole or not any(section.level for section in sections.all))
        spoken = [first.own, *first.every] if first.own is not None else first.every
        asked = {each for index in spoken for each in range(index, first.plan.inside(index))}
        every = {index: found for index in range(len(sections.all)) if (found := sight.own(index, since=since.get(index, 0))) is not None}
        self.here = set(every)
        complete = bool(every) and len(every) == len(sections.all)
        self.found += [found for index, found in every.items() if complete or index in asked]
        # Of a document another version of which was the last that was spoken of, all its sections may stand above though it was never given: one was taken out.
        self.all = complete and (before is not None and not first.changed or sight.document())
        self.any = bool(self.here or self.found)

    def rests(self) -> Tuple[str, ...]:
        """What gave those texts, by what each came from, in the order of the request; where the agent wrote a version, what it had seen of the one before among it."""
        plan_id, gave = self.first.given.plan['id'], self.standing.gave
        due: Dict[int, List[Tuple[int, int]]] = {}
        for version, start, end in self.found:
            due.setdefault(version, []).append((start, end))
        rests = set()
        while due:
            version, found = due.popitem()
            spans = _joined(found)
            for place, (facts, _source) in enumerate(gave):
                if place in rests or facts.get('plan') != plan_id or facts.get('version') != version:
                    continue
                wrote = facts.get('wrote')
                if wrote is None and not any(spans[max(0, bisect_left(spans, (to, 0)) - 1)][1] > start and spans[0][0] < to
                                             for start, to in PlanLooks([facts]).pieces(plan_id, version, 0, sys.maxsize)):
                    continue
                rests.add(place)
                if wrote is not None and wrote.get('before') is not None:
                    due.setdefault(wrote['before'], []).append((0, sys.maxsize))
        return tuple(dict.fromkeys(gave[place][1] for place in sorted(rests)))


def make(given: Given, room: Room, measure: Callable[[str], int]) -> Note:
    """The note of a plan for this run and this room (see the module). The same input gives the same text."""
    if room.full is not None:
        found = _Maker(given, room, measure).full(room.full)
        if found is not None:
            return found
    return _Maker(given, room, measure).short(room.short)


def beside(given: Given, room: Room, measure: Callable[[str], int], standing: Standing) -> Optional[Note]:
    """The note of a run where earlier ones of the plan stand in the request: what a first one would have now, were their room free, but for what is there by its text; or all a first one has,
    where half of that or more is missing. None where they leave no room for it, as it would be in short beside them or all together would take more than twice a note's own share: the earlier
    ones are then left out and a first one is made."""
    wide = room._replace(left=None if room.left is None else room.left + standing.tokens, short=None if room.short is None else room.short + standing.tokens)
    first = _Maker(given, wide, measure)
    if wide.full is None:
        first.short(None)
    elif first.full(wide.full) is None:
        return None
    above = _Above(first, standing)
    found = make(given, room, measure) if above.most else _Maker(given, room, measure).followed(contexts.UNKNOWN_RESULT if room.full is None else room.full, first, above)
    if found is None or found.content is None or found.short and room.full is not None:
        return None
    return found if standing.tokens + found.tokens <= 2 * (room.own if room.own is not None else contexts.UNKNOWN_RESULT) else None


__all__ = ['BEGINNING', 'DONE_TASK', 'DONE_TASK_ALONE', 'Given', 'NOT_WHOLE', 'Note', 'Room', 'Standing', 'WROTE', 'beside', 'done_alone', 'make', 'was_made_of']
