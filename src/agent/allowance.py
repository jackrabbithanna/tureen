"""What a person lets outside MCP clients start (`mcp_server.agents`, step 16, WP-359, WP-360), worked out from the
agents as they are now: what an agent's run would be laid with (`allowance`), what of it goes beyond what was allowed
(`beyond`), and how an entry of the setting stands (`standings`). Headless, and light enough for a view to import; the
MCP server (`mcp.agent_runs`), the engine's call `agents/forClients` and Preferences share it.

**An allowance** is what an entry keeps as `allowed`: what `agent.laying` lays for the agent's run, kind by kind, each a
sorted list of names:

- `tools`: the names of the tools the run would be given, the one default's by name where the agent names none, so that
  a tool the default gets later is a new one; without those no run of a client's has whatever its agent names
  (`tools.types.NEVER_OUTSIDE`, which a run leaves out as it starts), so that one of them is never new;
- `runs`: the models that run it, its target and its roles', each `HOST/MODEL`; none for an agent with no target of its
  own, which runs on the default, the person's to set and not followed here;
- `models`: its allowed models: `HOST/MODEL`, `HOST/*` for every model of a host, and `*` for every model, which is what
  an agent without a list has (`allowed_entries.merged`: no list narrows nothing) and which covers any;
- `skills`: `*` where its run has skills at all, `!NAME` for each it switches off and `NAME` for each it offers or loads
  by name; which skills are on is the library's and the folder's, and no part of the agent;
- `recipes`: the names of the saved recipes its sub-agents may run, while it may start any;
- `subagents`: whether it may start sub-agents.

**Beyond it** is a tool, a model, a skill or a recipe the agent has now and had not, or sub-agents switched on: the agent
is then widened, by another model to run it whatever its allowed models cover, and waits until the person allows it again. Any other change of it is none, less of anything too."""
from typing import Any, Iterable, Mapping, NamedTuple, Optional

from ..allowed_entries import meet
from ..settings_policy import MAX_MINUTES, MAX_TOOL_CALLS
from ..settings_registry import MCP_AGENTS
from ..skill_choice import OFF, choices, is_on
from ..tools import paths
from ..tools.types import NEVER_OUTSIDE
from . import laying
from .presets import AGENT_TOOLS, COMMAND, GIT, OS, SHELL

# The longest a client's run of an agent works, whatever the agent's settings and the profile's say, in minutes.
MOST_MINUTES = 30
# The profile such a run has.
PROFILE = 'mcp'
KINDS = ('tools', 'runs', 'models', 'skills', 'recipes')
EVERY, NOT = '*', '!'
# How an entry stands: its agent can be started; is gone; goes beyond what was allowed; has a folder no longer granted;
# would have no limit of tool calls; or has a model of its own that clients may not use, so that the engine refuses its
# runs, though it is offered. The first that holds, in this order.
OFFERED, GONE, WIDENED, NOT_GRANTED, NO_LIMIT, NO_MODEL = STATES = (
    'offered', 'gone', 'widened', 'notGranted', 'noLimit', 'modelNotAllowed')
# What an agent's tools for files and commands do, as `reaches` parts them.
REACHES = ('read', 'change', 'run', 'git')


class Around:
    """What of the engine an agent is laid with, read once for all the agents looked at together: the tools there are
    and the one default's, and the saved recipes, read where an agent names some."""

    def __init__(self, engine) -> None:
        self.engine = engine
        self.default = [tool['name'] for tool in engine.list_tools({'preset': 'agent'})['tools']]
        self.listed = [*(tool['name'] for tool in engine.list_tools({})['tools']), *self.default]
        self._recipes: Optional[list] = None

    def recipes(self) -> list:
        if self._recipes is None:
            self._recipes = self.engine.list_recipes()['recipes']
        return self._recipes


def _named(entry: Mapping) -> str:
    """A model, or an entry of allowed models, `{hostId, model}`, by its word."""
    if entry.get('hostId') is None:
        return EVERY
    return f'{entry["hostId"]}/{entry["model"] if entry.get("model") is not None else EVERY}'


def model_entry(word: str) -> tuple:
    """A model's word as an entry, (host id or None, model or None)."""
    host, _slash, model = word.partition('/')
    return (None, None) if word == EVERY else (host, None if model == EVERY else model)


def tools_of(found: Mapping, around: Around) -> list:
    """The names of the tools a client's run of the agent `found` would be given."""
    named, _unlisted = laying.own_tools(found['document'], around.listed)
    return [name for name in (around.default if named is None else named) if name not in NEVER_OUTSIDE]


def allowance(found: Mapping, around: Around) -> dict:
    """What a run of the saved agent `found` (as `agents/get` gives it) would be laid with now, as the module says."""
    document, lay, tools = found['document'], laying.laid(found, around.recipes), tools_of(found, around)
    subagents = laying.sub_agents_on(tools, lambda: around.default)
    runs = [_named(entry) for entry in (lay.target, *(lay.session.get('roles') or {}).values()) if entry]
    allowed = document.get('allowedModels')
    models = [EVERY] if allowed is None else [_named(entry) for entry in allowed]
    skills = [EVERY, *(f'{NOT}{name}' if chosen == OFF else name for name, chosen in choices(lay.skills).items())] \
        if is_on(lay.skills) else []
    recipes = [name for name in document.get('agentRecipes') or () if isinstance(name, str) and name not in lay.missing]
    return {'tools': sorted(set(tools)), 'runs': sorted(set(runs)), 'models': sorted(set(models)),
            'skills': sorted(set(skills)), 'recipes': sorted(set(recipes)) if subagents else [], 'subagents': subagents}


def beyond(allowed: Mapping, now: Mapping) -> dict:
    """What the allowance `now` has that `allowed` has not, in an allowance's own form: a skill no longer switched off by
    its name, and the five tools of sub-agents said as sub-agents alone where those are new."""
    subagents = now['subagents'] and not allowed['subagents']
    held = [model_entry(word) for word in allowed['models']]
    recipes = {name.casefold() for name in allowed['recipes']}
    skills: list = []
    if EVERY in now['skills']:
        had, has = set(allowed['skills']), set(now['skills'])
        if EVERY not in had:
            skills = [EVERY, *(name for name in has - had if name != EVERY and not name.startswith(NOT))]
        else:
            skills = [name for name in has - had if not name.startswith(NOT)]
            skills += [name[len(NOT):] for name in had - has if name.startswith(NOT)]
    return {'tools': [name for name in now['tools'] if name not in allowed['tools']
                      and not (subagents and name in AGENT_TOOLS)],
            'runs': [word for word in now['runs'] if word not in allowed['runs']],
            'models': [word for word in now['models']
                       if not any(meet(entry, model_entry(word)) == model_entry(word) for entry in held)],
            'skills': sorted(set(skills)),
            'recipes': [name for name in now['recipes'] if name.casefold() not in recipes], 'subagents': subagents}


def widened(new: Mapping) -> bool:
    return bool(new['subagents'] or any(new[kind] for kind in KINDS))


def bounded(settings: Mapping[str, Any], registry, values: Mapping[str, Any], most: int = MOST_MINUTES) -> Optional[dict]:
    """An agent's own `settings` as a client's run of it has them over the profile's `values`: tightening alone
    (`laying.tightened`), with its limit of tool calls and its minutes, `most` at the most, written whole, so that
    neither is looser should the profile's change before the run starts. None where it would have no limit of calls."""
    overrides = laying.tightened(settings, registry, values)
    calls = overrides.get(MAX_TOOL_CALLS, values[MAX_TOOL_CALLS])
    if calls is None:
        return None
    minutes = [given for given in (settings.get(MAX_MINUTES), values[MAX_MINUTES]) if given is not None]
    return {**overrides, MAX_TOOL_CALLS: calls, MAX_MINUTES: min([*minutes, most])}


def profile_values(engine, profile: str = PROFILE) -> dict:
    return {key: held['value'] for key, held in engine.settings_store.resolve_all(profile).items()}


def not_granted(engine, folders: Iterable[str]) -> Optional[str]:
    """The first of `folders` that no granted folder holds now, or None: read each time, so a folder taken back in
    Preferences is so for the next client that asks."""
    store = engine.folder_store
    held = paths.Folders(granted=tuple(store.grants()), own=store.own(), workspace=store.workspace())
    for path in folders:
        try:
            if held.where(path).grant is None:
                return path
        except paths.PathError:
            return path
    return None


def entries(engine) -> list:
    """The setting's entries as stored."""
    return list(engine.get_settings({'keys': [MCP_AGENTS]})['values'][MCP_AGENTS]['value'] or ())


class Standing(NamedTuple):
    """An entry of the setting with its agent as it is now: `found` (None: gone) and what is new of it (`new`, None for a
    gone one)."""
    entry: dict
    found: Optional[dict]
    new: Optional[dict]

    @property
    def allowed(self) -> bool:
        """Whether the agent is there, and no more than what the person allowed."""
        return self.new is not None and not widened(self.new)


def standings(engine, around: Optional[Around] = None, agents: Optional[Mapping[str, dict]] = None) -> list:
    """Every entry of the setting with its agent as it is now; the engine's tools and recipes are read only where there
    is an agent to lay (`around`, where the caller has them). `agents`: the saved agents by id where the caller has read
    them, so that what it says of an agent and of its entry is of the one reading."""
    made, held = [], around
    for entry in entries(engine):
        found = engine.get_agent({'id': entry['agent']}) if agents is None else agents.get(entry['agent'])
        if found is not None and held is None:
            held = Around(engine)
        made.append(Standing(entry, found, None if found is None or held is None
                             else beyond(entry['allowed'], allowance(found, held))))
    return made


def state_of(engine, standing: Standing, values: Mapping[str, Any]) -> tuple:
    """(how an entry stands, of `STATES`; the folder no longer granted, where that is it), `values` the profile's."""
    entry, found = standing.entry, standing.found
    if found is None:
        return GONE, None
    if not standing.allowed:
        return WIDENED, None
    missing = not_granted(engine, (entry['folder'], *entry['folders']))
    if missing is not None:
        return NOT_GRANTED, missing
    if bounded(found['document'].get('settings') or {}, engine.settings_store.registry, values) is None:
        return NO_LIMIT, None
    target = laying.laid(found, list).target
    if target and not engine.settings_store.is_allowed(PROFILE, target['hostId'], target['model']):
        return NO_MODEL, None
    return OFFERED, None


def reaches(names: Iterable[str], registry) -> tuple:
    """(the names of the tools for files and commands among `names`, by what they do (`REACHES`); whether a tool of an
    outside MCP server is among them), as the registry knows them: the OS tools' source, and which only look."""
    made: dict = {kind: [] for kind in REACHES}
    outside = False
    for name in names:
        tool = registry.get(name) if registry is not None else None
        if tool is None:
            continue
        outside = outside or getattr(tool, 'server_id', None) is not None
        if registry.source(name) == OS:
            made['git' if name == GIT else 'run' if name in (SHELL, COMMAND) else 'read' if tool.read_only
                 else 'change'].append(name)
    return made, outside
