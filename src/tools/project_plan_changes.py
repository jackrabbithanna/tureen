"""The two tools with which an agent changes the plans of the project its run began in (step 25, WP-466): `write_project_plan`, which makes a plan
or changes the document of one, and `update_project_tasks`, which changes its tasks. Of the source and under the switch of `project_plans`
(`tools.project_plans`, whose ways to name a plan and a section they share), and an agent's own run's alone: no chat's, no recipe's, no sub-agent's, and none of an
outside client's (`types.NEVER_OUTSIDE`). A run that reviews a task has the second alone, and only to add tasks. A third, which draws the project's diagrams, is made of `_Changing` too:
`tools.project_diagram`.

**A passage may come with its section** (`old_text` and `new_text` with `section`): it is then looked for in that section alone, and must be there once (`WriteProjectPlan._within`). The plan
has four forms and this is none of them; it was added after the measurement with two small models, where one gave the two together seven times of nine and went on doing so when it
was refused and told in words to leave the section out. With `after` a passage is refused.

**Decided on what the call would do.** `risk` works the change out from the plan as it is (`Written`, `Changes`) and says what kind it is (`types.PlanChange`): a status
marked, a result given, or anything else, by which the policy asks (`policy._plan`). What a call names that is so already is left out first, so a
call that changes nothing asks nothing and writes nothing. `asks`, a hash of what it would do and of what it would take away, is kept with a question: a call
that would do something else once it is answered is asked about again. In `run` the change is worked out once more inside the transaction that writes it, and refused where it
is not the one that was decided on (`MOVED`), so nothing is written that nobody decided. That holds between the calls of one reply too: those of one of the two tools run
one after another (`Tool.in_turn`), and one of each may run side by side, each on what it finds in its transaction. A version is kept as `seen` only where the question
answered for the call showed this very change, not where an earlier yes of the run let it through (`_Changing._shown`).

**What an agent has seen** of what it changes (`Sight`) is what was in the request its reply answered (`tools.plan_looks`). A change made from something older is refused, in words that say what to do next: in `risk`, so
that nobody is asked about it, and again in the transaction, where what changed while a question waited is found, and what an earlier call of the reply did:

- **the whole document** needs all of the newest version seen, or one with the same text; **a section**, also to take it out, all of that section as it is now; a new section and a passage nothing;
- **a task** is reworded, moved, given a section, taken out, brought back, marked or given a result only where the agent was given its words as they are now, and for a mark or a result its newest state. The refusal gives the task whole and
  is a look for the next reply. Only taking one that is not done needs nothing, since the answer gives its words. The store is handed the revision and the state the agent was shown, and looks once more;
- **a mark of done** is refused where the task's section was given to the agent, whole or in part, and has another text now. The refusal gives the section, or its first page, so the next mark is taken, however much
  was read; how much is kept with the task (`had`).

**What is too long to rewrite** (`tools.plan_rewrite`): the whole document, or a section, that would take more than the calling model can read and write again (`ToolContext.rewrites`) is refused in
both places, whatever was seen of it. What counts is the text that is there, with the smaller sections in it, also where the section is to be taken out. A new section and a passage work at every length.

**A text of an agent's is cleaned** (`agent.plan.cleaned`) before it is kept; `old_text` is found character for character. The person is shown a change with every hidden
character of it as its code point (`hidden_text`).

**What comes after the write** is never inside its transaction, and where some of it fails the call has made its change all the same and says so (`_after`): the windows
are told (`ProjectPlanCalls._plans_changed`), and the run's timeline by an activity of each plan's own (`run_words.PROJECT_PLAN`, `PROJECT_TASKS`), in place of the one before.

**Each result's facts** are `types.PLAN_GIVEN`'s, as `project_plans` keeps them: the plan and the project, by which a yes to a call that made the plan is
known to be for that plan (`executor._made_plan`); the version written, with the text the agent wrote of it (the whole, or the section); each task changed, `whole` where the agent
gave its words or was given them; and `wrote`: how a document was changed, the version it was made from and where the two differ. A refusal that gives a task or a section has facts too.

Words a model reads are English and not translated; those a person reads on a card are the views' (`run_words.plan_change_lines`, `plan_task_lines`)."""
import hashlib
import json
import logging
import time
import unicodedata
from bisect import bisect_left
from typing import Any, Callable, Dict, Iterable, List, NamedTuple, Optional, Tuple

from .. import line_diff
from ..agent import diagram_faults
from ..agent.plan import NAMED_PLACES, cleaned, replaced
from ..engine import events as ev
from ..hidden_text import hidden_character, visible, visible_line
from ..plan_sections import FOUND, Section, Sections, links
from ..project_plan_store import AGENT, MOST_PLANS, NameTaken, TooManyPlans
from ..project_store import REVIEW, PlanFinished, PlanGone, ProjectArchived, ProjectGone, VersionGone
from ..project_task_store import (DONE, IN_PROGRESS, MOST_CHANGES, MOST_TASKS, PENDING, PERSON, RESULT_CHARS, TASK_CHARS, BadChange, TaskGone, TaskHeld,
                                  TaskMarked, TaskOut, TooManyTasks)
from ..run_store import MOST_DOCUMENT_BYTES, DocumentTooLarge
from ..run_words import PROJECT_PLAN, PROJECT_TASKS, plan_change_question, plan_change_titles
from .os_write import DIFF_MOST_LINES, _cut
from .plan_looks import ALL, place
from .plan_looks import NONE as UNSEEN
from .plan_rewrite import SECTION_ALONE, SECTION_TOO_LONG, TOO_LONG, too_long
from .plan_sight import Sight
from .project_plans import AGAIN, FACTS_MOST, MOST_NUMBER, OUTSIDE, Answer, Refused, fenced, project_of, quoted, reading_call, shown_words, size
from .types import (DRAW_PROJECT_DIAGRAM, PLAN_GIVEN, READ, UPDATE_PROJECT_TASKS, WRITE, WRITE_PROJECT_PLAN, PlanChange, Preview, Risk, Tool, ToolContext, ToolError,
                    ToolResult, result_bytes)

log = logging.getLogger(__name__)

KINDS = ('agent',)
MOST_NAME = 100
# The forms a document is changed in.
WHOLE, SECTION, AFTER, PASSAGE, NEW = 'whole', 'section', 'after', 'passage', 'new'
# How many links, tasks and headings a result or a card names each of; how many other plans are looked at for a link's heading.
NAMED_MOST = 12
HEADINGS_MOST = 40
# How long the two texts of a card are compared, in seconds; past it the card says how long each is, and not what differs.
DIFF_SECONDS = 2.0
# The most a question keeps of what a call would do to the tasks.
CARD_BYTES = 48 * 1024
STATUS = {'to do': PENDING, 'in progress': IN_PROGRESS, 'done': DONE}
_SAID = {value: name for name, value in STATUS.items()}
NOTHING = 'Nothing was changed'
MOVED = (f'{NOTHING}: the plan changed between the check of this call and its write, perhaps by an earlier call of the same reply. Read what you need of it again, '
         'and then make the call again.')
FINISHED = f'{NOTHING}: plan {{0}} is finished, and only the user can open it again.'
DELETED = f'{NOTHING}: plan {{0}} was deleted. {{1}}'
TOO_LARGE = (f'{NOTHING}: the document would be {{0:,}} bytes long, and it may have {MOST_DOCUMENT_BYTES:,}. Write some of its sections as a plan of their '
            'own, linked from this one.')
FORMS = (f'{NOTHING}. Give one form of change: content alone for the whole document; section and content; after and content; or old_text and new_text.')
# A passage given with `section` is looked for in that section alone: a small model that is told to change "one passage of" a section gives both, and went on giving
# both where it was refused and told in words to leave the section out (measured with two small models, WP-466). With `after` it is refused.
PASSAGE_ALONE = (f'{NOTHING}. Leave after out: give plan, old_text and new_text. old_text must be there once, in the document or in the section you name with section.')
MISSING_THERE = (f'{NOTHING}: old_text is not in section {{0}} of the newest version. Copy it exactly as project_plans gives it, every space and line break '
                 'included, or leave section out to look in the whole document.')
TWICE_THERE = (f'{NOTHING}: old_text is in section {{0}} {{1}} times (at lines {{2}}), and it must be there once. Add more of the lines around the place to both '
               'texts.')
BOTH_PLANS = (f'{NOTHING}. Give plan or new_plan, not both: plan alone to change a plan there is, new_plan alone to make one.')
MISSING = (f'{NOTHING}: old_text is not in the newest version of the document. Copy it exactly as project_plans gives it, every space and line break '
           'included.')
TWICE = f'{NOTHING}: old_text is in the document {{0}} times (at lines {{1}}), and it must be there once. Add more of the lines around the place to both texts.'
NO_HEADING = f'{NOTHING}: content must begin with the heading of the section, as in {{0}}, since the heading is replaced or added with it.'
# What a write's answer ends with. A small model took "It is not approved by the user" alone for a refusal and wrote the change again and again (measured, WP-466).
KEPT = ' kept as version {0}, which the user has not approved yet.'
ONCE = ' Do not send this change again.'
# Said in place of `ONCE` where a section was written with a heading of another level, which a small model does by a slip: it moves the section, and what follows it, in the order of headings.
LEVEL = 'But the heading of the section was of level {0} and is of level {1} now: {2}. If that was not meant, write the section once more with {3} as its first line.'
OPEN_BLOCK = f'{NOTHING}: content leaves a block of code open, which would take in the sections after it. Close it and send the section again.'
EMPTY = (f'{NOTHING}: content alone is the whole document, and it is empty. Give the whole text in content; or, to take a section out, give section with '
         'empty content.')
HIDDEN = f'{NOTHING}: the name in new_plan holds the character U+{{0:04X}}, which nobody sees. Give the name without it.'
REVIEWS = f'{NOTHING}: this run reviews a task, so it may add new tasks and change none there is.'
UNSEEN_DOCUMENT = (f'{NOTHING}: content alone replaces the whole document of plan {{0}}, and you have not been given all of its newest version, {{1}}. Read it with {{2}} and send '
                   'the document again in a later reply, or change one section or one passage of it.')
UNSEEN_SECTION = (f'{NOTHING}: you have not been given all of section {{0}} as it is in version {{1}}, the newest. Read it with {{2}}, with each smaller section in it, and send '
                  'the section again in a later reply; or change one passage of it.')
UNSEEN_TASKS = f'{NOTHING}: you have not been given {{0}} as {{1}} now. Do what is still missing by the words below, and then make the call again in your next reply.'
UNSEEN_WORDLESS = (f'{NOTHING}: you have not been given {{0}} as {{1}} now, and there is no room for the words in this answer. Read {{2}} first, to the last page, with {{3}}, and make the call '
                   'again in a later reply.')
SECTION_CHANGED_BY = 'The section of {0} changed in version {1} or one before it, after you were last given it.'
SECTION_CHANGED = 'The section of {0} changed in version {1}, after you were last given it.'
CHECK_AGAIN = 'Check your work against it, and then mark the task again.'
MORE_CHANGED = 'More sections of tasks this call marks done have changed. Each is given as its task is marked again.'
# The least a refusal gives of a second section beside the first.
SECTION_LEAST = 1024
MEND = 'Mend each with old_text and new_text.'
_SENTINEL = 'tureen-closes-here'


def _hash(*parts: Any) -> str:
    return hashlib.sha256(json.dumps(parts, ensure_ascii=False).encode('utf-8', 'surrogatepass')).hexdigest()


def _given(args: dict, empty: Tuple[str, ...]) -> dict:
    """The arguments without those of the names `empty` that say nothing, as a small model fills them in."""
    return {key: value for key, value in args.items() if value is not None and not (key in empty and value == '')}


class Written(NamedTuple):
    """What a call of `write_project_plan` would write: its `form`; the text `before` it and the `text` after; the `asks` a question is known by; and, for a
    section and an opening, where in the new text what it wrote begins and ends, None for any other form and for one taken out."""
    form: str
    before: str
    text: str
    asks: str
    span: Optional[Tuple[int, int]] = None


class Changes(NamedTuple):
    """What a call of `update_project_tasks` would do: each change as the store takes one, without what the agent was last shown (`task`, the task as it is, beside
    it; None for a new one), and the `asks` a question is known by."""
    each: List[Tuple[dict, Optional[dict]]]
    asks: str


def changed_lines(old: List[str], new: List[str], version: int) -> Optional[dict]:
    """What a card shows of a text that would change from one `version`: the beginning of the unified diff, its `lines`, and how many are `added` and `removed`. None for texts of too many
    lines, and for those not compared in `DIFF_SECONDS`, as many lines of a few kinds are not: the card says how many lines there are, and has the rest of the question."""
    if max(len(old), len(new)) > DIFF_MOST_LINES:
        return None
    try:
        diff = line_diff.unified(old, new, f'version {version}', 'as it would be', time.monotonic() + DIFF_SECONDS)
    except line_diff.Late:
        return None
    shown, _some_left = _cut(diff)
    return {'diff': '\n'.join(shown), 'lines': len(diff), 'added': sum(line.startswith('+') for line in diff[2:]), 'removed': sum(line.startswith('-') for line in diff[2:])}


class Asked(NamedTuple):
    """What `risk` found and `preview` and `run` go by."""
    project: dict
    answer: Optional[Answer]  # None for a plan the call makes
    name: str
    change: Any  # `Written` or `Changes`; None for nothing to change
    args: dict  # the call's, without what says nothing


class _Changing(Tool):
    """What the two tools share, and the one that draws the project's diagrams (`tools.project_diagram`)."""
    as_written = True
    # What a call changes, in words, and the member of a question's facts that keeps what it would do (`executor.CHANGES_PLAN`, `CHANGES_DIAGRAM`, written out).
    changes, asked_by = 'plan', 'changesPlan'
    # A reply's calls of one of the two run one after another; one of each may run side by side, which is sound since each works its change out again in its transaction.
    in_turn = True

    def __init__(self, app: Any, context: Any = None):
        self.app, self.context = app, context

    def _project(self, ctx: ToolContext) -> dict:
        return project_of(self.app, ctx, self.name, KINDS, 'an agent', 'change', self.changes)

    def _answer(self, ctx: ToolContext, project: dict, plan: Any) -> Answer:
        """The plan a call names, read; `Refused` where there is none."""
        answer = Answer(self.app, ctx, project)
        answer.take(*answer.which(plan), None)
        return answer

    def _reviews(self, ctx: ToolContext) -> bool:
        db = self.app.storage.db
        work = db.plan_work.of_run(ctx.run_id)
        return work is not None and work['purpose'] == REVIEW

    def _asking(self, asked: Asked, plan_id: Optional[str], **what: Any) -> Risk:
        if asked.change is None:
            return Risk(READ, unasked=True, carried=asked)  # it is so already: nothing is asked, and nothing written
        return Risk(WRITE, carried=asked, plan=PlanChange(asked.project['id'], plan_id, visible_line(asked.name), asks=asked.change.asks, **what))

    def _tell(self, project_id: str, plan_id: str, others: Iterable[str] = ()) -> None:
        """Tell the windows, once the write is done: of the plan, and of the `others` whose links it changed."""
        self.app.engine._plans_changed(project_id, [plan_id, *others])

    def _emit(self, kind: str, plan_id: str, content: dict) -> None:
        if self.context is not None:
            self.context.emit(ev.activity_snapshot(f'{kind}-{plan_id}', kind, content))

    def _shown(self, ctx: ToolContext, asks: str) -> bool:
        """Whether the person said yes to this very change: the question answered for the call kept the same `asks`. An earlier yes of the run lets a call through
        that is another by then than the one its own question showed."""
        kept = (ctx.answered or {}).get(self.asked_by)
        return isinstance(kept, dict) and kept.get('asks') == asks

    def _after(self, job: Callable[[], Any], instead: Any = None) -> Any:
        """What `job` gives, a part of what comes after the write; `instead` where it fails, which is logged: the change is kept by then, and the call says so."""
        try:
            return job()
        except Exception:
            log.warning('A change of a plan by %s is kept, and something after it failed', self.name, exc_info=True)
            return instead

    def risk(self, args, ctx):
        try:
            return self._risk(args, ctx)
        except Refused as exc:
            raise ToolError(str(exc), exc.facts) from None

    def run(self, args, ctx, cancel):
        asked = ctx.risk.carried
        try:
            if asked.change is None:
                return self._same(asked)
            return self._run(asked, ctx, cancel)
        except (Refused, ToolError) as exc:
            return ToolResult(error=str(exc), facts=exc.facts)
        except Exception as exc:
            words = self._refusal(exc, asked)
            if words is None:
                raise
            return ToolResult(error=words)

    def _refusal(self, exc: Exception, asked: Any) -> Optional[str]:
        """What a refusal of a store's says to the model; None for what is none."""
        return _store_words(exc, asked.answer.number if asked.answer is not None else 0)

    def _risk(self, args: dict, ctx: ToolContext) -> Risk:
        raise NotImplementedError

    def _same(self, asked: Asked) -> ToolResult:
        raise NotImplementedError

    def _run(self, asked: Asked, ctx: ToolContext, cancel: Any) -> ToolResult:
        raise NotImplementedError


def _store_words(exc: Exception, number: int) -> Optional[str]:
    """What a refusal of a store's says to the model, of the plan of that `number`; None for what is none."""
    if isinstance(exc, PlanFinished):
        return FINISHED.format(number)
    if isinstance(exc, PlanGone):
        return DELETED.format(number, AGAIN)
    if isinstance(exc, DocumentTooLarge):
        return TOO_LARGE.format(exc.size)
    if isinstance(exc, NameTaken):
        return _taken(exc.name)
    if isinstance(exc, TooManyPlans):
        return f'{NOTHING}: this project has {MOST_PLANS} plans that are not finished, and it may have no more. The user can mark one as finished or delete it.'
    if isinstance(exc, (ProjectArchived, ProjectGone)):
        return f'{NOTHING}: the project is {"archived" if isinstance(exc, ProjectArchived) else "deleted"}, so no plan is made in it.'
    if isinstance(exc, VersionGone):
        return MOVED
    if isinstance(exc, TaskHeld):
        return _held(exc.task)
    if isinstance(exc, (TaskOut, TaskMarked, TaskGone, BadChange)):
        return MOVED
    if isinstance(exc, TooManyTasks):
        return f'{NOTHING}: plan {number} would have more than {MOST_TASKS} tasks. Take out tasks that are not needed, or put some into a plan of their own.'
    return None


def _taken(name: str) -> str:
    return (f'{NOTHING}: this project has a plan {quoted(name, 160)[0]} already, perhaps a finished one. Give another name, or change that plan by giving it '
            'as plan.')


def _named(numbers: List[int]) -> str:
    said = [str(number) for number in numbers[:NAMED_MOST]]
    more = f'{len(numbers) - NAMED_MOST} more' if len(numbers) > NAMED_MOST else said.pop() if len(said) > 1 else None
    return f'task{"" if len(numbers) == 1 else "s"} {", ".join(said)}{f" and {more}" if more is not None else ""}'


def _held(task: dict) -> str:
    title = quoted((task['holder'] or {}).get('title') or '', 160)[0]
    return f'{NOTHING}: another session has task {task["number"]}, {title}. Its status and its result are that session\'s to change until its run ends.'


# The document.

class WriteProjectPlan(_Changing):
    """`write_project_plan`: see the module."""
    name = WRITE_PROJECT_PLAN
    description = ('Make a plan of this project, or change the document of one. Use the smallest form that does it: old_text and new_text for a few words; '
                   'section and content where most of a section changes; after and content for a new section; content alone only for a new or a short '
                   'document. Write a long document in parts: first its beginning with the headings, then one section in each call. The document is for '
                   'what is to be done and why; tasks are kept with update_project_tasks. The user may be asked.')
    input_schema = {
        'type': 'object',
        'properties': {
            'plan': {'anyOf': [{'type': 'integer', 'minimum': 1}, {'type': 'string'}], 'description': 'The plan to change, its number or name.'},
            'new_plan': {'type': 'string', 'description': 'In place of plan: the name of a plan to make.'},
            'section': {'type': 'string', 'description': 'Replace this section, by the words of its heading or its #name, with all under it. Empty content '
                                                         'takes it out.'},
            'after': {'type': 'string', 'description': 'Add a new section after this one.'},
            'content': {'type': 'string', 'description': 'Markdown. For a section it begins with the heading.'},
            'old_text': {'type': 'string', 'description': 'One exact passage, found in the document once.'},
            'new_text': {'type': 'string', 'description': 'What takes its place.'}},
        'additionalProperties': False,
    }

    def __init__(self, app: Any, context: Any = None):
        super().__init__(app, context)
        self.title = plan_change_titles()[self.name]

    def _risk(self, args, ctx):
        project = self._project(ctx)
        if self._reviews(ctx):
            raise ToolError(REVIEWS)
        args = _given(args, ('plan', 'new_plan', 'section', 'after', 'old_text'))
        if 'plan' in args and 'new_plan' in args:
            raise ToolError(BOTH_PLANS)
        if 'plan' not in args and 'new_plan' not in args:
            raise ToolError(f'{NOTHING}. Give plan, the number or the name of a plan there is, or new_plan, the name of one to make. {AGAIN}')
        form = self._form(args)
        if form == NEW:
            name, text = self._name(args['new_plan'], project), self._bounded(cleaned(args.get('content', '')))
            text = text if text.strip() else ''
            return self._asking(Asked(project, None, name, Written(NEW, '', text, _hash(NEW, name, text)), args), None, words=True)
        answer = self._answer(ctx, project, args['plan'])
        if answer.plan['finished_at'] is not None:
            raise ToolError(FINISHED.format(answer.number))
        self._length(answer, form, args, ctx)
        change = self._written(answer, form, args)
        self._bounded(change.text)
        self._look(answer, change, args, ctx)
        asked = Asked(project, answer, answer.plan['name'], change if change.text != change.before else None, args)
        return self._asking(asked, answer.plan['id'], words=True)

    @staticmethod
    def _form(args: dict) -> str:
        """Which form of change the arguments name; ToolError where they are none, or two."""
        passage = 'old_text' in args or bool(args.get('new_text'))
        places = [name for name in ('section', 'after') if name in args]
        if passage and not args.get('content'):
            if 'old_text' in args and 'new_text' in args and 'new_plan' not in args:
                if places == [SECTION]:
                    return PASSAGE
                if places:
                    raise ToolError(PASSAGE_ALONE)
            if 'old_text' not in args or 'new_text' not in args or places or 'new_plan' in args:
                raise ToolError(FORMS)
            return PASSAGE
        if passage or len(places) > 1 or places and 'new_plan' in args:
            raise ToolError(FORMS)
        if 'new_plan' in args:
            return NEW
        if 'content' not in args:
            raise ToolError(FORMS)
        return {'section': SECTION, 'after': AFTER}[places[0]] if places else WHOLE

    def _name(self, given: str, project: dict) -> str:
        """The name of a new plan, that fits and is not taken."""
        name = unicodedata.normalize('NFC', ' '.join(given.split()))  # as the window holds a person's to (`engine.projects.check_words`)
        hidden = next((character for character in name if hidden_character(character)), None)
        if hidden is not None:
            raise ToolError(HIDDEN.format(ord(hidden)))
        name = cleaned(name)
        if len(name) > MOST_NAME:
            raise ToolError(f'{NOTHING}: a plan\'s name may have {MOST_NAME} characters, and this has {len(name)}. Give a shorter one.')
        if not name:
            raise ToolError(f'{NOTHING}: new_plan is empty. Give the plan a name.')
        db = self.app.storage.db
        there = db.project_plans.at(project['id'], None, name)
        if there is not None:
            raise ToolError(_taken(name))
        try:  # before anybody is asked; the store looks again as it makes the plan
            db.project_plans.check_new(project['id'])
        except (ProjectArchived, ProjectGone, TooManyPlans) as exc:
            raise ToolError(_store_words(exc, 0) or '') from None
        return name

    @staticmethod
    def _bounded(text: str) -> str:
        if size(text) > MOST_DOCUMENT_BYTES:
            raise ToolError(TOO_LARGE.format(size(text)))
        return text

    def _written(self, answer: Answer, form: str, args: dict) -> Written:
        """The document of the plan `answer` reads, as the call would make it."""
        text = answer.reading.sections.text
        content = cleaned(args.get('content', ''))
        if form == WHOLE:
            if text and not content.strip():
                raise ToolError(EMPTY)
            return Written(form, text, content if content.strip() else '', _hash(form, content, text))
        if form == PASSAGE:
            old, new = args['old_text'].replace('\r\n', '\n'), cleaned(args['new_text'])
            if old == new:
                raise ToolError(f'{NOTHING}: old_text and new_text are the same.')
            made = self._within(answer, text, old, new, args[SECTION]) if SECTION in args else replaced(text, old, new, MISSING, TWICE)
            return Written(form, text, made if made.strip() else '', _hash(form, old, new, *([args[SECTION]] if SECTION in args else [])))
        index = answer.found(args[form])
        if index is None:
            start, end = answer.opening
        else:
            start, end = answer.all[index].start, answer.all[index].end
        said = content.strip('\n') if content.strip() else ''
        gone, rest = text[start:end] if form == SECTION else '', text[end:]
        if not said and form == AFTER:
            raise ToolError(f'{NOTHING}: content is empty. Give the new section, beginning with its heading.')
        if said and rest.strip() and Sections(f'{said}\n\n# {_SENTINEL}').all[-1].words != _SENTINEL:
            raise ToolError(OPEN_BLOCK)
        if said and (index is not None or form == AFTER) and not self._heads(said):
            there = answer.all[index] if index is not None else None
            raise ToolError(NO_HEADING.format(quoted(f'{"#" * there.level} {there.words}', 160)[0] if there is not None and form == SECTION else '"## Tests"'))
        head = text[:start] if form == SECTION else text[:end].rstrip('\n') + '\n\n'
        if not said:
            made = head + rest.lstrip('\n') if rest.strip() else head.rstrip('\n') + ('\n' if head.strip() else '')
            return Written(form, text, made, _hash(form, gone, said))
        if rest.strip() and not rest.startswith('\n\n'):
            rest = '\n\n' + rest.lstrip('\n')
        return Written(form, text, f'{head}{said}{rest or chr(10)}', _hash(form, gone, said, args[form] if form == AFTER else ''), (len(head), len(head) + len(said)))

    @staticmethod
    def _heads(text: str) -> bool:
        found = Sections(text).all
        return bool(found) and bool(found[0].level) and not text[:found[0].start].strip()

    @staticmethod
    def _length(answer: Answer, form: str, args: dict, ctx: ToolContext) -> None:
        """`Refused` where what the call takes the place of is too long for the agent to rewrite, whatever it has seen of it and whatever it gave for it: looked at before anything else of the
        call, since each other refusal has it mend a call, or read a text, that would be refused for this."""
        number = answer.number
        if form == WHOLE and answer.is_too_long():
            raise Refused(f'{NOTHING}. {TOO_LONG} {reading_call(plan=number)} lists its sections.')
        if form != SECTION:
            return
        index = answer.found(args[SECTION])
        start, end = answer.opening if index is None else (answer.all[index].start, answer.all[index].end)
        if too_long(answer.reading.sections.text[start:end], ctx.rewrites, plan=number, section='#' if index is None else answer.ref(index)):
            if index is None or answer.inside(index) == index + 1:
                raise Refused(f'{NOTHING}. {SECTION_ALONE}')
            raise Refused(f'{NOTHING}. {SECTION_TOO_LONG} {answer.cursor("h", index, 0, 1)} lists those in it.')

    @staticmethod
    def _look(answer: Answer, change: Written, args: dict, ctx: ToolContext) -> None:
        """`Refused` where the agent has not seen what the change takes the place of as it is now."""
        if change.text == change.before or change.form not in (WHOLE, SECTION):
            return
        sight, number, version = Sight(answer, ctx.plan_looks() if ctx.plan_looks is not None else None), answer.number, answer.reading.version
        if change.form == WHOLE:
            if not sight.document():
                raise Refused(UNSEEN_DOCUMENT.format(number, version, reading_call(plan=number, whole=True)))
            return
        index = answer.found(args[SECTION])
        if sight.had(index) != ALL:
            label, ref = ('"#"', '#') if index is None else (answer.label(index, 160, above=True), answer.ref(index))
            raise Refused(UNSEEN_SECTION.format(label, version, reading_call(plan=number, section=ref)))

    def preview(self, args, ctx, risk):
        asked, change = risk.carried, risk.carried.change
        if change is None:
            return None
        new = asked.answer is None
        message = plan_change_question(self.title, risk.plan.name, 'new' if new else 'document')
        old_lines, new_lines = (visible(text).splitlines() for text in (change.before, change.text))
        if new:
            shown, _some_left = _cut(new_lines)
            facts: dict = {'new': True, 'text': '\n'.join(shown), 'lines': len(new_lines)}
            if len(shown) < len(new_lines):
                titles = [f'{"#" * section.level} {visible_line(section.words)}' for section in Sections(change.text).all if section.level]
                facts.update({'headings': [title if len(title) <= 200 else title[:199] + '…' for title in titles[:HEADINGS_MOST]],
                              'moreHeadings': max(0, len(titles) - HEADINGS_MOST)})
            return Preview({'planChange': facts}, message=message)
        facts = changed_lines(old_lines, new_lines, asked.answer.reading.version or 0) or {'hidden': True, 'was': len(old_lines), 'lines': len(new_lines)}
        return Preview({'planChange': facts}, message=message)

    def _same(self, asked):
        assert asked.answer is not None
        return ToolResult(summary=f'{asked.answer.name()} says that already, so {NOTHING.lower()} and no version was made.')

    def _run(self, asked, ctx, cancel):
        engine, db = self.app.engine, self.app.storage.db
        store = db.project_plans
        project_id, decided = asked.project['id'], asked.change
        seen = self._shown(ctx, decided.asks)  # what is written has the same `asks`, or it is refused below
        if asked.answer is None:
            plan_id, row = engine.write(lambda: store.begin(project_id, asked.name, decided.text, ctx.session_id, ctx.run_id, seen))
            left: list = []
            before = None
        else:
            plan_id, before = asked.answer.plan['id'], asked.answer.reading.version

            def make(newest: Optional[dict]) -> str:
                nonlocal before
                fresh = Answer(self.app, ctx, asked.project)
                fresh.take(asked.answer.number, None, None)
                self._length(fresh, decided.form, asked.args, ctx)
                now = self._written(fresh, decided.form, asked.args)
                self._look(fresh, now, asked.args, ctx)
                if now.asks != decided.asks:
                    raise Refused(MOVED)
                before = fresh.reading.version
                written.append(now)
                return now.text
            written: List[Written] = []
            row, made, left = engine.write(lambda: store.write(plan_id, make, AGENT, ctx.session_id, ctx.run_id, seen,
                                                               keep=db.plan_work.in_use(plan_id)))
            decided = written[-1]
            if not made:
                return self._same(asked)
        others = engine._also_told(store.linked, plan_id) if asked.answer is None else engine._also_told(store.links_changed, plan_id, row['version'])
        self._after(lambda: self._tell(project_id, plan_id, others))
        plan = self._after(lambda: store.named(plan_id)) or {'number': asked.answer.number if asked.answer is not None else 0, 'name': asked.name}
        self._after(lambda: self._emit(PROJECT_PLAN, plan_id, {
            'plan': plan_id, 'number': plan['number'], 'name': plan['name'], 'callId': ctx.call_id, 'version': row['version'] if row is not None else None,
            'size': row['size'] if row is not None else 0}))
        facts: dict = {'plan': plan_id, 'project': project_id, 'wrote': {'form': decided.form, 'before': before, 'place': place(decided.before, decided.text)}}
        if row is not None:
            facts.update({'version': row['version'], **self._after(lambda: self._gave(decided), {})})
        return ToolResult(summary=self._said(asked, plan, row, decided, left, ctx, cancel), facts={PLAN_GIVEN: facts})

    @staticmethod
    def _gave(change: Written) -> dict:
        """What the agent wrote of the document, as `types.PLAN_GIVEN` says a text that was given, and nothing more: a heading of a high level takes the sections after it into its own,
        which the agent need not have seen. What was written beyond the first section, before any heading, or under one too long to be kept is said as a piece of the document."""
        if change.form in (WHOLE, NEW):
            return {'document': {'from': 0, 'to': len(change.text), 'of': len(change.text)}}
        if change.span is None:
            return {}
        start, end = change.span
        piece = {'document': {'from': start, 'to': end, 'of': len(change.text)}}
        sections = Sections(change.text)
        section = next((each for each in sections.all if each.start == start and each.level), None)
        if section is None:
            return piece
        entry = {'kept': sections.keep(section), 'text': sections.fingerprint(section), 'own': False, 'at': start,
                 'from': 0, 'to': min(end, section.end) - start, 'of': section.end - start}
        if size(json.dumps(entry, ensure_ascii=False)) > 8 * 1024:
            return piece
        return {'sections': [entry], **(piece if end > section.end else {})}

    def _said(self, asked: Asked, plan: dict, row: Optional[dict], change: Written, left: List[dict], ctx: ToolContext, cancel: Any) -> str:
        name = f'plan {plan["number"]} {quoted(plan["name"], 160)[0]}'
        if row is None:
            return f'{name[:1].upper()}{name[1:]} is made, with no document yet. Write its beginning with content.'
        if not row['size']:
            return f'The document of {name} is cleared, in version {row["version"]}.'
        level = self._after(lambda: self._level(asked, change), [])
        parts = [(f'Done: {name} is made. Its document is' if asked.answer is None else f'Done: the document of {name} is changed. It is') + KEPT.format(row['version']) + (
            '' if level else ONCE), *level]
        room = result_bytes(ctx) - 1200
        for line in [*self._after(lambda: self._tasks_left(left, plan['number']), []),
                     *self._after(lambda: self._links(change, plan['number'], asked.project['id']), [])]:
            room -= size(line)
            if room > 0:
                parts.append(line)
        db, check = self.app.storage.db, ctx.check_diagram
        if check is not None:
            faults = self._after(lambda: diagram_faults.words(change.text, change.before, check, MEND, cancel, named=lambda: db.project_diagrams.names(asked.project['id']),
                                                              draws=DRAW_PROJECT_DIAGRAM))
            if faults:
                parts.append(faults)
        return '\n\n'.join(parts)

    @staticmethod
    def _within(answer: Answer, text: str, old: str, new: str, given: str) -> str:
        """`text` with the one place `old` is at in the section a call names replaced by `new`, as `agent.plan.replaced` does it for the whole; the lines are the document's."""
        index = answer.found(given)
        start, end = answer.opening if index is None else (answer.all[index].start, answer.all[index].end)
        label = '"#"' if index is None else answer.label(index, 160, above=True)
        places: List[int] = []
        at = text.find(old, start, end)
        while at != -1:
            places.append(at)
            at = text.find(old, at + 1, end)
        if not places:
            raise ToolError(MISSING_THERE.format(label))
        if len(places) > 1:
            lines = [str(text.count('\n', 0, place) + 1) for place in places[:NAMED_PLACES]]
            raise ToolError(TWICE_THERE.format(label, len(places), ', '.join(lines) + (', …' if len(places) > NAMED_PLACES else '')))
        return text[:places[0]] + new + text[places[0] + len(old):]

    @staticmethod
    def _level(asked: Asked, change: Written) -> List[str]:
        """Said where a section was written with a heading of another level than it had, which moves it, and what follows, in the document's order of headings."""
        if asked.answer is None or change.form != SECTION:
            return []
        index = asked.answer.found(asked.args[SECTION])
        written = Sections(asked.args.get('content', '').strip('\n')).all
        if index is None or not written or not written[0].level or written[0].level == asked.answer.all[index].level:
            return []
        was, now = asked.answer.all[index].level, written[0].level
        return [LEVEL.format(was, now, quoted(f'{"#" * now} {written[0].words}', 160)[0], quoted(f'{"#" * was} {written[0].words}', 160)[0])]

    @staticmethod
    def _tasks_left(left: List[dict], number: int) -> List[str]:
        if not left:
            return []
        lines = [f'- task {task["number"]}, whose section was {quoted(" > ".join([*task["section"]["above"], task["section"]["words"]]), 160)[0]}'
                 for task in left[:NAMED_MOST]]
        more = [f'- and {len(left) - NAMED_MOST} more'] if len(left) > NAMED_MOST else []
        return ['\n'.join([f'{len(left)} task{"" if len(left) == 1 else "s"} of plan {number} lost the section with this version. Give each its section '
                           'again with update_project_tasks:', *lines, *more])]

    def _links(self, change: Written, number: int, project_id: str) -> List[str]:
        """The links that lead nowhere since this version: those it adds, and those to this plan's own headings that it took away."""
        db, was = self.app.storage.db, set(links(change.before))
        store = db.project_plans
        looked: Dict[int, Any] = {number: Sections(change.text)}
        own_before = Sections(change.before) if was else None
        lost = []
        for link in links(change.text):
            if link.number == number:
                gone = link.section is not None and looked[number].named(link.section) is None
                if gone and (link not in was or own_before is not None and own_before.named(link.section or '') is not None):
                    lost.append(f'- plan:{link.number}#{quoted(link.section or "", 120)[0]}: this plan has no such heading')
                continue
            if link in was:
                continue
            if link.number not in looked:
                if len(looked) > NAMED_MOST:
                    break
                found = store.at(project_id, min(link.number, MOST_NUMBER), None)
                looked[link.number] = None if found is None else Sections((store.version(found) or {}).get('text') or '')
            target = looked[link.number]
            if target is None:
                lost.append(f'- plan:{link.number}: this project has no plan {link.number}')
            elif link.section is not None and target.named(link.section) is None:
                lost.append(f'- plan:{link.number}#{quoted(link.section, 120)[0]}: that plan has no such heading')
        if not lost:
            return []
        more = [f'- and {len(lost) - NAMED_MOST} more'] if len(lost) > NAMED_MOST else []
        return ['\n'.join(['Links in it that lead nowhere:', *lost[:NAMED_MOST], *more])]


# The tasks.

class UpdateProjectTasks(_Changing):
    """`update_project_tasks`: see the module."""
    name = UPDATE_PROJECT_TASKS
    description = ('Change the tasks of a plan of this project, which its sessions share: all changes of a call are made, or none. To take a task, mark it in '
                   'progress before you begin; mark it done when it is, with a result that says what was done and what is left. Marking never asks the user; '
                   'other changes may. Track the small steps of your own work with update_plan, not here.')
    input_schema = {
        'type': 'object',
        'properties': {
            'plan': {'anyOf': [{'type': 'integer', 'minimum': 1}, {'type': 'string'}], 'description': 'Its number or name.'},
            'changes': {'type': 'array', 'minItems': 1, 'items': {
                'type': 'object',
                'properties': {
                    'task': {'type': 'integer', 'minimum': 1, 'description': 'Its number; leave it out for a new task.'},
                    'status': {'enum': [*STATUS]},
                    'text': {'type': 'string', 'description': 'What is to be done.'},
                    'section': {'type': 'string', 'description': 'The section of the document that describes it.'},
                    'after': {'type': 'integer', 'minimum': 1, 'description': 'Put it after this task.'},
                    'first': {'type': 'boolean', 'description': 'Put it first.'},
                    'result': {'type': 'string', 'description': 'What was done, of a task you took.'},
                    'out': {'type': 'boolean', 'description': 'true takes it out, false brings it back.'}},
                'additionalProperties': False}}},
        'required': ['plan', 'changes'],
        'additionalProperties': False,
    }

    def __init__(self, app: Any, context: Any = None):
        super().__init__(app, context)
        self.title = plan_change_titles()[self.name]

    def _risk(self, args, ctx):
        project = self._project(ctx)
        answer = self._answer(ctx, project, args['plan'])
        change = self._changes(answer, args['changes'], ctx, self._reviews(ctx))
        kinds = [kind for each, _task in change.each for kind in each if kind != 'number']
        if answer.plan['finished_at'] is not None and any(
                kind not in ('status', 'result') or task is None or not self._mine(task, ctx) for each, task in change.each for kind in each if kind != 'number'):
            raise ToolError(FINISHED.format(answer.number))
        self._look(answer, change, ctx)
        asked = Asked(project, answer, answer.plan['name'], change if kinds else None, args)
        return self._asking(asked, answer.plan['id'], marks='status' in kinds, results='result' in kinds,
                            words=any(kind not in ('status', 'result') for kind in kinds))

    @staticmethod
    def _mine(task: dict, ctx: ToolContext) -> bool:
        return task['holder'] is not None and task['holder']['run_id'] == ctx.run_id

    def _changes(self, answer: Answer, given: List[dict], ctx: ToolContext, reviews: bool) -> Changes:
        """The changes a call names, without what is so already. `Refused` for one that cannot be made, whichever it is."""
        if len(given) > MOST_CHANGES:
            raise Refused(f'{NOTHING}: a call may have {MOST_CHANGES} changes, and this has {len(given)}.')
        tasks = {task['number']: task for task in (*answer.reading.tasks, *answer.reading.out)}
        given = [_given(each, ('text', 'section', 'result', 'status')) for each in given]
        named = [each['task'] for each in given if 'task' in each]
        twice = next((number for number in named if named.count(number) > 1), None)
        if twice is not None:
            raise Refused(f'{NOTHING}: task {twice} is named twice. Put all that changes of a task into one change.')
        moving = sum('after' in each or bool(each.get('first')) or 'out' in each or 'task' not in each for each in given)
        made: List[Tuple[dict, Optional[dict]]] = []
        for each in given:
            number = each.get('task')
            if number is not None and number not in tasks:
                raise Refused(f'{NOTHING}: plan {answer.number} has no task {min(number, MOST_NUMBER)}. {reading_call(plan=answer.number)} gives its tasks.')
            if reviews and number is not None:
                raise Refused(REVIEWS)
            task = tasks[number] if number is not None else None
            change = self._one(answer, each, task, ctx, tasks, moving < 2)
            if change:
                made.append(({'number': number, **change} if number is not None else change, task))
        added = sum(task is None or change.get('out') is False for change, task in made) - sum(change.get('out') is True for change, _task in made)
        if added > 0 and len(answer.reading.tasks) + added > MOST_TASKS:
            raise TooMany(answer.number, len(answer.reading.tasks))
        return Changes(made, _hash([[{key: value for key, value in change.items() if key != 'section'}, (change.get('section') or {}).get('name'),
                                     *([task['text'], task['status']] if task is not None else [])] for change, task in made]))

    @staticmethod
    def _takes(change: dict, task: dict) -> bool:
        """Whether a change takes a task that is not done, and does nothing else: its answer gives the words."""
        return set(change) == {'number', 'status'} and change['status'] == IN_PROGRESS and task['status'] != DONE

    @staticmethod
    def _knows(sight: Sight, change: dict, task: dict) -> bool:
        """Whether the agent was given the task's words as they are now, and its state for a change that names one."""
        return sight.looks.words(sight.plan, task['number'], task['revision']) and (
            not {'status', 'result'} & set(change) or sight.looks.state(sight.plan, task['number']) == task['state'])

    @staticmethod
    def _section(answer: Answer, change: dict, task: dict) -> Optional[int]:
        """The place in the list of the section a task has with the change; None for none, and for one that is not there now."""
        name = (change.get('section') or task['section'] or {}).get('name')
        section = answer.reading.sections.named(name) if name is not None else None
        return None if section is None else bisect_left(answer.begins, section.start)

    def _look(self, answer: Answer, changes: Changes, ctx: ToolContext) -> Sight:
        """What the agent has seen; `Refused`, with what is new, where the agent has not seen a task as it is now, or a section it marks a task of as done has changed since it was given it."""
        sight = Sight(answer, ctx.plan_looks() if ctx.plan_looks is not None else None)
        named = [(change, task) for change, task in changes.each if task is not None]
        stale = [task for change, task in named if not self._takes(change, task) and not self._knows(sight, change, task)]
        if stale:
            raise self._unseen(answer, stale, ctx)
        changed: Dict[int, Tuple[int, List[int]]] = {}  # by the section's place: since which version, and its tasks
        for change, task in named:
            index = self._section(answer, change, task) if change.get('status') == DONE else None
            if index is None or index not in changed and sight.had(index) != UNSEEN:
                continue
            since = changed[index][0] if index in changed else sight.given_before(index)
            if since is not None:
                changed.setdefault(index, (since, []))[1].append(task['number'])
        if changed:
            raise self._news(answer, sight, changed, ctx)
        return sight

    def _unseen(self, answer: Answer, tasks: List[dict], ctx: ToolContext) -> Refused:
        """The refusal of a change of tasks the agent has not seen as they are now, with the whole words of as many as fit."""
        numbers = [task['number'] for task in tasks]
        now = 'it is' if len(tasks) == 1 else 'they are'
        said = [UNSEEN_TASKS.format(_named(numbers), now), OUTSIDE]
        room = result_bytes(ctx) - size('\n'.join(said)) - 160
        given: List[dict] = []
        for task in tasks:
            words = f'Task {task["number"]} {self._stands_at(task, ctx)}{self._of_section(task, answer)}:\n{fenced(shown_words(task["text"]), answer.number)}'
            fact = {**{key: task[key] for key in ('number', 'revision', 'state')}, 'whole': True}
            if size(words) + 1 <= room and size(json.dumps([*given, fact])) <= FACTS_MOST - 256:
                room -= size(words) + 1
                said.append(words)
                given.append(fact)
        if not given:
            return Refused(UNSEEN_WORDLESS.format(_named(numbers), now, 'it' if len(tasks) == 1 else 'each', reading_call(plan=answer.number, task=numbers[0])))
        left = [number for number in numbers if number not in {each['number'] for each in given}]
        if left:
            said.append(f'There was no room for {_named(left)}. To read {"it" if len(left) == 1 else "each"}: {reading_call(plan=answer.number, task=left[0])}')
        return Refused('\n'.join(said), {'plan': answer.plan['id'], 'project': answer.project['id'], 'tasks': given})

    @staticmethod
    def _stands_at(task: dict, ctx: ToolContext) -> str:
        """How a task stands, and who made it so where anybody has marked it."""
        if task['out_at'] is not None:
            return 'was taken out of the plan'
        marked = task['marked']
        whom = 'the user' if marked['by'] == PERSON else 'this run' if marked['run_id'] == ctx.run_id else 'another run'
        return f'is {_SAID[task["status"]]}' + (f', last marked by {whom}' if task['state'] > 1 else '')

    @staticmethod
    def _news(answer: Answer, sight: Sight, changed: Dict[int, Tuple[int, List[int]]], ctx: ToolContext) -> Refused:
        """The refusal of a mark of done of tasks whose sections `changed`, with the text of as many sections as fit, and as the facts may
        name (`FACTS_MOST`), of the first a page at least."""
        said: List[str] = []
        texts: List[str] = []
        more = False
        facts: dict = {}
        room = result_bytes(ctx) - size(f'{NOTHING}. {CHECK_AGAIN} {MORE_CHANGED}') - 8
        for index, (since, numbers) in changed.items():
            version, exact = sight.changed_in(index, since)
            line = (SECTION_CHANGED if exact else SECTION_CHANGED_BY).format(_named(numbers), version)
            left = room - size(line) - 2
            if texts and left < SECTION_LEAST:
                more = True
                break
            answer.most, answer.given = left, {}
            text = answer.section(index)
            if 'document' in answer.given and 'document' in facts:
                more = True  # two sections whose headings are too long to be kept: one look at the document in a result
                break
            with_it = {**facts, **answer.given, 'sections': [*facts.get('sections', ()), *answer.given.get('sections', ())]}
            if texts and size(json.dumps(with_it, ensure_ascii=False)) > FACTS_MOST:
                more = True
                break
            facts = with_it
            said.append(line)
            texts.append(text)
            room = left - size(text)
        again = CHECK_AGAIN if len(said) == 1 and len(next(iter(changed.values()))[1]) == 1 else CHECK_AGAIN.replace('the task', 'the tasks')
        return Refused('\n'.join([' '.join([f'{NOTHING}.', *said, again, *([MORE_CHANGED] if more else [])]), *texts]), facts)

    def _one(self, answer: Answer, each: dict, task: Optional[dict], ctx: ToolContext, tasks: Dict[int, dict], alone: bool) -> dict:
        """What one change would do, as the store takes it."""
        which = f'task {task["number"]}' if task is not None else 'a new task'
        change: dict = {}
        if task is None:
            if 'text' not in each:
                raise Refused(f'{NOTHING}: a new task needs its text. To change a task there is, give its number as task.')
            if 'result' in each or each.get('status', 'to do') != 'to do' or each.get('out'):
                raise Refused(f'{NOTHING}: a new task is to do. Mark it in another call, by the number this one gives it.')
        if 'text' in each:
            text = cleaned(each['text']).strip()
            self._fits(which, 'text', text, TASK_CHARS)
            if not text:
                raise Refused(f'{NOTHING}: the text of {which} is empty.')
            if task is None or text != task['text']:
                change['text'] = text
        if 'section' in each:
            index = answer.found(each['section'])
            if index is None or not answer.all[index].level:
                raise Refused(f'{NOTHING}: {which} can be given a section under a heading alone, not the text before the first one.')
            name = answer.all[index].name
            if task is None or (task['section'] or {}).get('name') != name:
                change['section'] = {'version': answer.reading.version, 'name': name}
        if 'after' in each and each.get('first'):
            raise Refused(f'{NOTHING}: give after or first for {which}, not both.')
        if 'after' in each:
            after = each['after']
            if after not in tasks or task is not None and after == task['number']:
                raise Refused(f'{NOTHING}: {which} cannot stand after task {min(after, MOST_NUMBER)}, ' + (
                    'which is itself.' if after in tasks else f'which plan {answer.number} does not have.'))
        if ('after' in each or each.get('first')) and not (alone and task is not None and self._stands(answer, task, each.get('after'))):
            change['after'] = each.get('after')
        if task is None:
            return change
        if 'out' in each and each['out'] != (task['out_at'] is not None):
            change['out'] = each['out']
        status = STATUS[each['status']] if 'status' in each else None
        mine = self._mine(task, ctx)
        if status is not None and (status != task['status'] or status == IN_PROGRESS and not mine):
            change['status'] = status
        if 'result' in each:
            result = cleaned(each['result']).strip()
            self._fits(which, 'result', result, RESULT_CHARS)
            there = task['result']
            if result and (there is None or there['text'] != result or there['before'] or change):
                change['result'] = result
        if ('status' in change or 'result' in change) and task['holder'] is not None and not mine:
            raise Refused(_held(task))
        if 'result' in change and not mine:
            raise Refused(f'{NOTHING}: a result is taken from the run that took the task, and this one has not taken {which}. Mark it in progress first, and '
                          'give the result once the work is done.')
        if change and task['out_at'] is not None and 'out' not in change:
            raise Refused(f'{NOTHING}: {which} was taken out of the plan. Bring it back with out false, or leave it.')
        return change

    @staticmethod
    def _fits(which: str, field: str, text: str, most: int) -> None:
        if len(text) > most:
            raise Refused(f'{NOTHING}: the {field} of {which} has {len(text):,} characters, and it may have {most:,}. ' + (
                'What needs more words belongs into a section of the document.' if field == 'text' else 'Say it shorter.'))

    @staticmethod
    def _stands(answer: Answer, task: dict, after: Optional[int]) -> bool:
        """Whether the task stands there already."""
        numbers = answer.numbers
        if task['number'] not in numbers:
            return False
        at = numbers.index(task['number'])
        return after == (numbers[at - 1] if at else None)

    def preview(self, args, ctx, risk):
        asked = risk.carried
        if asked.change is None:
            return None
        lines = []
        for change, task in asked.change.each:
            line = {key: visible_line(value) if isinstance(value, str) else value for key, value in change.items() if key != 'section'}
            if 'section' in change:
                line['section'] = visible_line(asked.answer.reading.sections.named(change['section']['name']).words)
            if task is not None:
                line['was'] = visible_line(task['text'])
            lines.append(line)
        shown: List[dict] = []
        room = CARD_BYTES
        for line in lines:
            room -= size(json.dumps(line, ensure_ascii=False))
            if shown and room < 0:
                break
            shown.append(line)
        return Preview({'planTasks': shown, 'moreTasks': len(lines) - len(shown)}, message=plan_change_question(self.title, risk.plan.name, 'tasks'))

    def _same(self, asked):
        assert asked.answer is not None
        return ToolResult(summary=f'The tasks of plan {asked.answer.number} are as this call asks for already, so {NOTHING.lower()}.')

    def _run(self, asked, ctx, cancel):
        db, plan_id, reviews = self.app.storage.db, asked.answer.plan['id'], self._reviews(ctx)
        out = ctx.without_results is not None
        fresh = Answer(self.app, ctx, asked.project)
        kept: List[Tuple[dict, Optional[dict]]] = []

        def changes():
            """Read in the write's transaction, so that what is made is what was decided, from the tasks as they are."""
            fresh.take(asked.answer.number, None, None)
            now = self._changes(fresh, asked.args['changes'], ctx, reviews)
            sight = self._look(fresh, now, ctx)
            if now.asks != asked.change.asks:
                raise Refused(MOVED)
            for change, task in now.each:
                change = {key: value for key, value in change.items() if not (out and key == 'result')}
                if set(change) - {'number'}:
                    kept.append((change, task))
                    if task is None:
                        yield change
                        continue
                    shown = {'revision': task['revision'], 'state': task['state']} if self._knows(sight, change, task) else {}  # without them it is taken
                    if 'result' in change or change.get('status') == DONE:
                        index = self._section(fresh, change, task)
                        shown['had'] = sight.had(index) if index is not None else UNSEEN
                    yield {**change, **shown}
        made, written = self.app.engine.write(lambda: db.project_tasks.change(plan_id, changes(), AGENT, ctx.session_id, ctx.run_id))
        if not written:
            return self._same(asked)
        self._after(lambda: self._tell(asked.project['id'], plan_id))
        counts = self._after(lambda: self._counts(plan_id))
        if counts is not None:
            self._after(lambda: self._emit(PROJECT_TASKS, plan_id, {'plan': plan_id, 'number': asked.answer.number, 'name': asked.answer.plan['name'], **counts,
                                                                    'callId': ctx.call_id}))
        head = f'{asked.answer.name()}, tasks: ' + (f'{counts["done"]} of {counts["count"]} done.' if counts is not None else 'the changes are made.')
        if out:
            head += f' The mark is made, and the result was not kept: {ctx.without_results}'
        given = {task['number']: 'text' in change for (change, _was), task in zip(kept, made)}  # whether the agent has the whole words of each
        said = self._after(lambda: self._told(asked, kept, made, head, given, ctx, fresh), head)
        facts = {'plan': plan_id, 'project': asked.project['id'],
                 'tasks': [{**{key: task[key] for key in ('number', 'revision', 'state')}, 'whole': given[task['number']],
                            **({'as': was['revision']} if was is not None and not given[task['number']] else {})} for (_change, was), task in zip(kept, made)]}
        return ToolResult(summary=said, facts={PLAN_GIVEN: facts})

    def _counts(self, plan_id: str) -> dict:
        db = self.app.storage.db
        tasks = db.project_tasks.tasks(plan_id)
        return {'done': sum(task['status'] == DONE for task in tasks), 'count': len(tasks)}

    def _told(self, asked: Asked, kept: list, made: List[dict], head: str, given: Dict[int, bool], ctx: ToolContext, fresh: Answer) -> str:
        """What was done, after its first line `head` a line a task; then the whole words of each task that was taken, as many as fit, which `given` is told."""
        assert asked.answer is not None
        number, lines, taken = asked.answer.number, [], []
        words_of: List[int] = []
        for (change, was), task in zip(kept, made):
            if was is None:
                lines.append(f'- task {task["number"]} is new')
                continue
            said = [*(['reworded'] if 'text' in change else []), *(['given its section'] if 'section' in change else []),
                    *(['moved'] if 'after' in change else []), *([('taken out' if change['out'] else 'brought back')] if 'out' in change else []),
                    *([f'marked {_SAID[change["status"]]}'] if 'status' in change else []), *(['given its result'] if 'result' in change else [])]
            lines.append(f'- task {task["number"]} is {" and ".join(said)}')
            if change.get('status') == IN_PROGRESS:
                taken.append(task)
        room = result_bytes(ctx) - size(head) - 300
        while lines and size('\n'.join(lines)) > room:
            lines = [*lines[:max(1, len(lines) // 2)], f'- and more, {len(kept)} in all: {reading_call(plan=number)} gives them']
            if len(lines) <= 2:
                break
        parts = [head, *lines]
        room -= size('\n'.join(lines)) + size(OUTSIDE)
        for index, task in enumerate(taken):
            words = f'Task {task["number"]}, which this run has now{self._of_section(task, fresh)}:\n{fenced(shown_words(task["text"]), number)}'
            room -= size(words) + 1
            if room < 0:
                parts.append(f'To read the words of a task you took: {reading_call(plan=number, task=task["number"])}')
                break
            parts += [*([OUTSIDE] if not index else []), words]
            words_of.append(task['number'])
        given.update({number: True for number in words_of})
        return '\n'.join(parts)

    @staticmethod
    def _of_section(task: dict, answer: Answer) -> str:
        section = task['section']
        if section is None:
            return ''
        if section['state'] != FOUND:
            return ', whose section is not in the document any more'
        named: Optional[Section] = answer.reading.sections.named(section['name'])
        ref = f'#{section["name"]}' if size(section['name']) <= 60 and visible_line(section['name']) == section['name'] else named.words if named is not None else ''
        return f'. Its section: {reading_call(plan=answer.number, section=ref)}'


class TooMany(Refused):
    """More tasks than a plan may have."""

    def __init__(self, number: int, count: int):
        super().__init__(f'{NOTHING}: plan {number} has {count} tasks, and it may have {MOST_TASKS}. Take out tasks that are not needed, or put some into a plan '
                         'of their own.')


def plan_changing_tools(app: Any, context: Any = None) -> list:
    """The two, and the one that draws the project's diagrams (WP-468), over the application's context, to register under `registry.PLANS`; with the `context` of an agent's run, those of its
    loop, which write into its timeline."""
    from .project_diagram import DrawProjectDiagram  # asked for here: it is made of what is here
    return [WriteProjectPlan(app, context), UpdateProjectTasks(app, context), DrawProjectDiagram(app, context)]


__all__ = ['KINDS', 'Sight', 'UpdateProjectTasks', 'WriteProjectPlan', 'plan_changing_tools']
