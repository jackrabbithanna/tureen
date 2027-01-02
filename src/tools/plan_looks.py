"""What an agent has seen of its project's plans (step 25, WP-466), and of its own: what was in the request that its reply answered, and nothing that came after it. Pure: no store.

**What a request held** is said by the facts of what is really in it, `types.PLAN_GIVEN` (the form is `tools.project_plans`'): of the results of the tools that read and change
plans, a refusal's among them, and of a note a run is given, where its event has such a member. `chat_run.context_of` gives them (`gave`) as it builds the request, in their
order: a result that a summary took in or that was trimmed is not in the request, so it is no look either, and another agent's results never are. The agent's loop hands them to the
calls of the reply that answers that request (`Executor.run_calls`), and a round that waited, for the person or over a restart, has them worked out from the log again, without the
results of its own reply (`Executor.resume`): a tool asks `ToolContext.plan_looks`. So calls of one reply never help each other.

**Of a document** each look is a piece of a version, from one character to another, so that pages, sections and a section's own text add up. A version the agent wrote has what it
wrote, and what it had seen of the version that was made from, the place it changed among it only where it had seen what stood there.

**Of a task** it is the revisions whose words were given whole, in one result or in pages that are all there, and the newest state. Where the agent changed a task without its words, those
are the words of the revision before (`as`), and seen only where they were.

**An agent's own plan** is here too, by the same facts (step 25, WP-477): `SESSION`, the session's document, and `STEPS`, its list of steps. `agent.own_plan` says what gives them.

**A diagram of the project** is here too, by the same facts (step 25, WP-468): the pieces of its versions' sources, under a name of its own in place of a plan's id (`of_diagram`).
A version that removed it has no text, and was seen where anything gave it (`versions`).

**A log an older build wrote** may lack `at` of a section, `place` of a write and `as` of a task: the first two parts of WP-466 wrote none. What lacks what it needs is no look, and
nothing of it raises."""
import sys
from bisect import bisect_right
from functools import cached_property
from typing import Dict, Iterable, List, NamedTuple, Optional, Set, Tuple

from .types import EARLIER

# How much of a text was seen: `project_task_store`'s `ALL`, `PART` and `NONE`, written out, since the window loads this module and no store. A test holds them together.
ALL, PART, NONE = 'all', 'part', 'none'

# The names an agent's own plan goes by here in place of a plan's id (`agent.own_plan`): the session's document, and the agent's list of steps.
SESSION, STEPS = 'session', 'steps'

Span = Tuple[int, int]


def of_diagram(diagram_id: str) -> str:
    """The name a named diagram of a project goes by here in place of a plan's id, as no plan does."""
    return f'diagram:{diagram_id}'


class _Task(NamedTuple):
    revisions: Set[int]  # those whose words were given whole
    states: Set[int]
    pages: Dict[int, List[Span]]  # by revision, of its words


def _joined(spans: Iterable[Span]) -> List[Span]:
    """The pieces in their order, those that touch made one."""
    made: List[Span] = []
    for start, end in sorted(spans):
        if made and start <= made[-1][1]:
            made[-1] = made[-1][0], max(end, made[-1][1])
        else:
            made.append((start, end))
    return made


def _carried(spans: Iterable[Span], place: dict) -> List[Span]:
    """What was seen of a version, as pieces of the one made from it, in which the `was` characters from `at` on are `now` others."""
    at, end, more = place['at'], place['at'] + place['was'], place['now'] - place['was']
    made: List[Span] = []
    for start, to in _joined(spans):
        if start <= at and to >= end:
            made.append((start, to + more))
            continue
        if start < at:
            made.append((start, min(to, at)))
        if to > end:
            made.append((max(start, end) + more, to + more))
    return made


def _piece(given: Optional[dict], at: Optional[int]) -> List[Span]:
    """The piece a range names, of what begins at `at`; none where a part of it is not said."""
    if given is None or at is None or given.get('from') is None or given.get('to') is None:
        return []
    return [(at + given['from'], at + given['to'])]


def place(old: str, new: str) -> dict:
    """Where a text differs from the one it was made from, for `_carried`: all before and after it is the same in both."""
    def alike(most: int, same) -> int:
        """The greatest length, `most` at most, at which the two are the same."""
        low = 0
        while low < most:
            middle = (low + most + 1) // 2
            if same(low, middle):
                low = middle
            else:
                most = middle - 1
        return low
    least = min(len(old), len(new))
    begins = alike(least, lambda low, high: old[low:high] == new[low:high])
    ends = alike(least - begins, lambda low, high: old[len(old) - high:len(old) - low] == new[len(new) - high:len(new) - low])
    return {'at': begins, 'was': len(old) - begins - ends, 'now': len(new) - begins - ends}


class PlanLooks:
    """What was given of plans by `gave`, each a `types.PLAN_GIVEN`, in the order of the request. Taken apart once, where it is first asked."""

    def __init__(self, gave: Iterable[dict] = ()):
        self._gave = list(gave)

    def more(self, facts: Iterable[dict]) -> 'PlanLooks':
        """These, and what came after them."""
        return PlanLooks([*self._gave, *facts])

    @cached_property
    def read_here(self) -> 'PlanLooks':
        """What the reading of this run gave: without the results of the session's earlier runs, and without what the agent wrote, which no result gave."""
        return PlanLooks(facts for facts in self._gave if not facts.get(EARLIER) and facts.get('wrote') is None)

    def told(self, plan: str, text: str) -> bool:
        """Whether the last that was said of a section whose text has the hash `text` is that the agent has it already (`again`), and not the text."""
        for facts in reversed(self._gave):
            if facts.get('plan') != plan:
                continue
            if facts.get('again') == text:
                return True
            if any(each.get('text') == text for each in facts.get('sections') or ()):
                return False
        return False

    @property
    def any(self) -> bool:
        """Whether anything of a plan was given: known without taking it apart."""
        return bool(self._gave)

    @cached_property
    def _found(self) -> Tuple[Dict[str, Dict[int, List[Span]]], Dict[Tuple[str, int], _Task]]:
        texts: Dict[str, Dict[int, List[Span]]] = {}
        tasks: Dict[Tuple[str, int], _Task] = {}
        for facts in self._gave:
            plan, version, wrote = facts.get('plan'), facts.get('version'), facts.get('wrote')
            if plan is None:
                continue
            for each in facts.get('tasks') or ():
                if None not in (each.get('number'), each.get('revision'), each.get('state')):
                    self._task(tasks.setdefault((plan, each['number']), _Task(set(), set(), {})), each)
            if version is None:
                continue
            of = texts.setdefault(plan, {})
            spans: List[Span] = []
            if wrote is not None:  # the version before is not looked at any more: all that was seen of it and stands is here
                spans += _carried(of.pop(wrote.get('before'), ()), wrote['place']) if wrote.get('place') is not None else []
            spans += _piece(facts.get('document'), 0)
            # A line that a section was given before (`again`) needs nothing here: it counts as the text it speaks of while that is in the request, whose own facts say it then.
            for each in facts.get('sections') or ():
                spans += _piece(each, each.get('at'))
            if spans:
                of[version] = _joined([*of.get(version, ()), *spans])
        return texts, tasks

    @staticmethod
    def _task(seen: _Task, each: dict) -> None:
        revision, words = each['revision'], each.get('words') or {}
        seen.states.add(each['state'])
        page = _piece(words, 0)
        if page:
            seen.pages[revision] = _joined([*seen.pages.get(revision, ()), *page])
        if each.get('whole') or each.get('as') in seen.revisions or page and seen.pages[revision] == [(0, words.get('of'))]:
            seen.revisions.add(revision)

    def words(self, plan: str, number: int, revision: int) -> bool:
        """Whether the agent was given all the words of a task as they are at that revision."""
        found = self._found[1].get((plan, number))
        return found is not None and revision in found.revisions

    def state(self, plan: str, number: int) -> Optional[int]:
        """The newest state of a task the agent was shown; None for none."""
        found = self._found[1].get((plan, number))
        return None if found is None else max(found.states)

    def versions(self, plan: str) -> List[int]:
        """The versions of a plan's document of which something was given, the newest first."""
        return sorted(self._found[0].get(plan, ()), reverse=True)

    def pieces(self, plan: str, version: int, start: int, end: int) -> List[Span]:
        """The pieces that were given of what stands from `start` to `end` in a version."""
        spans = self._found[0].get(plan, {}).get(version, [])
        made: List[Span] = []
        for index in range(max(0, bisect_right(spans, (start, sys.maxsize)) - 1), len(spans)):  # they are in their order, and none reaches into the next
            begins, ends = spans[index]
            if begins >= end:
                break
            if ends > start:
                made.append((max(begins, start), min(ends, end)))
        return made

    def part(self, plan: str, version: int, text: str, start: int, end: int) -> str:
        """How much was given of what stands from `start` to `end` in the `text` of a version: `ALL`, but for blank lines between two pieces, `PART` or `NONE`."""
        within = self.pieces(plan, version, start, end)
        if not any(text[begins:ends].strip() for begins, ends in within):
            return NONE
        gaps = zip([start, *(ends for _begins, ends in within)], [*(begins for begins, _ends in within), end])
        return PART if any(text[begins:ends].strip() for begins, ends in gaps) else ALL


__all__ = ['ALL', 'NONE', 'PART', 'PlanLooks', 'SESSION', 'STEPS', 'of_diagram', 'place']
