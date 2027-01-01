"""A plan the agent keeps (step 10, WP-265): `update_plan`, a tool of an agent's loop's own, by which its model keeps a
short list of the steps of its task, each pending, in progress or completed, and the person sees it as it stands. No
widgets.

**The tool is the loop's own,** placed as the tools of sub-agents are (`agent.subagents`): a placeholder registered
under the source `agents` (`tools.registry.AGENTS`), never offered to an outside MCP client, whose call (`tureen tools
call update_plan`) ends in words; and the live one (`UpdatePlan` with the agent's context), put in its place each
stretch of a run that has it on (`ToolSet.putting`, `agent.loop`), for the run's first agent and for each sub-agent,
which has it whenever the run has it on. A recipe's run, alone or as a sub-agent, never has it: a recipe names its
tools, and this is not one it may name.

**A call gives the whole plan:** `plan`, a list of at most `MOST_STEPS` steps, each `{step, status}`, its text 1 to
`STEP_CHARS` characters once stripped and its status one of `STATUSES`; and `explanation`, at most `EXPLANATION_CHARS`
characters. A plan that does not fit is the call's error, in words that say which bound, and nothing is written.
Nothing is held about how many steps are in progress. A call with no steps clears the plan (WP-282, point 26): its
activity is written with none, and the model reads `CLEARED`.

**Or it marks steps** (WP-477): `marks`, each the number of a step of the plan as it stands (`standing`) and its new status. Nothing else of the plan changes (`marked`), so no model
writes a long list again to mark one step of it.

**No plan is replaced or cleared that the agent was not given whole** (WP-477, `agent.own_plan`): such a call is the call's error, in words that say how to read it, and `new`, true, is the word that
begins a new one all the same. Its activity says then how many steps the one it took the place of had (`replaces`). Marks change no step's words, and are always taken.

**Written as an activity** of the type `plan` (`events.ACTIVITY_SNAPSHOT`), one for each call that fits, by the live
tool through its agent's context, marked with its owner (`agent.owner`), with one id for every plan of one agent
(`activity_id`), so that each stands in place of the one before: `plan` for the run's first agent, `plan-<its id>`
for a sub-agent. Its content: `steps`, each `{step, status}`, the text cleaned as outside text; `explanation` where one
was given, cleaned the same; and `callId`, the call's id. The model reads `UPDATED` (`CLEARED`) and nothing else.
The calls of one reply run one after another, in the order they came (`Tool.in_turn`): each stands in place of the
one before, so run at once the plan left would be whichever call ended last.

**Never asked about, never counted.** Its class is `read`, and it is marked `Tool.unasked`: the policy lets its call
run before the limits and the asking, whatever the profile and the settings (`policy.BY_OWN`); and its result is marked
in its facts (`tools.types.PLAN`), so that it is not counted toward Maximum tool calls (`Executor._fold`), nor held as
one while it runs (`agent.owner.Held`). For the stuck check it is a call as any: the same plan written again and again
is a loop.

**A summary keeps it** (`agent.summary`): the newest plan of the agent at or before the part a summary takes in
(`newest`), as written (`written`), is kept on the summary's record and follows its note word for word; one cleared
(`cleared`) keeps none.

**The session's plan** (step 12, WP-282, points 13, 35 and 36): its orchestrator's newest plan, in whichever run of the
session it was written, read from the runs' logs (`session_plan`, over `RunStore.newest_activity`: one query over the
session's events, newest first, its current runs alone), a cleared one being none. A sub-agent's is its run's alone.
The engine gives it with the plans of the newest run's sub-agents (`sessions/plan`, `answer`). A run of the kind
`agent` is given it once, as its first agent begins, where it was written in an earlier run and has a step not
completed (`given`): one `CUSTOM` event `events.PLAN_GIVEN` keeps the note's words (`note_words`), written before the
run's first request, and every request of the run reads it from there, a message of the user's role after the
person's message, joined to it (`chat_run.context_of`). The session's plan document follows it in the same event, or
stands there alone (WP-334, `agent.plan_document.noted`). A run that writes its own plan goes on as before; a summary
that takes the note in keeps the plan it gave.

**A sub-agent's plan given** (step 12, WP-284, points 38 to 40): `spawn_agent`'s `plan`, a list of steps' texts
(`from_texts`, held to the bounds above), is written as the child's first plan, every step pending, under its id, and
kept as the child's own `events.PLAN_GIVEN` (`started`), whose words (`STARTED` and the plan as compact JSON) follow
its task, joined to it, in every request it sends; from then on the plan is the child's. `wait_agent` and `list_agents`
give how far each child's plan has come (`progress`)."""
from dataclasses import dataclass
import json
import re
from gettext import gettext as _
from typing import Any, Optional

from ..cli.output import MARK, clean
from ..engine import events as ev
from ..run_words import PLAN_LEFT_OUT
from ..tools.types import PLAN, PLAN_GIVEN, READ, Tool, ToolContext, ToolError, ToolResult
from . import own_plan
from . import owner as owners

NAME = 'update_plan'
# The activity's type (`events.ACTIVITY_SNAPSHOT`), and the id of the first agent's plan; a sub-agent's is
# `plan-<its id>`.
TYPE = 'plan'
# A step's status: not begun, under way, done.
PENDING, IN_PROGRESS, COMPLETED = 'pending', 'in_progress', 'completed'
STATUSES = (PENDING, IN_PROGRESS, COMPLETED)
MOST_STEPS = 50
STEP_CHARS = 500
EXPLANATION_CHARS = 1000
# How many of the places a passage is found at are named (`replaced`).
NAMED_PLACES = 5
# Words a model reads, in English: proposed by the lead (WP-265), for the user to read at the stop.
DESCRIPTION = ('Keep a short plan of this task: give the whole list of steps, each pending, in_progress or completed, '
               'or marks alone to change their status. Use it for work of several steps, update it as steps are finished or the '
               'plan changes, and keep at most one step in_progress. The person sees the plan as it stands. Skip it '
               'for a task of one or two steps. Call it with an empty list to clear a plan that no longer applies.')
ONE_OF = 'Give either plan, the whole list, or marks, the status of steps by their number.'
NO_LIST = 'There is no plan whose steps could be marked: give the whole list with plan.'
NO_STEP = 'There is no step {0}, so nothing was marked: the plan has {1}, numbered from 1.'
UPDATED = 'Plan updated.'
CLEARED = 'Plan cleared.'
# The note a later run of the session is given (WP-282, point 36): the plan as compact JSON between the two lines.
# Words a model reads, in English.
GIVEN = 'Your plan as you last wrote it with update_plan, in an earlier run of this session:'
LEFT = 'Steps not completed: {0} of {1}.'
# What the steps are called in the one sentence that stands in their place where they have no room (WP-477, `agent.own_note.no_room`), in that note and in a summary's.
NAMED = 'Your plan as you last wrote it with update_plan in an earlier run of this session, with {0} steps'
SUMMARISED_NAMED = 'Your plan as you last wrote it with update_plan before this summary, with {0} steps'
# Before an approved plan's text, in a note of a summary made before the plan document was given in its place (WP-334).
APPROVED = 'The plan as the person approved it:'
# What a sub-agent reads with the plan the agent that started it gave it (WP-284, point 39), the plan as compact JSON
# on the line after. Words a model reads, in English.
STARTED = ('Your plan, written by the agent that started you. It is yours: keep it with update_plan, and change it if '
           'the work needs it.')
INPUT = {
    'type': 'object',
    'properties': {
        'plan': {'type': 'array', 'description': 'The whole plan, in order; an empty list clears it.',
                 'items': {'type': 'object',
                           'properties': {'step': {'type': 'string', 'description': 'What the step does, briefly.'},
                                          'status': {'type': 'string', 'enum': list(STATUSES)}},
                           'required': ['step', 'status'], 'additionalProperties': False}},
        'marks': {'type': 'array', 'description': 'In place of plan: the status of steps by number, from 1.',
                  'items': {'type': 'object',
                            'properties': {'step': {'type': 'integer'}, 'status': {'type': 'string', 'enum': list(STATUSES)}},
                            'required': ['step', 'status']}},
        'new': {'type': 'boolean', 'description': 'Replace a plan you were not given whole.'},
        'explanation': {'type': 'string', 'description': 'Why the plan changed, briefly; optional.'}},
    'additionalProperties': False,
}

_SURROGATE = re.compile('[\ud800-\udfff]')


def placeholder() -> str:
    """What a call of the placeholder says (`update_plan` outside an agent's run)."""
    return f'{NAME} is a tool of an agent\'s run alone; it cannot be called here.'


def activity_id(owner: Optional[str]) -> str:
    """The id of every plan of the agent `owner` (None, the run's first)."""
    return TYPE if owner is None else f'{TYPE}-{owner}'


def cleaned(text: str) -> str:
    """Text a model wrote, cleaned as outside text, a lone surrogate marked: as a plan, and a question of the agent's
    (`agent.ask_user`), keep it."""
    return _SURROGATE.sub(MARK, clean(text))


def replaced(text: str, old: str, new: str, missing: str, twice: str) -> str:
    """`text` with the one place `old` is at replaced by `new`, found character for character, as a passage of the plan
    document (`agent.plan_document`) and of a named diagram (`agent.draw_diagram`) is; ToolError where it is at none, in the
    words `missing`, or at more, in the words `twice`, which take how many and the lines of the first."""
    places: list = []
    at = text.find(old)
    while at != -1:
        places.append(at)
        at = text.find(old, at + 1)
    if not places:
        raise ToolError(missing)
    if len(places) > 1:
        lines = [str(text.count('\n', 0, place) + 1) for place in places[:NAMED_PLACES]]
        raise ToolError(twice.format(len(places), ', '.join(lines) + (', …' if len(places) > NAMED_PLACES else '')))
    return text[:places[0]] + new + text[places[0] + len(old):]


def checked(args: dict) -> dict:
    """The activity's content for a call's arguments, but its `callId`: ToolError, in words that say which bound,
    for a plan that does not fit."""
    steps = args.get('plan')
    if not isinstance(steps, list):
        raise ToolError('The plan is a list of steps.')
    if len(steps) > MOST_STEPS:
        raise ToolError(f'The plan has {len(steps)} steps; it may have at most {MOST_STEPS}.')
    made = []
    for number, given in enumerate(steps, 1):
        text = given.get('step') if isinstance(given, dict) else None
        status = given.get('status') if isinstance(given, dict) else None
        if not isinstance(text, str) or not text.strip():
            raise ToolError(f'Step {number} has no text.')
        if len(text.strip()) > STEP_CHARS:
            raise ToolError(f'Step {number} is {len(text.strip())} characters long; a step may have at most '
                            f'{STEP_CHARS}.')
        if status not in STATUSES:
            raise ToolError(f'Step {number} has the status {status!r}; a step is {", ".join(STATUSES)}.')
        made.append({'step': cleaned(text.strip()), 'status': status})
    content: dict = {'steps': made}
    explanation = args.get('explanation')
    if explanation is not None:
        if not isinstance(explanation, str):
            raise ToolError('The explanation is text.')
        if len(explanation) > EXPLANATION_CHARS:
            raise ToolError(f'The explanation is {len(explanation)} characters long; it may have at most '
                            f'{EXPLANATION_CHARS}.')
        content['explanation'] = cleaned(explanation)
    return content


def last(history, owner: Optional[str] = None) -> Optional[dict]:
    """The plan of the agent `owner` as it stands by its run's log (`history`), as written: the newest it wrote in the run, else the one it was given
    (`events.PLAN_GIVEN`); None where there is none, and one cleared where that is the newest (`cleared`)."""
    plan = newest(history, owner)
    if plan is None:
        found = given_in(history, owner)
        plan = found[1].get('plan') if found is not None and isinstance(found[1].get('plan'), dict) else None
    return plan


def standing(context: Any) -> Optional[dict]:
    """The plan of the agent whose `context` it is as it stands, as written: `last`'s, else, of the run's first agent, the session's; None where there is none
    or it was cleared."""
    owner = owners.of(context)
    plan = last(context.history(), owner)
    if plan is None and owner is None:
        plan = session_plan(context.newest_activity(TYPE)).plan
    return None if plan is None or cleared(plan) else plan


def marked(args: dict, plan: Optional[dict]) -> dict:
    """The activity's content, but its `callId`, where a call marks the steps of the plan `plan`, as written, by their numbers (WP-477): that plan with the new statuses, and nothing else
    of it changed but the explanation where one is given. ToolError, in words a model reads, for marks that do not fit it."""
    if plan is None:
        raise ToolError(NO_LIST)
    made = [dict(step) for step in plan['plan']]
    for mark in args['marks']:
        if not 1 <= mark['step'] <= len(made):
            raise ToolError(NO_STEP.format(mark['step'], f'{len(made)} step{"" if len(made) == 1 else "s"}'))
        made[int(mark['step']) - 1]['status'] = mark['status']
    return {**checked({'explanation': plan.get('explanation'), **args, 'plan': []}), 'steps': made}


class UpdatePlan(Tool):
    """`update_plan`: the placeholder with no context, the live tool with the context of the agent whose it is (the
    loop's, a `RunContext` or an `agent.owner.Owned`)."""
    name = NAME
    description = DESCRIPTION
    input_schema = INPUT
    read_only = True
    unasked = True
    in_turn = True

    def __init__(self, context: Any = None):
        self.context = context
        self.title = _('Keep a Plan')

    def risk(self, args, ctx: ToolContext):
        if self.context is None:
            raise ToolError(placeholder())
        return READ

    def run(self, args, ctx: ToolContext, cancel) -> ToolResult:
        facts = {PLAN: True}
        if self.context is None:
            return ToolResult(error=placeholder(), facts=facts)
        try:
            if bool(args.get('marks')) == ('plan' in args):
                raise ToolError(ONE_OF)
            content = checked(args) if 'plan' in args else {}
            plan = standing(self.context)
            content = content or marked(args, plan)
        except ToolError as exc:
            return ToolResult(error=str(exc), facts=facts)
        steps = plan['plan'] if plan is not None else []
        was, now = own_plan.steps_text(steps), own_plan.steps_text(content['steps'])
        before = own_plan.steps_version(was) if steps else None
        if 'plan' in args and was != now and before is not None and not own_plan.has(own_plan.seen_by(ctx), own_plan.STEPS, before, was):
            if args.get('new') is not True:
                words, held = own_plan.steps_unseen(self.context, ctx, steps)
                return ToolResult(error=words, facts={**facts, **held})
            content['replaces'] = len(steps)
        gave = own_plan.wrote(own_plan.STEPS, own_plan.steps_version(now), now, before, was, 'plan' in args)
        own_plan.keep(ctx, gave)
        content['callId'] = ctx.call_id
        self.context.emit(ev.activity_snapshot(activity_id(owners.of(self.context)), TYPE, content))
        return ToolResult(summary=UPDATED if content['steps'] else CLEARED, facts={**facts, PLAN_GIVEN: gave})


def plan_tools() -> list:
    """The placeholder, to register under `tools.registry.AGENTS`."""
    return [UpdatePlan()]


def written(content: Any) -> Optional[dict]:
    """A plan as an activity holds it, as a summary keeps it and its note gives it: `{plan: steps, explanation}`, the
    explanation only where there is one, the steps empty for one cleared; None for what is no plan's content."""
    if not isinstance(content, dict) or not isinstance(content.get('steps'), list):
        return None
    made: dict = {'plan': content['steps']}
    if isinstance(content.get('explanation'), str):
        made['explanation'] = content['explanation']
    return made


def is_plan(event: dict, owner: Optional[str] = None) -> bool:
    """Whether a log event is a plan of the agent `owner`."""
    return (event.get('type') == ev.ACTIVITY_SNAPSHOT and event.get('activityType') == TYPE
            and owners.mine(event, owner))


def kept_gave(plan: Optional[dict], more: dict, left: Optional[str] = None) -> dict:
    """What a summary's record keeps beside the plan `plan`, as written (None for none), that no model is sent: `more`, with the plan's steps among what its note gives
    (`agent.own_plan`), but where that has one sentence in their place (`left`)."""
    if plan is None or left is not None:
        return more
    return {**more, PLAN_GIVEN: [own_plan.whole_steps(plan['plan']), *more.get(PLAN_GIVEN, ())]}


def cleared(plan: Optional[dict]) -> bool:
    """Whether a plan as written (`written`) is one a call with no steps cleared."""
    return isinstance(plan, dict) and not plan.get('plan')


def counted(plan: Optional[dict]) -> tuple:
    """(how many steps of a plan as written are completed, how many it has)."""
    steps = plan.get('plan') if isinstance(plan, dict) else None
    steps = steps if isinstance(steps, list) else []
    return sum(1 for step in steps if isinstance(step, dict) and step.get('status') == COMPLETED), len(steps)


def newest(history, owner: Optional[str] = None, through: Optional[int] = None) -> Optional[dict]:
    """The newest plan of the agent `owner` in a run's log (`history`, (sequence, event) in order), at or before the
    sequence `through` where given, as written (`written`): one cleared (`cleared`) where that is the newest, None for
    none written."""
    found = None
    for sequence, event in history:
        if through is not None and (sequence is None or sequence > through):
            continue
        if is_plan(event, owner):
            found = written(event.get('content')) or found
    return found


@dataclass(frozen=True)
class SessionPlan:
    """A session's plan (see the module): `plan` as written (`written`), None where there is none or it was cleared;
    `task_id`, the run it was written in (None with no plan); `current`, whether that run is the session's newest;
    `text`, the approved plan's text, where the session's plan was approved (WP-285: the session's mark)."""
    plan: Optional[dict] = None
    task_id: Optional[str] = None
    current: bool = False
    text: Optional[str] = None


def session_plan(found: Optional[dict], approval: Optional[dict] = None) -> SessionPlan:
    """The session's plan from what the store read (`RunStore.newest_activity` of the type `TYPE`: `newest`, the
    session's newest run, and `found`, the newest plan of its first agent with the run it was written in), with the
    text of the session's approval (`approval`, its mark `{at, taskId, text}`, WP-285) where there is one."""
    text = approval.get('text') if isinstance(approval, dict) and isinstance(approval.get('text'), str) else None
    activity = (found or {}).get('found')
    if not isinstance(activity, dict):
        return SessionPlan(text=text)
    plan = written(activity.get('content'))
    if plan is None or cleared(plan):
        return SessionPlan(text=text)
    return SessionPlan(plan, activity.get('taskId'), activity.get('taskId') == (found or {}).get('newest'), text)


def compact(plan: dict) -> str:
    """A plan as written (`written`) as compact JSON, as every note a model reads gives it."""
    return json.dumps(plan, ensure_ascii=False, separators=(',', ':'))


def finished(plan: Optional[dict]) -> bool:
    """Whether a plan as written has steps and every one is completed."""
    done, count = counted(plan)
    return 0 < count == done


def note_words(plan: dict) -> str:
    """The note's words for a plan as written: `GIVEN`, the plan as compact JSON as a summary's note gives it, and
    how many steps are not completed."""
    done, count = counted(plan)
    return '\n'.join((GIVEN, compact(plan), LEFT.format(count - done, count)))


def given(found: SessionPlan, task_id: str) -> Optional[dict]:
    """The value of the `events.PLAN_GIVEN` event the run `task_id` is given as it begins (see the module): the plan
    as written (`plan`), the run it was written in (`taskId`), how many steps are completed of how many (`done`,
    `count`) and the words every request of the run sends (`content`); None where the plan is not given: none, cleared,
    written in this run, or every step completed."""
    if found.plan is None or found.task_id is None or found.task_id == task_id:
        return None
    done, count = counted(found.plan)
    if done >= count:
        return None
    return {'plan': found.plan, 'taskId': found.task_id, 'done': done, 'count': count,
            PLAN_GIVEN: [own_plan.whole_steps(found.plan['plan'])], 'content': note_words(found.plan)}


def left_out(value: dict, words: str) -> dict:
    """That value where the steps have no room in the run's first request (WP-477): `words`, one sentence, in their place, and nothing that was given of them. It keeps the plan whole, which is the
    agent's as before."""
    return {**{key: item for key, item in value.items() if key != PLAN_GIVEN}, 'stepsSent': PLAN_LEFT_OUT, 'content': words}


def from_texts(texts: Any) -> Optional[dict]:
    """The activity's content, but its `callId`, of the plan `spawn_agent` gives a sub-agent (WP-284, point 38):
    `texts`, a list of steps' texts, each step pending, held to the bounds of `checked`; None for none or an empty
    list. ToolError, in words a model reads, for one that does not fit."""
    if not texts:
        return None
    if not isinstance(texts, list):
        raise ToolError('plan is a list of steps\' texts.')
    return checked({'plan': [{'step': text, 'status': PENDING} for text in texts]})


def started(plan: dict) -> dict:
    """The value of the `events.PLAN_GIVEN` of a sub-agent started with a plan (`from_texts`, as written): the plan,
    how many steps are completed of how many, and the words every request of the sub-agent sends after its task
    (`content`): `STARTED` and the plan as compact JSON."""
    done, count = counted(plan)
    return {'plan': plan, 'done': done, 'count': count, PLAN_GIVEN: [own_plan.whole_steps(plan['plan'])],
            'content': f'{STARTED}\n{compact(plan)}'}


def progress(plan: Optional[dict]) -> Optional[dict]:
    """What `wait_agent` and `list_agents` give of a sub-agent's plan as written (WP-284, point 40): `{done, steps,
    inProgress}`, how many steps are completed of how many and the text of the first in progress, left out where none
    is; None for no plan or one cleared."""
    if plan is None or cleared(plan):
        return None
    done, count = counted(plan)
    made: dict = {'done': done, 'steps': count}
    step = next((step['step'] for step in plan['plan'] if isinstance(step, dict) and step.get('status') == IN_PROGRESS
                 and isinstance(step.get('step'), str)), None)
    if step is not None:
        made['inProgress'] = step
    return made


def _shown(plan: dict) -> dict:
    """A plan as written (`written`) as `sessions/plan` gives it: `{steps, explanation?}`."""
    made: dict = {'steps': list(plan['plan'])}
    if 'explanation' in plan:
        made['explanation'] = plan['explanation']
    return made


def answer(found: SessionPlan, agents) -> dict:
    """`sessions/plan`'s result: the session's plan (`found`) as it stands, the run it was written in and whether that
    is the session's newest, how many steps are completed of how many, and `text`, the approved plan's text (null
    where the session's plan was not approved); and `agents`, each sub-agent of the newest run that has a plan, as (id, name, state, its
    plan's activity content), in the order they were started, a cleared one left out."""
    done, count = counted(found.plan)
    made: list = []
    for agent_id, name, state, content in agents:
        plan = written(content)
        if plan is None or cleared(plan):
            continue
        mine, steps = counted(plan)
        made.append({'id': agent_id, 'name': name, 'state': state, 'plan': _shown(plan), 'done': mine,
                     'count': steps})
    return {'plan': _shown(found.plan) if found.plan is not None else None, 'taskId': found.task_id,
            'current': found.current, 'done': done, 'count': count, 'agents': made, 'text': found.text}


def is_given(event: dict, owner: Optional[str] = None) -> bool:
    """Whether a log event, or a row of `RunStore.context_details`' events, is a run's `events.PLAN_GIVEN` of the
    agent `owner` (None for the run's first), which has one at most."""
    return event.get('type') == ev.CUSTOM and event.get('name') == ev.PLAN_GIVEN and owners.mine(event, owner)


def given_in(history, owner: Optional[str] = None) -> Optional[tuple]:
    """(its sequence, its value) of the `events.PLAN_GIVEN` of the agent `owner` in a run's log (`history`, (sequence,
    event)); None for none."""
    return next(((sequence, event['value']) for sequence, event in history
                 if is_given(event, owner) and isinstance(event.get('value'), dict)), None)


__all__ = ['APPROVED', 'CLEARED', 'COMPLETED', 'DESCRIPTION', 'EXPLANATION_CHARS', 'GIVEN', 'INPUT', 'IN_PROGRESS', 'LEFT',
           'MOST_STEPS', 'NAME', 'NAMED', 'NAMED_PLACES', 'NO_LIST', 'NO_STEP', 'ONE_OF', 'PENDING', 'STARTED', 'STATUSES', 'STEP_CHARS', 'SUMMARISED_NAMED', 'SessionPlan', 'TYPE', 'UPDATED',
           'UpdatePlan', 'activity_id', 'answer', 'checked', 'cleaned', 'cleared', 'compact', 'counted', 'finished',
           'from_texts', 'given', 'given_in', 'is_given', 'is_plan', 'kept_gave', 'last', 'left_out', 'marked', 'newest', 'note_words', 'placeholder', 'plan_tools', 'progress',
           'replaced', 'session_plan', 'standing', 'started', 'written']
