"""The knowledge library as resources of Tureen's MCP server (step 17, WP-363): the collections the person shares with
outside clients and their documents, by the addresses `tureen:collection/<id>` and `tureen:document/<id>`
(`artifact_ids.library_url`), each with `?offset=N` for a later part.

This module says what is served and in what shape; `mcp.server` answers with it, and says to whom. A read is a run of
`read_document` in the client's session (`Reading.arguments`), and the resource's `contents` are made from that run's
result: a collection's from its object, a document's text from the piece the call stored, whole, and not from the words a
model reads, which quote it. A resource is data: its text has no head and no frame, and where more of the document
follows, one last line of its own says at which address, which the entry's `_meta` holds too (`NEXT`)."""
import base64
import json
from typing import Callable, NamedTuple, Optional

from ..artifact_ids import COLLECTION, DOCUMENT, library_url, parse_library_url
from ..engine import events as ev
from ..tools import shared
from ..tools.documents import _shown
from ..tools.tureen import _plural
from ..tools.types import READ_DOCUMENT

# The most characters of a document, and the most documents of a collection, one part gives.
DOCUMENT_MOST = 100_000
LISTED_MOST = 500
# The most documents a tool's answer links to.
LINKS_MOST = 100
JSON, TEXT = 'application/json', 'text/plain'
# Every image of the library is kept as PNG (`knowledge`).
IMAGE = 'image/png'
# An entry's `_meta` where more of the document follows, under Tureen's own prefix, as the protocol asks of a key: the
# address of the next part, and the document's number of characters.
NEXT, CHARACTERS = f'{ev.TUREEN}/next', f'{ev.TUREEN}/characters'
SEARCH = 'search_collection'

_ONWARD = 'offset asks for the next part, whose address every part that goes on gives.'
TEMPLATES = [
    {'uriTemplate': 'tureen:collection/{id}{?offset}', 'name': 'A collection’s documents', 'mimeType': JSON,
     'description': 'The titles and addresses of the documents of a collection the user shares. id is the collection’s, '
                    f'as resources/list and list_models give it. {_ONWARD}'},
    {'uriTemplate': 'tureen:document/{id}{?offset}', 'name': 'A document',
     'description': 'The text of a document of a collection the user shares, or its image and caption. id is the '
                    f'document’s, as its collection’s list and a search’s document_id give it. {_ONWARD}'},
]


class Reading(NamedTuple):
    """One address of the library a client reads: as it wrote it (`uri`), and what it names."""
    uri: str
    kind: str
    id: str
    offset: int

    @property
    def arguments(self) -> dict:
        """The call of `read_document` that reads it."""
        made = {self.kind: self.id, 'limit': DOCUMENT_MOST if self.kind == DOCUMENT else LISTED_MOST}
        return {**made, 'offset': self.offset} if self.offset else made


def reading(uri: str) -> Optional[Reading]:
    """What `uri` names of the library; None for any other address."""
    try:
        return Reading(uri, *parse_library_url(uri))
    except ValueError:
        return None


def may_read(app, settings, profile: Optional[str], asked: Reading) -> bool:
    """Whether a run of `profile` may read what `asked` names, as the store says now; False for what does not exist."""
    allowed = shared.may_see if asked.kind == COLLECTION else shared.may_read
    return allowed(app, settings, profile, asked.id)


def listed(rows: list) -> list:
    """`resources/list`: the collections `rows` (`tools.shared.collections`), never their documents."""
    return [{'uri': library_url(COLLECTION, row['id']), 'name': _shown(row['name']) or row['id'], 'mimeType': JSON,
             'description': f'A collection of the user’s knowledge library: {_plural(row["documents"], "document")}. '
                            'Read it for their titles and addresses.'} for row in rows]


def contents(asked: Reading, found: dict, stored: Callable[[str], tuple]) -> Optional[list]:
    """The `contents` of what `asked` names, from the result of its run (`tool_run.result_of`); `stored` reads what the
    call stored by its URL, as (bytes, media type). None where the run read something else, as the tool, which takes a
    name too, may once what the id named is gone."""
    made = found.get('structured') or {}
    held = made.get(asked.kind) or {}
    if held.get('id') != asked.id:
        return None
    if asked.kind == COLLECTION:
        return [{'uri': asked.uri, 'mimeType': JSON,
                 'text': json.dumps(_documents(made), ensure_ascii=False, separators=(',', ':'))}]
    if made['kind'] == 'image':
        data, media_type = stored(found['artifactUrl'])
        entries = [{'uri': asked.uri, 'mimeType': media_type, 'blob': base64.b64encode(data).decode('ascii')}]
        return [*entries, _text(asked, held, made['caption'])] if made['caption'] else entries
    text = stored(found['artifactUrl'])[0].decode('utf-8') if found.get('artifactUrl') else ''
    return [_text(asked, held, text)]


def _documents(made: dict) -> dict:
    """A collection's part, from the tool's list."""
    part = {'collection': made['collection'], 'count': made['count'], 'offset': made['offset'], 'listed': made['listed'],
            'documents': [{'uri': library_url(DOCUMENT, row['id']), **{key: row[key] for key in (
                'title', 'characters', 'pages', 'image') if key in row}} for row in made['documents']]}
    end = made['offset'] + made['listed']
    return {**part, 'next': library_url(COLLECTION, made['collection']['id'], end)} if end < made['count'] else part


def _text(asked: Reading, document: dict, text: str) -> dict:
    """An entry of a document's text, or an image's caption, from the address's offset."""
    entry: dict = {'uri': asked.uri, 'mimeType': TEXT, 'text': text}
    end = asked.offset + len(text)
    if end < document['characters']:
        following = library_url(DOCUMENT, asked.id, end)
        entry['text'] += f'\n[More follows: read {following} to go on.]'
        entry['_meta'] = {NEXT: following, CHARACTERS: document['characters']}
    return entry


def links(found: dict) -> list:
    """The `resource_link` parts of a tool's result: to each document a search's hits are from, once each and in their
    order, or each `read_document` lists; none for any other result."""
    made = found.get('structured') or {}
    if found.get('tool') == SEARCH:
        named = [(hit['document_id'], hit['title'], (hit.get('media') or {}).get('type')) for hit in made.get('hits', ())]
    elif found.get('tool') == READ_DOCUMENT:
        named = [(row['id'], row['title'], IMAGE if row.get('image') else None) for row in made.get('documents', ())]
    else:
        return []
    once: dict = {}
    for document_id, title, image in named:
        once.setdefault(document_id, {'type': 'resource_link', 'uri': library_url(DOCUMENT, document_id),
                                      'name': _shown(title) or document_id, 'mimeType': image or TEXT})
    return list(once.values())[:LINKS_MOST]
