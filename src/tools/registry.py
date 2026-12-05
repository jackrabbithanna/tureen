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
    (`is_off`), where a name outside the set is an unknown tool."""

    def __init__(self, tools: list, validators: dict, off: Iterable[str] = ()):
        self._tools = {tool.name: tool for tool in tools}
        self._validators = validators
        self._off = frozenset(off)

    def __len__(self):
        return len(self.names())

    def __contains__(self, name):
        return name in self._tools

    def names(self) -> list:
        """The tools offered: those switched on."""
        return [name for name in self._tools if name not in self._off]

    def is_off(self, name: str) -> bool:
        """Whether `name` is a tool of the set switched off."""
        return name in self._off

    def get(self, name: str) -> Optional[Tool]:
        return self._tools.get(name)

    def wire_tools(self) -> list:
        return [_wire(self._tools[name]) for name in self.names()]

    def mcp_tools(self) -> list:
        return [_mcp(self._tools[name]) for name in self.names()]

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
        name = call['function']['name']
        arguments, error = self.check_arguments(name, call['function']['arguments'])
        return CheckedCall(name, self._tools.get(name), arguments, error)

    def _unknown(self, name):
        offered = ', '.join(self.names()) or 'none'
        return f'Unknown tool: {name}. The tools available are: {offered}.'


class ToolRegistry:
    """Every tool the app has, by source. A tool's name is unique across sources."""

    def __init__(self):
        self._lock = threading.Lock()
        self._sources: dict = {}  # source -> [tool name]
        self._tools: dict = {}
        self._validators: dict = {}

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

    def names(self, source: Optional[str] = None) -> list:
        """The names of the tools of `source`, or of every source; to choose a tool set from."""
        with self._lock:
            if source is None:
                return list(self._tools)
            if source not in self._sources:
                raise UnknownTool(f'Unknown source of tools: {source}')
            return list(self._sources[source])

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
            return ToolSet([self._tools[name] for name in every], {name: self._validators[name] for name in every},
                           switched_off)
