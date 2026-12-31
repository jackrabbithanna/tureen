"""A call made through `call_tool`, read as the call it makes (WP-454, step 24): the one place that knows the form.

Over the most outside tools whose definitions a run sends, its model finds a tool with `find_tools` and calls it through
the fixed tool `call_tool`, `{"name": NAME, "arguments": {…}}` (`tools.finding`), so that the list of tools it is sent, which
stands before the whole conversation, never changes and a host's cache of the prompt holds. The log keeps the call as the
model wrote it, as every later request sends it back; whatever reads a call for what it does (the executor, the timeline,
an approval, the terminal, a recipe saved from a run, the check for a stuck run, a summary) reads it here, as `NAME`'s
own call with its own arguments.

`called(name, arguments)` gives (name, arguments) of the call as it is meant, the arguments in the form given, text or an
object. It reads a call through where the tool named has the form of an outside server's name (`SERVER__TOOL`, or
`SERVER.TOOL` as a model may write it), which none of Tureen's own has; any other call, one of `call_tool` that names no such
tool among them, is given back as it is. `arguments` written as text that holds a JSON object is that object.
`fault(arguments)` says what is wrong with the form itself, and `gone` that a tool's server is not in the run, for the model.

Pure, with no more to load than the events' names, so that the engine, the window and the commands share it."""
import json
from typing import Any, Mapping, Optional

from .engine.events import TUREEN

# The tool's name, and its two members.
CALL = 'call_tool'
NAME, ARGUMENTS = 'name', 'arguments'
# What an outside tool's name has and none of Tureen's own does: what stands between its server's name and its own.
MARKS = ('__', '.')


def _object(value: Any) -> Any:
    """`value`, read where it is text that holds a JSON object; else as it is."""
    if isinstance(value, str):
        try:
            read = json.loads(value)
        except (ValueError, RecursionError):
            return value
        return read if isinstance(read, dict) else value
    return value


def named(name: Any) -> bool:
    """Whether `name` has the form of an outside tool's name."""
    return isinstance(name, str) and any(mark in name for mark in MARKS)


def called(name: Any, arguments: Any) -> tuple:
    """(name, arguments) of the call that a call of `name` with `arguments` makes; see the module."""
    if name != CALL:
        return name, arguments
    outer = _object(arguments)
    if not isinstance(outer, dict) or not named(outer.get(NAME)):
        return name, arguments
    inner = outer.get(ARGUMENTS)
    if not isinstance(arguments, str):
        inner = _object(inner)
        return outer[NAME].strip(), {} if inner is None else inner
    if inner is None:
        return outer[NAME].strip(), ''
    return outer[NAME].strip(), inner if isinstance(inner, str) else json.dumps(inner, ensure_ascii=False)


def of_start(event: Mapping) -> Any:
    """The name of the tool a TOOL_CALL_START's call is of, before its arguments are read: by the model's own call,
    which it keeps."""
    kept = ((event.get('metadata') or {}).get(TUREEN) or {}).get('call')
    return of_kept(event.get('toolCallName'), kept)


def of_kept(name: Any, kept: Any) -> Any:
    """The same of a call written under `name` whose start keeps the model's call `kept`."""
    if name != CALL:
        return name
    function = kept.get('function') if isinstance(kept, dict) else None
    return called(name, function.get(ARGUMENTS))[0] if isinstance(function, dict) else name


def shown(call: Any) -> Any:
    """A model's call in the wire form, as the call it makes; one that is read as it is, the very one given."""
    function = call.get('function') if isinstance(call, dict) else None
    if not isinstance(function, dict) or function.get(NAME) != CALL:
        return call
    name, arguments = called(CALL, function.get(ARGUMENTS))
    return call if name == CALL else {**call, 'function': {**function, NAME: name, ARGUMENTS: arguments}}


def gone(name: str, server: str) -> str:
    """What the model reads of a call through `call_tool` of a tool whose `server` the run left out."""
    return f'The server {server} is not available in this run, so {name} cannot be called. Go on without it.'


def fault(arguments: Any) -> Optional[str]:
    """What is wrong with the form of a call of `call_tool` whose own arguments are the object `arguments`, in words its
    model reads; None for nothing. What the tool named takes is not looked at."""
    name = arguments.get(NAME)
    if not isinstance(name, str) or not name.strip():
        return (f'{CALL} needs the name of the tool to call, as {{"name": "…", "arguments": {{…}}}}: a tool find_tools '
                'gave, by its name.')
    name = name.strip()
    if arguments.get(ARGUMENTS) is None:
        return (f'{CALL} needs the arguments of {name}, as {{"name": "{name}", "arguments": {{…}}}}: a JSON object, '
                '{} where the tool takes none.')
    if not isinstance(_object(arguments[ARGUMENTS]), dict):
        return f'The arguments of {name} must be a JSON object, with what its inputSchema asks for.'
    more = [key for key in arguments if key not in (NAME, ARGUMENTS)]
    if more:
        members = ', '.join(more[:5]) + (', …' if len(more) > 5 else '')
        return f'{CALL} takes name and arguments alone: put {members} inside arguments.'
    return None
