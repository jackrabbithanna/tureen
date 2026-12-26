"""The requests a sign-in to an outside MCP server makes (step 16, WP-357): to the addresses the server, and the
sign-in server it names, give. Headless, and only the standard library, as `client_http`.

**Which addresses** (`place_of`, `_addresses`). An address a server names is https, with no user, no fragment and no
control character, and it resolves to public addresses alone: one on this computer, on a private or a link-local
network is refused before anything is sent. The one exception is a server that is itself on this computer
(`on_this_computer`): it may name addresses on this computer, over http too. The addresses Tureen makes itself from the
server's own (`own`), which the person entered, may be on a private network, and are held to https all the same.

**How.** A name is looked up once, every address found is judged, and the connection is made to one of those judged,
never to a name looked up again. A request takes at most `REQUEST_SECONDS`, its answer at most `ANSWER_BYTES`; no
redirect is followed, no proxy used, and nothing of the person's is sent but what the caller gives. A `Stop` ends one at
once. Nothing here is logged, and no error holds what was sent."""
import contextlib
import http.client
import json
import socket
import ssl
import threading
import time
from dataclasses import dataclass
from gettext import gettext as _
from typing import Any, Callable, Iterator, Optional
from urllib.parse import urlencode, urlsplit

from .client import ClientError
from .client_http import CONTROL, _bounded, _Held, _lookup, usable_port

# One request, and the most read of its answer.
REQUEST_SECONDS = 10.0
ANSWER_BYTES = 256 * 1024
# The longest address taken from a server, and the most of one's site named in words.
ADDRESS_MOST = 2048
SITE_SAID = 100
LOOK_SECONDS = 0.05
# The names a server on this computer is reached by.
THIS_COMPUTER = ('127.0.0.1', '::1', 'localhost')
FORM, JSON = 'application/x-www-form-urlencoded', 'application/json'


class SignInFailed(ClientError):
    """A sign-in did not come about: the words, for a person, say why, and `code` is which of these it was."""
    HTTP_ONLY, HEADER, BUSY = 'httpOnly', 'header', 'busy'
    LOCKED, NO_KEYRING, PORTS = 'keyringLocked', 'noKeyring', 'ports'
    NOT_SAID, ANOTHER_SERVER, ADDRESS, UNREACHED, NOT_TAKEN = 'notSaid', 'anotherServer', 'address', 'unreached', 'notTaken'
    ISSUER, PKCE, NO_CLIENT, ANOTHER_ISSUER = 'issuer', 'pkce', 'noClient', 'anotherIssuer'
    REFUSED, ANSWER, GIVEN_UP, LATE = 'refused', 'answer', 'givenUp', 'late'

    def __init__(self, message: str, code: str):
        super().__init__(message)
        self.code = code


class Unreached(SignInFailed):
    """A request that could not be made or whose answer could not be read: it may go another time."""

    def __init__(self, site: str, reason: str):
        super().__init__(_('{site} did not answer: {reason}.').format(site=site, reason=reason), self.UNREACHED)


def given_up() -> SignInFailed:
    return SignInFailed(_('The sign-in was given up.'), SignInFailed.GIVEN_UP)


class Stop:
    """A sign-in being given up: what is under way is ended at once (`ending`), and nothing more is begun."""

    def __init__(self):
        self._event = threading.Event()
        self._lock = threading.Lock()
        self._ends: list = []

    def set(self):
        with self._lock:
            self._event.set()
            ends = list(self._ends)
        for end in ends:
            end()

    def is_set(self) -> bool:
        return self._event.is_set()

    def check(self):
        if self._event.is_set():
            raise given_up()

    @contextlib.contextmanager
    def ending(self, end: Callable[[], Any]) -> Iterator[None]:
        """While this lasts, `set` calls `end`; at once when it is set already."""
        with self._lock:
            self._ends.append(end)
            now = self._event.is_set()
        try:
            if now:
                end()
            yield
        finally:
            with self._lock:
                self._ends.remove(end)


@dataclass(frozen=True)
class Place:
    """An address taken apart: `host` as it is connected to, `local` where it may be on this computer, `own` where it
    may be on a private network."""
    secure: bool
    host: str
    port: Optional[int]
    target: str
    local: bool
    own: bool

    @property
    def site(self) -> str:
        return site_of(self.host, self.port)


@dataclass(frozen=True)
class Answer:
    status: int
    body: bytes

    def object(self) -> Optional[dict]:
        """The JSON object the answer holds, or None."""
        try:
            found = json.loads(self.body)
        except (ValueError, RecursionError):
            return None
        return found if isinstance(found, dict) else None


def site_of(host: str, port: Optional[int] = None) -> str:
    """A site as it is named to a person: its host, and its port where the address gives one."""
    host = f'[{host}]' if ':' in host else host
    return CONTROL.sub('?', host)[:SITE_SAID] + (f':{port}' if port else '')


def on_this_computer(url: str) -> bool:
    """Whether a server's address is on this computer by its own words (`THIS_COMPUTER`)."""
    return (urlsplit(url).hostname or '') in THIS_COMPUTER


def _refused(url: str) -> SignInFailed:
    try:
        parts = urlsplit(url) if isinstance(url, str) else urlsplit('')
        site = site_of(parts.hostname or '—')
    except ValueError:
        site = '—'
    return SignInFailed(_('The sign-in names an address Tureen does not use, at {site}: every one must be an HTTPS '
                          'address of a public site.').format(site=site), SignInFailed.ADDRESS)


def place_of(url: Any, local: bool, own: bool = False) -> Place:
    """The parts of an address a server names, `local` where that server is on this computer. SignInFailed for one that
    is not used, whatever it resolves to."""
    if not isinstance(url, str) or len(url) > ADDRESS_MOST or any(c.isspace() for c in url) or CONTROL.search(url) \
            or not url.isascii():
        raise _refused(url)
    try:
        parts = urlsplit(url)
        host = parts.hostname or ''
    except ValueError:
        raise _refused(url) from None
    port = usable_port(url)
    here = local and host in THIS_COMPUTER
    if not host or port is False or '@' in parts.netloc or '#' in url or \
            parts.scheme != 'https' and not (here and parts.scheme == 'http'):
        raise _refused(url)
    return Place(parts.scheme == 'https', host, port or None,
                 (parts.path or '/') + (f'?{parts.query}' if parts.query else ''), here, own)


def _addresses(place: Place, url: str, until: float, stop: Stop) -> list:
    """Where the place is, looked up on a thread of its own, every address judged."""
    from ..tools.web import local_address  # it loads GLib
    found: dict = {}

    def look():
        try:
            found['addresses'] = _lookup(place.host, place.port or (443 if place.secure else 80))
        except (OSError, UnicodeError) as error:
            found['error'] = error
    thread = threading.Thread(target=look, name='TureenMcpSignInLookup', daemon=True)
    thread.start()
    while thread.is_alive() and time.monotonic() < until:
        stop.check()
        thread.join(LOOK_SECONDS)
    if not found:
        raise Unreached(place.site, _('no answer in time'))
    if 'error' in found or not found['addresses']:
        raise Unreached(place.site, _('its name was not found'))
    for *_rest, where in found['addresses']:
        address = str(where[0]).partition('%')[0]
        if place.local:
            if not (address == '::1' or address.startswith('127.')):
                raise _refused(url)
        elif not place.own and local_address(address):
            raise _refused(url)
    return found['addresses']


def check_address(url: Any, local: bool, until: float, stop: Stop) -> Place:
    """An address a server names that the browser is to open, judged as one Tureen asks is, and not asked."""
    place = place_of(url, local)
    _addresses(place, url, min(until, time.monotonic() + REQUEST_SECONDS), stop)
    return place


def _connected(place: Place, found: list, held: _Held, until: float) -> socket.socket:
    failed: Optional[OSError] = None
    for family, kind, protocol, _name, where in found:
        sock = socket.socket(family, kind, protocol)
        try:
            if not held.take(sock):
                raise socket.timeout('ended')
            sock.settimeout(max(0.05, until - time.monotonic()))
            sock.connect(where)
            if place.secure:
                sock = ssl.create_default_context().wrap_socket(sock, server_hostname=place.host)
                if not held.take(sock):
                    raise socket.timeout('ended')
            return sock
        except OSError as error:
            sock.close()
            if held.shut:
                raise
            failed = error
    raise failed or OSError('no address')


def fetch(url: Any, local: bool, until: float, stop: Stop, own: bool = False, form: Optional[dict] = None,
          document: Optional[dict] = None, authorization: Optional[str] = None) -> Answer:
    """GET an address a server names, or POST `form` or a JSON `document` to it: its answer, whatever its status.
    SignInFailed for an address not used, or a sign-in given up; `Unreached` where nothing came, or too much."""
    place = place_of(url, local, own)
    until = min(until, time.monotonic() + REQUEST_SECONDS)
    found = _addresses(place, url, until, stop)
    headers = {'Accept': JSON, 'Connection': 'close'}
    body: Optional[bytes] = None
    if form is not None:
        body, headers['Content-Type'] = urlencode(form).encode('ascii'), FORM
    elif document is not None:
        body, headers['Content-Type'] = json.dumps(document).encode('ascii'), JSON
    if authorization is not None:
        headers['Authorization'] = authorization
    held = _Held(until)
    try:
        with stop.ending(held.shut_now):
            sock = _connected(place, found, held, until)
            kind = http.client.HTTPSConnection if place.secure else http.client.HTTPConnection
            held.connection = kind(place.host, place.port)
            held.connection.sock = sock
            held.connection.request('GET' if body is None else 'POST', place.target, body, headers)
            response = held.connection.getresponse()
            data = _bounded(response, ANSWER_BYTES)
            if held.shut:
                raise socket.timeout('ended')
    except (OSError, http.client.HTTPException, ValueError) as error:
        stop.check()
        late = held.shut or isinstance(error, (socket.timeout, TimeoutError))
        reason = _('no answer in time') if late else (getattr(error, 'reason', None)
                                                      if isinstance(error, ssl.SSLError) else None) \
            or (error.strerror if isinstance(error, OSError) else None) or error.__class__.__name__
        raise Unreached(place.site, str(reason)) from None
    finally:
        held.close()
    if data is None:
        raise Unreached(place.site, _('its answer was too large'))
    return Answer(response.status, data)


__all__ = ['Answer', 'Place', 'SignInFailed', 'Stop', 'Unreached', 'check_address', 'fetch', 'given_up',
           'on_this_computer', 'place_of', 'site_of']
