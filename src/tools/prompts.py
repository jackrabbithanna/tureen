"""The prompts of outside MCP servers (step 17, WP-368), as a person is offered them where a message is written, and what
one that is taken puts there. Headless; `engine.servers` asks the servers (`tools.mcp.OutsideTools`), and no run is given a
prompt.

**Offered** (`offered`): a server's list as it is shown, its words cleaned as outside text and a description cut.

**Taken** (`Taken`): its messages as one text, in their order: those of the user parted by an empty line, those of the
assistant so too, under a line that says whose they are; a link to a resource as a line that names it, as an agent's message
does (`attached_text.resource_line`). An image and an embedded resource are given apart, to be attached; anything else is
left out and named.

**What the field is given can be seen.** A control character that would work a terminal is replaced with U+FFFD, as in every
outside text; a prompt with any other character that a person would not see, by the check an imported recipe is held to
(`agent.recipe.hidden`), is refused whole."""
import re
from gettext import gettext as _
from typing import Any, NamedTuple, Optional

from ..attached_text import Served, resource_line
from ..cli.output import MARK
from ..mcp import addresses, client
from .mcp import LINE_SAID, _said, _text, scrubbed
from .resources import DESCRIBED

# The longest value a server suggests that is taken: one cut would be another value.
VALUE_MOST = 1000
_CONTROLS = re.compile('[\x00-\x08\x0b-\x1f\x7f-\x9f]')


class Part(NamedTuple):
    """A part of a prompt that could be attached: what names it, its address as it is shown ('' for an image, which has
    none), and its contents as a resource's (`text`, or `blob`)."""
    name: str
    address: str
    contents: dict


class Taken(NamedTuple):
    """A prompt taken: its text, the parts that could be attached, and what is left out, each named for a person."""
    text: str
    parts: list
    left: list


def offered(row: dict, found: client.Listed) -> list:
    """The prompts of the server `row` as a window lists them, each with the names it is asked for again by."""
    return [{'serverId': row['id'], 'serverName': row['name'], 'name': _text(entry['name']),
             'title': _said(_text(entry.get('title')), DESCRIBED),
             'description': _said(_text(entry.get('description')), DESCRIBED),
             'arguments': [{'name': _text(each['name']), 'description': _said(_text(each.get('description')), DESCRIBED),
                            'isRequired': each.get('required') is True} for each in entry.get('arguments') or ()]}
            for entry in found.entries]


def named(entries: Any, name: str) -> Optional[dict]:
    """Of a server's prompts, or of a prompt's arguments, the one `offered` named so; None for none."""
    entries = entries or ()
    return next((entry for entry in entries if entry['name'] == name),
                next((entry for entry in entries if _text(entry['name']) == name), None))


def suggested(values: list) -> list:
    """The values a server suggests for an argument, as they are shown and put in its field."""
    found = [_text(value) for value in values]
    return [value for value in dict.fromkeys(found) if value and len(value) <= VALUE_MOST]


def taken(messages: list, prompt: str, server: str) -> Taken:
    """What the messages of `prompt` (`client.BaseConnection.get_prompt`) put into a message. ClientError, in words, for one
    that holds a hidden character."""
    from ..agent.recipe import hidden

    def seen(text: Any) -> str:
        text = _CONTROLS.sub(MARK, scrubbed(text).replace('\r\n', '\n')) if isinstance(text, str) else ''
        found = hidden(text)
        if found is not None:
            raise client.ClientError(_('The prompt {prompt} of the server {name} holds a hidden character, U+{code}; it was '
                                       'not taken.').format(prompt=_text(prompt), name=server, code=f'{ord(found):04X}'))
        return text
    said: list = []  # (its role, its text)
    parts: list = []
    left: list = []
    for message in messages:
        content = message['content']
        kind, resource = content.get('type'), content.get('resource')
        words = ''
        if kind == 'text':
            words = seen(content.get('text'))
        elif kind == 'resource_link' and isinstance(content.get('uri'), str):
            at = addresses.split(content['uri'])
            name = next((each for each in (content.get('title'), content.get('name')) if isinstance(each, str) and each), '')
            words = resource_line(Served(_said(seen(at.out_of(name)), LINE_SAID), server, seen(at.shown)))
        elif kind == 'image':
            parts.append(Part(_('an image'), '', {'blob': content.get('data'), 'mimeType': content.get('mimeType')}))
        elif kind == 'resource' and isinstance(resource, dict) and isinstance(resource.get('uri'), str):
            address = _text(addresses.split(resource['uri']).shown)
            parts.append(Part(_said(address, LINE_SAID), address, resource))
        else:
            left.append(_('audio') if kind == 'audio' else _('a part of a kind Tureen does not read'))
        if words.strip():
            said.append((message['role'], words))
    pieces = [words if role == 'user' or number and said[number - 1][0] == role else f'{_("Assistant:")}\n{words}'
              for number, (role, words) in enumerate(said)]
    return Taken('\n\n'.join(pieces), parts, left)
