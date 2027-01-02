"""The tools of an agent's run, and the one rule that decides which: a file tool needs a working folder.

The file tools are the OS tools (`OS`, `tools.os.SOURCE`; `FILE_TOOLS` by name). A run works in folders where its record
names a working folder (`folder`, `works_in_folders`), and nothing else decides it: such a run may have the file tools,
and one without a folder has none of them (`file_tools_left_out`). There is one default for the tools, the agent's
(`AGENT`): every tool of Tureen's and the file tools, with the search a model's host runs, the plan, the tools of
sub-agents and the one that writes a skill where the run's kind offers them, the file tools left out where the run has no folder (`default_tools`). `shell` (and
`command` beside it) is offered only where the daemon decided that commands can run (`has_shell`), and `git` only
outside the Flatpak, and there only with host access and this computer's git (`has_git`; the tool refuses). The file
tools are offered to no outside MCP client, chat or typed call (`tools.registry.NAMED_ONLY`).

A preset is a name and the tools on when nothing names them. Nothing new writes one; `preset` is read where old data
holds it, with the meaning it had (`PRESETS`, `stored`): `conductor`, Tureen's own tools and the plan, for a session or
a draft that names it and no tools, and for a run kept before its tools were recorded (`preset`); `agent`, the one
default.

What a session records for its next run is in its settings' `request`, in the request record's fields for kind `agent`:
`tools` (the names switched on), `system`, `thinking` (`records.is_thinking`), `speed` (Fast, where it is asked for), `verbosity` (Reply
Detail, where one is), its folders: `folder`, the working folder, and `allowedFolders`, the further ones,
`agentRecipes`, the ids of the saved prompt recipes its runs' sub-agents may run, and `skills`, what is chosen of skills
(`skill_choice`), and `memory`, `{"on": false}` for runs with no notes (`agent.notes`). A run records what it uses in its own record, fixed as it starts (`loop.AgentKind.fill`). Pure and
light."""
from dataclasses import dataclass
from typing import Any, Iterable, Optional

from .. import flatpak, project_words
from ..records import is_thinking
from ..settings_registry import AGENT_PROMPT
from ..skill_choice import reads as reads_skills
from ..skill_choice import reads_memory

CONDUCTOR = 'conductor'
AGENT = 'agent'
# The speed a request may ask for (`records.FAST`) and how full its replies (`records.VERBOSITIES`), named here so that
# this module stays light.
FAST = 'fast'
VERBOSITIES = ('low', 'medium', 'high')
# The sources of Tureen's own tools and of the OS tools (`tools.tureen.SOURCE`, `tools.os.SOURCE`), the tool that runs
# commands (`tools.os_shell.Shell`) and the mode in which none can (`tools.contain.NO_SHELL`), named here so that this
# module stays light.
TUREEN, OS = 'tureen', 'os'
# The source of the tools a model's host runs (`tools.host_search.SOURCE`, WP-254) and the one it has, its web search:
# listed for every agent's run and every recipe's, in an agent's default and never in a recipe's (WP-379).
HOST = 'host'
SEARCH = 'web_search'
# The source of `read_resource` (`tools.registry.SERVERS`, WP-366): in the default, and in a run's request only where a
# server that is on has its resources switched on (`loop.AgentKind.tool_set`).
SERVERS = 'servers'
# The source of the tools that keep something in the library (`tools.registry.COLLECTIONS`, WP-370): in the default.
COLLECTIONS = 'collections'
# The source of `notify` (`tools.registry.NOTICES`, WP-372): in the default, and in a run's request only while the switch
# `notify.agent_message` is on (`loop.AgentKind.tool_set`); never a sub-agent's.
NOTICES = 'notices'
# The source of the tools of the notes an agent keeps between sessions (`tools.registry.MEMORY`, WP-374), by name: an
# agent's run's alone, as `AGENTS`, never a recipe's; in the default (`Preset.alone`), and in a run's request only while the
# run has memory (`loop.AgentKind.offers_memory`). A sub-agent has `recall` alone.
MEMORY = 'memory'
MEMORY_TOOLS = ('remember', 'recall', 'forget')
# Small Model's id where a session or a draft keeps which agent it took its settings from (their part `agent`). No
# stored agent has it: the store makes each one's id itself, a UUID, and takes none from outside.
SMALL_ID = 'builtin:small-model'
# The source of an agent's loop's own tools (`tools.registry.AGENTS`): the tools of sub-agents (`agent.subagents`,
# WP-257), the agent's plan (`agent.plan`, WP-265; `agent.plan_document`, WP-330), its question to the person
# (`agent.ask_user`, WP-290) and the skill it writes (`agent.create_skill`, WP-312); listed for an agent's run (`listed(agents=True)`), never a
# recipe's, so no recipe names them. Which are on by default is each preset's (`Preset.own`), where the run's kind
# offers them (`default_tools` with `agents`): never in a recipe's run. The tools of sub-agents (`subagents.NAMES`) go
# together.
AGENTS = 'agents'
AGENT_TOOLS = ('spawn_agent', 'wait_agent', 'send_input', 'close_agent', 'list_agents')
PLAN = 'update_plan'
# The plan document's tool (`agent.plan_document`, WP-330): under `update_plan`'s one switch, so in no default and no
# stored list; a run that has `update_plan` on is given it as its tools are settled (`with_document`).
WRITE_PLAN = 'write_plan'
# The tool that draws a diagram under a name (`agent.draw_diagram`, step 20, WP-401): under the same switch, as `write_plan`.
DRAW_DIAGRAM = 'draw_diagram'
# The agent's question to the person (WP-290): the run's first agent alone has it, never a sub-agent.
ASK = 'ask_user'
# The source of the tools of a project's plans (`tools.registry.PLANS`, step 25, WP-466), and the one by whose name their one switch is
# kept: an agent's run's alone, as `AGENTS`, never a recipe's; in the default, and in a run's request only where the run began in a
# project (`loop.AgentKind.tool_set`). Any agent of the run has the reading tool.
PLANS = 'plans'
PROJECT_PLANS = 'project_plans'
# The two that change them (`tools.project_plan_changes`), and the one that draws the project's named diagrams (`tools.project_diagram`, WP-468): under the
# same switch, so in no default and no stored list, and the run's first agent's alone (`with_document`).
PLAN_CHANGES = ('write_project_plan', 'update_project_tasks', 'draw_project_diagram')
# The tools of an agent's loop's own that a tab switches apart from its list of tools, in the order a default lists them, that of a
# project's plans among them.
OWN_TOOLS = (PLAN, ASK, PROJECT_PLANS, *AGENT_TOOLS)
# The tool that writes a skill into Tureen's library (`agent.create_skill`, WP-312): in the one default (WP-422), and a row of a
# tab's list of tools. The run's first agent alone has it, where the run is offered skills and its model calls tools; never a
# run an outside client starts (`tools.types.NEVER_OUTSIDE`).
CREATE_SKILL = 'create_skill'
# Every tool of the loop's own, and those of its notes: never a recipe's, nor a step of one saved from a run.
LOOP_TOOLS = (*OWN_TOOLS, *PLAN_CHANGES, WRITE_PLAN, DRAW_DIAGRAM, CREATE_SKILL, *MEMORY_TOOLS)
# The tools of an agent's run that has a list of skills (`agent.skill_tools`, WP-299), by name: in no registry and no
# default, and never a step of a recipe saved from a run.
SKILL_TOOLS = ('load_skill', 'read_skill_resource', 'search_skills')
# The tools by which a run over the most outside tools finds one and calls it (`tools.finding`), by name: never a step of a
# saved recipe, where the call of the tool found is one, by its own name (`called`).
FINDING_TOOLS = ('find_tools', 'call_tool')
SHELL = 'shell'
# The OS tool that works with a command kept running past its `shell` call (`tools.os_shell.Command`, WP-266): offered
# wherever `shell` is, and nowhere it is not.
COMMAND = 'command'
GIT = 'git'
NO_SHELL = 'no_shell'
# The file tools by name, the tools registered under `OS` (`tools.os`, `tools.os_write`, `tools.os_shell`,
# `tools.git`): what a recipe's document is read with, which has no registry to ask (`agent.recipe.works_in_folder`).
FILE_TOOLS = ('ls', 'find', 'grep', 'read', 'write', 'edit', 'export_diagram', SHELL, COMMAND, GIT)


@dataclass(frozen=True)
class Preset:
    """`sources` are the sources whose every tool is on when nothing names the tools, the host's (`HOST`) in an agent's
    run alone;
    `prompt` the setting that holds the editable part of the system prompt when nothing names one; `own` the loop's own
    tools its default has where the run's kind offers them, in that order; `alone` the sources whose every
    tool is on in an agent's run alone, never in a recipe's."""
    name: str
    sources: tuple
    prompt: str
    own: tuple = ()
    alone: tuple = ()


# The one default (`AGENT`), and the Conductor's, read where old data names it: Tureen's tools and the plan.
PRESETS = {CONDUCTOR: Preset(CONDUCTOR, (TUREEN, HOST), AGENT_PROMPT, own=(PLAN,)),
           AGENT: Preset(AGENT, (TUREEN, OS, SERVERS, COLLECTIONS, NOTICES, HOST), AGENT_PROMPT,
                         own=(*OWN_TOOLS, CREATE_SKILL),
                         alone=(MEMORY,))}


def sources(agents: bool = False) -> tuple:
    """The sources whose tools an agent's or a recipe's run may name: the one default's, every one, the file tools'
    among them; with `agents` those of an agent's run alone too, its loop's own, its notes' and those of a project's plans."""
    return (*PRESETS[AGENT].sources, *((AGENTS, MEMORY, PLANS) if agents else ()))


def preset(name: Any) -> Preset:
    """The preset of a run's record (`run_tools`): the one it names; Conductor's for one that names none, a run kept
    before presets were recorded."""
    return PRESETS[name] if isinstance(name, str) and name in PRESETS else PRESETS[CONDUCTOR]


def stored(name: Any) -> Preset:
    """The preset whose default a session's settings, a draft's or a request have where they name no tools: the one
    they name (old data), else the one default."""
    return PRESETS[name] if isinstance(name, str) and name in PRESETS else PRESETS[AGENT]


def works_in_folders(record: Any) -> bool:
    """Whether a run works in folders, with the file tools where they are on: its record (or request) names a working
    folder."""
    folder = record.get('folder') if isinstance(record, dict) else None
    return isinstance(folder, str) and bool(folder)


def file_tools(names: Any, registry) -> list:
    """The file tools among `names`: those registered under `OS`."""
    return [name for name in names or () if registry.source(name) == OS]


def file_tools_left_out(names: list, registry, folder: bool) -> list:
    """`names`, the file tools left out where the run has no working folder (`folder` False)."""
    return list(names) if folder else [name for name in names if registry.source(name) != OS]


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


def listed(registry, shell: bool = True, containment: Any = None, agents: bool = False, folder: bool = True) -> list:
    """The tools a run may name: those listed with every source (`sources`, `ToolRegistry.listed`), the file tools
    only where it works in folders (`folder`), with `agents` an agent's loop's own too, its notes' and those of a project's plans (`AGENTS`, `MEMORY`, `PLANS`:
    an agent's run, never a recipe's), and `shell` only where commands can run (`shell`), `git` only where it is offered (`has_git`): with
    none, it is not offered at all, and a call of it is an unknown tool's."""
    git = has_git(containment)
    named = tuple(source for source in sources(agents) if folder or source != OS)
    return [name for name in registry.listed(named)
            if _offered(name, registry, shell, git)]


def default_tools(found: Preset, registry, shell: bool = True, containment: Any = None, agents: bool = False,
                  folder: bool = True) -> list:
    """The tools a preset has on by default: every tool of each of its sources the registry has, in order, but the file
    tools where the run has no working folder (`folder` False); `shell` only where commands can run, `git` only where it
    is offered; and with `agents` (the run's kind offers the loop's own tools: an agent's run, never a recipe's), the
    search a model's host runs (`HOST`), the tools an agent's run alone has (`Preset.alone`) and, after them, the loop's
    own that the preset has on (`Preset.own`) and are registered. Every reader of a default asks here: the loop's
    `fill`, the player's, `tools/list` and the window's tab."""
    made: list = []
    for source in (*found.sources, *(found.alone if agents else ())):
        if source == HOST and not agents or source == OS and not folder:
            continue
        try:
            made += registry.names(source)
        except ValueError:  # a source not registered has no tools
            continue
    git = has_git(containment)
    made = [name for name in made if _offered(name, registry, shell, git)]
    if agents and found.own:
        registered = set(registry.listed((AGENTS, PLANS)))
        made += [name for name in found.own if name in registered and name not in made]
    return made


def names(value: Any) -> Optional[list]:
    """`value` as tool names, each once, when it is a list of names; else None."""
    if not isinstance(value, list) or not all(isinstance(name, str) and name for name in value):
        return None
    return list(dict.fromkeys(value))


def tool_names(value: Any) -> Optional[list]:
    """`value` as a run's or a session's list of tools (`names`): one that names `write_plan` or `draw_diagram`, by
    hand, names the switch they are under, `update_plan`; and one that names a tool that changes a project's plans or draws its diagrams, `project_plans`."""
    found = names(value)
    return None if found is None else list(dict.fromkeys(PLAN if name in (WRITE_PLAN, DRAW_DIAGRAM) else PROJECT_PLANS if name in PLAN_CHANGES
                                                         else name for name in found))


def told_of_plans(record: dict, profile: Any) -> bool:
    """Whether a run of this request and `profile` is told of the plans of its project (WP-467): an agent's run with their switch, `project_plans`, on,
    and none an outside MCP client started. A chat and a recipe's run are not. By the run's own list of tools, which is fixed as it is stored. Which agent of
    the run is told is the loop's to say (`loop.AgentKind._plans_told`)."""
    return (record.get('kind') == 'agent' and profile != 'mcp' and 'startedFor' not in record
            and PROJECT_PLANS in (tool_names(record.get('tools')) or ()))


def given_plans(names: Iterable[str], record: dict, profile: Any) -> bool:
    """Whether an agent whose tools on are `names` is given the plans of its run's project: in a run that is told of them (`told_of_plans`), with the tool that reads
    them among its own. A sub-agent too, unless it was started without that tool. The one place that says it: the loop, which tells an agent of them
    (`loop.AgentKind._plans_told`), and the executor, which says it of the calls that agent makes (`ToolContext.given_plans`), both ask here."""
    return PROJECT_PLANS in names and told_of_plans(record, profile)


def with_document(tools: list) -> list:
    """The tools a run has on, of a list of them that names the plan's switch by `update_plan` alone: `write_plan` and
    `draw_diagram` after it, and the tools that change a project's plans and draw its diagrams after the one that reads them."""
    under = {PLAN: (WRITE_PLAN, DRAW_DIAGRAM), PROJECT_PLANS: PLAN_CHANGES}
    return [made for name in tools for made in (name, *under.get(name, ()))]


def memory_of(member: Any, agent: Any) -> Optional[dict]:
    """What a session's request or a draft says of notes (`skill_choice.reads_memory`), `member`, where it took its settings
    from `agent` (its part `agent`); None for nothing. One made from Small Model before there were notes says nothing, and
    has none as Small Model has (WP-374): the tab writes `on` true where the person switches them on in it."""
    if reads_memory(member):
        return member
    return {'on': False} if isinstance(agent, dict) and agent.get('id') == SMALL_ID else None


def requested(settings: Any) -> dict:
    """What an agent session's settings (`sessions.settings`) name for its next run: `tools`, `system`, `thinking`,
    `speed` (`fast` alone: any other is Standard), `verbosity` (one of `VERBOSITIES` alone), `folder`,
    `allowedFolders`, `agentRecipes`, `skills`, `memory` and `projectInstructions` from their `request`, and `preset` where old
    data holds it, each when it reads as the request record takes it; a session's request is not checked when it is written
    (`settings_store.check_session`), so one that does not read is left out."""
    request = settings.get('request') if isinstance(settings, dict) else None
    if not isinstance(request, dict):
        return {}
    found: dict = {}
    if isinstance(request.get('preset'), str) and request['preset'] in PRESETS:
        found['preset'] = request['preset']
    tools = tool_names(request.get('tools'))
    if tools is not None:
        found['tools'] = tools
    if isinstance(request.get('system'), str):
        found['system'] = request['system']
    if is_thinking(request.get('thinking')):
        found['thinking'] = request['thinking']
    if request.get('speed') == FAST:
        found['speed'] = FAST
    if request.get('verbosity') in VERBOSITIES:
        found['verbosity'] = request['verbosity']
    if isinstance(request.get('folder'), str) and request['folder']:
        found['folder'] = request['folder']
    folders = names(request.get('allowedFolders'))
    if folders is not None:
        found['allowedFolders'] = folders
    recipes = names(request.get('agentRecipes'))
    if recipes is not None:
        found['agentRecipes'] = recipes
    if reads_skills(request.get('skills')):
        found['skills'] = request['skills']
    memory = memory_of(request.get('memory'), settings.get('agent'))
    if memory is not None:
        found['memory'] = memory
    if project_words.reads(request.get(project_words.FIELD)):
        found[project_words.FIELD] = request[project_words.FIELD]
    return found


def session_tools(settings: Any, registry) -> list:
    """The tools an agent session has switched on, as a run of it that names none gets them (`loop.AgentKind.fill`):
    its settings' `tools`, else the default of the preset they name (old data), else the one default, with the loop's
    own tools it has on (an agent's run offers them, `Preset.own`); the file tools left out where they name no working
    folder."""
    given = requested(settings)
    tools = given['tools'] if 'tools' in given else default_tools(stored(given.get('preset')), registry, agents=True)
    return file_tools_left_out(tools, registry, 'folder' in given)


def run_tools(record: dict, registry) -> list:
    """The tools a run has switched on: its record's `tools`, else (a run kept before they were recorded) its preset's
    default."""
    tools = tool_names(record.get('tools'))
    return tools if tools is not None else default_tools(preset(record.get('preset')), registry)
