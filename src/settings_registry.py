"""Every setting Tureen declares, as one registry: the shared policy's (`settings_policy`) and the application's own.
Read by the store, which checks each value against it, and by Preferences, which shows it."""
from gettext import gettext as _

from . import settings_policy
from .settings_descriptors import ACTIVITY, LIMITS, NOTIFICATIONS, Descriptor, Registry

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
# The desktop's notifications (step 4, WP-109), read by the window and by the daemon (`notifications`): a run that
# waits for an answer nobody sees; an agent's run that finished, or any run that finished with no window; a chat,
# decision or image reply that finished.
NOTIFY_APPROVAL = 'notify.approval'
NOTIFY_RUN_FINISHED = 'notify.run_finished'
NOTIFY_REPLY_FINISHED = 'notify.reply_finished'
# The tools outside MCP clients may not list or call (step 5, WP-135), by name; none to start with, so every tool is
# offered. Read at each request by the MCP server (`mcp.server`), and by the executor for a run of the `mcp` profile.
# One list for every client and every profile's own work is untouched: Preferences' MCP clients page edits it.
MCP_TOOLS = 'mcp_server.tools'
# MCP over HTTP (step 5, WP-139): whether the daemon listens on 127.0.0.1 while Tureen is in use, and on which port;
# read by the daemon (`mcp.http.Door`) as a client attaches or leaves and as either changes. Off to start with, and for
# every profile alike. WP-140 shows them on Preferences' MCP clients page.
MCP_HTTP = 'mcp_server.http'
MCP_HTTP_PORT = 'mcp_server.http_port'
DEFAULT_HTTP_PORT = 7750
DESCRIPTORS = (
    DEFAULT_MODEL,
    Descriptor(NOTIFY_APPROVAL, 'switch', True,
               label=lambda: _('A run waits for an answer'),
               help=lambda: _('Notify when a run asks a question and its tab is not in view or Tureen is closed. '
                              'Switched off, a question nobody can see is closed unanswered.'),
               group=NOTIFICATIONS, shown=True),
    Descriptor(NOTIFY_RUN_FINISHED, 'switch', True,
               label=lambda: _('A run finished'),
               help=lambda: _('Notify when an agent’s run that took a while finishes while Tureen is in the '
                              'background, and when a run finishes after Tureen was closed.'),
               group=NOTIFICATIONS, shown=True),
    Descriptor(NOTIFY_REPLY_FINISHED, 'switch', False,
               label=lambda: _('A reply finished'),
               help=lambda: _('Notify when a chat, decision or image reply that took a while finishes while Tureen '
                              'is in the background.'),
               group=NOTIFICATIONS, shown=True),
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
    Descriptor(MCP_TOOLS, 'names', [],
               label=lambda: _('Tools switched off for MCP clients'),
               help=lambda: _('The tools programs that reach Tureen over MCP may neither list nor call.')),
    Descriptor(MCP_HTTP, 'switch', False,
               label=lambda: _('MCP over HTTP'),
               help=lambda: _('Let programs on this computer reach Tureen’s tools over HTTP, with a token, while '
                              'Tureen is in use.')),
    Descriptor(MCP_HTTP_PORT, 'number', DEFAULT_HTTP_PORT, integer=True, minimum=1024, maximum=65535,
               label=lambda: _('Port for MCP over HTTP'),
               help=lambda: _('The port on 127.0.0.1 where programs reach Tureen over HTTP.')),
    Descriptor(AGENT_PROMPT, 'text', DEFAULT_AGENT_PROMPT,
               label=lambda: _('Agent instructions'),
               help=lambda: _('What an agent is told about its work, after the rules Tureen gives it.')),
)


def default_registry():
    """The descriptors of every part that declares settings."""
    return Registry(settings_policy.DESCRIPTORS, DESCRIPTORS)
