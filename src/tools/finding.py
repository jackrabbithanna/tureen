"""The search tool (WP-160, decision 5 of step 6): over the most outside tools a run may send the model
(`mcp_client.max_tools`), the run starts with none of their definitions and one tool of Tureen's own, `find_tools`.

**Over the limit** (`over`, counted among the outside tools the run's set switches on as it starts), the run's set
holds every chosen outside tool back (`ToolSet.searching`): each stays callable, under the same policy as any outside
call, but its definition is not offered. `find_tools` takes words and gives back the best matches among the run's
chosen outside tools alone, those of servers left out excepted (and, in a chat, those its server marks read-only):
their names, descriptions and input schemas, at most `MOST`, and no more than `FOUND_BYTES` of them, so that the
result's structured value is kept in the log whole. A tool found is offered from the next request on, for the rest
of the run: what was found is read from the run's log (`found`), so a later stretch, after a question or a restart,
offers the same (`offering`). At or under the limit nothing changes, and `find_tools` is not offered.

`find_tools` is in no registry: it is not in `tools/list`, a panel cannot choose it, and Tureen's MCP server does not
offer it. Its class is `read`. Its call is recorded as any of Tureen's tools', its result what it returned.

**Matching** is by words, with no model and no network: the knowledge search ranks by vectors alone, and the only
text search Tureen has (FTS5) is a store's SQL, so this is a plain BM25 over each tool's name, its server's and its
own name, its title and its description, the names counted twice. Words are runs of letters and digits, folded to
lower case, with camelCase split and a plural `s` dropped.

Nothing here imports a store or the engine.
"""
import json
import math
import re
from collections import Counter
from gettext import gettext as _
from typing import Any, Iterable, Optional

from ..engine import events as ev
from ..settings_registry import MCP_MAX_TOOLS
from ..structured import schema_validator
from .registry import ToolSet
from .types import READ, Tool, ToolContext, ToolResult

# The source `find_tools` counts as, for the answers that cover its calls: Tureen's own (`tools.tureen.SOURCE`).
SOURCE = 'tureen'

NAME = 'find_tools'
# The default most outside tools in a run (`mcp_client.max_tools`).
MOST_TOOLS = 40
# The most matches one call gives, and the most bytes of definitions it gives as compact JSON: under the executor's
# bound on a structured result kept in the log (`executor.CONTENT_BYTES`).
MOST = 5
FOUND_BYTES = 12 * 1024
# BM25's constants.
K1, B = 1.2, 0.75
WORDS = re.compile(r'[^\W_]+')
CAMEL = re.compile(r'(?<=[a-z0-9])(?=[A-Z])')


def is_outside(tool: Any) -> bool:
    return getattr(tool, 'server_id', None) is not None


def most_tools(settings: Any) -> int:
    """`mcp_client.max_tools` among resolved settings (key → `{value}`), or a plain value."""
    found = settings.get(MCP_MAX_TOOLS) if isinstance(settings, dict) else None
    value = found.get('value') if isinstance(found, dict) else found
    return value if isinstance(value, int) and not isinstance(value, bool) and value > 0 else MOST_TOOLS


def over(tools: ToolSet, settings: Any) -> bool:
    """Whether the outside tools `tools` switches on are more than `mcp_client.max_tools`."""
    return sum(1 for name in tools.names() if is_outside(tools.get(name))) > most_tools(settings)


def words(text: Any) -> list:
    """The words of `text` as they are matched."""
    found = []
    for word in WORDS.findall(CAMEL.sub(' ', str(text or ''))):
        word = word.casefold()
        found.append(word[:-1] if len(word) > 3 and word.endswith('s') and not word.endswith('ss') else word)
    return found


def _document(tool: Tool) -> list:
    names = ' '.join(str(part or '') for part in (tool.name, getattr(tool, 'server_name', None),
                                                   getattr(tool, 'real_name', None)))
    return words(names) * 2 + words(tool.title) + words(tool.description)


def ranked(query: str, tools: list) -> list:
    """`tools` that share a word with `query`, best first by BM25; ties in the order given."""
    wanted = list(dict.fromkeys(words(query)))
    if not wanted or not tools:
        return []
    documents = [Counter(_document(tool)) for tool in tools]
    lengths = [sum(document.values()) for document in documents]
    average = (sum(lengths) / len(lengths)) or 1.0
    count = len(documents)
    scores = []
    for position, (tool, document, length) in enumerate(zip(tools, documents, lengths)):
        score = 0.0
        for word in wanted:
            frequency = document.get(word, 0)
            if not frequency:
                continue
            having = sum(1 for other in documents if word in other)
            weight = math.log(1 + (count - having + 0.5) / (having + 0.5))
            score += weight * frequency * (K1 + 1) / (frequency + K1 * (1 - B + B * length / average))
        if score > 0:
            scores.append((-score, position, tool))
    return [tool for _score, _position, tool in sorted(scores, key=lambda item: item[:2])]


def definition(tool: Tool) -> dict:
    """What `find_tools` gives of a tool found."""
    return {'name': tool.name, 'description': tool.description, 'inputSchema': tool.input_schema}


INPUT = {
    'type': 'object',
    'properties': {
        'query': {'type': 'string', 'minLength': 1, 'maxLength': 500,
                  'description': 'Words for what the tool is to do, such as "read a file" or "search issues".'},
        'limit': {'type': 'integer', 'minimum': 1, 'maximum': MOST,
                  'description': f'How many tools to give at most; {MOST} by default.'}},
    'required': ['query'],
    'additionalProperties': False,
}


class FindTools(Tool):
    """`find_tools` over one run's chosen outside tools (`pool`)."""
    name = NAME
    input_schema = INPUT
    read_only = True

    def __init__(self, pool: Iterable[Tool]):
        self.pool = list(pool)
        self.title = _('Find Tools')
        self.description = (
            f'Finds tools of outside MCP servers you may use in this run: {len(self.pool)} of them, too many to list '
            'here. Give words for what you need; the best matches come back with their names, descriptions and input '
            'schemas, and from then on each is among your tools, to call by its name.')

    def risk(self, args: dict, ctx: ToolContext) -> str:
        return READ

    def run(self, args: dict, ctx: ToolContext, cancel: Any) -> ToolResult:
        most = args.get('limit') or MOST
        given: list = []
        size = 2
        for tool in ranked(args['query'], self.pool):
            if len(given) >= most:
                break
            one = definition(tool)
            length = len(json.dumps(one, ensure_ascii=False, separators=(',', ':')).encode('utf-8')) + 1
            if size + length > FOUND_BYTES:
                continue
            given.append(one)
            size += length
        if not given:
            summary = 'No tool matched those words. Try other words.'
        else:
            summary = (f'Found {len(given)}: ' + ', '.join(one['name'] for one in given)
                       + '. Each is now among your tools; call it by its name.')
        return ToolResult(summary=summary, structured={'tools': given})


def searching(tools: ToolSet, search: bool, chat: bool = False) -> ToolSet:
    """The run's set as it is offered: where `search` (`over`), its outside tools held back and `find_tools` added,
    finding among them (in a chat, among those their server marks read-only); else `tools` as it is."""
    if not search:
        return tools
    chosen = [tool for tool in map(tools.get, tools.names()) if tool is not None and is_outside(tool)]
    pool = [tool for tool in chosen if not chat or getattr(tool, 'read_only_hint', False)]
    finder = FindTools(pool)
    return tools.searching(finder, schema_validator(finder.input_schema), [tool.name for tool in chosen], SOURCE)


def _ours(event: dict) -> dict:
    return (event.get('metadata') or {}).get(ev.TUREEN) or {}


def found(events: Iterable, owner: Optional[str] = None) -> list:
    """The names `find_tools` gave the agent `owner` of a run (`agent.owner`; None, the run's first), in the order
    given, from its stored events (`(sequence, event)` or events): what its later requests are offered."""
    calls: set = set()
    names: list = []
    for item in events:
        event = item[1] if isinstance(item, tuple) else item
        if (event.get('subagentRunId') or None) != owner:
            continue
        if event['type'] == ev.TOOL_CALL_START and event.get('toolCallName') == NAME:
            calls.add(event['toolCallId'])
        elif event['type'] == ev.TOOL_CALL_RESULT and event.get('toolCallId') in calls:
            given = _ours(event).get('structured')
            for one in (given.get('tools') if isinstance(given, dict) else None) or ():
                if isinstance(one, dict) and isinstance(one.get('name'), str):
                    names.append(one['name'])
    return list(dict.fromkeys(names))


def offering(tools: ToolSet, events: Iterable, owner: Optional[str] = None) -> ToolSet:
    """`tools` with what `find_tools` found for the agent `owner` offered, where it is a tool `find_tools` finds
    among."""
    finder = tools.get(NAME)
    if not isinstance(finder, FindTools):
        return tools
    pool = {tool.name for tool in finder.pool}
    return tools.offering(name for name in found(events, owner) if name in pool)

