"""The shared policy's settings: the limits on a run and when to ask, whose meaning the layering rule fixes.

Each waits for a window when a settings file is imported (`imports='confirm'`, step 9, WP-228): a file could widen what a
run may do. `approval.read` is stored as `never`; that it holds only inside the run's folders is the OS agent's rule. Every
setting here is shown on Preferences' Tools page. How long an approval is remembered is the answer's own (its options),
so no setting says it.

**No limit** (step 14, WP-325). The limits of `UNLIMITED` may be empty, as the budget and the time may: None, set
by a person, is no limit, and never what a missing value or 0 means (0 tool calls allows none). None is the loosest value
(`Descriptor.looser`), so a recipe or a request never brings it where the setting is a number. Where a person emptied one
of `UNLIMITED` and nothing that would stop what it counts is set (`stops`), a warning says so beside it (`unstopped`,
`unstopped_words`); where the empty value is Tureen's own default, the row's help says what still ends a run.

**The window's defaults** (step 21, WP-410) are the descriptors' own: no limit of turns or tool calls, and few questions,
for the profiles `tab` and `agent`. A terminal's commands (`cli`) and outside clients (`mcp`) have theirs in
`profile_defaults`, each written out, so that a change of the window's does not move them.
"""
from gettext import gettext as _
from typing import Any, Mapping, Optional

from .settings_descriptors import APPROVALS, RUN_LIMITS, Descriptor

ASKING = ('never', 'once_per_run', 'always')
# When to ask before a model's host searches the web itself (WP-410, `tools.host_search`): read for the window's profiles
# alone (`WINDOW_PROFILES`). For a terminal's commands and outside clients `approval.network` decides that, as it does
# every other reach of the network, and this is not read.
HOST_SEARCH_ASKING = 'approval.host_search'
WINDOW_PROFILES = ('tab', 'agent')
# When to ask before an agent changes a plan of its project (step 25, WP-466, `Risk.plan`): its document, or its tasks but for
# their status, which is never asked about; and before it draws a diagram of the project (WP-468). No class of risk stands beside it, and no `--yes` lifts it.
PROJECT_PLANS_ASKING = 'approval.project_plans'
# When to ask before a tool writes files; it also says at which trust level a new folder is granted (`engine.folders`).
WRITE_ASKING = 'approval.write'
# The layers that hold what Tureen itself gives; every other layer's value is one somebody wrote.
BUILT_IN = ('default', 'profile_default')
# How many rounds of Tureen's tool calls a chat's model may make in one turn (`chat_run`).
CHAT_TOOL_ROUNDS = 'limits.chat_tool_rounds'
# How many sub-agents of an agent's run may work at once (`agent.subagents`).
AGENTS_AT_ONCE = 'limits.agents_at_once'
# How many approved tool calls of a run may work at once (`tools.executor`).
PARALLEL_CALLS = 'limits.parallel_tool_calls'
# How many minutes a run may work, every agent of it, before it stops and asks (`tools.policy.time_limit`).
MAX_MINUTES = 'limits.max_minutes'
# The most searches a model's host may make for one request, a chat's and an agent's run alike (step 14, WP-326,
# `tools.host_search.most_searches`): the run's Maximum tool calls where that is lower.
HOST_SEARCHES = 'limits.host_searches'
# model-updates: host-search-most
DEFAULT_HOST_SEARCHES = 5
# The most commands of one run kept running at once past their time limit (WP-326, `tools.running.most_running`).
RUNNING_COMMANDS = 'limits.running_commands'
DEFAULT_RUNNING_COMMANDS = 4
MAX_TOOL_CALLS = 'limits.max_tool_calls'
MAX_TURNS = 'limits.max_turns'
COST_BUDGET = 'limits.cost_budget'
# The limits whose empty value is Unlimited.
UNLIMITED = (MAX_TOOL_CALLS, MAX_TURNS, CHAT_TOOL_ROUNDS)
# Whether an agent's run plans first, its calls that change anything refused until the person approves its plan (step
# 12, WP-285, `tools.policy`, `agent.loop`): a session's setting, which a recipe, a request or an imported agent may
# switch on and not off. Its switch is on the agent tab's Plan panel.
PLAN_FIRST = 'approval.plan_first'
# The risk classes `--yes` may stop the asking for, for one invocation. Never `execute`, never the `mcp` profile.
SKIPPABLE = ('paid', 'read', 'write', 'network')


def stops(key: str, profile: Optional[str] = None) -> tuple:
    """The settings of which one set hides the warning beside the limit `key`. The run time limit is an agent's run's: it
    is not checked in a chat, nor for an outside client's calls (the `mcp` profile)."""
    return (COST_BUDGET,) if key == CHAT_TOOL_ROUNDS or profile == 'mcp' else (COST_BUDGET, MAX_MINUTES)


def unstopped(key: str, found: Mapping[str, Mapping[str, Any]], profile: Optional[str] = None) -> bool:
    """Whether somebody emptied the limit `key` with none of its `stops` set, as one place (a profile, a session) resolves
    them in `found`, each `{'value', 'layer'}` as `settings/get` gives it: False where the empty value is Tureen's own
    default (`BUILT_IN`), and while one of them is not known there. `profile` is the place's, where it is one's own."""
    return (key in UNLIMITED and key in found and found[key]['layer'] not in BUILT_IN
            and all(name in found and found[name]['value'] is None for name in (key, *stops(key, profile))))


def unstopped_words(key: str, profile: Optional[str] = None) -> str:
    """The warning beside the unlimited limit `key` (`unstopped`): what still ends a run, a chat's turn, or an outside
    client's calls."""
    if profile == 'mcp':
        return _('No cost budget is set. With no limit here, nothing stops an outside program’s calls. A cost budget '
                 'counts nothing on a host that gives no price.')
    if key == CHAT_TOOL_ROUNDS:
        return _('No cost budget is set. With no limit here, a chat’s turn ends only by its answer, Maximum tool calls '
                 'or Stop. A cost budget counts nothing on a host that gives no price.')
    return _('Neither a cost budget nor a run time limit is set. With no limit here, a run ends only by its answer, '
             'another limit, the rules for stuck runs or Stop. A cost budget counts nothing on a host that gives no '
             'price.')


def _unlimited():
    return _('Unlimited')


def _asking_labels():
    """`ASKING` in words. `never` is never asking, so it is worded as allowing: it must not read as the answer
    "Never Allow", which refuses."""
    return (_('Allow Without Asking'), _('Ask Once per Run'), _('Ask Every Time'))


def _approval(name, default, label, help, **profile_defaults):
    return Descriptor(f'approval.{name}', 'choice', default, profile_defaults, choices=ASKING, label=label, help=help,
                      per_profile=True, session=True, tighter='later', choice_labels=_asking_labels,
                      group=APPROVALS, shown=True, imports='confirm')


DESCRIPTORS = (
    Descriptor(MAX_TOOL_CALLS, 'number', None, {'cli': 100, 'mcp': 50}, integer=True, minimum=0, nullable=True, empty=_unlimited,
               label=lambda: _('Maximum tool calls'),
               help=lambda: _('How many tools a run may call before it stops and asks. 0 allows no tool call. Empty means '
                              'no limit. A run still ends by its answer, a cost budget or run time limit you set, the '
                              'rules for stuck runs or Stop.'),
               per_profile=True, session=True, tighter='smaller', group=RUN_LIMITS, shown=True, imports='confirm'),
    Descriptor(MAX_TURNS, 'number', None, {'cli': 50, 'mcp': 50}, integer=True, minimum=1, nullable=True, empty=_unlimited,
               label=lambda: _('Maximum turns'),
               help=lambda: _('How many turns the orchestrator may take before it stops and asks. Empty means no '
                              'limit. A run still ends by its answer, a cost budget or run time limit you set, the '
                              'rules for stuck runs or Stop.'),
               per_profile=True, session=True, tighter='smaller', group=RUN_LIMITS, shown=True, imports='confirm'),
    Descriptor(PARALLEL_CALLS, 'number', 4, integer=True, minimum=1, maximum=4,
               label=lambda: _('Tool calls at once'),
               help=lambda: _('How many approved tool calls may run at the same time.'),
               per_profile=True, session=True, group=RUN_LIMITS, shown=True, imports='confirm'),
    # How many sub-agents of an agent's run work at once (step 10, WP-257, `agent.subagents`); shown in Preferences by
    # WP-262.
    Descriptor(AGENTS_AT_ONCE, 'number', 3, integer=True, minimum=1, maximum=8,
               label=lambda: _('Agents at once'),
               help=lambda: _('How many sub-agents of a run may work at the same time.'),
               per_profile=True, session=True, group=RUN_LIMITS, shown=True, imports='confirm'),
    Descriptor(COST_BUDGET, 'number', None, minimum=0, nullable=True,
               label=lambda: _('Cost budget'),
               help=lambda: _('The most a run may spend on paid hosts. Empty means no budget.'),
               per_profile=True, session=True, tighter='smaller', group=RUN_LIMITS, shown=True, imports='confirm'),
    # The run's time worked, every agent's, from its log's own times (step 10, WP-263, `policy.time_limit`).
    Descriptor(MAX_MINUTES, 'number', None, integer=True, minimum=1, nullable=True,
               label=lambda: _('Run time limit'),
               help=lambda: _('How many minutes a run may work before it stops and asks. Time spent waiting for an '
                              'answer does not count. Empty means no limit.'),
               per_profile=True, session=True, tighter='smaller', group=RUN_LIMITS, shown=True, imports='confirm'),
    Descriptor(CHAT_TOOL_ROUNDS, 'number', 20, integer=True, minimum=1, maximum=50, nullable=True, empty=_unlimited,
               label=lambda: _('Rounds of tool calls in a chat'),
               help=lambda: _('How many times a chat’s model may call tools in one turn before the turn ends. Empty '
                              'means no limit.'),
               per_profile=True, session=True, tighter='smaller', group=RUN_LIMITS, shown=True, imports='confirm'),
    Descriptor(HOST_SEARCHES, 'number', DEFAULT_HOST_SEARCHES, integer=True, minimum=1, maximum=20,
               label=lambda: _('Host web searches in one request'),
               help=lambda: _('How many web searches a model’s host may make for one request, and never more than Maximum '
                              'tool calls. The default is 5; a larger value lets one reply search more, and cost more. '
                              'This limit does not apply to ChatGPT plans.'),
               per_profile=True, session=True, tighter='smaller', group=RUN_LIMITS, shown=True, imports='confirm'),
    Descriptor(RUNNING_COMMANDS, 'number', DEFAULT_RUNNING_COMMANDS, integer=True, minimum=1, maximum=16,
               label=lambda: _('Commands left running in a run'),
               help=lambda: _('How many commands of one run may go on at once past their time limit. The default is 4; '
                              'with a smaller value, more commands are stopped at their time limit.'),
               per_profile=True, session=True, tighter='smaller', group=RUN_LIMITS, shown=True, imports='confirm'),
    _approval('paid', 'never', lambda: _('Paid hosts'),
              lambda: _('When to ask before a run uses a paid host.'), cli='always', mcp='always'),
    _approval('read', 'never', lambda: _('Reading'),
              lambda: _('When to ask before a tool reads something, such as a collection, the models or an image.')),
    _approval('write', 'never', lambda: _('Writing files'),
              lambda: _('When to ask before a tool writes files. A folder you grant from now on gets the trust level '
                        'Write Without Asking with Allow Without Asking here, else Ask Before Writing. Folders granted '
                        'before keep their level.'), cli='once_per_run', mcp='once_per_run'),
    _approval('execute', 'once_per_run', lambda: _('Running commands'),
              lambda: _('When to ask before a tool runs a command.'), cli='always', mcp='always'),
    _approval('network', 'always', lambda: _('Network access'),
              lambda: _('When to ask before a tool reaches the network.')),
    _approval('host_search', 'never', lambda: _('Web search by the host'),
              lambda: _('When to ask before a model’s host searches the web itself, once for the run. The search goes to '
                        'the host that already has the conversation. Pages the agent fetches itself go by Network '
                        'access, and so does this search in a terminal and for outside clients.'),
              cli='always', mcp='always'),
    _approval('project_plans', 'once_per_run', lambda: _('Project plans'),
              lambda: _('When to ask before an agent changes a plan of its project: the document, or the tasks. Asked once per '
                        'run, a yes covers the later changes of that plan. Marking a task’s status never asks, and the result '
                        'of a task the agent did asks only with Ask Every Time. The same setting asks before an agent draws, changes '
                        'or removes a diagram of the project: once per run, a yes covers every diagram the run makes, and one '
                        'that was there before asks for itself.')),
    Descriptor('approval.wait_seconds', 'number', 300, integer=True, minimum=1,
               label=lambda: _('Approval wait (seconds)'),
               help=lambda: _('How long a question waits for an answer before the run is interrupted.'),
               group=APPROVALS, shown=True, imports='confirm'),
    Descriptor(PLAN_FIRST, 'switch', False, label=lambda: _('Plan first'),
               help=lambda: _('The agent plans before it changes anything, and you approve the plan.'),
               per_profile=True, session=True, tighter='on', group=APPROVALS, shown=True, imports='confirm'),
)
