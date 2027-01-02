"""What a run at work on a project's plan is told of a change of that plan (step 25, WP-467): the one that concerns it, which is that of a task it holds or reviews, or of that task's section,
by the user or another session. Every other change of the plan is found by reading. Pure: no store, no engine and no clock; who reads the stores and keeps and sends it is `agent.loop`.

**It goes by what the agent was told,** and not by what the run goes by (`plan_work_store.news`), of which the user may have said yes where the agent was told nothing. What it was told of a
task is said by three things, and each is needed: `told_revision` and `told_done` of the store, which move once the agent has answered the request that held it; what the request just built
holds (`looks`), which forgets what was trimmed; and what the news before said (`told`). What the run's own agent changed is told by the first.

**A task is news** (`due`) where it was reworded or given another section, marked done or taken out; where it was brought back after news that it was out, or opened again; and where it was changed and
is as it was again.

**Its section is news** (`_News.section_news`) where its text, with the smaller sections in it, is another than in the version the newest note or news of the run spoke of. What the run wrote
itself moves that on, and what it read since is known to it, also where that was trimmed. Of a task the run took later, and was told nothing of yet, it goes by what it read alone. That of a
task which is done or out is none, but for a review's.

**One message** (`find`) has all that changed since the last request: of each task what became of it, its words as they are now, or that nothing more is to be done for it, and its section by
its text where that takes at most half of a note's own share, else by its name and the call. It takes the place of what was said of those tasks before. The plan's text is fenced and quoted
as the note of the plan does it (`agent.project_note`), by the same functions.

Words a model reads are English and not translated."""
import hashlib
from typing import Callable, Dict, Iterable, NamedTuple, Optional, Sequence, Tuple

from ..plan_sections import FOUND, Sections
from ..project_store import DO_TASK, REVIEW
from ..project_task_store import DONE
from ..tools.plan_looks import ALL, PlanLooks
from ..tools.plan_sight import Sight
from ..tools.project_plans import OUTSIDE, fenced, reading_call, shown_words
from . import project_note

# What became of a task, in the order it is said; `CHANGED` where its words before are not known, or are what they were before it was changed and changed back.
OUT, BACK, IS_DONE, OPENED, REWORDED, ELSEWHERE, CHANGED = 'out', 'back', 'done', 'opened', 'reworded', 'elsewhere', 'changed'
# The words from here on are of the page's row `plan-note` too, whose marker is in `project_note`.
SAID = {OUT: 'taken out of the plan', BACK: 'brought back into the plan', IS_DONE: 'marked done', OPENED: 'opened again', REWORDED: 'reworded', ELSEWHERE: 'given another section',
        CHANGED: 'changed'}
HEAD = 'While you were at work, somebody else changed what this run works on in {0}.\nThis news takes the place of what was said of {1} before.'
AS_NOW = 'The task as the plan has it now:'
NO_MORE = 'Nothing more is to be done for it unless the user asks for it.'
REVIEW_GOES_ON = 'The review goes on all the same.'
SECTION = {CHANGED: 'Its section was changed by somebody else. It is {0}', ELSEWHERE: 'It has another section now, which is {0}', OPENED: 'Its section is {0}'}
TOO_LONG = 'It is too long to be given here. Before you begin, read it: {0}'


class Told(NamedTuple):
    """What the run's agent was last told by a note or news: of each task of which there was news the newest `entries`, by its number; and the `bases`, the version in which its section was
    told of and the hash of that, None for a section that was not there, of those and of the note's task; that `task`, None for none; and the `version` the note was made of, 0 for none."""
    entries: Dict[int, dict]
    bases: Dict[int, Tuple[int, Optional[str]]]
    task: Optional[int]
    version: int


class News(NamedTuple):
    """News (see the module): the exact text, its measured size, what it gives in the form of `tools.project_plans`, the `tasks` it is of, and the hash of the section of the note's task."""
    content: str
    tokens: int
    facts: dict
    tasks: Tuple[dict, ...]
    task_section: Optional[str]


def told(note: dict, news: Iterable[dict]) -> Told:
    """`Told`, of the value of the run's newest note and those of the news after it."""
    entries: Dict[int, dict] = {}
    bases = {note['task']: (note.get('version') or 0, note.get('taskSection'))} if note.get('task') is not None else {}
    for value in news:
        version = value.get('version') or 0
        for number in bases:
            if number == note['task']:
                bases[number] = version, value.get('taskSection')
        for entry in value['tasks']:
            entries[entry['number']] = entry
            bases[entry['number']] = version, entry.get('section')
    return Told(entries, bases, note.get('task'), note.get('version') or 0)


def _hash(text: str) -> str:
    return hashlib.sha256(text.encode('utf-8', 'surrogatepass')).hexdigest()


def _before(row: dict, entry: dict) -> Optional[Tuple[str, Optional[dict]]]:
    """The hash of the words and the section of a task as the agent was last told of it, by the last news of it or by the store; None where they are not known."""
    if entry and entry['revision'] >= row['told_revision']:
        return entry['words'], entry['kept']
    return None if row['was'] is None else (_hash(row['was'][0]), row['was'][1])


def due(row: dict, looks: PlanLooks, plan_id: str, entry: dict) -> Tuple[str, ...]:
    """What became of a task as `PlanWorkDatabase.watched` gives it that the agent was not told and the request does not say; `entry`, what the last news said of it."""
    words, state = looks.words(plan_id, row['number'], row['revision']), row['state'] in (looks.state(plan_id, row['number']), entry.get('state'))
    newer = row['revision'] > max(row['told_revision'], entry.get('revision', 0)) and not words
    if row['out']:
        return (OUT,) if newer else ()
    made = [BACK] if entry.get('out') and not words else []
    if row['done'] and not (row['told_done'] or entry.get('done') or state):
        made.append(IS_DONE)
    elif not row['done'] and (row['told_done'] or entry.get('done')) and not state:
        made.append(OPENED)
    if newer:
        was = _before(row, entry)
        if was is None:
            made += [] if made else [CHANGED]
        else:
            # Where nothing differs it was changed and put back, and the agent may have learned of the change, as of a task that was out, in another way than by news.
            made += [name for name, changed in ((REWORDED, was[0] != _hash(row['text'])), (ELSEWHERE, was[1] != row['section'])) if changed] or ([] if made else [CHANGED])
    return tuple(made)


def as_read(row: dict, tasks: Sequence[dict]) -> dict:
    """The task of a `row` as it is among the `tasks` that were read with the document, a moment later; what the agent was told of it stays."""
    task = next((each for each in tasks if each['number'] == row['number']), None)
    if task is None:
        return row
    return {**row, **{key: task[key] for key in ('revision', 'state', 'text')}, 'section': (task['section'] or {}).get('section'), 'done': task['status'] == DONE,
            'out': task['out_at'] is not None}


class Prints:
    """The hashes of the tasks' sections in the versions of one plan's document, each version taken apart once; `text` gives a version's, None for one that is no longer kept."""

    def __init__(self, text: Callable[[int], Optional[str]]):
        self._text = text
        self._made: Dict[Tuple[int, str], Optional[str]] = {}
        self._none: set = set()  # the versions that are no longer kept

    def learn(self, version: int, sections: Sections, kept: Sequence[dict]) -> None:
        for each in kept:
            state, section = sections.find(each)
            self._made[version, repr(each)] = sections.fingerprint(section) if state == FOUND and section is not None else None

    def of(self, version: int, kept: dict) -> Tuple[bool, Optional[str]]:
        """(Whether the version is kept, the hash of the section in it, None for one it does not have)."""
        if (version, repr(kept)) not in self._made and version not in self._none:
            text = self._text(version)
            if text is None:
                self._none.add(version)
            else:
                self.learn(version, Sections(text), [kept])
        return version not in self._none, self._made.get((version, repr(kept)))

    def changed(self, given: project_note.Given, kept: dict, base: Tuple[int, Optional[str]]) -> bool:
        """Whether a task's section, by its heading, is another now than when the agent was told of it in the version and with the hash that are its `base`, or wrote it itself."""
        since, known = base
        now = self.of(given.reading.version, kept)[1]
        if now == known:
            return False
        there, before = self.of(since, kept) if since else (True, None)
        if there:
            known = before  # by the section the task has now: its own run may have given it another
        base_print = known
        versions = sorted((each for each in given.plan['versions'] if since < each['version'] <= given.reading.version), key=lambda each: each['version'])
        for at, each in enumerate(versions):  # the run's own, each beside the one before it that is kept: another's are not taken apart
            there, print_ = self.of(each['version'], kept) if each['run_id'] == given.run_id else (False, None)
            if there:
                earlier = (self.of(other['version'], kept) for other in reversed(versions[:at]))
                known = print_ if print_ != next((was for kept_still, was in earlier if kept_still), base_print) else known
        return now != known


class _News(project_note._Maker):
    """The message. `looks` are those of the request it follows, and `read` with them all that was read or written in the session, also what was trimmed or a summary took in; `texts` are
    the older versions they speak of."""

    def __init__(self, given: project_note.Given, most: int, measure: Callable[[str], int], looks: PlanLooks, read: PlanLooks, texts: Dict[int, Optional[str]]):
        super().__init__(given, project_note.Room(own=most), measure)
        self.most, self.sight, self.read = most // 2, Sight(self.plan, looks, texts), Sight(self.plan, read, texts)
        self.tasks_read = {task['number']: task for task in (*given.reading.tasks, *given.reading.out)}

    def is_worked_on(self, row: dict) -> bool:
        """Whether there is work on the task yet: it is not out nor done, or it is reviewed."""
        return not row['out'] and (not row['done'] or self.given.purpose == REVIEW)

    def section_news(self, row: dict, what: Sequence[str], said: Told, prints: Prints) -> str:
        """Why the section of a task is to be told of too: `ELSEWHERE`, it has another; `OPENED`, it is to be worked on again, whatever became of the section; `CHANGED`; '' for no reason."""
        if not self.is_worked_on(row) or self.given.reading.version is None:
            return ''
        if ELSEWHERE in what:
            return ELSEWHERE
        if BACK in what or OPENED in what:
            return OPENED
        if row['section'] is None:
            return ''
        index, base, now = self.own_of(self.tasks_read.get(row['number'])), said.bases.get(row['number']), prints.of(self.given.reading.version, row['section'])[1]
        if base is None:  # taken later, and nothing told of it yet
            there, then = prints.of(said.version, row['section']) if said.version else (False, None)
            return CHANGED if index is not None and (not there or then != now) and self.read.had(index) != ALL and self.read.news(index) else ''
        if CHANGED in what:  # it may have been given another
            return CHANGED if prints.changed(self.given, row['section'], base) else ELSEWHERE if now != base[1] else ''
        if not prints.changed(self.given, row['section'], base):
            return ''
        part, version = self.read.given(index) if index is not None else ('', None)
        return '' if part == ALL and version is not None and version > base[0] else CHANGED

    def became(self, row: dict, what: Sequence[str], section: str, entry: dict) -> str:
        """What is said of one task: `what` became of it, and its `section` where there is a reason to (`section_news`); `entry`, what the last news said of it."""
        number, known = row['number'], max(row['told_revision'], entry.get('revision', 0))
        given = {key: row[key] for key in ('number', 'revision', 'state')}
        first = number in self.given.tasks[:1]
        said = [f'Task {number}, which this run {"does" if first and self.given.purpose == DO_TASK else "reviews" if first and self.given.purpose == REVIEW else "holds"}, ' + (
            f'was {project_note._and([SAID[each] for each in what])} by somebody else.' if what else 'is marked done, as before.' if row['done'] else 'is as it was.')]
        if row['out'] or row['done']:
            said.append(REVIEW_GOES_ON if self.is_worked_on(row) else NO_MORE)
        lines = [' '.join(said)]
        if _before(row, entry) == (_hash(row['text']), row['section']) and self.sight.looks.words(self.given.plan['id'], number, known) and not {BACK, OPENED, CHANGED}.intersection(what):
            self.seen.setdefault(2, []).append({**given, 'as': known})
        elif what:
            lines.append(f'{AS_NOW}\n{fenced(shown_words(row["text"]), self.number)}')
            self.seen.setdefault(2, []).append({**given, 'whole': True})
        if section or len(lines) > 1 and self.is_worked_on(row):
            self.task = self.tasks_read.get(number)
            self.own = self.own_of(self.task)
            lines.append(self.section_now(section))
        return '\n'.join(lines)

    def section_now(self, why: str) -> str:
        """The section of the task as it is now: its text where there is a reason to give it, and room."""
        index = self.own
        if index is None:
            return self.no_section()
        label, section = self.label(index, above=True), self.plan.all[index]
        if not why:
            return f'Its section is {label}, as before.'
        named = SECTION[why].format(label)
        part, version = self.sight.given(index)
        before = self.sight.given_before(index)
        if index in self.gave:
            return f'{named}, and its text is in this news already.'
        if part == ALL and version is not None and (before is None or before <= version):  # and nothing later of it that is different
            return f'{named}, and its text was given above.'
        for end, whole in ((section.end, True), (section.own_end, False)):
            more = '' if whole else '\n' + project_note.SECTION_HAS_MORE.format(self.plan.cursor('h', index, 0, 1))
            said = f'{named}. It says now:\n{self.piece(section.start, end)}{more}'
            takes = self.cost(said)
            if takes <= self.most:
                self.most -= takes
                self.saw(section.start, end, end, index, own=not whole)
                self.gave += [index] if whole else []
                return said
        return f'{named}. {TOO_LONG.format(reading_call(plan=self.number, section=self.plan.ref(index)))}'

    def print_of(self, number: Optional[int]) -> Optional[str]:
        """The hash of a task's section as it is now; None for no task and for no section."""
        index = self.own_of(self.tasks_read.get(number) if number is not None else None)
        return None if index is None else self.sections.fingerprint(self.plan.all[index])


def find(given: project_note.Given, rows: Iterable[dict], said: Told, most: int, measure: Callable[[str], int], looks: PlanLooks, read: PlanLooks,
         texts: Dict[int, Optional[str]], prints: Prints) -> Optional[News]:
    """The news of the tasks `rows` (`PlanWorkDatabase.watched`) for a run that was `said` so much of them, for a note's own share of `most` tokens; None for none. `given` is what a note of
    the run would be made of now: the tasks are as they are there."""
    maker = _News(given, most, measure, looks, read, texts)
    rows = [as_read(row, list(maker.tasks_read.values())) for row in rows]
    if given.reading.version is not None:
        prints.learn(given.reading.version, maker.sections, [row['section'] for row in rows if row['section'] is not None])
    found = []
    for row in rows:
        entry = said.entries.get(row['number'], {})
        what = due(row, looks, given.plan['id'], entry)
        section = maker.section_news(row, what, said, prints)
        if what or section:
            found.append((row, what, section, entry))
    if not found:
        return None
    numbers = [str(row['number']) for row, *_rest in found]
    lines = [HEAD.format(maker.plan.name(), f'task{"" if len(numbers) == 1 else "s"} {project_note._and(numbers)}'), OUTSIDE, *(maker.became(*each) for each in found)]
    entries = tuple({**{key: row[key] for key in ('number', 'revision', 'state', 'done', 'out')}, 'words': _hash(row['text']), 'kept': row['section'], 'section': maker.print_of(row['number'])}
                    for row, *_rest in found)
    content = '\n'.join(lines)
    return News(content, measure(content), maker.facts(), entries, maker.print_of(said.task))


__all__ = ['News', 'Prints', 'Told', 'due', 'find', 'told']
