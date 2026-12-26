"""A site as it is named to a person: its host, and its port where the address gives one. Headless and with nothing of the
engine's, so that the window names a site as a sign-in's words do (`mcp.oauth_http`)."""
import re
from urllib.parse import urlsplit

# The most of a site named in words.
SAID = 100
_CONTROL = re.compile(r'[\x00-\x1f\x7f]')


def site_of(host: str, port=None) -> str:
    host = f'[{host}]' if ':' in host else host
    return _CONTROL.sub('?', host)[:SAID] + (f':{port}' if port else '')


def site_at(address: str) -> str:
    """The site of an address: nothing else of it."""
    try:
        parts = urlsplit(address)
        return site_of(parts.hostname or '—', parts.port)
    except ValueError:
        return '—'
