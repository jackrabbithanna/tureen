"""How stored bytes are named: an artifact's id, the `tureen:artifact/<id>` URL events and parts use for it, and what
the artifact store refuses. Shared by the store, the engine and the window, which keeps no store of its own. And how the
knowledge library's collections and documents are named to an outside MCP client: `tureen:collection/<id>` and
`tureen:document/<id>`, each with an optional `?offset=N` for a later part."""
import re
import uuid

URL_PREFIX = 'tureen:artifact/'
COLLECTION, DOCUMENT = 'collection', 'document'
_LIBRARY_URL = re.compile(r'tureen:(collection|document)/([0-9A-Za-z._~-]+)(?:\?offset=([0-9]{1,18}))?')


class ArtifactError(Exception):
    """Something the artifact store refuses or cannot find."""


class ArtifactTaken(ArtifactError):
    """The artifact already belongs to another run, or to another session."""


class ArtifactFileError(ArtifactError):
    """An artifact's file does not hold what its row says."""


class ArtifactMissing(ArtifactFileError):
    """The artifact's file is gone."""


class ArtifactDamaged(ArtifactFileError):
    """The artifact's file differs from its row's size or sha256."""


def check_id(value):
    """An artifact id, as the store makes them: a UUID in its canonical text. Anything else is refused."""
    try:
        if isinstance(value, str) and str(uuid.UUID(value)) == value:
            return value
    except ValueError:
        pass
    raise ValueError(f'Not an artifact id: {value!r}')


def artifact_url(artifact_id):
    """The `tureen:artifact/<id>` URL that events and parts use for stored bytes."""
    return URL_PREFIX + check_id(artifact_id)


def parse_artifact_url(url):
    """The artifact id a `tureen:artifact/<id>` URL names. Anything else is refused."""
    if not isinstance(url, str) or not url.startswith(URL_PREFIX):
        raise ValueError(f'Not an artifact URL: {url!r}')
    return check_id(url[len(URL_PREFIX):])


def library_url(kind, named, offset=0):
    """The URL of the library's collection or document (`kind`) of the id `named`, from `offset`: a collection's part
    begins at that document, a document's at that character."""
    return f'tureen:{kind}/{named}' + (f'?offset={offset}' if offset else '')


def parse_library_url(url):
    """(kind, id, offset) of a URL of the library (`library_url`). Anything else is refused."""
    found = _LIBRARY_URL.fullmatch(url) if isinstance(url, str) else None
    if found is None:
        raise ValueError(f'Not a URL of the library: {url!r}')
    return found[1], found[2], int(found[3] or 0)
