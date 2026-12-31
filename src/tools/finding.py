"""The search tool (WP-160, decision 5 of step 6): over the most outside tools a run may send the model
(`mcp_client.max_tools`), the run starts with none of their definitions and one tool of Tureen's own, `find_tools`.

**Over the limit** (`over`, counted among the outside tools the run's set switches on as it starts), the run's set
holds every chosen outside tool back (`ToolSet.searching`): each stays callable, under the same policy as any outside
call, but its definition is not offered. `find_tools` takes words and gives back the best matches among the run's
chosen outside tools alone, those of servers left out excepted (and, in a chat, those its server marks read-only):
their names, descriptions and input schemas, at most `MOST`, and no more than three quarters of what the calling model
reads of a result (`found_bytes`), with room for the summary. Every tool that matched is found, whatever the model
(WP-278): a definition that does not fit is given by its name and as much of its description as fits, without its
schema, which the next request's tools hold; where not even the names fit, the first that do, with how many more
matched (`_definitions`). A tool found is offered from the next request on, for
the rest of the run: what was found is read from the run's log (`found`), the names the result keeps in its facts
(`FOUND`, kept whatever the model; a result written before WP-278 by its structured value), so a later stretch, after
a question or a restart, offers the same (`offering`). At or under the limit nothing changes, and `find_tools` is not offered.

`find_tools` is in no registry: it is not in `tools/list`, a panel cannot choose it, and Tureen's MCP server does not
offer it. Its class is `read`. Its call is recorded as any of Tureen's tools', its result what it returned.

**Matching** is by names, then by words, with no model and no network (`matching`). A tool the query names comes first
(`named`, WP-453), in the order the query names them: by its name as the model calls it, its server's own for it, or
that without a beginning all of its server's tools here share, whatever the case, and never inside a longer name. A
name of one word (`search`) is read as one only where the query is nothing else, so that "search for pages" stays
words. The rest are ranked by words (`ranked`): the knowledge search ranks by vectors alone, and the only text search
Tureen has (FTS5) is a store's SQL, so this is a plain BM25 over two fields, a tool's names (its own, its server's)
and its title with its description, a match in the names weighing more, however long the description. Words are runs
of letters and digits, folded to lower case, with camelCase split and a plural `s` dropped. Where more matched than
are given, the summary says how many.

Nothing here imports a store or the engine.
"""
import json
import math
import os.path
import re
from collections import Counter
from gettext import gettext as _
from typing import Any, Iterable, Optional

from ..engine import events as ev
from ..settings_registry import MCP_MAX_TOOLS
from ..structured import schema_validator
from .registry import ToolSet
from .types import READ, Tool, ToolContext, ToolResult, result_bytes

# The source `find_tools` counts as, for the answers that cover its calls: Tureen's own (`tools.tureen.SOURCE`).
SOURCE = 'tureen'

NAME = 'find_tools'
# The default most outside tools in a run (`mcp_client.max_tools`).
MOST_TOOLS = 40
# The most matches one call gives.
MOST = 5
# The names of the tools a call found, in its result's facts (`ToolResult.facts`): what later requests offer.
FOUND = 'found'
# BM25's constants.
K1, B = 1.2, 0.75
# What a word in a tool's names weighs beside the same word in its title or description: in names of about the common
# length, more than any count of it there adds (K1 bounds that at 2.2 times the word's weight).
NAMES_WEIGHT = 3
# What parts a beginning a server's tools share from the rest of their names.
SEPARATORS = '-_.'
# What may stand round a name that is the whole query.
AROUND = ' \t\r\n"\'`.,:;!?()[]{}<>'
WORDS = re.compile(r'[^\W_]+')
CAMEL = re.compile(r'(?<=[a-z0-9])(?=[A-Z])')


def is_outside(tool: Any) -> bool:
    return getattr(tool, 'server_id', None) is not None


def most_tools(settings: Any) -> int:
    """`mcp_client.max_tools` among resolved settings (key → `{value}`), or a plain value."""
    found = settings.get(MCP_MAX_TOOLS) if isinstance(settings, dict) else None
    value = found.get('value') if isinstance(found, dict) else found
    return value if isinstance(value, int) and not isinstance(value, bool) and value > 0 else MOST_TOOLS


def found_bytes(ctx: Optional[ToolContext]) -> int:
    """The most bytes of definitions one call gives, as compact JSON: three quarters of what the calling model reads of
    a result (`types.result_bytes`), with room for the summary."""
    return result_bytes(ctx) * 3 // 4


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


def _part_of_a_name(text: str, at: int, step: int) -> bool:
    """Whether the character of `text` at `at` goes on with the name beside it, `step` leading away from it: a letter or
    digit of ASCII, `_` or `-`, or a dot with one of these past it (a sentence's last dot is none)."""
    def of_name(place: int) -> bool:
        return 0 <= place < len(text) and text[place].isascii() and (text[place].isalnum() or text[place] in '_-')
    return of_name(at) or 0 <= at < len(text) and text[at] == '.' and of_name(at + step)


def _place(name: str, query: str) -> Optional[int]:
    """Where `query`, folded, first holds `name` as a whole name; None where it does not. A name of one word is held
    only by a query that is nothing else."""
    folded = name.casefold()
    if not folded:
        return None
    if len(words(name)) < 2:
        return 0 if query.strip(AROUND) == folded else None
    at = query.find(folded)
    while at >= 0:
        if not _part_of_a_name(query, at - 1, -1) and not _part_of_a_name(query, at + len(folded), 1):
            return at
        at = query.find(folded, at + 1)
    return None


def _name_forms(tools: list) -> list:
    """The names each of `tools` goes by in a query, in their order: as the model calls it, its server's own for it, and
    that without each beginning, up to a separator, that all of its server's tools among them share."""
    own = [str(getattr(tool, 'real_name', None) or tool.name) for tool in tools]
    of_server: dict = {}
    for tool, name in zip(tools, own):
        of_server.setdefault(tool.server_id, []).append(name)
    cuts = {}
    for server, names in of_server.items():
        shared = os.path.commonprefix(names) if len(names) > 1 else ''
        cuts[server] = [at + 1 for at, letter in enumerate(shared) if letter in SEPARATORS]
    return [[tool.name, name, *(name[cut:] for cut in cuts[tool.server_id])] for tool, name in zip(tools, own)]


def named(query: str, tools: list) -> list:
    """The outside `tools` that `query` names, in the order it names them; those of one name in the order given."""
    folded = query.casefold()
    places = []
    for position, (tool, forms) in enumerate(zip(tools, _name_forms(tools))):
        found = [place for place in (_place(form, folded) for form in forms) if place is not None]
        if found:
            places.append((min(found), position, tool))
    return [tool for _at, _position, tool in sorted(places, key=lambda item: item[:2])]


def matching(query: str, tools: list) -> list:
    """The outside `tools` that match `query`: those it names, then the rest by words, best first."""
    first = named(query, tools)
    names = {tool.name for tool in first}
    return first + [tool for tool in ranked(query, tools) if tool.name not in names]


def _fields(tool: Any) -> tuple:
    """The words of a tool's names, and of its title and description."""
    names = ' '.join(str(part or '') for part in (tool.name, getattr(tool, 'server_name', None),
                                                   getattr(tool, 'real_name', None)))
    return Counter(words(names)), Counter(words(tool.title) + words(tool.description))


def _scored(weight: float, count: int, length: int, average: float) -> float:
    """What BM25 gives a word of `weight` that a field of `length` words holds `count` times."""
    return weight * count * (K1 + 1) / (count + K1 * (1 - B + B * length / average))


def ranked(query: str, tools: list) -> list:
    """`tools` that share a word with `query`, best first by BM25 over their names and over their titles with their
    descriptions, summed; ties in the order given. The names have lengths of their own, so a long description lowers no
    match in them. A description's length counts the names beside it, twice, as before the fields were parted
    (WP-453), so that a query with no word of any name ranks as it did."""
    wanted = list(dict.fromkeys(words(query)))
    if not wanted or not tools:
        return []
    fields = [_fields(tool) for tool in tools]
    short = [sum(names.values()) for names, _text in fields]
    long = [2 * length + sum(text.values()) for length, (_names, text) in zip(short, fields)]
    count = len(fields)
    short_average, long_average = (sum(short) / count) or 1.0, (sum(long) / count) or 1.0
    having = {word: sum(1 for names, text in fields if word in names or word in text) for word in wanted}
    scores = []
    for position, (tool, (names, text)) in enumerate(zip(tools, fields)):
        score = 0.0
        for word in wanted:
            weight = math.log(1 + (count - having[word] + 0.5) / (having[word] + 0.5))
            if word in names:
                score += _scored(weight * NAMES_WEIGHT, names[word], short[position], short_average)
            if word in text:
                score += _scored(weight, text[word], long[position], long_average)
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
                  'description': 'Words for what the tool is to do, such as "read a file" or "search issues", or a tool\'s '
                                 'name.'},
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
            'here. Give words for what you need, or a tool\'s name; the best matches come back with their names, '
            'descriptions and input schemas, and from then on each is among your tools, to call by its name.')

    def risk(self, args: dict, ctx: ToolContext) -> str:
        return READ

    def run(self, args: dict, ctx: ToolContext, cancel: Any) -> ToolResult:
        every = matching(args['query'], self.pool)
        matched = every[:args.get('limit') or MOST]
        past = len(every) - len(matched)
        if not matched:
            return ToolResult(summary='No tool matched those words. Try other words.', structured={'tools': []},
                              facts={FOUND: []})
        names = [tool.name for tool in matched]
        # The longest summary the call can have without the names, so that what is left for the definitions is known
        # before they are made; the names are said in it where they fit beside them.
        longest = max((_found_words([], len(names), True, listed, past) for listed in range(len(names) + 1)),
                      key=lambda words: len(words.encode('utf-8')))
        most = result_bytes(ctx)
        room = min(found_bytes(ctx), most - len(longest.encode('utf-8')) - 1) - len('{"tools":}')
        given, cut = _definitions(matched, room)
        shown = [one['name'] for one in given]
        summary = _found_words(shown, len(matched), cut, len(given), past)
        if len(summary.encode('utf-8')) + 1 + _size({'tools': given}) > most:
            summary = _found_words([], len(matched), cut, len(given), past)
        return ToolResult(summary=summary, structured={'tools': given}, facts={FOUND: names})


def _size(value: Any) -> int:
    return len(json.dumps(value, ensure_ascii=False, separators=(',', ':')).encode('utf-8'))


def _short(tool: Tool, room: int) -> Optional[dict]:
    """A tool's name and as much of its description as fits `room` bytes as compact JSON, without its schema; None
    where not even its name does."""
    one = {'name': tool.name, 'description': ''}
    if _size(one) > room:
        return None
    text = str(tool.description or '')
    low, high = 0, len(text)
    while low < high:  # the most characters of the description that fit
        middle = (low + high + 1) // 2
        if _size({**one, 'description': text[:middle] + '…'}) <= room:
            low = middle
        else:
            high = middle - 1
    if low:
        one['description'] = text if low == len(text) else text[:low] + '…'
    return one


def _definitions(matched: list, room: int) -> tuple:
    """What a call gives of the tools it `matched`, in order, within `room` bytes of compact JSON (the list's, with
    its brackets and commas): each tool's whole definition where it fits beside the names of those after it; else its name
    and as much of its description as fits its share of what is left, without its schema; and, where not even the
    names fit, the first that do. The definitions, and whether any was given without its schema."""
    reserve = [_size({'name': tool.name, 'description': ''}) + 1 for tool in matched]
    count = len(matched)
    while count and sum(reserve[:count]) + 2 > room:
        count -= 1
    given: list = []
    cut = False
    used = 2
    for index, tool in enumerate(matched[:count]):
        later = sum(reserve[index + 1:count])
        whole = definition(tool)
        if used + _size(whole) + 1 + later <= room:
            given.append(whole)
            used += _size(whole) + 1
            continue
        # Its own name, and an even share of what is left past the names of it and those after it.
        share = reserve[index] - 1 + (room - used - later - reserve[index]) // (count - index)
        short = _short(tool, share)
        if short is None:  # cannot be: its name was reserved
            break
        given.append(short)
        used += _size(short) + 1
        cut = True
    return given, cut


def _found_words(shown: list, matched: int, cut: bool, listed: int, past: int) -> str:
    """The summary of a call that found `matched` tools and gives the definitions of the first `listed`, named
    `shown` (none: they are named below alone); `past` more matched, past the call's limit, and are not found."""
    named = ', '.join(shown) if shown else 'named below'
    if not listed:
        words = (f'Found {matched}, too many to describe here: each is among your tools now, with its name, '
                 'description and parameters. Call each by its name.')
    elif listed == matched:
        words = f'Found {matched}: {named}. Each is now among your tools; call it by its name.'
    else:
        more = (f'the {matched - listed} more are among your tools now too, with their names, descriptions and '
                'parameters' if matched - listed > 1 else 'the one more is among your tools now too, with its name, '
                'description and parameters')
        words = (f'Found {matched}, too many to describe here: the first {listed} are given, {named}; {more}. Call '
                 'each by its name.')
    if cut:
        words += (' A tool given below with no inputSchema has a definition too long to give here whole: its '
                  'parameters are in your tools now.')
    if past:
        words += (f' {past} more matched after these and {"are" if past > 1 else "is"} not given: ask again with other '
                  "words or a tool's name.")
    return words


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
            facts, given = _ours(event).get('facts'), _ours(event).get('structured')
            kept = facts.get(FOUND) if isinstance(facts, dict) else None
            if isinstance(kept, list):
                names.extend(name for name in kept if isinstance(name, str))
                continue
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

