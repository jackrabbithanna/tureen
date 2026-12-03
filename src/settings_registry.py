"""Every setting Tureen declares, as one registry: the shared policy's (`settings_policy`) and the application's own.
Read by the store, which checks each value against it, and by Preferences, which shows it."""
from gettext import gettext as _

from . import settings_policy
from .settings_descriptors import ACTIVITY, LIMITS, Descriptor, Registry

DEFAULT_MODEL = Descriptor('default_model', 'text', None, nullable=True,
                           label=lambda: _('Default model'),
                           help=lambda: _('The model commands and quick ask use on the default host.'))
# The activity record (step 3, WP-88): whether a command's session is kept when it does not say (`--save`,
# `--no-log`), read by the daemon as the run starts; and how long the activity's sessions are kept, read by the
# daemon's sweep (`engine.sessions`), 0 for ever.
RECORD_COMMANDS = 'activity.record_commands'
KEEP_DAYS = 'activity.keep_days'
# The most days `KEEP_DAYS` takes: ten years.
MOST_DAYS = 3650
# The part of an agent's system prompt a person may change (step 4, WP-100), read by its loop (`agent.loop`) after
# the part Tureen writes. A model reads it: English, never translated. Not shown in Preferences.
AGENT_PROMPT = 'agent.system_prompt'
DEFAULT_AGENT_PROMPT = (
    'You help the user with a task. Work one step at a time: when you need to find, read or change something, call '
    'a tool, read its result, then decide the next step. Do not guess what a tool would return; call it. If a call '
    'fails or is refused, read why, then try another way or tell the user. When the task is done, or you cannot go '
    'further, answer the user plainly: what you did, what you found, and anything left to do.')
# The most tokens each reply of an agent's orchestrator may hold (step 4, WP-106), sent as the request's maximum output
# tokens (`num_predict`); 0 or empty leaves it to the host. Read by its loop (`agent.loop`).
MAX_OUTPUT = 'agent.max_output_tokens'
DEFAULT_MAX_OUTPUT = 4096
DESCRIPTORS = (
    DEFAULT_MODEL,
    Descriptor(RECORD_COMMANDS, 'switch', True,
               label=lambda: _('Record commands'),
               help=lambda: _('Keep what each command did in the activity, apart from the history. A command run '
                              'with --save is kept in the history all the same.'),
               group=ACTIVITY, shown=True),
    Descriptor(KEEP_DAYS, 'number', 30, integer=True, minimum=0, maximum=MOST_DAYS,
               label=lambda: _('Keep activity for (days)'),
               help=lambda: _('How long commands and tool runs are kept before they are removed. 0 keeps them '
                              'for ever.'),
               group=ACTIVITY, shown=True),
    Descriptor(MAX_OUTPUT, 'number', DEFAULT_MAX_OUTPUT, integer=True, minimum=0, nullable=True,
               label=lambda: _('Maximum reply length (tokens)'),
               help=lambda: _('How many tokens each reply of an agent’s orchestrator may hold. 0 or empty leaves it '
                              'to the host.'),
               per_profile=True, session=True, group=LIMITS, shown=True),
    Descriptor(AGENT_PROMPT, 'text', DEFAULT_AGENT_PROMPT,
               label=lambda: _('Agent instructions'),
               help=lambda: _('What an agent is told about its work, after the rules Tureen gives it.')),
)


def default_registry():
    """The descriptors of every part that declares settings."""
    return Registry(settings_policy.DESCRIPTORS, DESCRIPTORS)
