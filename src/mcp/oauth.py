"""Signing in to an outside MCP server: what is asked of the server and of its sign-in server, and what is made of their
answers (step 16, WP-357), as the MCP specification of 2026-07-28 has it (basic/authorization, OAuth 2.1). Each function
is one exchange, or a judgement on one; which come when, and what is kept, is `sign_in`'s. Headless.

**Who Tureen is** (`CLIENT_ID`): the address of a small file of Tureen's own, `pages/oauth/client.json` in its source,
which a sign-in server reads. It can never change: every sign-in rests on it. The ports of `PORTS` are in that file as
the ways back; one may be added there and here, and none taken away while a release uses it.

**Nothing secret is in an error.** Of a refusal the words name its `error` where RFC 6749 §5.2 has it (`CODES`), and say
"an error" of any other. The `error_description` is a stranger's text: only a sign-in's own failure, which a person
reads, holds it (`described`), cut, with no control character and none of the sign-in's secrets."""
import base64
import hashlib
import re
import secrets
import time
import unicodedata
from dataclasses import dataclass, field
from gettext import gettext as _
from typing import Any, Iterable, Optional
from urllib.parse import quote, urlencode, urlsplit, urlunsplit

from .oauth_http import (Answer, SignInFailed, Stop, Unreached, check_address, fetch, on_this_computer, place_of)
from .oauth_listener import way_back

CLIENT_ID = 'https://jackrabbithanna.github.io/tureen/oauth/client.json'
PORTS = (21837, 21838, 21839)
CLIENT_NAME = 'Tureen'
GRANTS = ('authorization_code', 'refresh_token')
RESOURCE_WELL_KNOWN = '/.well-known/oauth-protected-resource'
SERVER_WELL_KNOWN, OPENID_WELL_KNOWN = '/.well-known/oauth-authorization-server', '/.well-known/openid-configuration'
OFFLINE = 'offline_access'
# RFC 6749 §5.2, the errors of a token endpoint; and those of an authorization endpoint (§4.1.2.1) beside them.
CODES = ('invalid_request', 'invalid_client', 'invalid_grant', 'unauthorized_client', 'unsupported_grant_type',
         'invalid_scope')
ANSWER_CODES = CODES + ('access_denied', 'unsupported_response_type', 'server_error', 'temporarily_unavailable')
DESCRIBED = 200
# A scope (RFC 6749 §3.3), the most taken of a list, and the longest token taken.
SCOPE = re.compile(r'[\x21\x23-\x5b\x5d-\x7e]{1,256}')
SCOPES_MOST = 100
TOKEN = re.compile(r'[\x21-\x7e]{1,65536}')
# How a client proves itself at the token endpoint.
NONE, BASIC, POST = 'none', 'client_secret_basic', 'client_secret_post'
# `WWW-Authenticate`: a scheme or a parameter, whose value is a token or a quoted string.
_PIECE = re.compile(r'\s*(?:,\s*)*([!#$%&\'*+.^_`|~0-9A-Za-z-]+)(?:\s*=\s*(?:"((?:[^"\\]|\\.)*)"|([^\s,"]*)))?')


class Refusal(SignInFailed):
    """The token endpoint, or the registration's, refused a request: `error` its code (one of `CODES`, or None)."""

    def __init__(self, site: str, error: Optional[str], said: str = ''):
        super().__init__(_('{site} refused the sign-in: {error}.').format(site=site, error=said or error or _('an error')),
                         SignInFailed.REFUSED)
        self.error = error


# What a server's refusal asks.

@dataclass(frozen=True)
class Challenge:
    """A `Bearer` challenge of `WWW-Authenticate`: the address of the server's metadata, the scopes and the error it
    names. All of it a stranger's."""
    metadata: Optional[str] = None
    scopes: tuple = ()
    error: Optional[str] = None


def scopes_of(value: Any) -> tuple:
    """Scopes from their one text, or a list of them: each once, none that is not one, `SCOPES_MOST` at most."""
    found = value.split() if isinstance(value, str) else value if isinstance(value, list) else []
    return tuple(dict.fromkeys(each for each in found if isinstance(each, str) and SCOPE.fullmatch(each)))[:SCOPES_MOST]


def challenge_of(header: Optional[str]) -> Challenge:
    """The first `Bearer` challenge of a `WWW-Authenticate`, whose schemes and parameters may be in any order."""
    found: dict = {}
    inside = False
    at = 0
    header = (header or '')[:16 * 1024]
    while True:
        match = _PIECE.match(header, at)
        if match is None or match.end() == at:
            break
        at = match.end()
        name, quoted, plain = match.group(1).lower(), match.group(2), match.group(3)
        if quoted is None and plain is None:  # a scheme
            if inside:
                break
            inside = name == 'bearer'
        elif inside:
            found.setdefault(name, re.sub(r'\\(.)', r'\1', quoted) if quoted is not None else plain)
    return Challenge(found.get('resource_metadata') or None, scopes_of(found.get('scope')), found.get('error'))


# The server's own metadata (RFC 9728).

def canonical(url: str) -> str:
    """A server's address as its tokens are asked for (RFC 8707): scheme and host in lower case, its scheme's own port
    left out, with no user, query or fragment."""
    parts = urlsplit(url)
    host = parts.hostname or ''
    host = f'[{host}]' if ':' in host else host
    port = parts.port
    if port is not None and port != {'http': 80, 'https': 443}.get(parts.scheme):
        host = f'{host}:{port}'
    return urlunsplit((parts.scheme, host, parts.path, '', ''))


def _origin(url: str) -> str:
    parts = urlsplit(canonical(url))
    return f'{parts.scheme}://{parts.netloc}'


@dataclass(frozen=True)
class Resource:
    """What a server says of signing in to it: its own name as it writes it, its sign-in servers, and its scopes."""
    resource: str
    issuers: tuple
    scopes: tuple = ()


def resource_of(url: str, name: str, metadata: Optional[str], until: float, stop: Stop) -> Resource:
    """The metadata of the server at `url`: at `metadata`, the address its refusal named, else at the well-known
    address made of its own, with its path and then without. It is used only where the `resource` it gives is the
    server's own address, or, from the well-known address of the whole site, that site's (RFC 9728 §3.3: what the
    address was made from)."""
    local, origin = on_this_computer(url), _origin(url)
    path = urlsplit(url).path
    whole = origin + RESOURCE_WELL_KNOWN
    made = ([whole + path] if path not in ('', '/') else []) + [whole]
    for where in [metadata] if metadata is not None else made:
        # An address made of the person's own may be on a private network; one only the server names may not.
        answer = fetch(where, local, until, stop, own=where in made)
        found = answer.object() if answer.status == 200 else None
        if found is None:
            continue
        allowed = {canonical(url)} | ({origin} if where == whole else set())
        allowed |= {each + '/' for each in allowed if each == origin} | {origin for each in allowed if each == origin + '/'}
        said = found.get('resource')
        if not isinstance(said, str) or said not in allowed:
            raise SignInFailed(_('The server {name} describes itself under another address than its own, so it was not '
                                 'signed in to.').format(name=name), SignInFailed.ANOTHER_SERVER)
        listed = found.get('authorization_servers')
        issuers = tuple(each for each in listed if isinstance(each, str)) if isinstance(listed, list) else ()
        if issuers:
            return Resource(said, issuers, scopes_of(found.get('scopes_supported')))
    raise SignInFailed(_('The server {name} does not say where to sign in to it.').format(name=name),
                       SignInFailed.NOT_SAID)


# The sign-in server's metadata (RFC 8414, OpenID Connect Discovery).

@dataclass(frozen=True)
class Issuer:
    """A sign-in server by its metadata, held to be its own."""
    issuer: str
    site: str
    authorization: str
    token: str
    registration: Optional[str] = None
    revocation: Optional[str] = None
    methods: Optional[tuple] = None
    documents: bool = False
    promises_iss: bool = False
    scopes: tuple = ()


def _text(value: Any) -> Optional[str]:
    return value if isinstance(value, str) and value else None


def _texts(value: Any) -> tuple:
    return tuple(each for each in value if isinstance(each, str)) if isinstance(value, list) else ()


def issuer_of(issuer: str, local: bool, until: float, stop: Stop) -> Issuer:
    """The metadata of the sign-in server a server names, at its well-known addresses in the specification's order.
    Refused where it is another's (its `issuer` not the very text asked for) or does not promise PKCE with S256."""
    place = place_of(issuer, local)
    parts = urlsplit(issuer)
    origin, path = f'{parts.scheme}://{parts.netloc}', parts.path.rstrip('/')
    places = [origin + SERVER_WELL_KNOWN + path, origin + OPENID_WELL_KNOWN + path]
    if path:
        places.append(origin + path + OPENID_WELL_KNOWN)
    found: Optional[dict] = None
    for where in places:
        answer = fetch(where, local, until, stop)
        found = answer.object() if answer.status == 200 else None
        if found is not None:
            break
    if found is None:
        raise SignInFailed(_('Nothing at {site} says how to sign in there.').format(site=place.site),
                           SignInFailed.NOT_SAID)
    if found.get('issuer') != issuer:
        raise SignInFailed(_('{site} describes itself as another sign-in server, so it was not used.')
                           .format(site=place.site), SignInFailed.ISSUER)
    if 'S256' not in _texts(found.get('code_challenge_methods_supported')):
        raise SignInFailed(_('{site} does not say that it protects a sign-in with PKCE (S256), so it was not used.')
                           .format(site=place.site), SignInFailed.PKCE)
    authorization, token = _text(found.get('authorization_endpoint')), _text(found.get('token_endpoint'))
    if authorization is None or token is None:
        raise _not_taken(place.site)
    listed = found.get('token_endpoint_auth_methods_supported')
    made = Issuer(issuer, place.site, authorization, token, _text(found.get('registration_endpoint')),
                  _text(found.get('revocation_endpoint')), _texts(listed) if isinstance(listed, list) else None,
                  found.get('client_id_metadata_document_supported') is True,
                  found.get('authorization_response_iss_parameter_supported') is True,
                  scopes_of(found.get('scopes_supported')))
    place_of(made.token, local)  # refused now, not once somebody has signed in
    check_address(made.authorization, local, until, stop)
    return made


def _not_taken(site: str) -> SignInFailed:
    return SignInFailed(_('{site} gave an answer Tureen does not take.').format(site=site), SignInFailed.NOT_TAKEN)


# Who Tureen is there.

@dataclass(frozen=True)
class Client:
    """Tureen as a sign-in server knows it: its id, how it proves itself, and the secret it does so with."""
    id: str
    method: str = NONE
    secret: Optional[str] = field(default=None, repr=False)

    def proof(self) -> tuple:
        """(what a form to the token endpoint holds of it, its `Authorization` or None)."""
        if self.method == BASIC and self.secret is not None:
            pair = f'{quote(self.id, safe="")}:{quote(self.secret, safe="")}'
            return {}, 'Basic ' + base64.b64encode(pair.encode('ascii')).decode('ascii')
        if self.method == POST and self.secret is not None:
            return {'client_id': self.id, 'client_secret': self.secret}, None
        return {'client_id': self.id}, None


def secret_method(methods: Optional[tuple]) -> str:
    """How a secret is given where nothing else says: as the sign-in server lists, `BASIC` where it lists none (RFC
    8414's default)."""
    return POST if methods is not None and BASIC not in methods and POST in methods else BASIC


def register(server: Issuer, ports: tuple, local: bool, until: float, stop: Stop) -> tuple:
    """Register Tureen with a sign-in server (RFC 7591): (the client, when its secret ends or None). SignInFailed in
    words where it is refused."""
    assert server.registration is not None
    asked = NONE if server.methods is not None and NONE in server.methods else secret_method(server.methods)
    answer = fetch(server.registration, local, until, stop, document={
        'client_name': CLIENT_NAME, 'redirect_uris': [way_back(port) for port in ports], 'grant_types': list(GRANTS),
        'response_types': ['code'], 'token_endpoint_auth_method': asked, 'application_type': 'native'})
    found = answer.object() or {}
    if answer.status not in (200, 201):
        raise SignInFailed(_('{site} refused to register Tureen: {error}.').format(
            site=server.site, error=described(found, CODES + ('invalid_redirect_uri', 'invalid_client_metadata'))),
            SignInFailed.REFUSED)
    given, secret = _text(found.get('client_id')), _text(found.get('client_secret'))
    method = found.get('token_endpoint_auth_method')
    if method is None:
        method = secret_method(server.methods) if secret is not None else NONE
    if given is None or method not in (NONE, BASIC, POST) or method != NONE and secret is None:
        raise _not_taken(server.site)
    ends = found.get('client_secret_expires_at')
    return (Client(given, method, secret if method != NONE else None),
            ends if isinstance(ends, (int, float)) and not isinstance(ends, bool) and ends > 0 else None)


# The browser's part.

@dataclass(frozen=True)
class Asked:
    """What one sign-in asked the browser for, by which its answer is judged."""
    address: str = field(repr=False)
    state: str = field(repr=False)
    verifier: str = field(repr=False)
    way_back: str
    scopes: tuple


def pkce() -> tuple[str, str]:
    """A fresh verifier and its S256 challenge."""
    verifier = secrets.token_urlsafe(48)
    digest = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode('ascii')).digest()).rstrip(b'=').decode('ascii')
    return verifier, digest


def ask(server: Issuer, client: Client, resource: str, scopes: Iterable[str], port: int) -> Asked:
    """The address the browser opens, with a new `state` and a new verifier (PKCE, S256)."""
    state = secrets.token_urlsafe(32)
    verifier, digest = pkce()
    scopes = tuple(scopes)
    query = {'response_type': 'code', 'client_id': client.id, 'redirect_uri': way_back(port), 'state': state,
             'code_challenge': digest, 'code_challenge_method': 'S256', 'resource': resource}
    if scopes:
        query['scope'] = ' '.join(scopes)
    joined = '&' if urlsplit(server.authorization).query else '?'
    return Asked(server.authorization.rstrip('?') + joined + urlencode(query), state, verifier, way_back(port), scopes)


def is_answer(asked: Asked, fields: dict) -> bool:
    """Whether an answer is this sign-in's, by its one `state`."""
    given = fields.get('state') or []
    return len(given) == 1 and secrets.compare_digest(given[0].encode('utf-8', 'surrogatepass'), asked.state.encode())


def code_of(server: Issuer, asked: Asked, fields: dict) -> str:
    """The code of an answer with this sign-in's `state`. SignInFailed where it is not from the sign-in server asked
    (RFC 9207: its `iss` compared as text, and there where the server promises one), saying nothing else of it; and
    where that server refused, in its words."""
    given = fields.get('iss') or []
    if given and given != [server.issuer] or not given and server.promises_iss:
        raise SignInFailed(_('The answer in the browser did not come from {site}, so the sign-in was ended.')
                           .format(site=server.site), SignInFailed.ANSWER)
    codes = fields.get('code') or []
    if fields.get('error'):
        said = {name: (fields.get(name) or [''])[0] for name in ('error', 'error_description')}
        raise SignInFailed(_('{site} refused the sign-in: {error}.').format(
            site=server.site, error=described(said, ANSWER_CODES, (asked.state, asked.verifier, *codes))),
            SignInFailed.REFUSED)
    if len(codes) != 1 or not codes[0]:
        raise _not_taken(server.site)
    return codes[0]


def described(found: dict, codes: tuple, hidden: Iterable[Optional[str]] = ()) -> str:
    """A refusal for a person: its error's name, and what it says of it, cut to `DESCRIBED`, no control character in
    it and none of `hidden`."""
    error, said = found.get('error'), found.get('error_description')
    made = error if isinstance(error, str) and error in codes else _('an error')
    if isinstance(said, str):
        for each in hidden:
            if each:
                said = said.replace(each, '…')
        said = ' '.join(''.join(c if unicodedata.category(c)[0] != 'C' else ' ' for c in said).split())[:DESCRIBED]
        if said:
            return f'{made}: {said.rstrip(".")}'
    return made


# The token endpoint.

@dataclass(frozen=True)
class Tokens:
    access: str = field(repr=False)
    refresh: Optional[str] = field(repr=False)
    ends: Optional[float]  # by the clock, or None where nothing was said
    scopes: Optional[tuple]  # None: those asked for


def _tokens(site: str, answer: Answer, hidden: tuple) -> Tokens:
    found = answer.object()
    if answer.status != 200:
        found = found or {}
        error = next((code for code in CODES if code == found.get('error')), None)
        if error is None and answer.status not in (400, 401):
            raise Unreached(site, f'HTTP {answer.status}')
        raise Refusal(site, error, described(found, CODES, hidden))
    access = (found or {}).get('access_token')
    kind = (found or {}).get('token_type')
    if found is None or not isinstance(access, str) or not TOKEN.fullmatch(access) or \
            not isinstance(kind, str) or kind.lower() != 'bearer':
        raise _not_taken(site)
    seconds = found.get('expires_in')
    if isinstance(seconds, str) and seconds.isdigit() and len(seconds) < 12:
        seconds = int(seconds)
    ends = None
    if isinstance(seconds, (int, float)) and not isinstance(seconds, bool) and abs(seconds) < 10 ** 10:
        ends = time.time() + seconds
    given = found.get('scope')
    return Tokens(access, _text(found.get('refresh_token')), ends, scopes_of(given) if isinstance(given, str) else None)


def exchange(server: Issuer, client: Client, resource: str, asked: Asked, code: str, local: bool, until: float,
             stop: Stop) -> Tokens:
    """The code of a sign-in for its tokens."""
    form, authorization = client.proof()
    form.update({'grant_type': 'authorization_code', 'code': code, 'redirect_uri': asked.way_back,
                 'code_verifier': asked.verifier, 'resource': resource})
    answer = fetch(server.token, local, until, stop, form=form, authorization=authorization)
    return _tokens(server.site, answer, (code, asked.verifier, asked.state, client.secret))


def renew(site: str, endpoint: str, client: Client, resource: str, refresh: str, local: bool, until: float,
          stop: Stop) -> Tokens:
    """New tokens for a refresh token."""
    form, authorization = client.proof()
    form.update({'grant_type': 'refresh_token', 'refresh_token': refresh, 'resource': resource})
    answer = fetch(endpoint, local, until, stop, form=form, authorization=authorization)
    return _tokens(site, answer, (refresh, client.secret))


def revoke(endpoint: str, client: Client, token: str, kind: str, local: bool, until: float, stop: Stop) -> bool:
    """Take a token back at the sign-in server (RFC 7009); whether it says so."""
    form, authorization = client.proof()
    form.update({'token': token, 'token_type_hint': kind})
    return fetch(endpoint, local, until, stop, form=form, authorization=authorization).status == 200
