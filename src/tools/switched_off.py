"""What a model is told of the outside MCP servers whose tools it does not have (step 24, WP-456): that a server has tools
which are switched off, and that a server was left out of the run. No widgets.

**Switched off** (`take`, `off_words`). For each server that is on and has a tool this run could have chosen and did not: how
many there are, never which, for the user can switch one on. Counted are the tools the Tools panel lists, those accepted,
readable and on in Preferences, and in a chat those a chat may choose (`types.chat_may_choose`). After it, where there are any,
how many more the user would first accept or switch on in Preferences. A tool that cannot be read is counted nowhere.
Counted once, before the run's first request, and kept in its log as one `CUSTOM` event `events.TOOLS_OFF`: every request of the
run says the same, a later stretch's and a new daemon's too, and a sub-agent is told what its parent is, for its spawn's
narrowing of its tools is nothing the user could change. With none, nothing is written and no request changes.

**Left out** (`left_words`). For each server the run left out (`tools.starting`), the kind of reason alone, from the code its
start ended with, and how many of its tools the agent had on, as the start kept them. The words of the failure may name folders
of this computer and hold the server's own: they are the person's, on the start's step, and never the model's. A start tried
again that then succeeds is no longer said.

**Not in a run that serves an outside MCP client** (`for_a_client`), which is not to learn how Tureen is set up.

The words are a model's: English, with nothing of a server's in them but the name the person gave it."""
from dataclasses import replace
from typing import Any, Iterable, List, Optional

from ..engine import events as ev
from ..engine import records as rec
from . import starting
from .mcp import source
from .registry import OUTSIDE_JOIN, ToolSet, UnknownTool
from .types import chat_may_choose

# Where the user switches a tool on: an agent's, and a chat's.
PANEL, CHAT = 'in the Tools panel', 'under Tools, on the pages below the chat\'s message'
# Why a server was left out, by its start's code; any other, and one of a log from before the kinds were told apart, is the first.
REASONS = {starting.LEFT: 'did not start', starting.TIMEOUT: 'did not start in time', starting.SIGN_IN: 'asks the user to sign in',
           starting.STOPPED: 'was stopped by the user as it started'}


def for_a_client(context: Any) -> bool:
    """Whether the run of `context` serves an outside MCP client: an agent's it started, or a sub-agent of one."""
    return context.profile == 'mcp' or rec.started_for(context.request) is not None


def counted(app: Any, tools: ToolSet, chat: bool = False) -> List[dict]:
    """The servers with tools switched off in a run whose set is `tools`, as they are now (see the module), each
    `{serverId, server, on, off, waiting}`."""
    outside = getattr(app, 'outside_tools', None)
    if outside is None:
        return []
    found, on = [], set(tools.names())
    for row in outside.store.servers():
        if not row['is_enabled']:
            continue
        try:
            names = app.tools.names(source(row['id']))
        except UnknownTool:
            continue
        listed = [tool.name for tool in map(app.tools.get, names) if tool is not None and (not chat or chat_may_choose(tool))]
        off = [name for name in listed if name not in on]
        if off:
            found.append({'serverId': row['id'], 'server': row['name'], 'on': len(listed) - len(off), 'off': len(off),
                          'waiting': _waiting(outside.store, row['id'], chat)})
    return found


def _waiting(store: Any, server_id: str, chat: bool) -> int:
    """How many readable tools of the server wait in Preferences, to be accepted or switched on."""
    off = {switch['tool'] for switch in store.tool_switches(server_id) if not switch['is_enabled']}
    return sum(1 for kept in store.tool_list(server_id) if (kept['mark'] is not None or kept['tool'] in off)
               and kept['left_out'] is None and isinstance(kept['definition'], dict)
               and (not chat or chat_may_choose({'outside': {'readOnly': _read_only(kept['definition'])}})))


def _read_only(definition: dict) -> bool:
    annotations = definition.get('annotations')
    return isinstance(annotations, dict) and annotations.get('readOnlyHint') is True


def take(context: Any, app: Any, tools: ToolSet, chat: bool = False) -> None:
    """Keep what is switched off in the run's log, where there is any and the log has none yet."""
    if for_a_client(context) or kept(event for _s, event in context.history()):
        return
    found = counted(app, tools, chat)
    if found:
        with context.holding():
            context.emit(ev.custom(ev.TOOLS_OFF, {'servers': found}))


def kept(events: Iterable[dict]) -> List[dict]:
    """The servers with tools switched off, as the run kept them; none where it kept none."""
    for event in events:
        if event.get('type') == ev.CUSTOM and event.get('name') == ev.TOOLS_OFF and isinstance(event.get('value'), dict):
            return event['value'].get('servers') or []
    return []


def off_words(servers: List[dict], chat: bool = False) -> Optional[str]:
    """The lines on tools switched off, of `counted` or `kept`; None for none."""
    return '\n'.join(_off_line(server, CHAT if chat else PANEL) for server in servers) or None


def _off_line(server: dict, where: str) -> str:
    off, waiting = server['off'], server['waiting']
    if server['on']:
        said = f'{off} more tool that is switched off' if off == 1 else f'{off} more tools that are switched off'
    else:
        said = '1 tool, which is switched off' if off == 1 else f'{off} tools, all switched off'
    line = f'The server {server["server"]} has {said}. If the task needs {"it" if off == 1 else "one"}, say so: the user can ' \
           f'switch it on {where}.'
    if waiting:
        line += f' {waiting} more {"waits" if waiting == 1 else "wait"} in Preferences, under MCP Servers, to be accepted or ' \
                'switched on.'
    return line


def left_words(events: Iterable[dict], names: Iterable[str]) -> Optional[str]:
    """The lines on servers left out of the run, for an agent whose tools on are `names`, or None: a server none of whose
    tools it had is not said. A start kept before WP-456 names no tools: they are told by the server's name."""
    lines, on = [], set(names)
    for start, code in starting.failed_starts(events).values():
        server, tools = start.get('server'), start.get('tools')
        count = len(on & set(tools)) if isinstance(tools, list) else \
            sum(1 for name in on if name.startswith(f'{server}{OUTSIDE_JOIN}'))
        if count:
            what, them = ('1 tool is', 'it') if count == 1 else (f'{count} tools are', 'them')
            lines.append(f'The MCP server {server} {REASONS.get(code, REASONS[starting.LEFT])}, so its {what} not available in '
                         f'this run. Say so in your answer if the task needed {them}.')
    return '\n'.join(lines) or None


def words(events: List[dict], names: Iterable[str], chat: bool = False, off: bool = True) -> Optional[str]:
    """All that an agent, or a chat's model, whose record switches on `names` is told, from the run's stored `events`; without
    `off`, of the servers left out alone. None for nothing."""
    lines = (off_words(kept(events), chat) if off else None, left_words(events, names))
    return '\n'.join(line for line in lines if line) or None


def after(wire: Any, said: Optional[str]) -> Any:
    """`wire` with `said` after its system text, after an empty line, or alone where it has none."""
    return replace(wire, system=f'{wire.system}\n\n{said}' if wire.system else said) if said else wire


__all__ = ['CHAT', 'PANEL', 'REASONS', 'after', 'counted', 'for_a_client', 'kept', 'left_words', 'off_words', 'take', 'words']
