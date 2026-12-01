"""The shared policy's settings: the limits on a run and when to ask, whose meaning the layering rule fixes.

`approval.read` is stored as `never`; that it holds only inside the run's folders is the OS agent's rule.
"""
from gettext import gettext as _

from .settings_descriptors import Descriptor

ASKING = ('never', 'once_per_run', 'always')
# How many rounds of Tureen's tool calls a chat's model may make in one turn (`chat_run`).
CHAT_TOOL_ROUNDS = 'limits.chat_tool_rounds'
REMEMBERING = ('call', 'run', 'always')
# The risk classes `--yes` may stop the asking for, for one invocation. Never `execute`, never the `mcp` profile.
SKIPPABLE = ('paid', 'read', 'write', 'network')


def _approval(name, default, label, help):
    return Descriptor(f'approval.{name}', 'choice', default, choices=ASKING, label=label, help=help,
                      per_profile=True, session=True, tighter='later')


DESCRIPTORS = (
    Descriptor('limits.max_tool_calls', 'number', 20, {'mcp': 50}, integer=True, minimum=0,
               label=lambda: _('Maximum tool calls'),
               help=lambda: _('How many tools a run may call before it stops and asks.'),
               per_profile=True, session=True, tighter='smaller'),
    Descriptor('limits.max_turns', 'number', 12, integer=True, minimum=1,
               label=lambda: _('Maximum turns'),
               help=lambda: _('How many turns the orchestrator may take before it stops and asks.'),
               per_profile=True, session=True, tighter='smaller'),
    Descriptor('limits.parallel_tool_calls', 'number', 2, integer=True, minimum=1, maximum=4,
               label=lambda: _('Tool calls at once'),
               help=lambda: _('How many approved tool calls may run at the same time.'),
               per_profile=True, session=True),
    Descriptor('limits.cost_budget', 'number', None, minimum=0, nullable=True,
               label=lambda: _('Cost budget'),
               help=lambda: _('The most a run may spend on paid hosts. Empty means no budget.'),
               per_profile=True, session=True, tighter='smaller'),
    Descriptor(CHAT_TOOL_ROUNDS, 'number', 8, integer=True, minimum=1, maximum=50,
               label=lambda: _('Rounds of tool calls in a chat'),
               help=lambda: _('How many times a chat’s model may call tools in one turn before the turn ends.'),
               per_profile=True, session=True, tighter='smaller'),
    _approval('paid', 'always', lambda: _('Paid hosts'),
              lambda: _('When to ask before a run uses a paid host.')),
    _approval('read', 'never', lambda: _('Reading files'),
              lambda: _('When to ask before a tool reads files.')),
    _approval('write', 'once_per_run', lambda: _('Writing files'),
              lambda: _('When to ask before a tool writes files.')),
    _approval('execute', 'always', lambda: _('Running commands'),
              lambda: _('When to ask before a tool runs a command.')),
    _approval('network', 'always', lambda: _('Network access'),
              lambda: _('When to ask before a tool reaches the network.')),
    Descriptor('approval.remember', 'choice', 'call', choices=REMEMBERING,
               label=lambda: _('Remember approvals for'),
               help=lambda: _('How long an approval lasts unless you choose otherwise.'),
               per_profile=True, tighter='earlier'),
    Descriptor('approval.wait_seconds', 'number', 300, integer=True, minimum=1,
               label=lambda: _('Approval wait (seconds)'),
               help=lambda: _('How long a question waits for an answer before the run is interrupted.')),
)
