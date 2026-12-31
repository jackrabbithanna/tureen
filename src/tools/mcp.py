"""The tools of outside MCP servers in the registry (step 6): one `Tool` for each tool a server offers that the user
has accepted, under the source of its server (`source`), and the calls of them over the daemon's connections.

**Which tools register** (`OutsideTools.refresh`): those of a server that is on, from its tool list as last kept
(`McpServerDatabase.tool_list`), whose fingerprint is the one the user accepted (decision 3: a tool new or changed is
off until looked at) and that the user has not switched off (`tool_switches`). The list is kept on disk, so the tools
register as the engine opens (`register_all`, before the runs that wait are re-armed) with no server started; a
waiting run finds its tool, and its server is started only when the call is answered and runs. The source is
replaced whenever the list, a switch or an acceptance changes, and taken away with its server; a tool whose
definition and name are as they were stays the same object. A tool the registry does not take is left out by itself,
and marked so in the kept list with a code (`leave_out`, `LEFT_OUT`); the rest of its server's tools register.

**Names.** `server__part`: the row's name (at most 32 characters, `mcp_servers.NAME`), then the part the kept list
gave the tool when it was first kept, and keeps while its row lives (`mcp_servers`: its own name, each character
outside `[A-Za-z0-9_-]` written `_`, cut to fit 64 in all, unique within the server), so a tool listed later never
takes an earlier one's name. The tool keeps the server's own name for the call (`OutsideTool.real_name`). A model's
`server.tool` is read as the set's tool of that server whose own name is `tool` (`ToolSet.repaired`).

**A tool's words** are the server's, cleaned as outside text (`cli.output.clean`, a lone surrogate written as its
mark): its title (the definition's, its annotations', else its name) and its description. **Its risk** is read from
its kept definition, which is the one the user accepted (a tool whose definition changed since is not registered),
and never reaches the server: `network` where its annotations say `readOnlyHint`, `write` otherwise (decision 2). In a chat
alone (`ToolContext.kind`), `network` too where the person trusts it as read-only for chats (step 24, WP-463).
**Whether a chat may use it** (`OutsideTool.chat_use`, `types.chat_use`) is read from the store each time it is asked, as its
trust level is: a change of the person's trust makes no new tool, so an agent's call of it under way goes on, and a chat's
call that waited is refused once the trust is gone, up to the moment it is sent.
**Its trust level** (`OutsideTool.trust`), the tool's own where the user set one, else its server's, is read from the
store at each call; the policy puts it where `approval.*` stands for Tureen's own tools (L5, `policy`).

**A call** (`OutsideTools.call`) is MCP's `tools/call` by the tool's real name over the server's connection in the
daemon (`mcp.client.Servers`, `attach`): started at the first call that needs it, under its start's time limit (its
row's, else `mcp_client.start_seconds`), kept between calls, and ended once no call nor list read (`tools`) has used
it for `mcp_client.idle_seconds`; an ending and a start of the same server never overlap (`_Use.gate`). Before each
call the server's list is taken (`Connection.tools`: as read while it is fresh, read again after the server said it
changed or its time to live ran out, and kept, which registers the server's tools again), and the call is refused, in
words, unless the registry still holds the very tool the run was given (decision 3 while calls run: a tool changed,
dropped or switched off since is not called). The run's stop is the protocol's cancel; the server's progress reaches
the run (`ToolContext.progress`); the call has its row's `call_seconds`, else `mcp_client.call_seconds`. A server
switched off, removed or reached otherwise is ended (`changed`, on a thread of its own), and the calls waiting on it
fail saying so.

**A server's question** (WP-159). The call runs on a thread of its own (`_Pending`), so that a question its server
asks while it runs (`client`'s `asked`) can be put to somebody: the tool's run then gives the executor a
`questions.Question` in place of a result, held while the run waits, and the call goes on once it is answered
(`Question.follow`: the result, or the next question). The server's switch for a model's answer is read from its row
as it asks. A question waits for as long as its run does (`questions.SAFETY_SECONDS` at most, against a leak); every
question the call no longer waits on (stopped, ended, its run let go of: `Question.halt`) is answered `cancel`, two
asked at once included.

**A run's folders** (step 9, WP-232). A server whose switch is on (`roots`) and that asks for roots while a call
waits (`client`'s `roots`) is told the folders of the call's run (`told`): only a run whose tools work in folders, an
agent's or a recipe's with a working folder (`ToolContext.works_in_folders`), and of it the folders its own tools may
work in (`ToolContext.folders`, as `paths.run_folders` made them for the executor), the working folder first, one
inside another told already left out, each as a `file://` URI of its real path (`paths.real`) with its last part as its
name (`roots_of`). Any other run, a chat's, a typed call's, and a run with no working folder, is told none.

**Its result** (`result_of`): the text parts, joined, are a `text` artifact and what the model reads, cut to leave
room for the rest within what the calling model reads of a result (`types.result_bytes`), and at least a first part
of it beside many other parts (`_fitted`), with the handle to the whole
and how the run reads on from the cut (`types.how_to_read`); each image an
`image` artifact, named to the model by its handle; an embedded text resource a `text` artifact, named by its handle;
`structuredContent` the result's `structured`, and stored as an artifact of its own, the result's handle, when it is
too large to give whole, so that the handle and a path into it reach it; `isError` the tool's error, in the server's
words. **A server that says the same twice** (step 24, WP-452), as the specification asks of one that gives
`structuredContent`: where the one text part is that value (`same_twice`), the model reads it once and the text's
artifact is the only one stored. It reads the text as the server gave it, where it fits whole; else the value as compact
JSON, where that fits (a text written with line breaks and indents is longer); else the text cut. The result says that
its summary is the value (`ToolResult.once`), which stays its `structured`, for the record. Audio, resource links and
binary resources are not fetched nor stored: each is described to the model in a line (the first `LINES`, then how many
more), and kept in the call's metadata without its bytes where that is small enough (`executor._small_parts`). What a
model reads is English and not translated; words of the server's are said as the server's.

**What a server offers to read** (step 17, WP-366), for `read_resource` (`tools.resources`) and whoever else asks:
`readable` gives the servers that are on and whose switch for resources is on, from the store at each call, and
`resources`, `resource_templates` and `read_resource` ask one over its connection, in use as a call's is. Where the
switch of a result's server is on, an address the result gives (a `resource_link`'s, an embedded resource's) is
shown and kept without a sign-in it holds (`mcp.addresses`), its own kept in memory alone (`shown_address`,
`own_address`), and kept among the result's facts (`GIVEN`), by which the address may be opened later in the session;
a link's line says how, where the run has `read_resource`. Where it is off, a result is as it always was. Its prompts
(WP-368: `prompts`, `get_prompt`, `complete`) are asked for in the same way, for a person alone: no run is given one.

Tureen's MCP server never offers these tools to its own clients, nor runs a call of one (`mcp.server`,
`executor`).
"""
import base64
import binascii
import contextlib
from functools import partial
from gettext import gettext as _
import json
import logging
import math
import os
import queue
import re
import threading
import time
from collections import OrderedDict
from typing import Any, Callable, Iterator, Optional
from urllib.parse import quote_from_bytes

from ..cli.output import MARK, clean
from ..mcp import addresses, client
from ..settings_registry import MCP_CALL_SECONDS, MCP_IDLE_SECONDS
from . import paths, questions
from .registry import OUTSIDE_JOIN, TAKEN, UNFIT, ToolRegistry
from .types import (MARKED, NETWORK, READ_RESOURCE, TRUSTED, UNACCEPTED, WRITE, Tool, ToolContext, ToolResult, how_to_read,
                    kept_chat_use, result_bytes)

log = logging.getLogger(__name__)

# The registry's source of a server's tools: this, then the server's id.
SOURCE = 'mcp:'
CALL = 'tools/call'
# The kind of run in which a tool the person trusts for chats counts as read-only.
CHAT = 'chat'
# How often idle connections are looked for, at most: a quarter of the idle time, within these.
LOOK_SECONDS = (0.05, 30.0)
IDLE_SECONDS = 600.0
# How long a question waits for its answer when the run's settings do not say (`approval.wait_seconds`).
WAIT_SECONDS = 300.0
WAIT = 'approval.wait_seconds'
# The most of a server's words an error gives, in characters; and a line describing a part of a result.
SAID = 2000
LINE_SAID = 300
# The parts of a result described in a line each, at most; the rest are counted.
LINES = 20
# The longest text of a result, in bytes as UTF-8, that is parsed to see whether it is the result's structured value
# (`same_twice`): the client itself bounds no result.
SAME_BYTES = 1024 * 1024
# What of a server's progress notice reaches the run.
PROGRESS_PARTS = ('progress', 'total', 'message')
# Why a kept tool was left out of the registry (`mcp_servers.tool_list`'s `left_out`), as a code the window words:
# its kept definition is not one Tureen can read (`DEFINITION`); the registry found it unfit, most often its input
# schema (`registry.UNFIT`); or its name is another tool's (`registry.TAKEN`).
DEFINITION = 'definition'
LEFT_OUT = (DEFINITION, UNFIT, TAKEN)
# The member of a result's facts that holds the addresses of resources its server gave (WP-366), as they are shown, one
# that is not the server's own marked `altered`; the most of them, and of their bytes.
GIVEN = 'resources'
GIVEN_MOST, GIVEN_BYTES = 200, 12 * 1024
# How many addresses that are not shown as they are the daemon remembers the server's own of.
ADDRESSES_MOST = 2000
_SURROGATE = re.compile('[\ud800-\udfff]')


def source(server_id: str) -> str:
    """The registry's source of a server's tools."""
    return SOURCE + server_id


def scrubbed(value: Any) -> Any:
    """`value` as JSON holds it, each lone surrogate in a string written as `cli.output.MARK`: text a server gave
    can hold one, which UTF-8 cannot."""
    if isinstance(value, str):
        return _SURROGATE.sub(MARK, value)
    if isinstance(value, dict):
        return {scrubbed(key): scrubbed(inner) for key, inner in value.items()}
    if isinstance(value, list):
        return [scrubbed(inner) for inner in value]
    return value


def _text(value: Any) -> str:
    return clean(scrubbed(value)) if isinstance(value, str) else ''


def file_uri(path: str) -> str:
    """A `file://` URI of an absolute path: its bytes percent-encoded but for `/` and what a URI leaves as it is."""
    return 'file://' + quote_from_bytes(os.fsencode(path), safe='/')


def roots_of(folders: Optional[paths.Folders]) -> list:
    """What a server is told of a run's folders (see the module): each folder of `folders.granted` not inside one
    told before it, in its order (the working folder first), as `{uri, name}` of its real path."""
    told: list = []
    for grant in folders.granted if folders is not None else ():
        path = paths.real(grant.path)
        if not any(paths.within(path, earlier) for earlier in told):
            told.append(path)
    return [{'uri': file_uri(path), 'name': os.path.basename(path) or path} for path in told]


class OutsideTool(Tool):
    """One tool of an outside MCP server, as the user accepted it (see the module)."""
    kind = 'text'

    def __init__(self, owner: 'OutsideTools', server: dict, name: str, definition: dict):
        self.owner = owner
        self.server_id: str = server['id']
        self.server_name = server['name']
        self.definition = definition
        self.real_name = definition['name']
        self.name = name
        found = definition.get('annotations')
        annotations: dict = found if isinstance(found, dict) else {}
        self.title = (_text(definition.get('title')) or _text(annotations.get('title')) or _text(self.real_name))
        self.description = _text(definition.get('description'))
        self.input_schema = definition.get('inputSchema') or {}  # the registry checks it
        self.read_only_hint = annotations.get('readOnlyHint') is True

    def same(self, server: dict, name: str, definition: dict) -> bool:
        """Whether this tool is the one `server`'s kept `definition`, registered as `name`, would make."""
        return (self.server_id, self.server_name, self.name, self.definition) == (server['id'], server['name'], name,
                                                                                  definition)

    def risk(self, args, ctx):
        """See the module: in a chat by whether it may use the tool, in any other run by its server's mark."""
        reads = self.read_only_hint
        if ctx is not None and ctx.kind == CHAT:
            use = self.chat_use()
            # One no longer accepted as it was goes by the mark it was registered with: `_called` refuses it and says why.
            reads = use in (MARKED, TRUSTED) or (use == UNACCEPTED and reads)
        return NETWORK if reads else WRITE

    def chat_use(self) -> str:
        """Whether a chat may use the tool now, and why (`types.chat_use`), from the store."""
        kept = self.owner.store.kept_tool(self.server_id, self.real_name)
        return kept_chat_use(kept) if kept is not None and kept['definition'] == self.definition else UNACCEPTED

    def trust(self) -> Optional[str]:
        """The tool's own trust level where the user gave it one, else its server's: read from the store at each
        call, so a change takes effect at the next (rules and lists are read live). None when neither can be read,
        which the policy asks about."""
        store = self.owner.store
        own = next((switch['trust'] for switch in store.tool_switches(self.server_id)
                    if switch['tool'] == self.real_name), None)
        if own is not None:
            return own
        row = store.get(self.server_id)
        return row['trust'] if row is not None else None

    def holds_secret(self, text: str) -> bool:
        return self.owner.holds_secret(self.server_id, text)

    def run(self, args, ctx: ToolContext, cancel) -> ToolResult:
        return self.owner.call(self, args, ctx, cancel)


class _Use:
    """A server's use: how many calls and list reads are under way, when the last ended, whether a connection was
    opened since the last idle ending, and the gate a start and an idle ending take, one at a time."""

    def __init__(self):
        self.gate = threading.Lock()
        self.busy = 0
        self.last = time.monotonic()
        self.open = False


class OutsideTools:
    """The outside servers' tools in `registry`, from the server list (`store`, an `McpServerDatabase`), and their
    calls over the daemon's connections (`attach`). `write(job)` runs a store's write on the storage writer;
    `setting(key)` reads a setting's value now (None when it cannot)."""

    def __init__(self, registry: ToolRegistry, store, write: Callable[[Callable], Any],
                 setting: Callable[[str], Any] = lambda key: None):
        self.registry, self.store, self.write, self.setting = registry, store, write, setting
        self.servers: Optional[client.Servers] = None
        self._lock = threading.Lock()
        self._refreshing = threading.Lock()
        self._uses: dict = {}  # server id -> _Use
        self._chat_uses: dict = {}  # server id -> {a tool's own name: whether a chat may use it, as last registered}
        self._closed = threading.Event()
        self._watching: Optional[threading.Thread] = None
        self._addresses: OrderedDict = OrderedDict()  # (server id, session, address as shown) -> the server's own
        registry.explainers.append(self.absent)

    # The registry.

    def register_all(self):
        """Register every server's accepted tools from the kept lists: as the engine opens."""
        for row in self.store.servers():
            try:
                self.refresh(row['id'])
            except Exception:
                log.exception('The tools of the MCP server %s could not be registered', row['name'])

    def refresh(self, server_id: str) -> list:
        """Register a server's tools as its row and its kept list now say, in place of those it had; none, and its
        source taken away, for a server off or gone. The names registered."""
        with self._refreshing:
            return self._refresh(server_id)

    def _refresh(self, server_id: str) -> list:
        row = self.store.get(server_id)
        if row is None or not row['is_enabled']:
            self.registry.remove(source(server_id))
            self._chat_uses.pop(server_id, None)
            return []
        listed = self.store.tool_list(server_id)
        self._chat_uses[server_id] = {kept['tool']: kept_chat_use(kept) for kept in listed}
        off = {switch['tool'] for switch in self.store.tool_switches(server_id) if not switch['is_enabled']}
        tools: list = []
        why: dict = {}
        for kept in listed:
            if kept['mark'] is not None or kept['tool'] in off:
                continue
            definition, part = kept['definition'], kept.get('registered')
            if not isinstance(definition, dict) or definition.get('name') != kept['tool'] or not part:
                why[kept['tool']] = (DEFINITION, 'its kept definition or name cannot be read')
                continue
            name = row['name'] + OUTSIDE_JOIN + part
            old = self.registry.get(name)
            if isinstance(old, OutsideTool) and old.owner is self and old.same(row, name, definition):
                tools.append(old)
            else:
                tools.append(OutsideTool(self, row, name, definition))
        real = {tool.name: tool.real_name for tool in tools}
        for name, reason in self.registry.replace(source(server_id), tools).items():
            why[real.get(name, name)] = reason
        for kept in listed:
            code, words = why.get(kept['tool'], (None, None))
            if code != kept['left_out']:
                if code is not None:
                    log.warning('The tool %r of the MCP server %s was left out: %s', kept['tool'], row['name'], words)
                self._mark(server_id, kept['tool'], code)
        return self.registry.names(source(server_id))

    def shown(self, server_id: str) -> list:
        """What a window lists of a server's registered tools, to tell whether a refresh changed it: each tool's name,
        title, description, whether its server marks it read-only, and whether a chat may use it, as when they were registered."""
        try:
            names = self.registry.names(source(server_id))
        except ValueError:
            return []
        found = [self.registry.get(name) for name in names]
        uses = self._chat_uses.get(server_id, {})
        return [(tool.name, tool.title, tool.description, tool.read_only_hint, uses.get(tool.real_name)) for tool in found
                if isinstance(tool, OutsideTool)]

    def absent(self, name: str) -> Optional[str]:
        """Why `name`, an outside tool's registered name (`server__part`), is not registered, in words: its server is
        switched off, the tool is switched off, it is new or changed and not accepted, or no server lists it; None
        for a name that is no outside tool's, or one that is registered."""
        if not isinstance(name, str) or OUTSIDE_JOIN not in name or self.registry.get(name) is not None:
            return None
        server, _join, part = name.partition(OUTSIDE_JOIN)
        row = self.store.named(server) if server else None
        if row is None:
            return _('The outside tool {0} is gone: no outside server is named {1}.').format(name, server)
        kept = next((kept for kept in self.store.tool_list(row['id']) if kept.get('registered') == part), None)
        if kept is None:
            return _('The outside tool {0} is gone: its server {1} no longer lists it.').format(name, server)
        if not row['is_enabled']:
            return _('The outside tool {0} is off: its server {1} is switched off.').format(name, server)
        if kept['mark'] is not None:
            return _('The outside tool {0} is not accepted: it is new or changed, and waits to be looked at in '
                     'Preferences.').format(name)
        if any(switch['tool'] == kept['tool'] and not switch['is_enabled']
               for switch in self.store.tool_switches(row['id'])):
            return _('The outside tool {0} is switched off in Preferences.').format(name)
        return None

    def _mark(self, server_id: str, tool: str, code: Optional[str]):
        try:
            self.write(lambda: self.store.leave_out(server_id, tool, code))
        except Exception:
            log.exception('Why the tool %r of the MCP server %s was left out could not be kept', tool, server_id)

    def changed(self, server_id: str, end: bool = False):
        """A server's row changed, or it was removed: with `end` (switched off, removed, or reached otherwise now),
        its connection is ended on a thread of its own, the calls waiting on it failing, and the next call starts
        another; its tools are registered again either way."""
        if end:
            self.end(server_id, wait=False, tell=False)  # the caller tells the change
        self.refresh(server_id)

    def end(self, server_id: str, wait: bool = True, tell: bool = True):
        """End the server's connection: taken from the holder now, and closed now or, without `wait`, on a thread of
        its own; without `tell`, the holder does not tell how the server now is."""
        with self._lock:
            self._uses.pop(server_id, None)
        servers = self.servers
        if servers is not None:
            try:
                servers.end(server_id, wait=wait, tell=tell)
            except Exception:
                log.exception('The connection to the MCP server %s could not be ended', server_id)

    def holds_secret(self, server_id: str, text: str) -> bool:
        """Whether a text has a secret value of the server's in it, or that cannot be told (`client.Servers.holds_secret`):
        yes or no, never a value. No keyring is read for it. A server whose row marks no value secret has none."""
        try:
            row = self.store.get(server_id)
            if row is None:
                return True
            if not client.secret_names(row):
                return False
            return self.servers is None or self.servers.holds_secret(row, text)
        except Exception:
            log.exception('Whether a text has a secret of the MCP server %s could not be told', server_id)
            return True

    def abandon(self, server_id: str, started: bool = True) -> bool:
        """A run's start of the server was cancelled: its connection is ended where nothing else uses it or waits on
        it, the start itself aside where it is `started` (counted in use, as `start`'s `entered` says); otherwise it
        is left to whoever uses it, and ended when idle (the connection is shared, C18). Whether it was ended."""
        with self._lock:
            use = self._uses.get(server_id)
            alone = use is None or use.busy <= (1 if started else 0)
        if alone:
            self.end(server_id, wait=False, tell=True)
        return alone

    # The connections.

    def attach(self, servers: client.Servers):
        """The daemon's connections, which calls are made over (none before: a call then fails, saying why)."""
        self.servers = servers
        if servers is not None:
            servers.signed_in = self.signed_in

    def signed_in(self, server_id: str):
        """Somebody signed in to the server: its tools are read once, as a run's start reads them, so that the new ones
        wait to be accepted where the window that asked is gone too. One switched off is not started; one that cannot be
        read says so by its state."""
        try:
            row = self.store.get(server_id)
            if row is not None and row['is_enabled']:
                self.tools(row)
        except client.ClientError as error:
            log.info('The tools of the MCP server %s were not read after its sign-in: %s', server_id, error)
        except Exception:
            log.exception('The tools of the MCP server %s could not be read after its sign-in', server_id)

    def close(self):
        """Stop looking for idle connections: as the engine stops, before the daemon ends its servers."""
        self._closed.set()

    def idle_seconds(self) -> float:
        value = self.setting(MCP_IDLE_SECONDS)
        return float(value) if isinstance(value, (int, float)) and not isinstance(value, bool) and value > 0 \
            else IDLE_SECONDS

    def _watch(self):
        with self._lock:
            if self._watching is not None or self._closed.is_set():
                return
            self._watching = threading.Thread(target=self._watching_idle, name='TureenMcpIdle', daemon=True)
            self._watching.start()

    def _watching_idle(self):
        while True:
            seconds = self.idle_seconds()
            if self._closed.wait(min(max(seconds / 4, LOOK_SECONDS[0]), LOOK_SECONDS[1])):
                return
            try:
                self._end_idle(seconds)
            except Exception:
                log.exception('The idle MCP servers could not be looked for')

    def _end_idle(self, seconds: float):
        """End each connection no call nor list read has used for `seconds`: under its server's gate, so a call
        starting meanwhile waits for the ending and then starts the server again."""
        with self._lock:
            uses = [(server_id, use) for server_id, use in self._uses.items() if use.open]
        for server_id, use in uses:
            if not use.gate.acquire(blocking=False):
                continue  # a call is starting it
            try:
                with self._lock:
                    idle = (use.busy == 0 and time.monotonic() - use.last >= seconds
                            and self._uses.get(server_id) is use)
                if idle:
                    log.info('Ending the MCP server %s, idle for %g seconds', server_id, seconds)
                    servers = self.servers
                    if servers is not None:
                        servers.end(server_id)
                    use.open = False
            finally:
                use.gate.release()

    @contextlib.contextmanager
    def _using(self, server_id: str) -> Iterator[_Use]:
        """The server is in use while this lasts: no idle ending while it does."""
        with self._lock:
            use = self._uses.setdefault(server_id, _Use())
            use.busy += 1
        self._watch()
        try:
            yield use
        finally:
            with self._lock:
                use.busy -= 1
                use.last = time.monotonic()

    def _connection(self, servers: client.Servers, row: dict, use: _Use):
        with use.gate:
            connection = servers.connection(row)
            use.open = True
        return connection

    def tools(self, row: dict, seconds: float = client.LIST_SECONDS) -> dict:
        """The server's tools by name, as `Servers.tools` gives them: its connection started if need be, and ended
        when idle as a call's is. ClientError when there is no holder of connections, or as `Servers.tools`."""
        servers = self.servers
        if servers is None:
            raise client.ClientError(f'The MCP server {row["name"]} is reached only by Tureen\'s daemon.')
        with self._using(row['id']) as use:
            return self._connection(servers, row, use).tools(seconds)

    def start(self, row: dict, seconds: Optional[float] = None, entered: Optional[Callable[[], None]] = None) -> None:
        """Start the server's connection now, where it is not running, under its start's time limit, or `seconds`
        for this start alone (a run's start tried again with longer, `tools.starting`); ended when idle as a call's
        is. `entered` is called once the start is counted as a use of the server. ClientError as
        `Servers.connection` raises it, `client.StartTimedOut` for a start out of time."""
        servers = self.servers
        if servers is None:
            raise client.ClientError(f'The MCP server {row["name"]} is reached only by Tureen\'s daemon.')
        given = dict(row, start_seconds=seconds) if seconds else row
        with self._using(row['id']) as use:
            if entered is not None:
                entered()
            self._connection(servers, given, use)

    # What a server offers to read.

    def readable(self) -> list:
        """The servers whose resources may be asked for now: those that are on and have the switch for them on."""
        return [row for row in self.store.servers() if row['is_enabled'] and row.get('resources')]

    def resources(self, row: dict, stop: Optional[threading.Event] = None) -> client.Listed:
        """The resources a server of `readable` lists (`client.BaseConnection.resources`), its connection started if need
        be. ClientError, in words, where it cannot be asked: `client.NotOffered` for one that offers none."""
        return self._reading(row, lambda connection: connection.resources(stop=stop))

    def resource_templates(self, row: dict, stop: Optional[threading.Event] = None) -> client.Listed:
        """The templates of resources it lists, as `resources`."""
        return self._reading(row, lambda connection: connection.resource_templates(stop=stop))

    def read_resource(self, row: dict, uri: str, stop: Optional[threading.Event] = None) -> list:
        """The contents of one resource, by the server's own address of it, within the time of a call of the server's
        tools (`_call_seconds`). Which address may be read is the caller's to have checked."""
        return self._reading(row, lambda connection: connection.read_resource(uri, self._call_seconds(row), stop=stop))

    def prompts(self, row: dict, stop: Optional[threading.Event] = None) -> client.Listed:
        """The prompts it lists, as `resources`."""
        return self._reading(row, lambda connection: connection.prompts(stop=stop))

    def get_prompt(self, row: dict, name: str, arguments: dict, stop: Optional[threading.Event] = None) -> list:
        """The messages of one prompt, by the server's own name of it, within the time of a call of the server's tools."""
        return self._reading(row, lambda connection: connection.get_prompt(name, arguments, self._call_seconds(row),
                                                                           stop=stop))

    def complete(self, row: dict, prompt: str, argument: str, value: str,
                 stop: Optional[threading.Event] = None) -> list:
        """What it suggests for an argument of a prompt (`client.BaseConnection.complete`)."""
        return self._reading(row, lambda connection: connection.complete(prompt, argument, value, stop=stop))

    def _reading(self, row: dict, asked: Callable) -> Any:
        servers = self.servers
        if servers is None:
            raise client.ClientError(f'The MCP server {row["name"]} is reached only by Tureen\'s daemon.')
        with self._using(row['id']) as use:
            return asked(self._connection(servers, row, use))

    def shown_address(self, server_id: str, session_id: Optional[str], address: str) -> str:
        """An address a server gave as it is shown and kept: without a sign-in, and cleaned as outside text. Where that is
        not the address itself, the server's own is remembered for the session (`own_address`), in memory alone."""
        shown = _text(addresses.split(address).shown)
        if shown != address:
            with self._lock:
                self._addresses[(server_id, session_id, shown)] = address
                self._addresses.move_to_end((server_id, session_id, shown))
                while len(self._addresses) > ADDRESSES_MOST:
                    self._addresses.popitem(last=False)
        return shown

    def own_address(self, server_id: str, session_id: Optional[str], shown: str) -> Optional[str]:
        """The server's own address of one `shown_address` gave otherwise in the session; None for none remembered."""
        with self._lock:
            return self._addresses.get((server_id, session_id, shown))

    # A call.

    def call(self, tool: OutsideTool, args: dict, ctx: ToolContext, cancel) -> Any:
        """The call (see the module): its result, or the first question its server asks while it runs."""
        servers = self.servers
        if servers is None:
            return ToolResult(error=f'The tool {tool.name} is from the outside MCP server {tool.server_name}, which '
                                    'only Tureen\'s daemon reaches; it was not called.')
        row = self.store.get(tool.server_id)
        gone = self._gone(tool, row)
        if gone is not None:
            return ToolResult(error=gone)
        assert row is not None
        return _Pending(self, servers, tool, row, args, ctx).begin(cancel)

    def _called(self, servers: client.Servers, tool: OutsideTool, row: dict, args: dict, ctx: ToolContext,
                stop: threading.Event, asked, roots: Optional[Callable[[], list]] = None) -> ToolResult:
        sent = False
        try:
            with self._using(tool.server_id) as use:
                connection = self._connection(servers, row, use)
                connection.tools()  # fresh, or read again and kept: the registry then says what was accepted
                if self.registry.get(tool.name) is not tool:
                    return ToolResult(error=self._gone(tool, self.store.get(tool.server_id)) or self._changed(tool))
                chat = tool.chat_use() if ctx.kind == CHAT else MARKED
                if chat == UNACCEPTED:
                    return ToolResult(error=self._gone(tool, self.store.get(tool.server_id)) or self._changed(tool))
                if chat not in (MARKED, TRUSTED):  # the trust taken back while the server started
                    return ToolResult(error=f'The user no longer trusts the tool {tool.name} of the MCP server '
                                            f'{tool.server_name} as read-only in chats. It was not called.')
                sent = True
                result = connection.call(CALL, {'name': tool.real_name, 'arguments': args}, self._call_seconds(row),
                                         progress=_progress(ctx), stop=stop, asked=asked, roots=roots)
        except client.RequestCancelled:
            return ToolResult(error=f'The call of {tool.name} was cancelled, and the server was told so.')
        except client.RemoteError as error:
            return ToolResult(error=f'The server {tool.server_name} refused the call of {tool.real_name}: '
                                    f'{_said(str(error))}', arrived=sent)
        except client.ClientError as error:
            return ToolResult(error=self._gone(tool, self.store.get(tool.server_id)) or _said(str(error)))
        return result_of(result if isinstance(result, dict) else {}, tool, ctx,
                         partial(self.shown_address, tool.server_id, ctx.session_id) if row.get('resources') else None)

    def _call_seconds(self, row: dict) -> float:
        for value in (row.get('call_seconds'), self.setting(MCP_CALL_SECONDS)):
            if isinstance(value, (int, float)) and not isinstance(value, bool) and value > 0:
                return float(value)
        return client.CALL_SECONDS

    @staticmethod
    def _gone(tool: OutsideTool, row: Optional[dict]) -> Optional[str]:
        """Why a call of `tool` cannot be made now: its server removed, switched off, or changed into another."""
        if row is None:
            return f'The MCP server {tool.server_name} was removed, so {tool.name} cannot be called.'
        if not row['is_enabled']:
            return f'The MCP server {tool.server_name} is switched off, so {tool.name} cannot be called.'
        return None

    @staticmethod
    def _changed(tool: OutsideTool) -> str:
        return (f'The tool {tool.name} of the MCP server {tool.server_name} is no longer the one the user accepted: '
                'the server changed or dropped it, or the user switched it off. It was not called; it can be called '
                'again once the user accepts it as it now is.')


class _Pending:
    """One call of an outside tool under way on a thread of its own (see the module): what it gives, its result or
    a question of its server's, is taken in turn by `next`, on whichever thread follows the call now (the tool's run,
    then each `Question.follow`), whose cancel stops it."""

    def __init__(self, owner: 'OutsideTools', servers: client.Servers, tool: OutsideTool, row: dict, args: dict,
                 ctx: ToolContext):
        self.owner, self.servers, self.tool, self.row, self.args, self.ctx = owner, servers, tool, row, args, ctx
        self.stop = threading.Event()
        self.came: queue.Queue = queue.Queue()
        self.open: set = set()  # the questions asked and not yet answered
        self._open_lock = threading.Lock()
        wait = (ctx.settings or {}).get(WAIT)
        self.wait = float(wait) if isinstance(wait, (int, float)) and not isinstance(wait, bool) and wait > 0 \
            else WAIT_SECONDS

    def begin(self, cancel) -> Any:
        threading.Thread(target=self._work, name=f'TureenMcpCall {self.tool.name}', daemon=True).start()
        return self.next(cancel)

    def _work(self):
        try:
            outcome: Any = self.owner._called(self.servers, self.tool, self.row, self.args, self.ctx, self.stop,
                                              self._asked, self.told)
        except Exception as error:  # noqa: BLE001 -- given as the call's failure, never lost on this thread
            log.exception('The call of %s failed', self.tool.name)
            outcome = ToolResult(error=f'The call of {self.tool.name} failed: {error}')
        finally:
            self._stopped()  # the call no longer waits on any question
        self.came.put(outcome)

    def _asked(self, params: Any) -> dict:
        """A question of the server's while the call runs, on the thread it came on: given to whoever follows the
        call, and its answer waited for."""
        row = self.owner.store.get(self.tool.server_id)
        question = questions.Question(self.tool.server_id, self.tool.server_name, self.tool.real_name, params,
                                      bool(row and row.get('model_answers')))
        question.follow, question.halt = self.next, self.halt
        with self._open_lock:
            self.open.add(question)
        if self.stop.is_set():
            question.answer(questions.CANCEL)
        else:
            self.came.put(question)
        try:
            return question.wait(questions.bound(self.wait))
        finally:
            with self._open_lock:
                self.open.discard(question)

    def told(self) -> list:
        """The run's folders, as a server that asks for roots while the call waits is told them (see the module):
        none but a run's whose tools work in folders."""
        return roots_of(self.ctx.folders) if self.ctx.works_in_folders else []

    def _stopped(self):
        with self._open_lock:
            left = list(self.open)
        for question in left:
            question.answer(questions.CANCEL)

    def halt(self):
        """Stop the call (its run let go of it): every open question answered `cancel`, the server told."""
        self._stopped()  # each answer first, then the call's cancel
        self.stop.set()

    def next(self, cancel) -> Any:
        """What the call gives next: its result, or a question; `cancel` stops the call meanwhile."""
        unhook = _linked(cancel, self.stop, self._stopped)
        try:
            return self.came.get()
        finally:
            unhook()


def _linked(cancel, stop: threading.Event, also: Optional[Callable[[], None]] = None) -> Callable[[], None]:
    """Set `stop`, and call `also`, once `cancel` (a `Gio.Cancellable`, or anything with `is_cancelled()`) is
    cancelled; what undoes the link."""
    def stopped(*_args):
        stop.set()
        if also is not None:
            also()
    connect = getattr(cancel, 'connect', None)
    if callable(connect) and hasattr(cancel, 'disconnect'):
        handler = connect(stopped)
        return lambda: cancel.disconnect(handler) if handler else None
    done = threading.Event()

    def watching():
        while not done.wait(0.05):
            if cancel is not None and cancel.is_cancelled():
                stopped()
                return
    threading.Thread(target=watching, name='TureenMcpCancel', daemon=True).start()
    return done.set


def _progress(ctx: ToolContext) -> Callable[[dict], None]:
    """A server's progress as the run is told it: its `progress`, `total` and `message`, nothing else."""
    def told(params: dict) -> None:
        if ctx.progress is not None and isinstance(params, dict):
            ctx.progress({name: params[name] for name in PROGRESS_PARTS if name in params})
    return told


def _said(text: str, most: int = SAID) -> str:
    text = scrubbed(text)
    return text if len(text) <= most else text[:most - 1].rstrip() + '…'


def _bytes(text: str) -> int:
    return len(text.encode('utf-8'))


def _cut(text: str, most: int) -> str:
    """`text` cut to at most `most` bytes as UTF-8, on a character's edge."""
    data = text.encode('utf-8')
    return text if len(data) <= most else data[:max(0, most)].decode('utf-8', 'ignore')


def _size(part: dict, key: str) -> Optional[int]:
    value = part.get(key)
    if not isinstance(value, str):
        return None
    try:
        return len(base64.b64decode(value, validate=True))
    except (binascii.Error, ValueError):
        return None


def _without_bytes(part: dict, key: str) -> dict:
    kept = {name: value for name, value in part.items() if name != key}
    size = _size(part, key)
    if size is not None:
        kept['size'] = size
    return kept


def _stored(store, *args, **kwargs) -> Optional[str]:
    """What `store` gives for an artifact: its handle, or None when there is no store or it refused."""
    if store is None:
        return None
    try:
        return store(*args, **kwargs)
    except ValueError:
        log.warning('A part of an MCP tool\'s result could not be stored', exc_info=True)
        return None


def _typed(value: Any) -> str:
    return f' ({_said(value, LINE_SAID)})' if isinstance(value, str) else ''


def _more(count: int) -> str:
    return f'… and {count} more parts, not described here.'


def _cut_note(length: int, at: int, handle: Optional[str], ctx: ToolContext) -> str:
    """The note after a text of `length` characters cut at `at`: where the whole is and how to read on from there."""
    whole = f'the whole text is {handle}) {how_to_read(handle, ctx, offset=at)}' if handle else 'the rest is not stored)'
    return f'\n… (cut at {at} of {length} characters; {whole}'


def _text_note(text: str, shown: str, handle: Optional[str], ctx: ToolContext) -> str:
    """What follows the text a model reads of a result's text parts: where the rest is, from where it was cut, or the
    handle of the whole; '' for a text given whole that was not stored."""
    if shown != text:
        return _cut_note(len(text), len(shown), handle, ctx)
    return f'\n(stored as {handle})' if handle is not None and text else ''


def _fitted(text: str, handle: Optional[str], lines: list, ctx: ToolContext, most: int) -> tuple:
    """The lines on the result's other parts and the text a model reads, together within `most` bytes with the line
    break between them: the text keeps at least a first part of it with its note (the handle of the whole and how to
    read on, where it is stored), the lines what is left after it, whole and in order (the first `LINES` at most),
    with a last line saying how many more parts are not described; the text then has what the lines leave. Nothing is
    cut within a line or a character."""
    whole = text + _text_note(text, text, handle, ctx)
    # The longest note a cut text can have, and the least of the text that is given with it.
    note = _bytes(_cut_note(len(text), len(text), handle, ctx)) if text else 0  # its offset at its longest
    least = min(_bytes(whole), note + min(_bytes(text), max(256, most // 4))) if text else 0
    room = most - least - (1 if text else 0)
    kept: list = []
    used = 0
    for number, line in enumerate(lines[:LINES]):
        more = len(lines) - number - 1
        after = used + _bytes(line) + (1 if kept else 0)
        if after + (1 + _bytes(_more(more)) if more else 0) > room:
            break
        kept.append(line)
        used = after
    if len(kept) < len(lines):
        last = _more(len(lines) - len(kept))
        if used + _bytes(last) + (1 if kept else 0) <= room:
            kept.append(last)
    told = '\n'.join(kept)
    left = most - _bytes(told) - (1 if told and text else 0)
    if _bytes(whole) <= left:
        return told, whole
    shown = _cut(text, left - note)
    return told, shown + _text_note(text, shown, handle, ctx)


def _no_constant(word: str) -> Any:
    raise ValueError(f'{word} is not JSON')


def _equal(one: Any, other: Any) -> bool:
    """Whether two parsed JSON values are the same as JSON: objects by their members in any order, lists in order,
    strings letter for letter, numbers by their value (`1` is `1.0`, never `true`). A number JSON has no way to write,
    NaN or one past a float's range, is the same as nothing."""
    left = [(one, other)]
    while left:
        a, b = left.pop()
        if isinstance(a, dict):
            if not isinstance(b, dict) or a.keys() != b.keys():
                return False
            left.extend((value, b[key]) for key, value in a.items())
        elif isinstance(a, list):
            if not isinstance(b, list) or len(a) != len(b):
                return False
            left.extend(zip(a, b))
        elif isinstance(a, (int, float)) and not isinstance(a, bool):
            if isinstance(b, bool) or not isinstance(b, (int, float)) or a != b:
                return False
            if isinstance(a, float) and not math.isfinite(a):
                return False
        elif type(a) is not type(b) or a != b:
            return False
    return True


def same_twice(texts: list, structured: Optional[dict]) -> bool:
    """Whether a result's text parts (`texts`) say its structured value and nothing else, so that a model need read it
    only once: there is one, not empty, and it is the value's JSON (`_equal`; parsed up to `SAME_BYTES`), or, letter for
    letter, the string that is the value's only member, whatever the member's name."""
    if structured is None or len(texts) != 1 or not texts[0]:
        return False
    text = texts[0]
    if len(structured) == 1 and next(iter(structured.values())) == text:
        return True
    if not text.lstrip(' \t\r\n').startswith('{') or len(text) > SAME_BYTES or _bytes(text) > SAME_BYTES:
        return False
    try:
        return _equal(json.loads(text, parse_constant=_no_constant), structured)
    except (ValueError, RecursionError):
        return False


def _linked_line(part: dict, address: Any, hidden: bool, tool: OutsideTool, ctx: ToolContext) -> str:
    """The line on a resource a server linked: how to open it, where the run may (`address` is then the one shown, and
    `hidden` whether a sign-in was taken out of it)."""
    if isinstance(address, str) and address and len(address) <= client.ADDRESS_MOST and ctx.reads_resources:
        call = json.dumps({'server': tool.server_name, 'uri': address}, ensure_ascii=False)
        return (f'The server linked a resource: {_said(address, LINE_SAID)}'
                + (f' {addresses.NOT_SHOWN}' if hidden else '') + f'. {READ_RESOURCE} {call} opens it.')
    return (f'The server linked a resource, not fetched: {_said(str(part.get("uri", "")), LINE_SAID)}'
            + (f' {addresses.NOT_SHOWN}' if hidden else '') + _typed(part.get('name')))


def _given(found: list) -> Optional[dict]:
    """The facts that keep the addresses a result gave, those that fit in `GIVEN_MOST` and `GIVEN_BYTES`; None for none."""
    kept: list = []
    size = 0
    for address in found:
        if address in kept:
            continue
        size += _bytes(json.dumps(address, ensure_ascii=False)) + 1
        if len(kept) >= GIVEN_MOST or size > GIVEN_BYTES:
            break
        kept.append(address)
    return {GIVEN: kept} if kept else None


def result_of(result: dict, tool: OutsideTool, ctx: ToolContext,
              shows: Optional[Callable[[str], str]] = None) -> ToolResult:
    """A `tools/call` result as Tureen's (see the module). `shows`, where the server's resources are switched on, gives
    an address of one as it is shown."""
    result = scrubbed(result)
    given: list = []

    def shown_part(part: dict) -> tuple:
        """(what names a resource, its address as it is shown, noted as given; whether a sign-in was taken out)."""
        uri = part.get('uri')
        if shows is None or not isinstance(uri, str) or not uri:
            return part, False
        address = shows(uri)
        if len(address) <= client.ADDRESS_MOST:
            given.append(address if address == uri else {'uri': address, 'altered': True})
        hidden = addresses.split(uri)
        named = {key: hidden.out_of(part[key]) for key in ('name', 'title', 'description')
                 if hidden.secret and isinstance(part.get(key), str)}
        return dict(part, uri=address, **named), bool(hidden.secret)
    found = result.get('content')
    parts: list = found if isinstance(found, list) else []
    texts: list = []
    lines: list = []
    content: list = []
    images: list = []
    resources: list = []
    for part in parts:
        if not isinstance(part, dict):
            continue
        kind = part.get('type')
        if kind == 'text' and isinstance(part.get('text'), str):
            texts.append(part['text'])
            content.append(part)
        elif kind == 'image':
            images.append(part)
        elif kind == 'audio':
            kept = _without_bytes(part, 'data')
            content.append(kept)
            media = _said(part['mimeType'], LINE_SAID) if isinstance(part.get('mimeType'), str) else 'of no stated type'
            size = f', {kept["size"]} bytes' if 'size' in kept else ''
            lines.append(f'The server gave audio ({media}{size}), which is not given here nor stored.')
        elif kind == 'resource_link':
            part, hidden = shown_part(part)
            content.append(part)
            lines.append(_linked_line(part, part.get('uri') if shows is not None else None, hidden, tool, ctx))
        elif kind == 'resource' and isinstance(part.get('resource'), dict):
            named, hidden = shown_part(part['resource'])
            resources.append((dict(part, resource=named), f' {addresses.NOT_SHOWN}' if hidden else ''))
        else:
            lines.append(f'The server gave a part of a kind Tureen does not read ({_said(str(kind), LINE_SAID)}).')
    found = result.get('structuredContent')
    structured: Optional[dict] = found if isinstance(found, dict) else None
    text = '\n'.join(texts)
    if result.get('isError') is True:
        words = _said(text) if text else 'it gave no reason'
        return ToolResult(error=f'The tool {tool.real_name} of the server {tool.server_name} failed: {words}',
                          content=content, structured=structured, facts=_given(given), arrived=True)
    store = ctx.store_artifact
    handle = _stored(store, 'text', text=text) if texts else None
    first = handle
    for part, mark in resources:
        resource = part['resource']
        uri = _said(str(resource.get('uri', '')), LINE_SAID) + mark
        if isinstance(resource.get('text'), str):
            stored = _stored(store, 'text', text=resource['text'])
            content.append(dict(part, resource={key: value for key, value in resource.items() if key != 'text'}))
            lines.append(f'The server gave a resource, {uri}{_typed(resource.get("mimeType"))}: '
                         + (f'its text is {stored}.' if stored else 'its text could not be stored.'))
            first = first or stored
        else:
            content.append(dict(part, resource=_without_bytes(resource, 'blob')))
            blob = _size(resource, 'blob')
            lines.append('The server gave a resource, not given here nor stored: '
                         f'{uri}{_typed(resource.get("mimeType"))}' + (f', {blob} bytes.' if blob is not None else '.'))
    for image in images:
        data, media = image.get('data'), image.get('mimeType')
        try:
            body = base64.b64decode(data, validate=True) if isinstance(data, str) else None
        except (binascii.Error, ValueError):
            body = None
        stored = None
        if body is not None and isinstance(media, str) and media.lower().startswith('image/'):
            stored = _stored(store, 'image', data=body, media_type=media)
        if stored is None or body is None:
            lines.append('The server gave an image Tureen could not keep.')
            continue
        content.append({'type': 'image', 'mimeType': media, 'data': data})
        lines.append(f'Image {stored} ({_said(media, LINE_SAID)}, {len(body)} bytes).')
        first = first or stored
    most = result_bytes(ctx)
    # Where the text could not be stored, both are given, as the value may still be.
    once = handle is not None and same_twice(texts, structured)
    value = json.dumps(structured, ensure_ascii=False, separators=(',', ':')) if structured is not None else ''
    fits = _bytes(value) <= most
    if not fits and not once:
        # Too large to give: the executor names the result's handle, which is then this value's.
        first = _stored(store, 'text', structured=structured)
    told, shown = _fitted(text, handle, lines, ctx, most)
    if once and fits and not shown.startswith(text):
        # The text would be cut and the value need not be: the shorter of the two whole, as a value that fits always is.
        short = min(text, value, key=_bytes)
        shown = short + _text_note(short, short, handle, ctx)
    summary = '\n'.join(piece for piece in (shown, told) if piece)
    return ToolResult(artifact=first, content=content, structured=structured, summary=summary, facts=_given(given),
                      once=once, arrived=True)
