"""Session links (step 4, WP-110): `tureen://session/ID` names a stored session, and opening one only shows it.

The desktop file declares the scheme (`x-scheme-handler/tureen`), the launcher sends such an argument to the window
(`cli.names.branch`), and the application reads each link it is given to open (`TureenApplication.do_open`) here. A
link is read strictly: the scheme `tureen` and the host `session` (in either case, as RFC 3986 has them), then one
path segment that is a session's id as the engine makes it, a UUID in lower case. Anything else, a query, a fragment,
credentials, a port, an encoded character, a second segment, a trailing slash or a link longer than any session's,
names no session. Headless: no toolkit."""
import re
from typing import Optional

SCHEME = 'tureen'
HOST = 'session'
# The engine's session ids (`str(uuid.uuid4())`).
SESSION_ID = re.compile(r'[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}')
LONGEST = len(f'{SCHEME}://{HOST}/') + 36


def link(session_id: str) -> str:
    """The link to the session `session_id`."""
    return f'{SCHEME}://{HOST}/{session_id}'


def session_of(text: object) -> Optional[str]:
    """The session id `text` links to, or None when it is not a session link as the module reads one."""
    if not isinstance(text, str) or len(text) > LONGEST or not text.isascii():
        return None
    scheme, colon, rest = text.partition(':')
    if not colon or scheme.lower() != SCHEME or not rest.startswith('//'):
        return None
    host, slash, path = rest[2:].partition('/')
    if host.lower() != HOST or not slash:
        return None
    return path if SESSION_ID.fullmatch(path) else None
