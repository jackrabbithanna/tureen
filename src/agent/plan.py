"""A plan the agent keeps (step 10, WP-265): `update_plan`, a tool of an agent's loop's own, by which its model keeps a
short list of the steps of its task, each pending, in progress or completed, and the person sees it as it stands. No
widgets.

**The tool is the loop's own,** placed as the tools of sub-agents are (`agent.subagents`): a placeholder registered
under the source `agents` (`tools.registry.AGENTS`), never offered to an outside MCP client, whose call (`tureen tools
call update_plan`) ends in words; and the live one (`UpdatePlan` with the agent's context), put in its place each
stretch of a run that has it on (`ToolSet.putting`, `agent.loop`), for the run's first agent and for each sub-agent,
which has it whenever the run has it on. A recipe's run, alone or as a sub-agent, never has it: a recipe names its
tools, and this is not one it may name.

**Each call gives the whole plan:** `plan`, a list of at least one and at most `MOST_STEPS` steps, each `{step,
status}`, its text 1 to `STEP_CHARS` characters once stripped and its status one of `STATUSES`; and `explanation`, at
most `EXPLANATION_CHARS` characters. A plan that does not fit is the call's error, in words that say which bound, and
nothing is written. Nothing is held about how many steps are in progress.

**Written as an activity** of the type `plan` (`events.ACTIVITY_SNAPSHOT`), one for each call that fits, by the live
tool through its agent's context, marked with its owner (`agent.owner`), with one id for every plan of one agent
(`activity_id`), so that each stands in place of the one before: `plan` for the run's first agent, `plan-<its id>`
for a sub-agent. Its content: `steps`, each `{step, status}`, the text cleaned as outside text; `explanation` where one
was given, cleaned the same; and `callId`, the call's id. The model reads `UPDATED` and nothing else.

**Never asked about, never counted.** Its class is `read`, and it is marked `Tool.unasked`: the policy lets its call
run before the limits and the asking, whatever the profile and the settings (`policy.BY_OWN`); and its result is marked
in its facts (`tools.types.PLAN`), so that it is not counted toward Maximum tool calls (`Executor._fold`), nor held as
one while it runs (`agent.owner.Held`). For the stuck check it is a call as any: the same plan written again and again
is a loop.

**A summary keeps it** (`agent.summary`): the newest plan of the agent at or before the part a summary takes in
(`newest`), as written (`written`), is kept on the summary's record and follows its note word for word."""
import re
from gettext import gettext as _
from typing import Any, Optional

from ..cli.output import MARK, clean
from ..engine import events as ev
from ..tools.types import PLAN, READ, Tool, ToolContext, ToolError, ToolResult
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
# Words a model reads, in English: proposed by the lead (WP-265), for the user to read at the stop.
DESCRIPTION = ('Keep a short plan of this task: call it with the whole list of steps each time, each step pending, '
               'in_progress or completed. Use it for work of several steps, update it as steps are finished or the '
               'plan changes, and keep at most one step in_progress. The person sees the plan as it stands. Skip it '
               'for a task of one or two steps.')
UPDATED = 'Plan updated.'
INPUT = {
    'type': 'object',
    'properties': {
        'plan': {'type': 'array', 'description': 'The whole plan, in order.',
                 'items': {'type': 'object',
                           'properties': {'step': {'type': 'string', 'description': 'What the step does, briefly.'},
                                          'status': {'type': 'string', 'enum': list(STATUSES)}},
                           'required': ['step', 'status'], 'additionalProperties': False}},
        'explanation': {'type': 'string', 'description': 'Why the plan changed, briefly; optional.'}},
    'required': ['plan'],
    'additionalProperties': False,
}

_SURROGATE = re.compile('[\ud800-\udfff]')


def placeholder() -> str:
    """What a call of the placeholder says (`update_plan` outside an agent's run)."""
    return f'{NAME} is a tool of an agent\'s run alone; it cannot be called here.'


def activity_id(owner: Optional[str]) -> str:
    """The id of every plan of the agent `owner` (None, the run's first)."""
    return TYPE if owner is None else f'{TYPE}-{owner}'


def _cleaned(text: str) -> str:
    return _SURROGATE.sub(MARK, clean(text))


def checked(args: dict) -> dict:
    """The activity's content for a call's arguments, but its `callId`: ToolError, in words that say which bound,
    for a plan that does not fit."""
    steps = args.get('plan')
    if not isinstance(steps, list) or not steps:
        raise ToolError('The plan has no step: give at least one.')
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
        made.append({'step': _cleaned(text.strip()), 'status': status})
    content: dict = {'steps': made}
    explanation = args.get('explanation')
    if explanation is not None:
        if not isinstance(explanation, str):
            raise ToolError('The explanation is text.')
        if len(explanation) > EXPLANATION_CHARS:
            raise ToolError(f'The explanation is {len(explanation)} characters long; it may have at most '
                            f'{EXPLANATION_CHARS}.')
        content['explanation'] = _cleaned(explanation)
    return content


class UpdatePlan(Tool):
    """`update_plan`: the placeholder with no context, the live tool with the context of the agent whose it is (the
    loop's, a `RunContext` or an `agent.owner.Owned`)."""
    name = NAME
    description = DESCRIPTION
    input_schema = INPUT
    read_only = True
    unasked = True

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
            content = checked(args)
        except ToolError as exc:
            return ToolResult(error=str(exc), facts=facts)
        content['callId'] = ctx.call_id
        self.context.emit(ev.activity_snapshot(activity_id(owners.of(self.context)), TYPE, content))
        return ToolResult(summary=UPDATED, facts=facts)


def plan_tools() -> list:
    """The placeholder, to register under `tools.registry.AGENTS`."""
    return [UpdatePlan()]


def written(content: Any) -> Optional[dict]:
    """A plan as an activity holds it, as a summary keeps it and its note gives it: `{plan: steps, explanation}`, the
    explanation only where there is one; None for what is no plan's content."""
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


def newest(history, owner: Optional[str] = None, through: Optional[int] = None) -> Optional[dict]:
    """The newest plan of the agent `owner` in a run's log (`history`, (sequence, event) in order), at or before the
    sequence `through` where given, as written (`written`); None for none."""
    found = None
    for sequence, event in history:
        if through is not None and (sequence is None or sequence > through):
            continue
        if is_plan(event, owner):
            found = written(event.get('content')) or found
    return found


__all__ = ['COMPLETED', 'DESCRIPTION', 'EXPLANATION_CHARS', 'INPUT', 'IN_PROGRESS', 'MOST_STEPS', 'NAME', 'PENDING',
           'STATUSES', 'STEP_CHARS', 'TYPE', 'UPDATED', 'UpdatePlan', 'activity_id', 'checked', 'is_plan', 'newest',
           'placeholder', 'plan_tools', 'written']
