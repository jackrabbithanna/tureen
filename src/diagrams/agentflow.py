"""An AgentFlow diagram of a saved agent (`of_agent`) and of a run that has ended (`of_run`), written by Tureen with no
model asked (step 20, WP-402): the source, which the diagram's window shows. No widgets and no store: each is given what the
engine's calls give (`agents/get` and `tools/list`; `runs/outline`), and the same gives the same source, byte for byte.

**Names only.** A diagram is made to be shared: it holds the names of agents, tools, MCP servers and models, how often a
tool was used and how an agent ended, and never a prompt, an instruction, a task, a path, an argument, a result or an
address. A model whose name is a file's path is shown by the file's name.

**An agent** is a container with its model, its tools in the order its page lists them (one that writes or runs is an
action), a connector for each MCP server with a dotted line from each of its tools, and a container for each recipe its
sub-agents may run, from the tool that starts them. **A run** is a container for its first agent, from its task to how it
ended, by way of each tool it used, with how often; the tools with failed calls have the line that ends in a cross; and
each sub-agent stands inside the agent that started it.

**Its ids are Tureen's own,** a letter and a number, so that no name can be a keyword. **A label** is a name on one line
(`hidden_text.visible_line`), cut at `LABEL` characters, with what Mermaid would read as its own written as `#NUMBER;`
(`ESCAPED`, found by trial with Mermaid 13.0.0). The diagram runs from left to right, since what has no line between it,
such as an agent's tools, then stands in a column and not in a row of eight thousand pixels.

**Its bounds.** `TOOLS` in the agent or the first agent of a run, `CHILD_TOOLS` in a sub-agent, `CHILDREN` containers of
sub-agents, `CONNECTORS`: past each, a node says how many more there are. A run of more than `WHOLE` sub-agents is drawn in
a shorter form: those of one agent with the same name (a number at its end aside), the same tools and the same end are one
container with their count. Where long names still make more than Mermaid takes, every label is cut shorter."""
from gettext import gettext as _, ngettext
import re
from typing import Any, Dict, Iterable, List, Optional, Tuple

from .. import skill_choice
from ..agent import create_skill
from ..agent.presets import AGENT, AGENT_TOOLS, ASK, FILE_TOOLS, MEMORY_TOOLS, PLAN, PLAN_CHANGES, PROJECT_PLANS, SMALL_ID, tool_names
from ..agent.recipe import ORCHESTRATOR
from ..agent.saved import small_model
from ..hidden_text import visible_line
from ..run_words import state_words
from ..tools import host_search
from .settings import SOURCE_LIMIT

LABEL = 60
TOOLS, CHILD_TOOLS, CHILDREN, WHOLE, CONNECTORS = 60, 12, 24, 12, 24
# The cuts tried in turn, each the most characters of a label, until the source is one Mermaid takes.
CUTS = (LABEL, 30, 15, 6)
SPAWN = AGENT_TOOLS[0]
# A quotation mark and a backtick end or change a label; a number sign and a semicolon make an entity, an ampersand and the
# angle brackets one of HTML's or a tag; two percent signs begin a comment or a directive; a backslash before an n is a new line.
ESCAPED = re.compile(r'["`#;&<>%\\]')
_NUMBERED = re.compile(r'[\s_#-]*\d+$')
_AUTOMATIC = re.compile(r'agent-\d+')  # the name a sub-agent has where the model gave none (`agent.subagents`)
_FILE = re.compile(r'(?:[/~.]|[A-Za-z]:[\\/])')


def label(text: Any, most: int = LABEL) -> str:
    """`text` as a label's, in its quotes."""
    said = ' '.join(visible_line(text).split()) or '…'
    if len(said) > most:
        said = said[:most - 1].rstrip() + '…'
    return '"' + ESCAPED.sub(lambda found: f'#{ord(found[0])};', said) + '"'


class _Source:
    """The lines of a diagram as it is written: what stands in its containers, then the lines between them."""

    def __init__(self, most: int) -> None:
        self.most = most
        self.lines: List[str] = ['agentflow LR']
        self.between: List[str] = []
        self.depth = 0
        self.counts: Dict[str, int] = {}

    def _id(self, letter: str) -> str:
        self.counts[letter] = self.counts.get(letter, 0) + 1
        return f'{letter}{self.counts[letter]}'

    def _add(self, line: str) -> None:
        self.lines.append('  ' * self.depth + line)

    def node(self, letter: str, text: Any, shape: str, connector: Optional[str] = None) -> str:
        made = self._id(letter)
        used = f', connectorRef: "{connector}.{made}"' if connector else ''
        self._add(f'{made}[{label(text, self.most)}]@{{ shape: {shape}{used} }}')
        return made

    def connector(self, name: Any) -> str:
        made = self._id('c')
        self._add(f'connector {made}[{label(name, self.most)}]')
        self._add(f'{made}@{{ protocol: "mcp" }}')
        return made

    def open(self, name: Any) -> str:
        made = self._id('a')
        self._add(f'flow {made}[{label(name, self.most)}]')
        self.depth += 1
        return made

    def close(self) -> None:
        self.depth -= 1
        self._add('end')

    def line(self, start: str, arrow: str, end: str) -> None:
        self.between.append(f'{start} {arrow} {end}')

    def text(self) -> str:
        return '\n'.join([*self.lines, *self.between]) + '\n'


def _fitting(write) -> str:
    """The source `write` makes with the longest labels that Mermaid takes."""
    made = ''
    for most in CUTS:
        source = _Source(most)
        write(source)
        made = source.text()
        if len(made) <= SOURCE_LIMIT:
            break
    return made


# A saved agent.

def _model(document: dict) -> str:
    target = document.get('target') or (document.get('roles') or {}).get(ORCHESTRATOR)
    if not isinstance(target, dict):
        return _('The model bound to the role {0}').format(ORCHESTRATOR)
    name = str(target.get('model') or '')
    return _('{0}: {1}').format(_('Model'), re.split(r'[\\/]', name.rstrip('\\/'))[-1] if _FILE.match(name) else name)


def _outside(tool: dict) -> dict:
    found = tool.get('outside')
    return found if isinstance(found, dict) else {}


def _place(tool: dict) -> tuple:
    """Where an agent's page lists a tool: Tureen's own, the file tools, each server's by its name; then what has pages of
    its own, the sub-agents, the question, the plan and a project's plans."""
    name, outside = tool.get('name'), _outside(tool)
    if outside:
        return 2, str(outside.get('server') or '').casefold(), str(outside.get('serverId') or '')
    return (1 if name in FILE_TOOLS else 3 if name in AGENT_TOOLS else 4 if name == ASK else 5 if name in (PLAN, PROJECT_PLANS, *PLAN_CHANGES) else 0), '', ''


def _acts(tool: dict) -> bool:
    """Whether a tool writes or runs something: one that is not marked as only looking things up."""
    outside = _outside(tool)
    return not (outside.get('readOnly') if outside else (tool.get('annotations') or {}).get('readOnlyHint'))


def of_agent(document: dict, tools: Iterable[dict], recipes: Iterable[str] = ()) -> str:
    """The source for an agent's `document`; `tools` those it has switched on that there are, as `tools/list` gives them, and
    `recipes` the names of the saved recipes its sub-agents may run."""
    listed = sorted(tools, key=_place)  # a stable sort: each part in the order given
    names = list(dict.fromkeys(recipes)) if any(tool.get('name') == SPAWN for tool in listed) else []

    def write(source: _Source) -> None:
        servers: Dict[str, str] = {}
        for tool in listed:
            outside = _outside(tool)
            if outside and outside.get('serverId') not in servers and len(servers) < CONNECTORS:
                servers[str(outside.get('serverId'))] = source.connector(outside.get('server'))
        source.open(document.get('name'))
        source.node('m', _model(document), 'refdoc')
        spawn = None
        # The tool that starts agents is drawn whatever is left out, for the lines from it.
        shown = listed if len(listed) <= TOOLS else [
            tool for number, tool in enumerate(listed) if number < TOOLS - 1 or tool.get('name') == SPAWN][:TOOLS]
        for tool in shown:
            server = servers.get(str(_outside(tool).get('serverId'))) if _outside(tool) else None
            made = source.node('t', tool.get('title') or tool.get('name'), 'action' if _acts(tool) else 'tool', server)
            if server is not None:
                source.line(made, '-.-', server)
            if tool.get('name') == SPAWN:
                spawn = made
        _more_tools(source, len(listed) - len(shown))
        source.close()
        for name in names[:CHILDREN]:
            made = source.open(name)
            source.close()
            source.line(spawn or '', '-->', made)
        if len(names) > CHILDREN:
            source.line(spawn or '', '-->', _more_agents(source, len(names) - CHILDREN))
    return _fitting(write)


def read_agent(engine: Any, agent_id: Optional[str]) -> Optional[Tuple[str, str]]:
    """An agent's name and its source, read from the engine as the agent's page reads it: a saved agent's by its id, Small
    Model's by its own, and Agent's, whose document holds nothing, for None. None for one that is there no more. A tool or a
    recipe the agent names that there is none of is left out, as the page leaves it out."""
    if agent_id is None:
        document: dict = {'name': _('Agent')}
    else:
        found = small_model() if agent_id == SMALL_ID else engine.get_agent({'id': agent_id})
        if found is None:
            return None
        document = found['document']
    default = engine.list_tools({'preset': AGENT})['tools']
    listed = {tool['name']: tool for tool in (*engine.list_tools()['tools'], *default)}
    listed.pop(host_search.NAME, None)
    listed.update({tool['name']: tool for tool in (host_search.listing(), create_skill.listing())})
    named = tool_names(document.get('tools'))
    names = {tool['name'] for tool in default} if named is None else set(named)
    if not skill_choice.is_on(document.get('memory')):
        names -= set(MEMORY_TOOLS)
    recipes = document.get('agentRecipes') or []
    there = {row['name'].casefold() for row in engine.list_recipes()['recipes'] if row.get('kind') == 'prompt'} if recipes else set()
    return document['name'], of_agent(document, [tool for name, tool in listed.items() if name in names],
                                      [name for name in recipes if name.casefold() in there])


# A run.

class _Agent:
    """A sub-agent of a run, or in the shorter form several that are equal."""

    def __init__(self, agent: dict) -> None:
        name, recipe = str(agent.get('name') or ''), agent.get('recipe')
        self.name = str(recipe) if recipe and _AUTOMATIC.fullmatch(name) else name
        self.ids = [agent['id']]
        self.by, self.ending = agent.get('by'), agent['ending']
        self.tools: List[dict] = [dict(tool) for tool in agent['tools']]

    def key(self) -> tuple:
        return (_NUMBERED.sub('', self.name) or self.name, self.by, state_words(self.ending),
                frozenset(tool['name'] for tool in self.tools))

    def join(self, other: '_Agent') -> None:
        self.name = self.key()[0]
        self.ids += other.ids
        counted = {tool['name']: tool for tool in self.tools}
        for tool in other.tools:
            for field in ('count', 'failed'):
                counted[tool['name']][field] += tool[field]


def _joined(agents: List[_Agent]) -> List[_Agent]:
    found: Dict[tuple, _Agent] = {}
    for agent in agents:
        first = found.setdefault(agent.key(), agent)
        if first is not agent:
            first.join(agent)
    return list(found.values())


def of_run(outline: dict) -> str:
    """The source for a run, from what `runs/outline` gives of it."""
    short = len(outline['agents']) > WHOLE

    def write(source: _Source) -> None:
        under: Dict[Optional[str], List[_Agent]] = {}
        for each in outline['agents']:
            under.setdefault(each.get('parent'), []).append(_Agent(each))
        room = CHILDREN

        def children(ids: list) -> List[_Agent]:
            found = [agent for agent_id in ids for agent in under.get(agent_id, ())]
            return _joined(found) if short else found

        def below(agents: List[_Agent]) -> int:
            """How many sub-agents these are, with every one they started."""
            total, left = 0, [agent_id for agent in agents for agent_id in agent.ids]
            while left:
                total += 1
                left += [agent_id for agent in under.get(left.pop(), ()) for agent_id in agent.ids]
            return total

        def inside(ids: list, tools: List[dict], ending: dict, first: bool) -> None:
            nonlocal room
            start = source.node('i', _('Task'), 'input') if first else None
            most = TOOLS if first else CHILD_TOOLS
            started = children(ids)
            begins = {agent.by for agent in started}
            shown = tools if len(tools) <= most else [
                tool for number, tool in enumerate(tools) if number < most - 1 or tool['name'] in begins][:most]
            made = {}
            for tool in shown:
                # Translators: a tool, or an equal sub-agent, and how many times: "read ×12".
                said = _('{0} ×{1}').format(tool['name'], tool['count'])
                if tool['failed']:
                    # Translators: {0} is a tool with how often it was used, {1} how many of those calls failed: "shell ×3, 1 failed".
                    said = ngettext('{0}, {1} failed', '{0}, {1} failed', tool['failed']).format(said, tool['failed'])
                made[tool['name']] = source.node('t', said, 'tool')
            more = _more_tools(source, len(tools) - len(shown))
            if any(tool['failed'] for tool in shown):
                failed = source.node('f', _('Failed calls'), 'task')
                for tool in shown:
                    if tool['failed']:
                        source.line(made[tool['name']], '--x', failed)
            kept = started[:room]
            room -= len(kept)
            for agent in kept:
                name = _('{0} ×{1}').format(agent.name, len(agent.ids)) if len(agent.ids) > 1 else agent.name
                container = source.open(name)
                inside(agent.ids, agent.tools, agent.ending, False)
                source.close()
                begun = made.get(agent.by or '') or start
                if begun is not None:
                    source.line(begun, '-->', container)
            if started[len(kept):]:
                left = _more_agents(source, below(started[len(kept):]))
                begun = made.get(started[len(kept)].by or '') or start
                if begun is not None:
                    source.line(begun, '-->', left)
            end = source.node('e', state_words(ending), 'task')
            through = [*made.values(), *([more] if more else [])]
            for each in through:
                if start is not None:
                    source.line(start, '-->', each)
                source.line(each, '-->', end)
            if start is not None and not through:
                source.line(start, '-->', end)

        source.open(outline.get('name') or _('Agent'))
        inside([None], outline['tools'], outline['ending'], True)
        source.close()
    return _fitting(write)


def _more_tools(source: _Source, count: int) -> Optional[str]:
    return source.node('n', ngettext('{0} more tool', '{0} more tools', count).format(count), 'task') if count > 0 else None


def _more_agents(source: _Source, count: int) -> str:
    return source.node('n', ngettext('{0} more sub-agent', '{0} more sub-agents', count).format(count), 'task')


__all__ = ['CHILDREN', 'CHILD_TOOLS', 'LABEL', 'TOOLS', 'WHOLE', 'label', 'of_agent', 'of_run', 'read_agent']
