"""A saved agent (`agent.saved`) laid on a new run, for whoever starts one with no window: `tureen run --agent`
(`cli.agents`) and an outside MCP client's `run_agent` (`mcp.agent_runs`, step 16, WP-359). Pure: what it needs of the
engine is handed in, so both lay an agent alike; the window lays its own on a tab (`AgentTab.choose_agent`).

What becomes of it differs: a command's run is a session's first, whose settings the agent's become; a client's run has
them in its request (`tightened`), which may only tighten."""
from typing import Any, Callable, Iterable, Mapping, NamedTuple, Optional

from ..records import chosen_thinking

# The role a run with no target uses.
ORCHESTRATOR = 'orchestrator'


class Laid(NamedTuple):
    """What a saved agent gives a new run (`laid`): its model (`target`, `{hostId, model}`, None for none), its own
    binding of the role orchestrator (`orchestrator`), its Thinking (`thinking`, None: the model's default), its
    speed (`speed`, `fast` or None for Standard), its Reply Detail (`verbosity`, None for Automatic), its instructions (`system`, None for none), the ids of the saved
    prompt recipes its sub-agents may run (`recipes`, sent only while the tools of sub-agents are on) and the names it
    gives that no saved prompt recipe has (`missing`, said only then), what it chooses of skills
    (`skills`, None for nothing), whether its runs have the notes kept between sessions (`memory`, None for the setting's),
    its settings (`settings`, the session's layer, below the request's), and the new
    session's own settings (`session`: `roles`, `allowedModels` and `overrides` where it has them, and `agent`; the run
    adds `request`)."""
    target: Optional[dict]
    orchestrator: Optional[dict]
    thinking: bool | str | None
    speed: Optional[str]
    verbosity: Optional[str]
    system: Optional[str]
    recipes: Optional[list]
    missing: list
    skills: Optional[dict]
    memory: Optional[dict]
    settings: dict
    session: dict


def tool_names(value) -> Optional[list]:
    """An agent's `tools` as names, each once (`agent.presets.names`); None where it names none."""
    if not isinstance(value, list) or not all(isinstance(name, str) and name for name in value):
        return None
    return list(dict.fromkeys(value))


def bound(roles) -> dict:
    """The roles an agent binds, a role left unbound (null) not among them."""
    return {name: dict(binding) for name, binding in roles.items() if isinstance(binding, dict)} \
        if isinstance(roles, dict) else {}


def instructions(text) -> Optional[str]:
    """An agent's instructions as a run is sent them: None for none, or for only spaces."""
    return text if isinstance(text, str) and text.strip() else None


def laid(found: Mapping, recipes: Callable[[], Iterable[Mapping]]) -> Laid:
    """A saved agent (`agents/get`'s) as a new run of it starts; `recipes` gives the saved recipes (`recipes/list`'s),
    asked only where the agent names some. One it names that no saved prompt recipe has, whatever its case, is left out
    (`missing`)."""
    document = found['document']
    roles = bound(document.get('roles'))
    wanted = [name for name in document.get('agentRecipes') or () if isinstance(name, str)]
    chosen, missing = None, []
    if wanted:
        ids = {str(row.get('name')).casefold(): row['id'] for row in recipes() if row.get('kind') == 'prompt'}
        missing = [name for name in wanted if name.casefold() not in ids]
        chosen = [ids[name.casefold()] for name in wanted if name.casefold() in ids] or None
    session: dict = {}
    if roles:
        session['roles'] = roles
    if document.get('allowedModels') is not None:
        session['allowedModels'] = document['allowedModels']
    if document.get('settings'):
        session['overrides'] = document['settings']
    session['agent'] = {'id': found['id'], 'name': found['name'], 'updatedAt': found['updatedAt']}
    target = document.get('target')
    return Laid(dict(target) if isinstance(target, dict) else None, roles.get(ORCHESTRATOR),
                chosen_thinking(document.get('thinking')),
                'fast' if document.get('speed') == 'fast' else None, document.get('verbosity'),
                instructions(document.get('system')), chosen, missing,
                document['skills'] if isinstance(document.get('skills'), dict) else None,
                document['memory'] if isinstance(document.get('memory'), dict) else None,
                dict(document.get('settings') or {}), session)


def own_tools(document: Mapping, listed: Iterable[str]) -> tuple:
    """(the tools an agent names that there are, None where it names none and has the one default; those it names that
    there are not), `listed` the names `tools/list` gives, the one default's among them. `write_plan` and
    `draw_diagram`, and the two that change a project's plans, are in no list, and an agent has them where it names them."""
    from .presets import DRAW_DIAGRAM, PLAN_CHANGES, WRITE_PLAN
    known = {*listed, WRITE_PLAN, DRAW_DIAGRAM, *PLAN_CHANGES}
    names = tool_names(document.get('tools'))
    if names is None:
        return None, []
    return [name for name in names if name in known], [name for name in names if name not in known]


def sub_agents_on(tools: Optional[Iterable[str]], default: Callable[[], Iterable[str]]) -> bool:
    """Whether a run sent `tools` (None: the one default, whose names `default` gives) has the tools of sub-agents on:
    all of them."""
    from .presets import AGENT_TOOLS
    return set(AGENT_TOOLS) <= set(default() if tools is None else tools)


def tightened(settings: Mapping[str, Any], registry, values: Mapping[str, Any]) -> dict:
    """An agent's own `settings` as a request may hold them, over `values`, what the run has without them: a policy
    setting looser than its value there is left out, so that the value there holds (a request that named it would be
    refused whole, `LooserValue`). An agent raises no limit its caller has; it lowers any."""
    return {key: value for key, value in settings.items()
            if key in registry and key in values and not registry.get(key).looser(value, values[key])}
