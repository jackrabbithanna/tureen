"""The ChatGPT public client, token exchange and OpenID identity checks (WP-385). No account storage."""
import re
import time
from dataclasses import dataclass
from datetime import datetime
from typing import Any
from urllib.parse import urlencode

import jwt

from .mcp.oauth import SCOPE, SCOPES_MOST, TOKEN
from .mcp.oauth_http import Answer, SignInFailed, Stop, fetch, place_of

ISSUER = 'https://auth.openai.com'
DISCOVERY = ISSUER + '/.well-known/openid-configuration'
AUTHORIZE = ISSUER + '/api/accounts/authorize'
TOKEN_URL = ISSUER + '/api/accounts/oauth/token'
RESOURCE = 'https://api.openai.com/v1'
DYNAMIC = 'dynamic_agent_client'
PLAN = 'chatgpt.tokens.use.direct'
SCOPES = 'openid profile email offline_access resource.invoke ' + PLAN
UNUSABLE = ('invalid_grant', 'invalid_refresh_token', 'token_expired', 'refresh_token_expired',
            'refresh_token_invalidated', 'refresh_token_reused')


class Failed(Exception):
    """Only a local code crosses the boundary, never a server's words or the contents of a token."""

    def __init__(self, code: str):
        self.code = code
        super().__init__(code)


@dataclass(frozen=True, repr=False)
class Tokens:
    id_token: str
    access_token: str
    refresh_token: str
    scopes: tuple[str, ...]
    received_at: float
    expires_in: int
    earliest_refresh_at: float | None

    @property
    def plan(self) -> bool:
        return PLAN in self.scopes


@dataclass(frozen=True, repr=False)
class Verified:
    issuer: str
    subject: str
    client_id: str
    tokens: Tokens


def issued(value: Any) -> bool:
    return isinstance(value, str) and value != DYNAMIC and bool(re.fullmatch(r'[!-~]{1,512}', value))


def address(host_id: str, redirect: str, state: str, nonce: str, challenge: str, client_id: str, consent: bool) -> str:
    fields = dict(response_type='code', client_id=client_id or DYNAMIC, redirect_uri=redirect,
                  ext_agent_host_id=host_id, state=state, nonce=nonce, code_challenge=challenge,
                  code_challenge_method='S256', resource=RESOURCE, scope=SCOPES)
    if not client_id:
        fields['agent_name_hint'] = 'Tureen'
    if consent:
        fields['prompt'] = 'consent'
    return AUTHORIZE + '?' + urlencode(fields)


def _answer(url: str, until: float, stop: Stop, form: dict | None) -> Answer:
    """Only the pinned issuer can be asked, including addresses learned from discovery."""
    if stop.is_set():
        raise Failed('cancelled')
    if time.monotonic() >= until:
        raise Failed('timeout')
    if not isinstance(url, str) or not url.startswith(ISSUER + '/'):
        raise Failed('issuer')
    try:
        place_of(url, False)
        answer = fetch(url, False, until, stop, form=form)
    except SignInFailed:
        raise Failed('cancelled' if stop.is_set() else 'unreached') from None
    if answer.status == 429 or 500 <= answer.status <= 599:
        raise Failed('unreached')
    return answer


def request(url: str, until: float, stop: Stop, form: dict | None = None) -> dict:
    answer = _answer(url, until, stop, form)
    body = answer.object()
    if answer.status == 200 and body is not None and 'error' not in body:
        return body
    if form and body and answer.status in (400, 401):
        error = body.get('error')
        code = error.get('code') if isinstance(error, dict) else error
        if code == 'invalid_client':
            raise Failed('invalidClient')
        if code in UNUSABLE:
            raise Failed('invalidGrant')
    raise Failed('answer')


def discovery(until: float, stop: Stop) -> dict:
    metadata = request(DISCOVERY, until, stop)
    if metadata.get('issuer') != ISSUER:
        raise Failed('issuer')
    return metadata


def renew(client_id: str, old: Tokens, stop: Stop) -> Tokens:
    """Refresh never changes the verified identity. A successful rotation must supply both new tokens."""
    form = dict(grant_type='refresh_token', client_id=client_id, refresh_token=old.refresh_token, resource=RESOURCE)
    body = request(TOKEN_URL, time.monotonic() + 10, stop, form)
    body['id_token'] = old.id_token
    try:
        found = tokens(body)
        if found.refresh_token and found.refresh_token != old.refresh_token:
            return found
    except Failed:
        pass
    raise Failed('reconnect')


def revoke(client_id: str, refresh: str, stop: Stop) -> bool:
    """Revocation can succeed with an empty body. Retry temporary failures only, within one deadline."""
    until = time.monotonic() + 20
    form = dict(client_id=client_id, token=refresh, token_type_hint='refresh_token')
    for delay in (0, .2, .5):
        if stop.is_set() or time.monotonic() + delay >= until:
            break
        if delay:
            time.sleep(delay)
        try:
            url = discovery(until, stop).get('revocation_endpoint', '')
            return _answer(url, until, stop, form).status == 200
        except Failed as error:
            if error.code != 'unreached':
                break
    return False


def _earliest(value: Any) -> float | None:
    if value is None:
        return None
    if isinstance(value, str) and len(value) <= 64:
        try:
            date = datetime.fromisoformat(value)
            if date.tzinfo is not None:
                value = date.timestamp()
        except (ValueError, OverflowError, OSError):
            pass
    if type(value) in (float, int) and 0 <= value < 253402300800:
        return float(value)
    raise Failed('answer')


def tokens(body: dict) -> Tokens:
    received = time.time()
    access, identity, refresh = (body.get(name, '') for name in ('access_token', 'id_token', 'refresh_token'))
    kind, scope, expires = body.get('token_type'), body.get('scope', ''), body.get('expires_in')
    if not isinstance(kind, str) or kind.lower() != 'bearer' or not isinstance(scope, str) or \
            type(expires) is not int or not 0 < expires <= 2**31 - 1:
        raise Failed('answer')
    scopes = tuple(scope.split(' ', SCOPES_MOST)) if scope else ()
    if len(scopes) > SCOPES_MOST or any(not SCOPE.fullmatch(item) for item in scopes):
        raise Failed('answer')
    need_refresh = 'offline_access' in scopes or 'refresh_token' in body
    for value in (identity, access, refresh) if need_refresh else (identity, access):
        if not isinstance(value, str) or not TOKEN.fullmatch(value):
            raise Failed('answer')
    return Tokens(identity, access, refresh, scopes, received, expires, _earliest(body.get('earliest_refresh_at')))


def _key(token: str, until: float, stop: Stop) -> jwt.PyJWK:
    """Read current keys at every sign-in. Only the key id comes from the token."""
    header = jwt.get_unverified_header(token)
    kid = header.get('kid')
    if header.get('alg') != 'RS256' or not isinstance(kid, str) or not 0 < len(kid) <= 256:
        raise Failed('identity')
    url = discovery(until, stop).get('jwks_uri', '')
    keys = request(url, until, stop).get('keys')
    if not isinstance(keys, list) or len(keys) > 128:
        raise Failed('identity')
    key, = [item for item in keys if isinstance(item, dict) and item.get('kid') == kid]
    if key.get('use', 'sig') != 'sig' or key.get('alg', 'RS256') != 'RS256' or key.get('kty') != 'RSA' or \
            key.get('key_ops', ['verify']) != ['verify'] or 'd' in key:
        raise Failed('identity')
    n, e = key['n'], key['e']
    if not re.fullmatch('[A-Za-z0-9_-]{1,1366}', n) or not re.fullmatch('[A-Za-z0-9_-]{1,8}', e):
        raise Failed('identity')
    return jwt.PyJWK.from_dict({'kty': 'RSA', 'n': n, 'e': e}, algorithm='RS256')


def exchange(code: str, client_id: str, redirect: str, verifier: str, nonce: str, subject: str,
             until: float, stop: Stop) -> Verified:
    if not issued(client_id):
        raise Failed('client')
    form = dict(grant_type='authorization_code', code=code, client_id=client_id, redirect_uri=redirect,
                code_verifier=verifier, resource=RESOURCE)
    found = tokens(request(TOKEN_URL, until, stop, form))
    try:
        key = _key(found.id_token, until, stop)
        claims = jwt.decode(found.id_token, key, algorithms=['RS256'], issuer=ISSUER, audience=client_id,
                            options={'require': ['iss', 'sub', 'aud', 'exp', 'nonce'], 'enforce_minimum_key_length': True})
        sub = claims['sub']
        if not re.fullmatch('[!-~]{1,255}', sub) or claims['nonce'] != nonce or \
                claims.get('azp', client_id) != client_id or claims['aud'] not in (client_id, [client_id]) or \
                type(claims['exp']) is not int:
            raise Failed('identity')
    except (jwt.PyJWTError, ValueError, TypeError, KeyError, OverflowError, RecursionError):
        raise Failed('identity') from None
    if subject and subject != sub:
        raise Failed('differentAccount')
    if time.time() >= found.received_at + found.expires_in:
        raise Failed('expired')
    return Verified(ISSUER, sub, client_id, found)
