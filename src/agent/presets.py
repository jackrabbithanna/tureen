"""An agent session's presets, and the tools a session or a run of one has switched on. A preset is a name, the tools
on when nothing names them, and the setting that holds the editable part of its system prompt. Only Conductor
exists until step 7's "New Agent".

What a session records for its next run is in its settings' `request`, in the request record's fields for kind
`agent`: `preset`, `tools` (the names switched on), `system`, `thinking`, and its folders: `folder`, the working
folder, and `allowedFolders`, the further ones (step 7). A run records what it uses in its own
record, fixed as it starts (`loop.AgentKind.fill`), which checks a request's preset against `PRESETS`. Pure and light."""
from dataclasses import dataclass
from typing import Any, Optional

from ..settings_registry import AGENT_PROMPT

CONDUCTOR = 'conductor'
# The source of Tureen's own tools (`tools.tureen.SOURCE`), named here so that this module stays light.
TUREEN = 'tureen'


@dataclass(frozen=True)
class Preset:
    """`sources` are the sources of tools whose every tool is on when nothing names the tools; `prompt` the setting
    that holds the editable part of the system prompt when nothing names one."""
    name: str
    sources: tuple
    prompt: str


PRESETS = {CONDUCTOR: Preset(CONDUCTOR, (TUREEN,), AGENT_PROMPT)}


def preset(name: Any) -> Preset:
    """The preset of a name; Conductor's for one that names none, as a run kept before presets were recorded."""
    return PRESETS[name] if isinstance(name, str) and name in PRESETS else PRESETS[CONDUCTOR]


def default_tools(found: Preset, registry) -> list:
    """The tools a preset has on by default: every tool of each of its sources the registry has, in order."""
    made: list = []
    for source in found.sources:
        try:
            made += registry.names(source)
        except ValueError:  # a source not registered has no tools
            continue
    return made


def names(value: Any) -> Optional[list]:
    """`value` as tool names, each once, when it is a list of names; else None."""
    if not isinstance(value, list) or not all(isinstance(name, str) and name for name in value):
        return None
    return list(dict.fromkeys(value))


def requested(settings: Any) -> dict:
    """What an agent session's settings (`sessions.settings`) name for its next run: `preset`, `tools`, `system`,
    `thinking`, `folder` and `allowedFolders` from their `request`, each when it reads as the request record takes it;
    a session's request is not checked when it is written (`settings_store.check_session`), so one that does not read
    is left out."""
    request = settings.get('request') if isinstance(settings, dict) else None
    if not isinstance(request, dict):
        return {}
    found: dict = {}
    if isinstance(request.get('preset'), str) and request['preset'] in PRESETS:
        found['preset'] = request['preset']
    tools = names(request.get('tools'))
    if tools is not None:
        found['tools'] = tools
    if isinstance(request.get('system'), str):
        found['system'] = request['system']
    if isinstance(request.get('thinking'), (bool, str)):
        found['thinking'] = request['thinking']
    if isinstance(request.get('folder'), str) and request['folder']:
        found['folder'] = request['folder']
    folders = names(request.get('allowedFolders'))
    if folders is not None:
        found['allowedFolders'] = folders
    return found


def session_tools(settings: Any, registry) -> list:
    """The tools an agent session has switched on: its settings' `tools`, else its preset's default."""
    given = requested(settings)
    return given['tools'] if 'tools' in given else default_tools(preset(given.get('preset')), registry)


def run_tools(record: dict, registry) -> list:
    """The tools a run has switched on: its record's `tools`, else (a run kept before they were recorded) its preset's
    default."""
    tools = names(record.get('tools'))
    return tools if tools is not None else default_tools(preset(record.get('preset')), registry)
