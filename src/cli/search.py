"""`tureen search COLLECTION QUERY`: a run of kind `tool` of `search_collection` (`approver.run`; a call of the read
class, which the person typed, so it is not asked about), its passages printed on standard output, each under a line
that names its source: its number, its document's title, its pages, that it is an image's caption, and the address
of the web page or the MCP server it came from. A passage's text follows, each of its lines indented, so that none starts as a
source's line does. With `--json`, the run's events. The collection is named as the tool takes it, by its name or
its id; `--count` and `--budget` are the tool's own."""
from gettext import gettext as _

from . import options, statuses
from .output import INDENT, cell_text


def add(commands):
    search = commands.add_parser('search', help=_('Search a collection for passages'),
                                 description=_('Search a collection of Tureen’s library for the passages nearest a '
                                               'query, and print each with its source.'))
    search.add_argument('collection', metavar=_('COLLECTION'), help=_('The collection’s name or id'))
    search.add_argument('query', metavar=_('QUERY'), help=_('What to search for'))
    search.add_argument('--count', type=int, metavar=_('N'),
                        help=_('The most passages to give, from 1 to 20; 6 without it'))
    search.add_argument('--budget', type=int, metavar=_('N'),
                        help=_('The most tokens the passages may hold together, from 256 to 64000; 8000 without it'))
    options.add(search)
    search.set_defaults(run=search_collection)


def search_collection(arguments, service) -> int:
    chosen = options.read(arguments, service.output)
    if chosen is None:
        return statuses.USAGE
    from ..engine import records as rec
    from . import approver
    given = {'collection': arguments.collection, 'query': arguments.query}
    for key in ('count', 'budget'):
        if getattr(arguments, key) is not None:
            given[key] = getattr(arguments, key)
    record = rec.request_record('tool', name='search_collection', arguments=given, yes=list(chosen.yes) or None)
    return approver.run(service, record, [rec.text_part('search_collection')], chosen,
                        answer=lambda result: passages(result, service.output))


def source(number: int, hit: dict) -> str:
    """The line that names a passage's source."""
    said = [cell_text(hit.get('title')) or '?']
    pages = [str(page) for page in hit.get('pages') or [] if isinstance(page, int)]
    if len(pages) == 1:
        said.append(_('page {0}').format(pages[0]))
    elif pages:
        said.append(_('pages {0}').format(', '.join(pages)))
    if hit.get('media'):
        said.append(_('an image’s caption'))
    return f'[{number}] ' + ' · '.join(said)


def passages(result, output) -> str:
    """The text printed for a search's result: each passage under its source, a blank line between; nothing, and
    that said on standard error, when there are none."""
    from ..run_words import origin_words
    from ..tools.types import ORIGINS
    hits = ((result or {}).get('structured') or {}).get('hits') if isinstance(result, dict) else None
    if not hits:
        output.say(_('No passage of the collection was near enough to the query.'))
        return ''
    origins = result.get(ORIGINS) or {}
    blocks = []
    for number, hit in enumerate(hits, 1):
        lines = [source(number, hit)]
        address = (hit.get('web_source') or {}).get('final_url')
        if address:
            lines.append(INDENT + cell_text(address))
        origin = origin_words(origins.get(hit.get('document_id')))
        if origin:
            lines.append(INDENT + cell_text(origin))
        # Every kind of line break starts an indented line: none can start a line of its own.
        text = str(hit.get('text') or '').splitlines()
        while text and not text[0].strip():
            text.pop(0)
        while text and not text[-1].strip():
            text.pop()
        lines.extend((INDENT + line).rstrip() for line in text)
        blocks.append('\n'.join(lines))
    return '\n\n'.join(blocks) + '\n'
