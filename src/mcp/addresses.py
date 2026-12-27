"""The addresses of what an outside MCP server offers to read (step 17, WP-366), as text alone: nothing here opens one.
Headless, and no GLib.

**A sign-in in an address** (`scheme://user:secret@host/…`) is the server's and is shown to nobody: `split` takes out
the part before the host, to the character, so that an address given back without it can be made whole again (`Hidden`).
`providers.transport.public_url` does the same for the address of a host, but writes the address anew and loads GLib.

**A template** (RFC 6570, `file:///{path}`) names its blanks. Tureen reads two forms of a blank, `{name}` and `{?a,b}`,
and an address fits a template (`fits`) when the template's fixed parts are found in it in their order, from its start
to its end, each blank taking at least one character; the `?` of the second form is a fixed part. A `{?a,b}` may be
absent, as the RFC has it for a blank with no value: `tureen:document/{id}{?offset}` makes `tureen:document/x` too, which
is how another Tureen lists a document (WP-365's real check found the address refused). A template of any other form
fits nothing."""
import re
from typing import NamedTuple, Optional
from urllib.parse import quote

# What stands beside an address shown without its sign-in.
NOT_SHOWN = '(sign-in part not shown)'
# The shortest user and password, or password, taken out of a server's words.
PART_LEAST = 4
_AUTHORITY = re.compile(r'[^/?#]*//([^/?#]*)')
_NAME = r'[A-Za-z0-9_.%-]+'
_BLANK = re.compile(r'\{(\?)?(' + _NAME + r'(?:,' + _NAME + r')*)\}')
_QUERY = re.compile(r'\{\?' + _NAME + r'(?:,' + _NAME + r')*\}')


class Hidden(NamedTuple):
    """An address in three: up to its sign-in, the sign-in with its `@` ('' for none), and the rest."""
    before: str
    secret: str
    after: str

    @property
    def shown(self) -> str:
        """The address without the sign-in."""
        return self.before + self.after

    def out_of(self, text: str) -> str:
        """A server's words beside its address without the sign-in, and without its parts where they are long enough to
        be told from any other word."""
        if not self.secret:
            return text
        text = text.replace(self.secret, '')
        for part in (self.secret[:-1], self.secret[:-1].partition(':')[2]):
            if len(part) >= PART_LEAST:
                text = text.replace(part, '…')
        return text


def split(address: str) -> Hidden:
    """`address` with its sign-in apart. One whose password holds a `/`, `?` or `#`, which no address may, has it taken
    out up to its last `@`: what stands where a port would is then no number."""
    found = _AUTHORITY.match(address)
    if found is None:
        return Hidden(address, '', '')
    start, end = found.span(1)
    at = address.rfind('@', start, end)
    if at < 0:
        _host, colon, port = address[start:end].rpartition(':')
        if colon and port and not port.isdigit() and '{' not in port and ']' not in port:
            at = address.rfind('@', end)
    return Hidden(address, '', '') if at < 0 else Hidden(address[:start], address[start:at + 1], address[at + 1:])


def blanks(template: str) -> Optional[list]:
    """The names of a template's blanks, in order; None for a template of a form Tureen does not read."""
    parts = _parts(template)
    return None if parts is None else parts[1]


def filled(template: str, values: dict) -> Optional[str]:
    """The address `template` makes with `values`, by the names of its blanks, each written into it as RFC 6570 says. A
    `{?a,b}` takes those given, and with none given is left out; a blank `{name}` needs its value. None where one is
    lacking, and for a template of a form Tureen does not read."""
    if _parts(template) is None:
        return None
    lacking = False

    def put(found) -> str:
        nonlocal lacking
        names = found.group(2).split(',')
        given = [(name, values[name]) for name in names if values.get(name)]
        if not given:
            lacking = lacking or not found.group(1)
            return ''
        if found.group(1):
            return '?' + '&'.join(f'{name}={quote(value, safe="")}' for name, value in given)
        return quote(given[0][1], safe='')
    made = _BLANK.sub(put, template)
    return None if lacking else made


def _parts(template: str) -> Optional[tuple]:
    """(The fixed parts, before, between and after the places left blank; the blanks' names), or None."""
    fixed: list = ['']
    names: list = []
    at = 0
    for found in _BLANK.finditer(template):
        fixed[-1] += template[at:found.start()] + (found.group(1) or '')
        several = found.group(2).split(',')
        if len(several) > 1 and not found.group(1):
            return None  # `{a,b}`, a form of its own
        names += several
        fixed.append('')
        at = found.end()
    fixed[-1] += template[at:]
    if any('{' in part or '}' in part for part in fixed):
        return None
    return fixed, names


def fits(template: str, address: str) -> bool:
    """Whether `template` makes `address` (see the module), with every `{?a,b}` given or with each left out. In time that
    follows the lengths of the two."""
    if _fits(template, address):
        return True
    without = _QUERY.sub('', template)
    return without != template and _fits(without, address)


def _fits(template: str, address: str) -> bool:
    parts = _parts(template)
    if parts is None:
        return False
    fixed = parts[0]
    if len(fixed) == 1:
        return address == fixed[0]
    if not address.startswith(fixed[0]):
        return False
    at = len(fixed[0])
    for part in fixed[1:-1]:
        found = address.find(part, at + 1)
        if found < 0:
            return False
        at = found + len(part)
    return len(address) - len(fixed[-1]) >= at + 1 and address.endswith(fixed[-1])


def made_whole(template: str, address: str) -> Optional[str]:
    """`address`, made by a template as it was shown, as the server's own template makes it: with the template's sign-in,
    where it has one, put back. None where the template does not make it. A template whose sign-in is a blank makes
    none."""
    hidden = split(template)
    if '{' in hidden.secret or '}' in hidden.secret:
        return None
    if not hidden.secret:
        return address if fits(template, address) else None
    if '{' in hidden.before or not address.startswith(hidden.before) or not fits(hidden.shown, address):
        return None
    return hidden.before + hidden.secret + address[len(hidden.before):]
