"""The shared policy's settings: the limits on a run and when to ask, whose meaning the layering rule fixes.

Each waits for a window when a settings file is imported (`imports='confirm'`, step 9, WP-228): a file could widen what a
run may do. `approval.read` is stored as `never`; that it holds only inside the run's folders is the OS agent's rule. Every
setting here is shown on Preferences' Tools page. How long an approval is remembered is the answer's own (its options),
so no setting says it.
"""
from gettext import gettext as _

from .settings_descriptors import APPROVALS, LIMITS, Descriptor

ASKING = ('never', 'once_per_run', 'always')
# How many rounds of Tureen's tool calls a chat's model may make in one turn (`chat_run`).
CHAT_TOOL_ROUNDS = 'limits.chat_tool_rounds'
# How many sub-agents of an agent's run may work at once (`agent.subagents`).
AGENTS_AT_ONCE = 'limits.agents_at_once'
# How many minutes a run may work, every agent of it, before it stops and asks (`tools.policy.time_limit`).
MAX_MINUTES = 'limits.max_minutes'
# Whether an agent's run plans first, its calls that change anything refused until the person approves its plan (step
# 12, WP-285, `tools.policy`, `agent.loop`): a session's setting, which a recipe, a request or an imported agent may
# switch on and not off. Its switch is on the agent tab's Plan page.
PLAN_FIRST = 'approval.plan_first'
# The risk classes `--yes` may stop the asking for, for one invocation. Never `execute`, never the `mcp` profile.
SKIPPABLE = ('paid', 'read', 'write', 'network')


def _asking_labels():
    """`ASKING` in words. `never` is never asking, so it is worded as allowing: it must not read as the answer
    "Never Allow", which refuses."""
    return (_('Allow Without Asking'), _('Ask Once per Run'), _('Ask Every Time'))


def _approval(name, default, label, help):
    return Descriptor(f'approval.{name}', 'choice', default, choices=ASKING, label=label, help=help,
                      per_profile=True, session=True, tighter='later', choice_labels=_asking_labels,
                      group=APPROVALS, shown=True, imports='confirm')


DESCRIPTORS = (
    Descriptor('limits.max_tool_calls', 'number', 20, {'mcp': 50}, integer=True, minimum=0,
               label=lambda: _('Maximum tool calls'),
               help=lambda: _('How many tools a run may call before it stops and asks.'),
               per_profile=True, session=True, tighter='smaller', group=LIMITS, shown=True, imports='confirm'),
    Descriptor('limits.max_turns', 'number', 12, integer=True, minimum=1,
               label=lambda: _('Maximum turns'),
               help=lambda: _('How many turns the orchestrator may take before it stops and asks.'),
               per_profile=True, session=True, tighter='smaller', group=LIMITS, shown=True, imports='confirm'),
    Descriptor('limits.parallel_tool_calls', 'number', 2, integer=True, minimum=1, maximum=4,
               label=lambda: _('Tool calls at once'),
               help=lambda: _('How many approved tool calls may run at the same time.'),
               per_profile=True, session=True, group=LIMITS, shown=True, imports='confirm'),
    # How many sub-agents of an agent's run work at once (step 10, WP-257, `agent.subagents`); shown in Preferences by
    # WP-262.
    Descriptor(AGENTS_AT_ONCE, 'number', 3, integer=True, minimum=1, maximum=8,
               label=lambda: _('Agents at once'),
               help=lambda: _('How many sub-agents of a run may work at the same time.'),
               per_profile=True, session=True, group=LIMITS, shown=True, imports='confirm'),
    Descriptor('limits.cost_budget', 'number', None, minimum=0, nullable=True,
               label=lambda: _('Cost budget'),
               help=lambda: _('The most a run may spend on paid hosts. Empty means no budget.'),
               per_profile=True, session=True, tighter='smaller', group=LIMITS, shown=True, imports='confirm'),
    # The run's time worked, every agent's, from its log's own times (step 10, WP-263, `policy.time_limit`).
    Descriptor(MAX_MINUTES, 'number', None, integer=True, minimum=1, nullable=True,
               label=lambda: _('Run time limit'),
               help=lambda: _('How many minutes a run may work before it stops and asks. Time spent waiting for an '
                              'answer does not count. Empty means no limit.'),
               per_profile=True, session=True, tighter='smaller', group=LIMITS, shown=True, imports='confirm'),
    Descriptor(CHAT_TOOL_ROUNDS, 'number', 8, integer=True, minimum=1, maximum=50,
               label=lambda: _('Rounds of tool calls in a chat'),
               help=lambda: _('How many times a chat’s model may call tools in one turn before the turn ends.'),
               per_profile=True, session=True, tighter='smaller', group=LIMITS, shown=True, imports='confirm'),
    _approval('paid', 'always', lambda: _('Paid hosts'),
              lambda: _('When to ask before a run uses a paid host.')),
    _approval('read', 'never', lambda: _('Reading'),
              lambda: _('When to ask before a tool reads something, such as a collection, the models or an image.')),
    _approval('write', 'once_per_run', lambda: _('Writing files'),
              lambda: _('When to ask before a tool writes files.')),
    _approval('execute', 'always', lambda: _('Running commands'),
              lambda: _('When to ask before a tool runs a command.')),
    _approval('network', 'always', lambda: _('Network access'),
              lambda: _('When to ask before a tool reaches the network.')),
    Descriptor('approval.wait_seconds', 'number', 300, integer=True, minimum=1,
               label=lambda: _('Approval wait (seconds)'),
               help=lambda: _('How long a question waits for an answer before the run is interrupted.'),
               group=APPROVALS, shown=True, imports='confirm'),
    Descriptor(PLAN_FIRST, 'switch', False, label=lambda: _('Plan first'),
               help=lambda: _('The agent plans before it changes anything, and you approve the plan.'),
               per_profile=True, session=True, tighter='on', group=APPROVALS, shown=True, imports='confirm'),
)
