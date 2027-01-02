"""What an agent has seen of its own plan (step 25, WP-477): of the session's plan document (`agent.plan_document`) and of its list of steps (`agent.plan`), so that it replaces
neither where it was not given all of it. No widgets, and nothing is written here but a text kept under a handle.

**It is said as of a project's plan** (`tools.plan_looks`): what gave a text says so in its facts, under `types.PLAN_GIVEN`, and what the agent has seen is what was in the request that its reply
answered. The document is there under the name `SESSION`, by the number of its version: one that was restored is another version, though it reads as an older one did. The list is under
`STEPS`, as its JSON (`steps_text`), by a number made from that, since a list has none. Such facts are on:

- a result of `write_plan` and of `update_plan`, with what it was made from (`wrote`), by which what was seen of the version before is carried over;
- the note of the session's plan (`events.PLAN_GIVEN`), a list of them, for what it gives of the texts (`agent.own_note`): none for a line that they stand above;
- a page of `read_result` of a handle that holds the plan (`HELD`, `holds`);
- a summary's record, beside what it keeps of the plan (`agent.summary.Summary.gave`);
- the answer to a plan's question (`events.PLAN_ANSWERED`), for an answer of the agent's that became the document.

**The calls of one reply:** what the agent itself wrote in an earlier one counts (`keep`, `seen_by`), since nobody else writes a session's plan while a run is at work; what it read in one does not.

**A log of an older build** has none of it: there the agent is refused once, and reads.

Words a model reads are English and not translated."""
import hashlib
import json
from typing import Any, Dict, Iterable, List, Optional

from ..context import estimate_tokens
from ..engine import events as ev
from ..tools.plan_looks import ALL, SESSION, STEPS, PlanLooks, place
from ..tools.plan_rewrite import too_long
from ..tools.types import READ_RESULT, ToolContext, how_to_read
from . import owner as owners

# Beside what names the handle a text of the plan is kept under, in an `events.PLAN_GIVEN` or `events.SUMMARY` event, and in the facts of a result: `{digest, words, handle, plan, version}`, the
# text's SHA-256, the words that name it, the handle, and what it holds, so that a later note names the same one for the same text. A log of an older build has the first two alone.
HELD = 'planTextHeld'
# The same of the list of steps in such an event, where it was left out for want of room (`agent.own_note`).
STEPS_HELD = 'planStepsHeld'
# What the calls of a reply share of what the agent wrote in them (`ToolContext.shared`).
WRITTEN = 'ownPlan'
UNSEEN_DOCUMENT = ('Nothing was written: version {0} of the plan document is ~{1:,} tokens long, and you have not been given all of it. Before you write, read all of it: {2}. '
                   'To change a part, give old_text and new_text. For a new plan in its place, add new: true.')
# The same where the run cannot read it, and where the model could never write it whole.
UNREADABLE_DOCUMENT = ('Nothing was written: version {0} of the plan document is ~{1:,} tokens long, you have not been given all of it, and this run cannot read it. '
                       'To change a part, give old_text and new_text. For a new plan in its place, add new: true.')
LONG_DOCUMENT = ('Nothing was written: version {0} of the plan document is ~{1:,} tokens long, too long for you to write it whole again. '
                 'Change one passage of it with old_text and new_text. For a new plan in its place, add new: true.')
UNSEEN_STEPS = ('Nothing was changed: your plan has {0} steps, and you have not been given all of them. Before you write, read all of them: {1}. '
                'To change the status of steps, give marks. For a new plan in its place, add new: true.')
UNREADABLE_STEPS = ('Nothing was changed: your plan has {0} steps, you have not been given all of them, and this run cannot read them. '
                    'To change the status of steps, give marks. For a new plan in its place, add new: true.')


class Unseen(Exception):
    """What a call would replace was not all given to the agent: the `version`, and its `text`."""

    def __init__(self, version: int, text: str):
        super().__init__(version)
        self.version, self.text = version, text


def steps_text(steps: Iterable[dict]) -> str:
    """A list of steps as what was seen of it goes by; '' for none."""
    steps = list(steps)
    return json.dumps(steps, ensure_ascii=False, separators=(',', ':')) if steps else ''


def steps_version(text: str) -> int:
    """The number a list goes by, of its text."""
    return int(hashlib.sha256(text.encode('utf-8', 'replace')).hexdigest()[:12], 16)


def whole(plan: str, version: int, text: str) -> dict:
    """What gave all of a text."""
    return {'plan': plan, 'version': version, 'document': {'from': 0, 'to': len(text), 'of': len(text)}}


def whole_steps(steps: Iterable[dict]) -> dict:
    text = steps_text(steps)
    return whole(STEPS, steps_version(text), text)


def wrote(plan: str, version: int, text: str, before: Optional[int], was: str, all_of_it: bool) -> dict:
    """What the agent's own call wrote: `text`, as `version`, in place of `was`, the version `before` (None for none). Where it wrote only a part (`all_of_it` is false), what it had seen of that is
    carried over and no more."""
    made = whole(plan, version, text) if all_of_it and text else {'plan': plan, 'version': version}
    return {**made, 'wrote': {'form': 'whole' if all_of_it else 'passage', 'before': before, 'place': place(was, text)}}


def seen_by(ctx: ToolContext) -> PlanLooks:
    """What the agent whose call it is has seen of plans, with what it wrote in the calls of this reply before."""
    looks = ctx.plan_looks() if ctx.plan_looks is not None else PlanLooks()
    return looks.more((ctx.shared or {}).get(WRITTEN, ()))


def keep(ctx: ToolContext, facts: dict) -> None:
    """Have the later calls of this reply know what this one wrote."""
    if ctx.shared is not None:
        ctx.shared.setdefault(WRITTEN, []).append(facts)


def has(looks: PlanLooks, plan: str, version: int, text: str) -> bool:
    """Whether the agent was given all of a version's text."""
    return not text.strip() or looks.part(plan, version, text, 0, len(text)) == ALL


def _held(where: Any) -> List[dict]:
    found = [where.get(key) for key in (HELD, STEPS_HELD)] if isinstance(where, dict) else []
    return [held for held in found if isinstance(held, dict) and isinstance(held.get('words'), str)]


def _of_event(event: dict) -> List[dict]:
    """What an event of a run's log says of the handles of texts of the plan."""
    if event.get('type') == ev.CUSTOM and event.get('name') in (ev.PLAN_GIVEN, ev.SUMMARY):
        return _held(event.get('value'))
    if event.get('type') == ev.TOOL_CALL_RESULT:
        return _held(((event.get('metadata') or {}).get(ev.TUREEN) or {}).get('facts'))
    return []


def held(context: Any, plan: str, version: Optional[int], text: str, reads: bool, old: bool = True) -> dict:
    """The handle that `text` is kept under, as `HELD` says it: the one the run's log names for the same text, else the text is stored now, once, as a text of the run. `reads` says whether the
    run has `read_result`; `old`, that one an older build named will do, which says its handle in its words alone."""
    data = text.encode('utf-8')
    digest, owner = hashlib.sha256(data).hexdigest(), owners.of(context)
    for _sequence, event in reversed(context.history()):
        found = next((each for each in _of_event(event) if each.get('digest') == digest and (old or each.get('handle') is not None)), None) if owners.mine(event, owner) else None
        if found is not None:
            return {**found, 'plan': plan, 'version': version} if found.get('handle') is not None and version is not None else found
    name = context.store_artifact(data, 'text/plain', 'text')['name']
    words = f'It is kept as {name}. ' + how_to_read(name, ToolContext(reads_results=reads))
    return {'digest': digest, 'words': words, 'handle': name, 'plan': plan, 'version': version}


def holds(details: dict, owner: Optional[str]) -> Dict[str, dict]:
    """What each handle holds of the plan of the agent `owner`, as the session's log names them (`RunContext.context_details`): `{plan, version}`."""
    found: Dict[str, dict] = {}
    for event in details['events']:
        if not owners.mine(event, owner):
            continue
        ours = event.get('ours')
        if event['type'] == ev.TOOL_CALL_RESULT:
            every = _held((ours or {}).get('facts'))
        else:
            every = _held(ours) if event['type'] == ev.CUSTOM and event.get('name') in (ev.PLAN_GIVEN, ev.SUMMARY) else []
        for kept in every:
            if isinstance(kept.get('handle'), str) and type(kept.get('version')) is int:
                found[kept['handle']] = {'plan': kept.get('plan'), 'version': kept['version']}
    return found


def _reading(kept: dict) -> str:
    return f'{READ_RESULT} {json.dumps({"result": {"ref": kept["handle"]}})}'


def document_unseen(context: Any, ctx: ToolContext, unseen: Unseen) -> tuple:
    """(what the model is told where it would replace a document it has not all seen, the facts of the handle it is told)."""
    tokens = estimate_tokens(unseen.text)
    if too_long(unseen.text, ctx.rewrites_own):
        return LONG_DOCUMENT.format(unseen.version, tokens), {}
    if not ctx.reads_results:
        return UNREADABLE_DOCUMENT.format(unseen.version, tokens), {}
    kept = held(context, SESSION, unseen.version, unseen.text, True, old=False)
    return UNSEEN_DOCUMENT.format(unseen.version, tokens, _reading(kept)), {HELD: kept}


def steps_unseen(context: Any, ctx: ToolContext, steps: List[dict]) -> tuple:
    """The same of its list of steps."""
    if not ctx.reads_results:
        return UNREADABLE_STEPS.format(len(steps)), {}
    text = steps_text(steps)
    kept = held(context, STEPS, steps_version(text), text, True, old=False)
    return UNSEEN_STEPS.format(len(steps), _reading(kept)), {HELD: kept}


__all__ = ['HELD', 'SESSION', 'STEPS', 'STEPS_HELD', 'Unseen', 'document_unseen', 'has', 'held', 'holds', 'keep', 'seen_by', 'steps_text', 'steps_unseen', 'steps_version', 'whole', 'whole_steps',
           'wrote']
