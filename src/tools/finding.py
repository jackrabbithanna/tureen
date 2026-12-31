"""The search tool (WP-160, decision 5 of step 6): over the most outside tools a run may send the model
(`mcp_client.max_tools`), the run is sent none of their definitions, and two tools of Tureen's own: `find_tools`, which
finds one, and `call_tool`, which calls it (WP-454, step 24).

**Over the limit** (`over`, counted among the outside tools the run's set switches on as it starts), the run's set
holds every chosen outside tool back (`ToolSet.searching`): each stays callable, under the same policy as any outside
call, but its definition is not offered. `find_tools` takes words and gives back the best matches among the run's
chosen outside tools alone, those of servers left out excepted (and, in a chat, those it may use, `types.chat_use`):
their names, descriptions and input schemas, at most `MOST`, and no more than three quarters of what the calling model
reads of a result (`found_bytes`), with room for the summary. A definition that does not fit beside the others is given
by its name and as much of its description as fits, and the model asks again by that name alone for its parameters; one
too long even alone is stored as a text the model reads a page at a time, and given with its handle (`DEFINITION`);
where not even the names fit, the first that do, with how many more matched (`_definitions`). At or under the limit
nothing changes, and neither tool is offered.

**The tools sent never change** (WP-454). They stand before the whole conversation, so one added to them would have the
host read all of it anew, past its cache of the prompt. So a tool found joins nothing: its definition stands once, in the
search's result, and the model calls it through `call_tool`, `{"name", "arguments"}`. **Such a call is the outside
tool's own** from the executor's first check on (`called`, which every reader of a call goes by): its handles, its schema, its
class, the policy, the question, its limits, its result and its record are those of a call by its name. `call_tool` itself
has no class, no rule and no question, and is never run: the executor settles a call it cannot read through in words
(`CallTool.refused`), and gives with arguments that do not fit the schema they are to fit (`CallTool.schema`). What a call
may name is any outside tool of the run held back, found or not; a direct call of one runs as it always did.

Neither tool is in a registry: they are not in `tools/list`, a panel cannot choose them, and Tureen's MCP server does not
offer them. `find_tools` is of the class `read`, its call recorded as any of Tureen's tools', its result what it returned.

**Matching** is by names, then by words, with no model and no network (`matching`). A tool the query names comes first
(`named`, WP-453), in the order the query names them: by its name as the model calls it, its server's own for it, or
that without a beginning all of its server's tools here share, whatever the case, and never inside a longer name. A
name of one word (`search`) is read as one only where the query is nothing else, so that "search for pages" stays
words. A query that is one tool's name and nothing else gives that tool alone (`only`, WP-454), so that its definition has the
whole room. The rest are ranked by words (`ranked`): the knowledge search ranks by vectors alone, and the only text search
Tureen has (FTS5) is a store's SQL, so this is a plain BM25 over two fields, a tool's names (its own, its server's)
and its title with its description, a match in the names weighing more, however long the description. Words are runs
of letters and digits, folded to lower case, with camelCase split and a plural `s` dropped. Where more matched than
are given, the summary says how many.

Nothing here imports a store or the engine.
"""
import json
import math
import os.path
import logging
import re
import threading
from collections import Counter
from gettext import gettext as _
from typing import Any, Iterable, Optional

from ..called import ARGUMENTS, CALL, NAME as NAMED
from ..settings_registry import MCP_MAX_TOOLS
from ..structured import schema_validator
from .registry import ToolSet
from .types import READ, READ_RESULT, Tool, ToolContext, ToolError, ToolResult, chat_may_choose, result_bytes

log = logging.getLogger(__name__)

# The source the two tools count as, for the answers that cover its calls: Tureen's own (`tools.tureen.SOURCE`).
SOURCE = 'tureen'

NAME = 'find_tools'
# The default most outside tools in a run (`mcp_client.max_tools`).
MOST_TOOLS = 40
# The most matches one call gives.
MOST = 5
# What holds the handle of a definition too long to give, in its place among those a call gives.
DEFINITION = 'definition'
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


def only(query: str, tools: list) -> Optional[Any]:
    """The one of the outside `tools` whose name `query` is, and nothing else; None where it is more, or names several. Its
    name as the model calls it, which a search gives, goes before the other forms, and as it is written before any case.
    Of the other forms (its server's own name for it, and that without a beginning all its server's tools share) only one of
    several words is a name alone: one word, `search`, is a word too, and such a query is matched as any (`matching`), the
    tool it names first and then the rest."""
    bare = query.strip(AROUND)
    folded = bare.casefold()
    for found in ([tool for tool in tools if tool.name == bare], [tool for tool in tools if tool.name.casefold() == folded],
                  [tool for tool, forms in zip(tools, _name_forms(tools))
                   if len(words(bare)) > 1 and folded in [form.casefold() for form in forms]]):
        if found:
            return found[0] if len(found) == 1 and folded else None
    return None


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


INPUT: dict = {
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
# What a call is checked by: a `limit` past the most is taken, and gives the most (`FindTools.run`).
TAKEN: dict = {**INPUT, 'properties': {'query': INPUT['properties']['query'], 'limit': {'type': 'integer', 'minimum': 1}}}


class FindTools(Tool):
    """`find_tools` over one run's chosen outside tools `tools`; in a `chat`, those it may use as it asks (`pool`)."""
    name = NAME
    input_schema = INPUT
    read_only = True

    def __init__(self, tools: Iterable[Tool], chat: bool = False):
        self.tools, self.chat = list(tools), chat
        self.title = _('Find Tools')
        self.description = (
            'Finds tools of the outside MCP servers you may use in this run, too many to list here. Give words for what '
            'you need, or a tool\'s name; the best matches come back with their names, descriptions and input schemas. '
            f'Call one through {CALL}, with its name and its arguments.')
        self._stored: dict = {}  # a tool's name: the handle of its definition, stored once
        self._lock = threading.Lock()

    @property
    def pool(self) -> list:
        return [tool for tool in self.tools if not self.chat or chat_may_choose(tool)]

    def risk(self, args: dict, ctx: ToolContext) -> str:
        return READ

    def run(self, args: dict, ctx: ToolContext, cancel: Any) -> ToolResult:
        pool = self.pool
        alone = only(args['query'], pool)
        every = matching(args['query'], pool) if alone is None else [alone]
        matched = every[:min(int(args.get('limit') or MOST), MOST)]
        past = len(every) - len(matched)
        if not matched:
            return ToolResult(summary='No tool matched those words. Try other words.', structured={'tools': []})
        # The longest summary the call can have without the names, so that what is left for the definitions is known
        # before they are made; the names are said in it where they fit beside them.
        count, some = len(matched), _handle_room()
        longest = max((_found_words([], count, True, some, listed, past) for listed in range(count + 1)),
                      key=lambda words: len(words.encode('utf-8')))
        most = result_bytes(ctx)
        room = min(found_bytes(ctx), most - len(longest.encode('utf-8')) - 1) - len('{"tools":}')
        given, cut, handle = _definitions(matched, room, lambda tool: self.stored(tool, ctx))
        shown = [one['name'] for one in given]
        summary = _found_words(shown, count, cut, handle, len(given), past)
        if len(summary.encode('utf-8')) + 1 + _size({'tools': given}) > most:
            summary = _found_words([], count, cut, handle, len(given), past)
        return ToolResult(summary=summary, structured={'tools': given})

    def stored(self, tool: Tool, ctx: ToolContext) -> Optional[str]:
        """The handle of `tool`'s definition, stored once for as long as the run's stretch goes on, so that asking again
        reads the same; None where nothing stores or reads it."""
        if ctx.store_artifact is None or not ctx.reads_results:
            return None
        with self._lock:
            if tool.name not in self._stored:
                try:
                    self._stored[tool.name] = ctx.store_artifact('text', structured=definition(tool))
                except Exception:
                    log.warning('The definition of %s could not be stored', tool.name, exc_info=True)
                    return None
            return self._stored[tool.name]


class CallTool(Tool):
    """`call_tool`, through which a tool `find_tools` found is called (see the module): what the model is offered, and
    the words of what the executor cannot call. It is never run."""
    name = CALL
    input_schema = {
        'type': 'object',
        'properties': {
            NAMED: {'type': 'string', 'description': f'The name of a tool {NAME} gave.'},
            ARGUMENTS: {'type': 'object', 'description': 'Its arguments, as its inputSchema asks for them; {} for none.'}},
        'required': [NAMED, ARGUMENTS],
        'additionalProperties': False,
    }

    def __init__(self, finder: FindTools):
        self.finder = finder
        self.title = _('Call Tool')
        self.description = (f'Calls a tool {NAME} gave, by its name, with the arguments its definition asks for. It is '
                            'that tool\'s own call, and its result is what comes back.')

    def risk(self, args: dict, ctx: ToolContext) -> str:
        return READ

    def run(self, args: dict, ctx: ToolContext, cancel: Any) -> ToolResult:
        raise ToolError(self.refused(args.get(NAMED), False))

    def refused(self, name: Any, own: bool) -> str:
        """What the model reads of a call that names no outside tool of the run: one of Tureen's `own`, or none."""
        if own:
            return f'{name} is one of your own tools: call it directly, by its name, not through {CALL}.'
        return f'There is no outside tool named {name} in this run. Find the tool with {NAME}, and call it by the name given.'

    def schema(self, tool: Tool, words: str, ctx: ToolContext) -> str:
        """`words`, what is wrong with a call's arguments, with the input schema of `tool`, which they are to fit: whole
        where it fits what the calling model reads, else by the handle its definition is stored under; the words alone of a
        tool `find_tools` would not give this run."""
        if all(tool.name != one.name for one in self.finder.pool):
            return words
        whole = (f'{words}\nThe inputSchema of {tool.name}: '
                 + json.dumps(tool.input_schema, ensure_ascii=False, separators=(',', ':')))
        if len(whole.encode('utf-8')) <= result_bytes(ctx):
            return whole
        handle = self.finder.stored(tool, ctx)
        if handle is None:
            return f'{words}\nThe inputSchema of {tool.name} is too long to give here.'
        return f'{words}\nThe definition of {tool.name} is too long to give here: {_reads(handle)}.'


def _reads(handle: str) -> str:
    call = json.dumps({'result': {'ref': handle}})
    return f'{READ_RESULT} {call} reads it a page at a time'


def _handle_room() -> str:
    """A handle as long as one gets, for the room its words and its place among the definitions take."""
    return 'text#1234567'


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


def _definitions(matched: list, room: int, stored: Any) -> tuple:
    """What a call gives of the tools it `matched`, in order, within `room` bytes of compact JSON (the list's, with
    its brackets and commas): each tool's whole definition where it fits beside the names of those after it; else its name
    and as much of its description as fits its share of what is left, without its schema, and, where it would not fit alone
    either, the handle `stored` gives its definition; and, where not even the names fit, the first that do. The
    definitions, whether any was given short that fits alone, and the first handle given: '' where the definitions too long alone
    could not be stored, None where there are none."""
    marked = _size({DEFINITION: _handle_room()}) - 1  # with the comma before it, without its braces
    alone = [_size(definition(tool)) + 3 <= room for tool in matched]
    reserve = [_size({'name': tool.name, 'description': ''}) + 1 + (0 if fits else marked)
               for tool, fits in zip(matched, alone)]
    count = len(matched)
    while count and sum(reserve[:count]) + 2 > room:
        count -= 1
    given: list = []
    cut, handle = False, None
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
        if not alone[index]:
            share -= marked
        short = _short(tool, share)
        if short is None:  # cannot be: its name was reserved
            break
        if alone[index]:
            cut = True
        else:
            kept = stored(tool) or ''
            handle = handle or kept
            if kept:
                short[DEFINITION] = kept
        given.append(short)
        used += _size(short) + 1
    return given, cut, handle


def _found_words(shown: list, matched: int, cut: bool, handle: Optional[str], listed: int, past: int) -> str:
    """The summary of a call that found `matched` tools and gives the first `listed`, named `shown` (none: they are named
    below alone); `cut` and `handle` as `_definitions` gives them; `past` more matched, past the call's limit."""
    named = ', '.join(shown) if shown else 'named below'
    if not listed:
        words = f'Found {matched}, with names too long to give here: ask again with other words.'
    elif listed == matched:
        words = f'Found {matched}: {named}. Call each through {CALL}, with its name and its arguments.'
    else:
        words = (f'Found {matched}, too many to give here: the first {listed} are given, {named}. Call each through {CALL}, '
                 'with its name and its arguments; ask again with other words for the rest.')
    if cut:
        words += ' For the parameters of one given with no inputSchema, ask again by its name alone.'
    if handle == '':
        words += (' One whose definition is too long to give here at all may still be called: what is wrong with its '
                  'arguments is said.')
    elif handle is not None:
        words += f' One given with "{DEFINITION}" has a definition too long to give here: {_reads(handle)}.'
    if past:
        words += (f' {past} more matched after these and {"are" if past > 1 else "is"} not given: ask again with other '
                  "words or a tool's name.")
    return words


def searching(tools: ToolSet, search: bool, chat: bool = False) -> ToolSet:
    """The run's set as it is offered: where `search` (`over`), its outside tools held back and, last, `find_tools` added,
    finding among them (in a chat, among those it may use), and `call_tool`; else `tools` as it is, but in a chat with those
    it may not use held back: such a call is known, and the policy refuses it."""
    chosen = [tool for tool in map(tools.get, tools.names()) if tool is not None and is_outside(tool)]
    if not search:
        return tools.holding(tool.name for tool in chosen if not chat_may_choose(tool)) if chat else tools
    finder = FindTools(chosen, chat)
    caller = CallTool(finder)
    return tools.searching(finder, schema_validator(TAKEN), [tool.name for tool in chosen], SOURCE).adding(
        [caller], {CALL: schema_validator(caller.input_schema)}, SOURCE)
