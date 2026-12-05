"""The outside MCP servers a run needs, started before its first request (step 6, WP-158); and the most outside tools
one run may have (decision 5).

**Which.** The servers of the outside tools the run's set has on (`tools.mcp.OutsideTool.server_id`), in the order
of the set, each once: a server that is off or removed is not started (a call of its tool is refused in words, as at
any call), nor one already connected.

**A start** is a subagent of the run (`RunContext.subagent`), named by its server and marked `serverStart` with the
server's id and name, the seconds it has, and whether it is required (C19): the window shows it as a step with that
time, and its Cancel is `runs/stopSubagent`; a stop of the run does the same. A cancel abandons this run's wait at
once, and the start counts as cancelled however it then ends; the connection, which runs share (C18), is ended only
where no other run or call uses it or waits on it. Servers start after the run's other checks (its target), each
under its server's start time (its row's, else `mcp_client.start_seconds`). Started, the subagent finishes; else it
fails with words that say what follows:

- **a required server** that did not start fails the run before its first request, in words;
- **one that is not required** has its tools left out of the run, and the subagent's words say so;
- **a start that ran out of time** (`client.StartTimedOut`), where somebody can answer, first asks (a question with
  options, `serverStart` kept on it): to try again with twice the time, for that start alone, or, for one not
  required, to go on without its tools; the subagent's words then say only that it ran out of time. Answered, the
  next stretch carries on from that server; walked away from, or with nobody to ask, it is as any failure.

What a run left out is read from its log (the subagents' endings), so a later stretch and a restart leave out the
same (`left_out`, `ToolSet.without`): the model is never offered those tools, nor are they said to be offered
(`left_out_names`), and a call of one is an unknown tool's.

**The limit:** at most `mcp_client.max_tools` outside tools in one run; a run that names more is refused before it
starts (`over_limit`), in words that say how many are chosen and how many may be."""
from gettext import gettext as _
import logging
import threading
from typing import Any, Optional

from ..engine import events as ev
from ..mcp import client
from ..settings_registry import MCP_MAX_TOOLS
from .executor import asks_roles, can_ask
from .registry import ToolSet

# Tureen's member, on a start's subagent and on its question.
START = 'serverStart'
# The question's options: try again with longer, or go on without the server's tools.
RETRY, WITHOUT = 'retry_longer', 'without_server'
# The default most outside tools in a run (`mcp_client.max_tools`), and the most seconds a start tried again may have.
MOST_TOOLS = 40
MOST_SECONDS = 3600.0
# How long past its own time a start is waited for before it is taken as out of time.
WAIT_MARGIN = 30.0
# The subagent's error codes: a required server's, one whose tools were left out, and a start out of time.
REQUIRED, LEFT, TIMEOUT = 'required', 'leftOut', 'timeout'

log = logging.getLogger(__name__)


def outside_names(names, registry) -> list:
    """Those of `names` that are outside servers' tools registered now."""
    return [name for name in names if getattr(registry.get(name), 'server_id', None) is not None]


def most_tools(settings: Any) -> int:
    """`mcp_client.max_tools` among resolved settings (key → `{value}`), or a plain value."""
    found = settings.get(MCP_MAX_TOOLS) if isinstance(settings, dict) else None
    value = found.get('value') if isinstance(found, dict) else found
    return value if isinstance(value, int) and not isinstance(value, bool) and value > 0 else MOST_TOOLS


def limit_words(chosen: int, most: int) -> str:
    return _('Tools of outside servers chosen: {0}. A run may have at most {1}.').format(chosen, most)


def over_limit(names, registry, settings: Any) -> Optional[str]:
    """Why a run of the tools `names` is not started: more outside tools than `mcp_client.max_tools`; else None."""
    chosen = len(outside_names(dict.fromkeys(names or ()), registry))
    most = most_tools(settings)
    return limit_words(chosen, most) if chosen > most else None


def _ours(item: dict) -> dict:
    return (item.get('metadata') or {}).get(ev.TUREEN) or {}


def left_out(context) -> set:
    """The ids of the servers whose tools this run left out: each whose latest start in the run failed."""
    return left_out_of(event for _s, event in context.history())


def left_out_of(events) -> set:
    """`left_out`, from the run's stored events."""
    starts: dict = {}
    failed: set = set()
    for event in events:
        if event['type'] == ev.SUBAGENT_STARTED and isinstance(_ours(event).get(START), dict):
            starts[event['subagentRunId']] = _ours(event)[START].get('serverId')
        elif event['type'] == ev.SUBAGENT_ERROR and event.get('subagentRunId') in starts:
            failed.add(starts[event['subagentRunId']])
        elif event['type'] == ev.SUBAGENT_FINISHED and event.get('subagentRunId') in starts:
            failed.discard(starts[event['subagentRunId']])
    return failed


def left_out_names(registry, events) -> set:
    """The registered names of the tools of the servers a run left out, from its stored events: what the kind's
    `tools` leaves out of what it says the model is offered."""
    servers = left_out_of(events)
    if not servers:
        return set()
    return {name for name in registry.names() if getattr(registry.get(name), 'server_id', None) in servers}


def without(tools: ToolSet, servers: set) -> ToolSet:
    """`tools` without the tools of `servers`."""
    if not servers:
        return tools
    return tools.without([name for name in tools.every() if getattr(tools.get(name), 'server_id', None) in servers])


def answered(context) -> Optional[dict]:
    """The start's question this stretch answers: `{server: what the question kept, choice: the option chosen, or
    None for none}`; None when the stretch answers no such question."""
    for item in context.asked():
        found = _ours(item).get(START)
        if not isinstance(found, dict):
            continue
        entry = next((entry for entry in context.resume if entry.get('interruptId') == item.get('id')), None)
        payload = (entry or {}).get('payload')
        choice = payload.get('optionId') if (entry or {}).get('status') == ev.RESOLVED and isinstance(payload, dict) \
            else None
        return {'server': found, 'choice': choice}
    return None


def servers_of(tools: ToolSet) -> list:
    """The ids of the servers of the outside tools `tools` has on, each once, in the set's order."""
    return list(dict.fromkeys(getattr(tools.get(name), 'server_id', None) for name in tools.names()
                              if getattr(tools.get(name), 'server_id', None) is not None))


def asks(context) -> bool:
    """Whether a start out of time is asked about: somebody can answer a question with options."""
    return asks_roles(context.profile, context.request) and can_ask(context)


class _Start:
    """One server's start in a run: a subagent of it, the start itself on a thread of its own, and the hook that
    cancels it. A cancel abandons this run's wait at once; the connection, which runs share (C18), is ended only
    where nothing else uses it or waits on it (`OutsideTools.abandon`). A cancel that comes at any point before the
    run has taken the start's result makes the start a cancelled one, whatever the result."""

    def __init__(self, outside, context, row: dict, seconds: float):
        self.outside, self.context, self.row, self.seconds = outside, context, row, seconds
        self.lock = threading.Lock()
        self.finished = threading.Event()
        self.done = False
        self.cancelled = False
        self.entered = False  # counted in use of the server (`OutsideTools.start`)
        self.error: Optional[client.ClientError] = None

    def cancel(self):
        """The run, or this start alone, was stopped."""
        with self.lock:
            if self.done or self.cancelled:
                return
            self.cancelled = True
        self.finished.set()
        with self.lock:
            entered = self.entered
        self.outside.abandon(self.row['id'], started=entered)

    def _starting(self):
        try:
            with self.lock:
                if self.cancelled:
                    return
            self.outside.start(self.row, self.seconds, entered=self._entered)
        except client.ClientError as error:
            self.error = error
        except Exception as error:  # noqa: BLE001 -- said as the start's failure, never lost on this thread
            log.exception('The MCP server %s could not be started', self.row['id'])
            self.error = client.StartFailed(str(error) or type(error).__name__)
        finally:
            self.finished.set()

    def _entered(self):
        with self.lock:
            self.entered = True

    def run(self) -> Optional[client.ClientError]:
        """Start the server: None, or the error it did not start with (one cancelled says so by `cancelled`).
        Raises `Stopped` when the run was stopped."""
        row = self.row
        subagent = self.context.subagent(row['name'], metadata=ev.tureen_metadata(**{START: {
            'serverId': row['id'], 'server': row['name'], 'seconds': self.seconds,
            'required': bool(row.get('is_required'))}}))
        self.subagent = subagent
        self.context.on_cancel(self.cancel, subagent=subagent.id)
        threading.Thread(target=self._starting, name='TureenMcpStart', daemon=True).start()
        # The start keeps its own time; past it and a margin, it is taken as out of time.
        ended = self.finished.wait(self.seconds + WAIT_MARGIN)
        with self.lock:
            self.done = True
            cancelled = self.cancelled
        self.context.check()
        if cancelled:
            return client.StartFailed(_('The start was cancelled.'))
        if not ended:
            return client.StartTimedOut(f'The server {row["name"]} did not finish starting within '
                                        f'{self.seconds:g} seconds.')
        if self.error is not None:
            return self.error
        subagent.finish()
        return None


def start(app, context, tools: ToolSet, question: Optional[dict] = None, metadata=None) -> tuple:
    """Start the servers `tools` needs (see the module), on a run's first stretch or on one that answers a start's
    question (`answered`): (the set without the tools of servers left out, None), or (None, the run's outcome): its
    failure for a required server not started, or the question. `metadata` goes on a failure (the host not asked)."""
    outside = getattr(app, 'outside_tools', None)
    if outside is None or outside.servers is None:
        return without(tools, left_out(context)), None
    store = outside.store
    longer: dict = {}
    if question is not None:
        server = question['server']
        if question['choice'] == RETRY:
            longer[server.get('serverId')] = server.get('seconds')
        elif server.get('required'):
            return None, context.fail(required_words(server.get('server'), _('It was not tried again.')), REQUIRED,
                                      metadata=metadata)
    skipped = left_out(context) - set(longer)  # a server tried again is started again
    for server_id in servers_of(tools):
        if server_id in skipped:
            continue
        row = store.get(server_id)
        if row is None or not row['is_enabled'] or outside.servers.state(server_id)[0] == client.CONNECTED:
            continue
        seconds = longer.get(server_id) or row.get('start_seconds') or outside.servers.start_seconds()
        one = _Start(outside, context, row, float(seconds))
        error = one.run()
        if error is None:
            continue
        required = bool(row.get('is_required'))
        timed_out = isinstance(error, client.StartTimedOut) and not one.cancelled
        if timed_out and asks(context):
            # Said as it is, out of time, until the question is answered: what follows depends on the answer.
            one.subagent.fail(str(error), TIMEOUT)
            return None, _ask(context, row, min(float(seconds) * 2, MOST_SECONDS), str(error), required)
        reason = _('The start was cancelled.') if one.cancelled else str(error)
        words = required_words(row['name'], reason) if required else left_words(row['name'], reason)
        one.subagent.fail(words, TIMEOUT if timed_out else REQUIRED if required else LEFT)
        if required:
            return None, context.fail(words, REQUIRED, metadata=metadata)
    return without(tools, left_out(context)), None


def required_words(server: Any, reason: str) -> str:
    return _('The MCP server {0} is required, and it did not start: {1}').format(server, reason)


def left_words(server: Any, reason: str) -> str:
    return _('The MCP server {0} did not start, so its tools are left out of this run: {1}').format(server, reason)


def _ask(context, row: dict, seconds: float, said: str, required: bool):
    """The question after a start out of time: try again with `seconds`, or (not required) go on without."""
    options = [ev.permission_option(RETRY, _('Try Again With {0} Seconds').format(f'{seconds:g}'), ev.ALLOW_ONCE)]
    if not required:
        options.append(ev.permission_option(WITHOUT, _('Go On Without Its Tools'), ev.REJECT_ONCE))
    schema = {'type': 'object', 'required': ['optionId'], 'additionalProperties': False,
              'properties': {'optionId': {'enum': [option['optionId'] for option in options]}}}
    kept = {'serverId': row['id'], 'server': row['name'], 'seconds': seconds, 'required': required}
    return context.ask([context.interrupt(ev.QUESTION, said, response_schema=schema, options=options,
                                          metadata={START: kept})])
