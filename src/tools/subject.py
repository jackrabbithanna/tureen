"""What a call of an outside server's tool is for, as its question names it (WP-461, step 24): by rule, from the call's own
arguments, as the tool will get them. Headless, with nothing of the policy: what is named decides nothing, and is never the
`site` an answer is compared by.

`subject_of(arguments, schema, holds)` looks at the arguments themselves, never inside one, and gives:

- `{'kind': 'site', 'words': …}`: exactly one argument is an http or https address and nothing else (`is_address`), named
  by its site alone (`site_of`): no login, path or query. Only where it is certain that the call goes there: the tool's
  schema declares that argument, no other argument holds what reads as an address (`_holds_address`), and the one text the
  schema requires, where there is one, is that address;
- else `{'kind': 'text', 'words': …}`: exactly one of the names the tool's schema requires has a text, that text on one
  line and cut (`text_of`); where that text is an address, its site;
- else None, and the question is as it is for a call that names nothing.

What the server says of its tool (a description, a title, an argument's name) chooses nothing.

**Shown as a model's text.** In a text, every hidden character (`hidden_text`: a line break, a tab, a control, a direction
mark, a zero-width or tag character, a variation selector) is shown as its code point, and so is half a surrogate pair; a
text of nothing else names nothing. An address that holds one, a backslash or a percent sign in its host, or a letter in it
that two readings of a name take to two hosts (`_TWO_WAYS`), has no site that can be told for certain, and names nothing.

`holds(text)` says whether a text has a secret of the server's in it (`tools.mcp.OutsideTool.holds_secret`); the argument
whole is asked about before it is cut, and what is named of it again: where either has one, nothing is named."""
import re
from typing import Any, Callable, Optional
from urllib.parse import urlsplit

from ..hidden_text import hidden_character, visible_line

SITE, TEXT = 'site', 'text'
# The most characters of a text, and of a site, that are named.
TEXT_MOST = 80
SITE_MOST = 100
_ADDRESS = re.compile(r'https?://\S+', re.IGNORECASE)
_BEGINS = re.compile(r'[a-z][a-z0-9+.-]*://', re.IGNORECASE)
_BEGINS_WEB = re.compile(r'https?://', re.IGNORECASE)
# How deep, and how many values, a list or an object is looked through for an address; past either it counts as holding one.
DEPTH_MOST, LOOKED_MOST = 4, 200
# The older reading of a host's name (IDNA 2003, `web.target_of`'s) makes other letters of these, a newer one keeps them.
_TWO_WAYS = frozenset('ßẞς')


def is_address(value: Any) -> bool:
    """Whether a value is a text that is an http or https address and nothing else, spaces round it aside."""
    return isinstance(value, str) and _ADDRESS.fullmatch(value.strip()) is not None


def _begins(form: re.Pattern, text: str) -> bool:
    """Whether a text begins with `form`, spaces and hidden characters before it aside."""
    for place, character in enumerate(text):
        if not (character.isspace() or hidden_character(character)):
            return form.match(text, place) is not None
    return False


def _holds_address(value: Any) -> bool:
    """Whether an argument reads as an address, whatever its scheme, or is a list or an object with an http or https one in it."""
    if isinstance(value, str):
        return _begins(_BEGINS, value)
    looked = 0
    level = [value] if isinstance(value, (list, dict)) else []
    for _depth in range(DEPTH_MOST):
        inner: list = []
        for each in level:
            for found in (part for pair in each.items() for part in pair) if isinstance(each, dict) else each:
                looked += 1
                if looked > LOOKED_MOST or isinstance(found, str) and _begins(_BEGINS_WEB, found):
                    return True
                if isinstance(found, (list, dict)) and found:
                    inner.append(found)
        level = inner
    return bool(level)


def site_of(address: str) -> Optional[str]:
    """The site of an address: its host, as it is asked for, and its port where it is not the scheme's own; one too long is
    cut at its start, as the end of a host says whose it is. None where it cannot be told for certain."""
    from .types import ToolError
    from .web import target_of  # late: it loads what fetches
    address = address.strip()
    if '\\' in address or any(hidden_character(character) for character in address):
        return None
    try:
        parts = urlsplit(address)
        place = parts.netloc.rpartition('@')[2]
        if '%' in place or _TWO_WAYS & set(place):
            return None
        site = target_of(f'{parts.scheme}://{place}/').site
    except (ToolError, ValueError):
        return None
    return site if len(site) <= SITE_MOST else '…' + site[1 - SITE_MOST:]


def text_of(text: str) -> Optional[str]:
    """A text as it is named: on one line, each hidden character shown, cut at `TEXT_MOST` characters; None where it shows
    nothing."""
    if all(character.isspace() or hidden_character(character) or '\ud800' <= character <= '\udfff' for character in text):
        return None
    made: list = []
    size = 0
    for character in text.strip(' '):
        shown = f'⟨U+{ord(character):04X}⟩' if '\ud800' <= character <= '\udfff' else visible_line(character)
        made.append(shown)
        size += len(shown)
        if size > TEXT_MOST:
            break
    else:
        return ''.join(made)
    while size > TEXT_MOST - 1:  # a code point shown is left out whole, never cut in two
        size -= len(made.pop())
    return ''.join(made) + '…'


def subject_of(arguments: Any, schema: Any, holds: Callable[[str], bool]) -> Optional[dict]:
    """What the call is for (see the module), or None."""
    if not isinstance(arguments, dict):
        return None
    schema = schema if isinstance(schema, dict) else {}
    required, declared = schema.get('required'), schema.get('properties')
    wanted = {name for name in required if isinstance(name, str)} if isinstance(required, list) else set()
    texts = [name for name in wanted if isinstance(arguments.get(name), str)]
    addresses = [name for name, value in arguments.items() if is_address(value)]
    if (len(addresses) == 1 and isinstance(declared, dict) and addresses[0] in declared
            and not any(_holds_address(value) for name, value in arguments.items() if name != addresses[0])
            and (len(texts) != 1 or texts == addresses)):
        given = arguments[addresses[0]]
    elif len(texts) == 1:
        given = arguments[texts[0]]
    else:
        return None
    kind = SITE if is_address(given) else TEXT
    words = site_of(given) if kind == SITE else text_of(given)
    if not words or holds(given) or holds(words):
        return None
    return {'kind': kind, 'words': words}
