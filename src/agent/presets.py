"""An agent session's presets, and the tools a session or a run of one has switched on. A preset is a name, the tools
on when nothing names them, and the setting that holds the editable part of its system prompt: Conductor, with
Tureen's own tools, and the New Agent (step 7, WP-180), with the OS tools beside them. The OS tools are listed for a
run of a preset whose sources name them, and nowhere else (`tools.registry.NAMED_ONLY`): such a run needs a working
folder, and is offered `shell` (and `command` beside it, WP-266) only where the daemon decided that commands can run
(`has_shell`), and `git` only
outside the Flatpak, and there only with host access and this computer's git (`has_git`, WP-187; the tool refuses).
A recipe's run has one of these presets too: Conductor's, or the New Agent's for a recipe for it (`agent.recipe`'s
`preset`, step 9, WP-230).

What a session records for its next run is in its settings' `request`, in the request record's fields for kind
`agent`: `preset`, `tools` (the names switched on), `system`, `thinking`, its folders: `folder`, the working
folder, and `allowedFolders`, the further ones (step 7), and `agentRecipes`, the ids of the saved prompt recipes its
runs' sub-agents may run (step 10, WP-261). A run records what it uses in its own
record, fixed as it starts (`loop.AgentKind.fill`), which checks a request's preset against `PRESETS`. Pure and light."""
from dataclasses import dataclass
from typing import Any, Optional

from .. import flatpak
from ..settings_registry import AGENT_PROMPT

CONDUCTOR = 'conductor'
AGENT = 'agent'
# The sources of Tureen's own tools and of the OS tools (`tools.tureen.SOURCE`, `tools.os.SOURCE`), the tool that runs
# commands (`tools.os_shell.Shell`) and the mode in which none can (`tools.contain.NO_SHELL`), named here so that this
# module stays light.
TUREEN, OS = 'tureen', 'os'
# The source of the tools a model's host runs (`tools.host_search.SOURCE`, WP-254): listed for both presets, on in
# none by default.
HOST = 'host'
# The source of an agent's loop's own tools (`tools.registry.AGENTS`): the tools of sub-agents (`agent.subagents`,
# WP-257) and the agent's plan (`agent.plan`, WP-265); in no preset's sources, so no recipe names them; listed for an
# agent's run of either preset (`listed(agents=True)`). Which are on by default is each preset's (`Preset.own`), where
# the run's kind offers them (`default_tools` with `agents`): never in a recipe's run. The tools of sub-agents
# (`subagents.NAMES`) go together, in the New Agent's default alone (WP-262); the plan in both presets'.
AGENTS = 'agents'
AGENT_TOOLS = ('spawn_agent', 'wait_agent', 'send_input', 'close_agent', 'list_agents')
PLAN = 'update_plan'
# Every tool of an agent's loop's own, in the order a default lists them.
OWN_TOOLS = (PLAN, *AGENT_TOOLS)
SHELL = 'shell'
# The OS tool that works with a command kept running past its `shell` call (`tools.os_shell.Command`, WP-266): offered
# wherever `shell` is, and nowhere it is not.
COMMAND = 'command'
GIT = 'git'
NO_SHELL = 'no_shell'


@dataclass(frozen=True)
class Preset:
    """`sources` are the sources of tools a run of the preset may name, each of whose every tool is on when nothing
    names the tools but the host's (`HOST`); `prompt` the setting that holds the editable part of the system prompt
    when nothing names one; `own` the loop's own tools its default has where the run's kind offers them
    (`OWN_TOOLS`, in that order): the plan in both, the tools of sub-agents in the New Agent's alone (decision 32 of
    step 10)."""
    name: str
    sources: tuple
    prompt: str
    own: tuple = ()


PRESETS = {CONDUCTOR: Preset(CONDUCTOR, (TUREEN, HOST), AGENT_PROMPT, own=(PLAN,)),
           AGENT: Preset(AGENT, (TUREEN, OS, HOST), AGENT_PROMPT, own=OWN_TOOLS)}


def preset(name: Any) -> Preset:
    """The preset of a name; Conductor's for one that names none, as a run kept before presets were recorded."""
    return PRESETS[name] if isinstance(name, str) and name in PRESETS else PRESETS[CONDUCTOR]


def works_in_folders(found: Preset) -> bool:
    """Whether a run of the preset has the OS tools, and so needs a working folder."""
    return OS in found.sources


def has_shell(containment: Any) -> bool:
    """Whether commands can run in the mode the daemon decided (`Engine.containment`, a `tools.contain.Check`): not
    where none was decided (an engine with no daemon), nor in the Flatpak's `no_shell`."""
    return containment is not None and getattr(containment, 'mode', None) != NO_SHELL


def has_git(containment: Any = None) -> bool:
    """Whether the git tool is offered: natively; in the Flatpak only where commands run on this computer (host
    access, WP-187: `containment`'s kind `host`) and its probe found a git there new enough (`Facts.has_git`)."""
    if not flatpak.in_flatpak():
        return True
    return (getattr(containment, 'mode', None) == 'contained' and getattr(containment, 'kind', None) == 'host'
            and bool(getattr(getattr(containment, 'facts', None), 'has_git', False)))


def _offered(name: str, registry, shell: bool, git: bool) -> bool:
    return registry.source(name) != OS or (name not in (SHELL, COMMAND) or shell) and (name != GIT or git)


def listed(found: Preset, registry, shell: bool = True, containment: Any = None, agents: bool = False) -> list:
    """The tools a run of the preset may name: those listed with its sources (`ToolRegistry.listed`), with `agents`
    an agent's loop's own too (`AGENTS`: an agent's run, never a recipe's), and `shell` only where commands can run
    (`shell`), `git` only where it is offered (`has_git`): with none, it is not offered at all, and a call of it is an
    unknown tool's."""
    git = has_git(containment)
    sources = (*found.sources, AGENTS) if agents else found.sources
    return [name for name in registry.listed(sources) if _offered(name, registry, shell, git)]


def default_tools(found: Preset, registry, shell: bool = True, containment: Any = None, agents: bool = False) -> list:
    """The tools a preset has on by default: every tool of each of its sources the registry has, in order, but those a
    model's host runs (`HOST`), which a session turns on; `shell` only where commands can run, `git` only where it is
    offered; and with `agents` (the run's kind offers the loop's own tools: an agent's run, never a recipe's), the
    loop's own tools after them that the preset has on (`Preset.own`) and are registered. Every reader of a default
    asks here: the loop's `fill`, `tools/list` and the window's tab."""
    made: list = []
    for source in found.sources:
        if source == HOST:
            continue
        try:
            made += registry.names(source)
        except ValueError:  # a source not registered has no tools
            continue
    git = has_git(containment)
    made = [name for name in made if _offered(name, registry, shell, git)]
    if agents and found.own:
        registered = set(registry.listed((AGENTS,)))
        made += [name for name in found.own if name in registered and name not in made]
    return made


def names(value: Any) -> Optional[list]:
    """`value` as tool names, each once, when it is a list of names; else None."""
    if not isinstance(value, list) or not all(isinstance(name, str) and name for name in value):
        return None
    return list(dict.fromkeys(value))


def requested(settings: Any) -> dict:
    """What an agent session's settings (`sessions.settings`) name for its next run: `preset`, `tools`, `system`,
    `thinking`, `folder`, `allowedFolders` and `agentRecipes` from their `request`, each when it reads as the request
    record takes it;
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
    recipes = names(request.get('agentRecipes'))
    if recipes is not None:
        found['agentRecipes'] = recipes
    return found


def session_tools(settings: Any, registry) -> list:
    """The tools an agent session has switched on: its settings' `tools`, else its preset's default, as its runs get
    it (an agent's run offers the loop's own tools: the default has those of its preset, `Preset.own`)."""
    given = requested(settings)
    return given['tools'] if 'tools' in given else default_tools(preset(given.get('preset')), registry, agents=True)


def run_tools(record: dict, registry) -> list:
    """The tools a run has switched on: its record's `tools`, else (a run kept before they were recorded) its preset's
    default."""
    tools = names(record.get('tools'))
    return tools if tools is not None else default_tools(preset(record.get('preset')), registry)
