"""The registry of tools: sources register theirs, and a consumer takes a tool set by names, never the whole.

A tool set gives its definitions in OpenAI's shape (`wire_tools`, what `tool_calling.parse_tools` checks and
every provider sends) and in MCP's (`mcp_tools`), and checks a call's arguments against the tool's schema.
Errors a model reads are not translated.
"""
import copy
import json
import re
import threading
from dataclasses import dataclass
from typing import Any, Iterable, Optional

from ..structured import schema_validator
from ..tool_calling import InvalidTools, mismatch_words, parse_tools, valid_call
from .types import ARTIFACT_KINDS, Tool

# A name every provider takes: OpenAI's rule for a function name, which MCP's allows too.
NAME = re.compile(r'[A-Za-z0-9_-]{1,64}')
NAME_LENGTH = 64
# An outside server's tool is registered as `server__part` (`tools.mcp`, `mcp_servers`).
OUTSIDE_JOIN = '__'
# The source of the OS tools (`tools.os`, step 7), the tools for files and commands: listed only for a run with a
# working folder (`agent.presets`), and never offered to an outside MCP client (`mcp.server`, and a run of the `mcp`
# profile refuses them, `executor`); a call the user typed reaches them too (`tool_run`).
OS = 'os'
# The source of the tools a model's host runs as it answers (`tools.host_search`, WP-254): listed only where it is named
# (an agent's run, a chat's own switch), never offered as functions, nor to an outside MCP client.
HOST = 'host'
# The source of the tools an agent's loop has of its own (`agent.subagents`, WP-257, WP-258; `agent.plan`, WP-265;
# `agent.plan_document`, WP-330; `agent.draw_diagram`, WP-401; `agent.ask_user`, WP-290; `agent.create_skill`, WP-312):
# `update_plan`, `write_plan`, `draw_diagram`, `ask_user`, `create_skill`, `spawn_agent`, `wait_agent`, `send_input`,
# `close_agent` and `list_agents`, registered as placeholders the loop puts its own in place of; listed only for an agent's
# run, never offered to an outside MCP client, and a call that reaches a placeholder ends in words.
AGENTS = 'agents'
# The source of the tool that reads what outside MCP servers offer (`tools.resources`, step 17, WP-366): listed for an
# agent's run alone, and never offered to an outside MCP client, nor to an agent one started.
SERVERS = 'servers'
# The source of the tools that keep something in the library (`tools.collections`, step 17, WP-370): listed for an agent's
# run and a recipe's, never for a chat, and never offered to an outside MCP client, nor to an agent one started.
COLLECTIONS = 'collections'
# The source of the tool that sends the person a desktop notification (`tools.notify`, step 17, WP-372): listed for an
# agent's run and a recipe's, never for a chat or a sub-agent, and never offered to an outside MCP client, nor to an agent
# one started.
NOTICES = 'notices'
# The source of the tools of the notes an agent keeps between sessions (`tools.memory`, step 17, WP-374): listed for an
# agent's run alone, never for a chat or a recipe's, and never offered to an outside MCP client, nor to an agent one started.
MEMORY = 'memory'
# The source of the tools of a project's plans (`tools.project_plans`, step 25, WP-466): listed for an agent's run and a chat, and offered
# only where the run began in a project; never a recipe's, and never offered to an outside MCP client, nor to an agent one started.
PLANS = 'plans'
# The source of the tools for outside MCP clients alone (`tools.diagram`, step 20, WP-400): listed for them (`tools/list` with
# `clients`, `mcp.server`) and by the switches of what they are offered, never for a chat, an agent's run or a recipe's.
CLIENTS = 'clients'
# (The tools of skills an agent's run has, of the source `skills`, are in no registry: `agent.skill_tools`, WP-299.)
# The sources whose tools `ToolRegistry.listed` leaves out unless it is given them by name.
NAMED_ONLY = (OS, HOST, AGENTS, SERVERS, COLLECTIONS, NOTICES, MEMORY, PLANS, CLIENTS)
# Why `ToolRegistry.replace` left a tool out: it is unfit (its name, schema or another field), or its name is given
# twice or is another tool's.
UNFIT = 'unfit'
TAKEN = 'taken'


class InvalidTool(ValueError):
    """A tool, or a source of them, that cannot be registered."""


class UnknownTool(ValueError):
    """A tool set asked for a name no source registered."""


def _wire(tool: Tool) -> dict:
    return {'type': 'function',
            'function': {'name': tool.name, 'description': tool.description, 'parameters': tool.input_schema}}


def _mcp(tool: Tool) -> dict:
    result = {'name': tool.name, 'title': tool.title, 'description': tool.description,
              'inputSchema': tool.input_schema}
    if tool.output_schema is not None:
        result['outputSchema'] = tool.output_schema
    if tool.read_only:
        result['annotations'] = {'readOnlyHint': True}
    return result


def _checked(tool: Any) -> Any:
    """The validator of `tool`'s input schema, once the tool is found fit to register."""
    if not isinstance(tool, Tool):
        raise InvalidTool(f'{tool!r} is not a Tool')
    name = tool.name
    if not isinstance(name, str) or not NAME.fullmatch(name):
        raise InvalidTool(f'{name!r} is not a usable tool name: 1 to 64 letters, digits, _ or -')
    for attribute in ('title', 'description'):
        if not isinstance(getattr(tool, attribute), str):
            raise InvalidTool(f'The {attribute} of {name} must be a string')
    if not isinstance(tool.read_only, bool):
        raise InvalidTool(f'read_only of {name} must be true or false')
    if tool.kind is not None and tool.kind not in ARTIFACT_KINDS:
        raise InvalidTool(f'{name} makes an unknown kind of artifact: {tool.kind!r}')
    try:
        parse_tools(json.dumps([_wire(tool)], allow_nan=False))
    except (InvalidTools, TypeError, ValueError, RecursionError) as exc:
        raise InvalidTool(f'{name}: {exc}') from exc
    if tool.output_schema is not None:
        if not isinstance(tool.output_schema, dict) or tool.output_schema.get('type') != 'object':
            raise InvalidTool(f'The output schema of {name} must be an object schema')
        try:
            schema_validator(tool.output_schema)
        except (ValueError, RecursionError) as exc:
            raise InvalidTool(f'{name}: {exc}') from exc
    return schema_validator(tool.input_schema)


def _wrapped(schema: Any, value: Any) -> Any:
    """`value` with each lone value wrapped into a list of one where `schema` says plainly `array`: what small
    models send most often in place of a list. Nothing else is repaired; None is left as it is."""
    if not isinstance(schema, dict) or value is None:
        return value
    if schema.get('type') == 'array':
        if not isinstance(value, list):
            value = [value]
        items = schema.get('items')
        return [_wrapped(items, item) for item in value] if isinstance(items, dict) else value
    properties = schema.get('properties')
    if isinstance(value, dict) and isinstance(properties, dict):
        return {key: _wrapped(properties[key], item) if key in properties else item for key, item in value.items()}
    return value


def check_arguments(tool: Tool, arguments: Any, validator: Any = None) -> tuple[Optional[dict], Optional[str]]:
    """`(arguments, None)`, repaired by the small-model rule and copied, when they fit `tool`'s input schema;
    else `(None, error)` in words a model can read. The caller's arguments are left as they were."""
    if not isinstance(arguments, dict):
        return None, 'The arguments must be a JSON object.'
    repaired = _wrapped(tool.input_schema, copy.deepcopy(arguments))
    try:
        validator = validator or schema_validator(tool.input_schema)
        error = next(validator.iter_errors(repaired), None)
    except Exception as exc:
        return None, str(exc)
    return (repaired, None) if error is None else (None, mismatch_words(error))


@dataclass
class CheckedCall:
    """A call from a model, checked: the tool and its repaired arguments, or the error the model reads."""
    name: Optional[str]
    tool: Optional[Tool] = None
    arguments: Optional[dict] = None
    error: Optional[str] = None


class ToolSet:
    """The tools one consumer may call, in the order asked for; and those it has switched off (`off`), which it is
    never offered but which a call may name: such a call is known and checked as any, and the policy refuses it
    (`is_off`), where a name outside the set is an unknown tool.

    A tool switched on may also be held back (`held`, WP-160): callable as any tool on, by its own name or through
    `call_tool` (`called`, WP-454), but its definition is not offered (`wire_tools`, `mcp_tools`).

    The servers a run left out (`gone`, by name; `tools.starting`) are known to it by name alone (`server_without`).

    Each tool's source, as the registry has it (`sources`, by name; `source`), tells the policy whose answers cover
    whose calls (step 7, WP-172): Tureen's own, an outside server's, the OS tools'."""

    def __init__(self, tools: list, validators: dict, off: Iterable[str] = (), held: Iterable[str] = (),
                 sources: Optional[dict] = None, gone: Iterable[str] = ()):
        self._tools = {tool.name: tool for tool in tools}
        self._validators = validators
        self._off = frozenset(off)
        self._held = frozenset(held) - self._off
        self._sources = {name: sources[name] for name in self._tools if name in sources} if sources else {}
        self._gone = frozenset(gone)

    def __len__(self):
        return len(self.names())

    def __contains__(self, name):
        return name in self._tools

    def names(self) -> list:
        """The tools switched on, held back or not."""
        return [name for name in self._tools if name not in self._off]

    def offered(self) -> list:
        """The tools whose definitions are offered: those switched on and not held back, and none a model's host runs
        (`hosted`) or that is never offered (`Tool.withheld`)."""
        return [name for name in self.names() if name not in self._held and not self._tools[name].by_host
                and not self._tools[name].withheld]

    def hosted(self) -> list:
        """The tools switched on that a model's host runs as it answers (`Tool.by_host`): never offered as functions."""
        return [name for name in self.names() if self._tools[name].by_host]

    def is_held(self, name: str) -> bool:
        """Whether `name` is a tool of the set switched on whose definition is held back."""
        return name in self._held

    def source(self, name: str) -> Optional[str]:
        """The source the tool `name` was registered under; None for one the set does not hold or knows none of."""
        return self._sources.get(name)

    def searching(self, tool: Tool, validator: Any, held: Iterable[str], source: Optional[str] = None) -> 'ToolSet':
        """This set with `tool` added, on, of `source`, and the tools `held` held back."""
        tools = [found for name, found in self._tools.items() if name != tool.name] + [tool]
        return ToolSet(tools, {**self._validators, tool.name: validator}, self._off, held,
                       {**self._sources, tool.name: source}, self._gone)

    def adding(self, tools: Iterable[Tool], validators: dict, source: str) -> 'ToolSet':
        """This set with `tools` after its own, on, of `source`, each checked by its validator in `validators` (an
        agent's tools of skills, which no registry holds, WP-299); one of the same name gives way."""
        added = {tool.name: tool for tool in tools}
        kept = [found for name, found in self._tools.items() if name not in added]
        return ToolSet([*kept, *added.values()], {**self._validators, **validators}, self._off - set(added),
                       self._held - set(added), {**self._sources, **dict.fromkeys(added, source)}, self._gone)

    def putting(self, tools: Iterable[Tool], validators: Optional[dict] = None) -> 'ToolSet':
        """This set with each of `tools` in place of its tool of the same name, on, off or held back as that one was,
        its validator and source kept (an agent's loop's own tools in place of their placeholders, WP-257); a tool
        the set does not hold is left out. `validators`, by name, are of those whose schema takes what their placeholder's
        does not (`tools.memory.Remember`)."""
        given = {tool.name: tool for tool in tools if tool.name in self._tools}
        if not given:
            return self
        return ToolSet([given.get(name, tool) for name, tool in self._tools.items()],
                       {**self._validators, **{name: made for name, made in (validators or {}).items() if name in given}}, self._off,
                       self._held, self._sources, self._gone)

    def holding(self, names: Iterable[str]) -> 'ToolSet':
        """This set with the tools `names` that are on held back too: callable, not offered (an agent's `edit` in
        the block form of edits, WP-181)."""
        found = set(names) & set(self.names())
        if found <= self._held:
            return self
        return ToolSet(list(self._tools.values()), self._validators, self._off, self._held | found, self._sources,
                       self._gone)

    def every(self) -> list:
        """Every tool of the set, on or off."""
        return list(self._tools)

    def is_off(self, name: str) -> bool:
        """Whether `name` is a tool of the set switched off."""
        return name in self._off

    def get(self, name: str) -> Optional[Tool]:
        return self._tools.get(name)

    def without(self, names: Iterable[str], servers: Iterable[str] = ()) -> 'ToolSet':
        """This set with the tools `names` left out, on or off: a call of one is then an unknown tool's. `servers`: the names of
        the outside servers left out with them."""
        gone = set(names)
        kept = [tool for name, tool in self._tools.items() if name not in gone]
        return ToolSet(kept, {tool.name: self._validators[tool.name] for tool in kept}, self._off - gone,
                       self._held - gone, self._sources, self._gone | set(servers))

    def server_without(self, name: str) -> Optional[str]:
        """The server left out of the set whose tool `name` names, as `SERVER__TOOL` or `SERVER.TOOL`; None for none."""
        return next((server for server in self._gone if name.startswith((server + OUTSIDE_JOIN, server + '.'))), None)

    def repaired(self, name: Any) -> Any:
        """The name a model meant (C19, after goose): an outside tool's `server.tool`, where the set holds no tool
        of the name written, is the name of the set's tool of that server whose own name is `tool` (`server_name`
        and `real_name`), whatever its registered name is. Any other name is given back as it is."""
        if not isinstance(name, str) or name in self._tools or '.' not in name:
            return name
        server, _dot, tool = name.partition('.')
        for registered, found in self._tools.items():
            if (getattr(found, 'server_id', None) is not None and getattr(found, 'server_name', None) == server
                    and getattr(found, 'real_name', None) == tool):
                return registered
        return name

    def wire_tools(self) -> list:
        return [_wire(self._tools[name]) for name in self.offered()]

    def mcp_tools(self, hosted: bool = False) -> list:
        """The definitions offered, in MCP's shape; with `hosted`, those a model's host runs in their place among them
        (`tools/list` of a default or a session, which says what is on)."""
        found = {*self.offered(), *(self.hosted() if hosted else ())}
        return [_mcp(self._tools[name]) for name in self.names() if name in found]

    def check_arguments(self, name: str, arguments: Any) -> tuple[Optional[dict], Optional[str]]:
        """As `check_arguments` for the tool `name`; a name outside the set is an error."""
        tool = self._tools.get(name)
        if tool is None:
            return None, self._unknown(name)
        return check_arguments(tool, arguments, self._validators[name])

    def check_call(self, call: Any) -> CheckedCall:
        """A model's call in the wire shape (`{'function': {'name', 'arguments'}}`), checked."""
        if not valid_call(call):
            function = call.get('function') if isinstance(call, dict) else None
            name = function.get('name') if isinstance(function, dict) else None
            return CheckedCall(name if isinstance(name, str) else None,
                               error='The tool call is malformed: it needs a function name and a JSON object '
                                     'of arguments.')
        name = self.repaired(call['function']['name'])
        arguments, error = self.check_arguments(name, call['function']['arguments'])
        return CheckedCall(name, self._tools.get(name), arguments, error)

    def _unknown(self, name):
        offered = ', '.join(self.offered()) or 'none'
        return f'Unknown tool: {name}. The tools available are: {offered}.'


class ToolRegistry:
    """Every tool the app has, by source. A tool's name is unique across sources.

    Tureen's own sources register once (`register`), all or nothing. A source that changes (an outside MCP server's,
    `tools.mcp`) is replaced whole (`replace`), each tool that does not fit left out by itself and said why, or
    removed (`remove`). A tool set taken before keeps the tools it was given."""

    def __init__(self):
        self._lock = threading.Lock()
        self._sources: dict = {}  # source -> [tool name]
        self._tools: dict = {}
        self._validators: dict = {}
        # What says why a name is not registered (`explain`): each a function of the name, giving words or None.
        self.explainers: list = []

    def register(self, source: str, tools: Iterable[Tool]):
        """Add the tools of `source`. A tool that is unfit, or a name already taken, refuses the whole source."""
        tools = list(tools)
        if not isinstance(source, str) or not source:
            raise InvalidTool(f'{source!r} is not a usable source name')
        validators = {}
        for tool in tools:
            validator = _checked(tool)
            if tool.name in validators:
                raise InvalidTool(f'{source} gives the tool {tool.name} twice')
            validators[tool.name] = validator
        with self._lock:
            if source in self._sources:
                raise InvalidTool(f'The source {source} is already registered')
            taken = [name for name in validators if name in self._tools]
            if taken:
                raise InvalidTool(f'A tool named {taken[0]} is already registered')
            self._sources[source] = list(validators)
            self._tools.update((tool.name, tool) for tool in tools)
            self._validators.update(validators)

    def replace(self, source: str, tools: Iterable[Tool]) -> dict:
        """Put the tools of `source` in place of those it had (none: the source is added). A tool that is unfit, given
        twice, or named as another source's tool is, is left out by itself; the rest register. Why each was left out,
        by its name (its name as given, or its position where it has none): (`UNFIT` or `TAKEN`, the words)."""
        if not isinstance(source, str) or not source:
            raise InvalidTool(f'{source!r} is not a usable source name')
        fit: dict = {}
        left_out: dict = {}
        for position, tool in enumerate(tools):
            name = getattr(tool, 'name', None)
            key = name if isinstance(name, str) and name else f'#{position}'
            try:
                validator = _checked(tool)
            except InvalidTool as exc:
                left_out[key] = (UNFIT, str(exc))
                continue
            if tool.name in fit:
                left_out[key] = (TAKEN, f'{source} gives the tool {tool.name} twice')
                continue
            fit[tool.name] = (tool, validator)
        with self._lock:
            for name in self._sources.pop(source, []):
                self._tools.pop(name, None)
                self._validators.pop(name, None)
            for name in [name for name in fit if name in self._tools]:
                left_out[name] = (TAKEN, f'A tool named {name} is already registered')
                del fit[name]
            self._sources[source] = list(fit)
            self._tools.update((name, tool) for name, (tool, _validator) in fit.items())
            self._validators.update((name, validator) for name, (_tool, validator) in fit.items())
        return left_out

    def remove(self, source: str) -> bool:
        """Take away the tools of `source`; whether it was registered."""
        with self._lock:
            names = self._sources.pop(source, None)
            for name in names or ():
                self._tools.pop(name, None)
                self._validators.pop(name, None)
        return names is not None

    def get(self, name: str) -> Optional[Tool]:
        """The tool registered as `name`, or None."""
        with self._lock:
            return self._tools.get(name)

    def explain(self, name: str) -> Optional[str]:
        """Why `name` is not registered, in a person's words, where a source can say (an outside server's tool
        switched off, not accepted or gone, `tools.mcp`); else None."""
        for explainer in list(self.explainers):
            said = explainer(name)
            if said is not None:
                return said
        return None

    def names(self, source: Optional[str] = None) -> list:
        """The names of the tools of `source`, or of every source; to choose a tool set from."""
        with self._lock:
            if source is None:
                return list(self._tools)
            if source not in self._sources:
                raise UnknownTool(f'Unknown source of tools: {source}')
            return list(self._sources[source])

    def listed(self, sources: Iterable[str] = ()) -> list:
        """The names of the tools of every source but those listed only where named (`NAMED_ONLY`) and not named in
        `sources`: what a run, a chat, a recipe and `tools/list` may name and offer. A run names the OS tools' source
        only where it has a working folder (`agent.presets.listed`). A call the user typed reaches any registered tool
        (`names`)."""
        named = set(sources)
        with self._lock:
            hidden = {name for source in NAMED_ONLY if source not in named for name in self._sources.get(source, ())}
            return [name for name in self._tools if name not in hidden]

    def source(self, name: str) -> Optional[str]:
        """The source the tool `name` is registered under; None for a name not registered."""
        with self._lock:
            return next((source for source, given in self._sources.items() if name in given), None)

    def tool_set(self, names: Iterable[str], off: Iterable[str] = ()) -> ToolSet:
        """The tools named, each once, in the order given, and the tools `off` names, switched off (`ToolSet`). An
        unknown name refuses the whole set."""
        wanted = list(dict.fromkeys(names))
        switched_off = [name for name in dict.fromkeys(off) if name not in wanted]
        every = wanted + switched_off
        with self._lock:
            unknown = [name for name in every if name not in self._tools]
            if unknown:
                raise UnknownTool('Unknown tool: ' + ', '.join(map(str, unknown)))
            sources = {name: source for source, given in self._sources.items() for name in given}
            return ToolSet([self._tools[name] for name in every], {name: self._validators[name] for name in every},
                           switched_off, sources=sources)
