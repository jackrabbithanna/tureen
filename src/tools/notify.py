"""`notify` (step 17, WP-372): a person's own agent sends the person a desktop notification in the middle of its work. Of a
source of its own (`registry.NOTICES`): the first agent of a run the person started has it, and a recipe's; never a chat, a
sub-agent, an outside MCP client or an agent one started (`types.NEVER_OUTSIDE`). With its switch off
(`settings_registry.NOTIFY_AGENT_MESSAGE`) no request holds it (`agent.loop.AgentKind.tool_set`).

**Never asked about** (`Risk.unasked`): it changes nothing. It counts toward Maximum tool calls as any call.

**At most one in `APART_SECONDS`, and `MOST` in a run,** counted from the run's own log: the result of each one sent keeps
when it was sent among its facts (`SENT_AT`), so a daemon started again and a run gone on with count on. A reply's calls run
one after another (`in_turn`), and the count is read on the storage writer, behind the result of the call before.

**What is sent** is Tureen's to shape (`notifications.message_notice`); who sends it, the engine's (`engine.messages`). What
the model is told is English, never says that the person read it, and is a result like any: nothing here fails a run."""
import time
from gettext import gettext as _
from typing import Any

from .. import notifications
from ..engine.names import AGENT_KINDS
from ..settings_registry import NOTIFY_AGENT_MESSAGE
from .types import NOTIFY, READ, Risk, Tool, ToolError, ToolResult

MESSAGE_MOST, TITLE_MOST = 300, 60
APART_SECONDS = 30
MOST = 10
# When a message was sent, in seconds since the epoch, in its result's facts.
SENT_AT = 'notified'

WAS_SENT = 'The notification was sent. Whether the user has read it is not known.'
TOO_SOON = 'No notification was sent: one was sent less than 30 seconds ago. Go on with the work.'
TOO_MANY = 'No notification was sent: this run has sent its ten. Go on with the work.'
IN_VIEW = 'No notification was sent: the user has this session in view and can read what you write here.'
NO_SERVICE = 'No notification was sent: this computer has no notification service Tureen can use.'


class Notify(Tool):
    """See the module."""
    name = NOTIFY
    description = ('Send the user a desktop notification about something they would want to know before the run ends, such '
                   'as a long step that finished or a result worth a look. The end of the run and a question to the user are '
                   'told already: do not send one for those. Say it in one or two sentences. You are told whether it was '
                   'sent, never whether it was read.')
    input_schema = {
        'type': 'object',
        'properties': {'message': {'type': 'string', 'minLength': 1, 'maxLength': MESSAGE_MOST},
                       'title': {'type': 'string', 'maxLength': TITLE_MOST}},
        'required': ['message'],
        'additionalProperties': False,
    }
    as_written = True
    in_turn = True

    def __init__(self, app: Any, settings: Any, runs: Any):
        self.app, self.settings, self.runs = app, settings, runs
        self.title = _('Send Notification')

    def risk(self, args, ctx):
        if not self.settings.resolve_global(NOTIFY_AGENT_MESSAGE, 'agent').value:
            raise ToolError(f'Unknown tool: {NOTIFY}.')  # switched off since the run's tools were settled
        run = self.runs.get_run(ctx.run_id)
        if run is None or run['kind'] not in AGENT_KINDS:
            raise ToolError(f'{NOTIFY} is a tool for an agent at work: it cannot be called by itself.')
        if not ' '.join(notifications.plain(args['message']).split()):
            raise ToolError('The message is empty.')
        return Risk(READ, unasked=True)

    def run(self, args, ctx, cancel):
        engine, runs = self.app.engine, self.runs
        sent = engine.write(lambda: runs.facts_of(ctx.run_id, SENT_AT))
        now = time.time()
        if len(sent) >= MOST:
            return ToolResult(summary=TOO_MANY)
        if any(0 <= now - at < APART_SECONDS for at in sent):
            return ToolResult(summary=TOO_SOON)
        name = ctx.agent or (runs.get_session(ctx.session_id) or {}).get('title')
        notice = notifications.message_notice(ctx.run_id, len(sent) + 1, ctx.session_id, name, args['message'],
                                              args.get('title'))
        outcome = engine.tell_person(notice, cancel.is_cancelled)
        if outcome == 'sent':
            return ToolResult(summary=WAS_SENT, facts={SENT_AT: time.time()})
        return ToolResult(summary=IN_VIEW if outcome == 'inView' else NO_SERVICE)


def notify_tools(app: Any, settings: Any, runs: Any) -> list:
    """The tool over the application's context, the settings and the run store, to register under `registry.NOTICES`."""
    return [Notify(app, settings, runs)]
