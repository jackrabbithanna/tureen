"""Signing in to an outside MCP server (WP-357; `mcp.oauth`, `mcp.oauth_http`, `mcp.oauth_listener`, `mcp.sign_in`, and the
token in `mcp.client_http`): the whole flow against a scripted server (`test_mcp_client_http.Harness`) and a scripted
sign-in server (`Signing`), both on 127.0.0.1, with a stand-in for the browser and the keyring in memory. Without GTK.

Every server ends at its test's end or at its life; the ports of the way back are free ones, never Tureen's own."""
import base64
import contextlib
import hashlib
import http.server
import json
import logging
import shutil
import tempfile
import threading
import time
import unittest
import urllib.error
import urllib.request
from pathlib import Path
from unittest.mock import patch
from urllib.parse import parse_qs, urlencode, urlsplit

from src import credentials, mcp_servers
from src.mcp import client, oauth, oauth_http, oauth_listener, sign_in
from src.mcp.oauth_http import SignInFailed, Stop
from host_kit import MemoryKeys
from test_mcp_client_http import LIFE, Harness, free_port
from test_mcp_servers import ServerCase

ROOT = Path(__file__).resolve().parents[1]
DOCUMENT = 'https://client.example/tureen.json'
WAIT = 20.0
OPENER = urllib.request.build_opener(urllib.request.ProxyHandler({}))


def open_page(address: str) -> str:
    """The browser: an address opened, redirects followed; the page's text."""
    try:
        with OPENER.open(address, timeout=WAIT) as page:
            return page.read().decode()
    except urllib.error.HTTPError as error:
        with error:
            return error.read().decode()


class Signing:
    """A sign-in server on 127.0.0.1. `metadata` is what it says of itself; `answer` changes the browser's answer (a
    member None is left out), `token` the token endpoint's: a dict put over the usual one, or (status, dict). Every
    request is in `seen`: (verb, path, headers, form or document)."""

    def __init__(self):
        self.seen: list = []
        self.answer: dict = {}
        self.token = {}
        self.registered: dict = {'client_id': 'registered-1'}
        self.scope = ''
        self.issued: list = []
        self.slow = 0.0
        self.hold = None  # an event a renewal's answer waits for
        owner = self

        class Handler(http.server.BaseHTTPRequestHandler):
            def log_message(self, format, *args):
                pass

            def reply(self, status, body, headers=()):
                data = json.dumps(body).encode()
                self.send_response(status)
                for name, value in headers:
                    self.send_header(name, value)
                self.send_header('Content-Type', 'application/json')
                self.send_header('Content-Length', str(len(data)))
                self.end_headers()
                self.wfile.write(data)

            def do_GET(self):
                parts = urlsplit(self.path)
                owner.seen.append(('GET', parts.path, dict(self.headers), dict(parse_qs(parts.query))))
                if parts.path == '/authorize':
                    query = {name: value[0] for name, value in parse_qs(parts.query).items()}
                    owner.scope = query.get('scope', '')
                    answer = dict({'code': f'code-{len(owner.seen)}', 'state': query['state'], 'iss': owner.url},
                                  **owner.answer)
                    answer = {name: value for name, value in answer.items() if value is not None}
                    self.reply(302, {}, (('Location', f'{query["redirect_uri"]}?{urlencode(answer)}'),))
                elif parts.path in owner.places:
                    self.reply(200, owner.metadata)
                else:
                    self.reply(404, {})

            def do_POST(self):
                data = self.rfile.read(int(self.headers.get('Content-Length', '0'))).decode()
                form = json.loads(data) if self.path == '/register' else \
                    {name: value[0] for name, value in parse_qs(data).items()}
                owner.seen.append(('POST', self.path, dict(self.headers), form))
                if self.path == '/register':
                    self.reply(201, owner.registered)
                elif self.path == '/token':
                    time.sleep(owner.slow)
                    if owner.hold is not None and form['grant_type'] == 'refresh_token':
                        owner.hold.wait(WAIT)
                    number = len(owner.issued) + 1
                    made = {'access_token': f'access-{number}', 'token_type': 'Bearer', 'expires_in': 3600,
                            'refresh_token': f'refresh-{number}', 'scope': owner.scope}
                    status, change = owner.token if isinstance(owner.token, tuple) else (200, owner.token)
                    if status == 200:
                        made = {name: value for name, value in dict(made, **change).items() if value is not None}
                        owner.issued.append(made['access_token'])
                    self.reply(status, made if status == 200 else change)
                else:
                    self.reply(200, {})

        self.server = http.server.ThreadingHTTPServer(('127.0.0.1', 0), Handler)
        self.server.daemon_threads = True
        self.url = f'http://127.0.0.1:{self.server.server_address[1]}'
        self.places = ['/.well-known/oauth-authorization-server']
        self.metadata = {'issuer': self.url, 'authorization_endpoint': f'{self.url}/authorize',
                         'token_endpoint': f'{self.url}/token', 'registration_endpoint': f'{self.url}/register',
                         'revocation_endpoint': f'{self.url}/revoke', 'code_challenge_methods_supported': ['S256'],
                         'client_id_metadata_document_supported': True,
                         'token_endpoint_auth_methods_supported': ['none', 'client_secret_basic', 'client_secret_post']}
        self.thread = threading.Thread(target=self.server.serve_forever, kwargs={'poll_interval': 0.02}, daemon=True)
        self.thread.start()
        self.timer = threading.Timer(LIFE, self.server.shutdown)
        self.timer.daemon = True
        self.timer.start()

    def stop(self):
        self.timer.cancel()
        self.server.shutdown()
        self.server.server_close()

    def of(self, path: str) -> list:
        """What each request to a path held."""
        return [held for _verb, found, _headers, held in self.seen if found == path]

    def paths(self) -> list:
        return [found for _verb, found, _headers, _held in self.seen]


class Case(unittest.TestCase):
    """A server that takes the sign-in server's tokens alone, and a daemon's holder of connections."""
    form = 'second'

    def setUp(self):
        self.folder = tempfile.mkdtemp(prefix='tmsi')
        self.addCleanup(shutil.rmtree, self.folder, True)
        self.signing = Signing()
        self.addCleanup(self.signing.stop)
        self.good = None  # the tokens taken; None: any issued
        self.more = None  # the scope a call is refused for (403)
        self.challenge = ''  # added to the 401's
        self.prm_places = ['/.well-known/oauth-protected-resource/mcp']
        self.named = True  # whether the 401 names the metadata's address
        self.harness = Harness({'form': self.form, 'tools': [{'name': 'look', 'inputSchema': {'type': 'object'}}],
                                'guard': self.guard})
        self.addCleanup(self.harness.stop)
        self.prm = {'resource': self.harness.url, 'authorization_servers': [self.signing.url]}
        self.prm_seen: list = []
        self.keys = MemoryKeys()
        self.kept: list = []
        self.ports = (free_port(), free_port(), free_port())
        self.row = {'id': 'server-1', 'name': 'tracker', 'transport': 'http', 'url': self.harness.url, 'headers': {}}
        self.servers = self.opened()

    def opened(self, **options) -> client.Servers:
        options = dict({'client_id': DOCUMENT, 'ports': self.ports, 'wait_seconds': WAIT}, **options)
        made = client.Servers(self.folder, self.keys, '0.0-test', start_seconds=lambda: 10.0,
                              signed=lambda *kept: self.kept.append(kept), sign_in=options)
        self.addCleanup(made.end_all)
        return made

    def guard(self, handler) -> bool:
        if handler.path.startswith('/.well-known/'):
            self.prm_seen.append((handler.path, dict(handler.headers)))
            handler.reply(200, self.prm) if handler.path in self.prm_places else handler.reply(404, {})
            return False
        given = (handler.headers.get('Authorization') or '').removeprefix('Bearer ')
        if given not in (self.signing.issued if self.good is None else self.good):
            where = f'resource_metadata="http://127.0.0.1:{self.harness.port}{self.prm_places[0]}"' if self.named else ''
            handler.reply(401, {'said': given}, (('WWW-Authenticate', f'Bearer {where}{self.challenge}'),))
            return False
        if self.more is not None and self.more not in self.signing.scope.split():
            handler.reply(403, {}, (('WWW-Authenticate', f'Bearer error="insufficient_scope", scope="{self.more}"'),))
            return False
        return True

    # What a person and a run do.

    def sign(self, browse=open_page, servers=None, row=None) -> sign_in.SignIn:
        servers, row = servers or self.servers, row or self.row
        made = servers.sign_ins.start(row, browse)
        self.assertTrue(made.wait(WAIT))
        return made

    def fails(self, code: str, browse=open_page, servers=None, row=None) -> str:
        with self.assertRaises(SignInFailed) as raised:
            self.sign(browse, servers, row)
        self.assertEqual(raised.exception.code, code, str(raised.exception))
        return str(raised.exception)

    def tools(self, row=None) -> list:
        connection = self.servers.connection(row or self.row)
        connection._fresh_until = 0.0  # a list kept is no request
        return list(connection.tools(WAIT))

    def record(self) -> dict:
        return json.loads(self.keys.server_secrets[('server-1', 'signIn', 'tokens')])

    def change_record(self, **changes):
        """The tokens' record changed as time changes it: in the keyring and in what is held in memory."""
        entry = self.servers.sign_ins._entry(self.row)
        with entry.lock:
            entry.record = dict(entry.record, **changes)

    def state(self) -> dict:
        return self.servers.sign_ins.state(self.row)

    def asked(self) -> dict:
        """The last authorization request."""
        return {name: value[0] for name, value in self.signing.of('/authorize')[-1].items()}


class FlowTests(Case):
    def test_a_server_that_asks_is_signed_in_to_and_its_tools_are_listed(self):
        with self.assertRaises(client.SignInNeeded) as raised:
            self.tools()
        self.assertEqual(str(raised.exception), 'The server tracker asks you to sign in. Sign in to it in '
                                                'Preferences, under MCP Servers.')
        self.assertEqual(self.signing.seen, [])  # nothing but a person's word starts one
        self.assertEqual(self.state(), {'state': 'signedOut', 'waiting': False})
        pages = []
        made = self.sign(lambda address: pages.append(open_page(address)))
        self.assertIn(oauth_listener.words(oauth_listener.DONE), pages[0])
        self.assertNotIn('<script', pages[0])
        self.assertNotIn(self.asked()['state'], pages[0])
        self.assertEqual(self.tools(), ['look'])
        self.assertEqual(self.state(), {'state': 'signedIn', 'site': made.site, 'waiting': False})
        asked, [form] = self.asked(), self.signing.of('/token')
        self.assertEqual((asked['client_id'], asked['response_type'], asked['code_challenge_method'], asked['resource']),
                         (DOCUMENT, 'code', 'S256', self.harness.url))
        self.assertEqual(asked['redirect_uri'], f'http://127.0.0.1:{self.ports[0]}/callback')
        self.assertEqual(asked['code_challenge'], base64.urlsafe_b64encode(
            hashlib.sha256(form['code_verifier'].encode()).digest()).rstrip(b'=').decode())
        self.assertGreaterEqual(len(form['code_verifier']), 43)
        self.assertEqual((form['grant_type'], form['resource'], form['redirect_uri'], form['client_id']),
                         ('authorization_code', self.harness.url, asked['redirect_uri'], DOCUMENT))
        self.assertNotIn('/register', self.signing.paths())
        self.assertEqual({key[1:] for key in self.keys.server_secrets}, {('signIn', 'tokens')})
        self.assertEqual([kept[:2] for kept in self.kept], [('server-1', self.harness.url)] * len(self.kept))
        self.assertEqual(self.kept[-1][2]['state'], 'signedIn')
        # Another daemon, with the row as kept: signed in still, from the keyring.
        self.servers.end_all()
        self.servers, self.row = self.opened(), dict(self.row, sign_in=self.kept[-1][2])
        self.assertEqual(self.tools(), ['look'])
        self.assertEqual(len(self.signing.of('/token')), 1)

    def test_state_and_verifier_are_new_each_time(self):
        for _time in range(2):
            self.sign()
        asked = self.signing.of('/authorize')
        self.assertNotEqual(asked[0]['state'], asked[1]['state'])
        self.assertNotEqual(asked[0]['code_challenge'], asked[1]['code_challenge'])

    def test_a_server_not_asked_before_is_asked_first(self):
        self.challenge = ', scope="files:read"'
        self.sign()
        self.assertEqual(self.asked()['scope'], 'files:read')
        self.assertEqual(list(Path(self.folder).rglob('*.ask*')), [])

    def test_a_first_sign_in_sends_the_servers_other_secret_header_too(self):
        """Its challenge alone names the metadata and the scopes, and it comes only to a request with the header."""
        self.row['headers'] = {'X-Key': {'secret': True}}
        self.keys.save_server_secret('server-1', 'headers', 'X-Key', 'the-key')
        self.prm_places, self.challenge = ['/.well-known/elsewhere'], ', scope="files:read"'

        def guard(handler):
            if handler.path == '/mcp' and handler.headers.get('X-Key') != 'the-key':
                handler.reply(400, {})
                return False
            return self.guard(handler)
        self.harness.options['guard'] = guard
        self.sign()
        self.assertEqual(self.asked()['scope'], 'files:read')
        self.assertEqual(self.tools(), ['look'])

    def test_a_server_that_sets_its_own_token_is_never_signed_in_to(self):
        row = dict(self.row, headers={'Authorization': 'Bearer mine'})
        self.assertIn('remove that header first', self.fails(SignInFailed.HEADER, row=row))
        with self.assertRaises(client.StartFailed):
            self.tools(row)
        self.assertEqual({headers.get('Authorization') for _verb, headers, _body in self.harness.posts}, {'Bearer mine'})
        self.assertIsNone(self.servers.sign_ins.signer(row))
        self.assertEqual(self.fails(SignInFailed.HTTP_ONLY, row={'id': 'x', 'name': 'x', 'transport': 'stdio'}),
                         'Only a server reached over HTTP can be signed in to.')

    def test_a_server_that_asks_nothing_is_sent_no_token_and_the_keyring_is_not_asked(self):
        self.good = ['']
        self.keys.unavailable = True
        self.assertEqual(self.tools(), ['look'])
        self.assertNotIn('Authorization', {name for _verb, headers, _body in self.harness.posts for name in headers})
        self.assertEqual((self.kept, self.state()['state']), ([], None))


class DiscoveryTests(Case):
    def test_the_metadata_is_found_by_the_challenge_the_path_or_the_root(self):
        for named, places, resource, seen in (
                (True, ['/.well-known/elsewhere'], self.harness.url, ['/.well-known/elsewhere']),
                (False, ['/.well-known/oauth-protected-resource/mcp'], self.harness.url,
                 ['/.well-known/oauth-protected-resource/mcp']),
                (False, ['/.well-known/oauth-protected-resource'], self.harness.url.removesuffix('/mcp'),
                 ['/.well-known/oauth-protected-resource/mcp', '/.well-known/oauth-protected-resource'])):
            with self.subTest(named=named, places=places):
                self.named, self.prm_places, self.prm['resource'] = named, places, resource
                self.prm_seen.clear()
                servers = self.opened()
                self.sign(servers=servers)
                self.assertEqual([path for path, _headers in self.prm_seen], seen)
                self.assertEqual(self.asked()['resource'], resource)
                for _path, headers in self.prm_seen:
                    self.assertFalse({'Authorization', 'Cookie'} & set(headers))

    def test_the_sign_in_servers_metadata_is_found_at_each_address_of_the_specification(self):
        issuer = f'{self.signing.url}/tenant1'
        self.signing.metadata['issuer'] = self.prm['authorization_servers'][0] = issuer
        self.signing.answer = {'iss': issuer}
        tried = ['/.well-known/oauth-authorization-server/tenant1', '/.well-known/openid-configuration/tenant1',
                 '/tenant1/.well-known/openid-configuration']
        for number, place in enumerate(tried):
            with self.subTest(place=place):
                self.signing.places = [place]
                self.signing.seen.clear()
                self.sign()
                self.assertEqual(self.signing.paths()[:number + 1], tried[:number + 1])

    def test_what_is_another_servers_is_refused_before_anything_is_opened(self):
        opened: list = []
        changes = ((self.prm, 'resource', 'https://other.example/mcp', SignInFailed.ANOTHER_SERVER),
                   (self.prm, 'authorization_servers', [], SignInFailed.NOT_SAID),
                   (self.signing.metadata, 'issuer', self.signing.url + '/', SignInFailed.ISSUER),
                   (self.signing.metadata, 'code_challenge_methods_supported', ['plain'], SignInFailed.PKCE),
                   (self.signing.metadata, 'code_challenge_methods_supported', None, SignInFailed.PKCE),
                   (self.signing.metadata, 'token_endpoint', 'http://token.example/token', SignInFailed.ADDRESS),
                   (self.signing.metadata, 'authorization_endpoint', 'javascript:alert(1)', SignInFailed.ADDRESS),
                   (self.signing.metadata, 'authorization_endpoint', None, SignInFailed.NOT_TAKEN))
        for held, name, value, code in changes:
            with self.subTest(name=name, value=value):
                before = held[name]
                held[name] = value
                self.fails(code, opened.append)
                held[name] = before
        places, self.signing.places = self.signing.places, []
        self.fails(SignInFailed.NOT_SAID, opened.append)
        self.signing.places = places
        self.assertEqual(opened, [])
        self.assertNotIn('/token', self.signing.paths())
        self.sign()  # and one after them is not held up

    def test_only_https_to_a_public_address_but_for_a_server_of_this_computer(self):
        for url in ('http://signing.example/x', 'https://127.0.0.1/x', 'https://10.0.0.7/x', 'https://[::1]/x',
                    'https://169.254.169.254/x', 'https://user:pass@signing.example/x', 'file:///etc/passwd', 'https:///x'):
            with self.subTest(url=url), patch.object(oauth_http, '_Held', side_effect=AssertionError('sent')):
                with self.assertRaises(SignInFailed) as raised:
                    oauth_http.fetch(url, False, time.monotonic() + 5, Stop())
                self.assertEqual(raised.exception.code, SignInFailed.ADDRESS)
                self.assertNotIn('pass', str(raised.exception))
        self.assertTrue(all(map(oauth_http.on_this_computer, ('http://127.0.0.1:1/x', 'http://localhost/', 'http://[::1]/'))))
        self.assertFalse(oauth_http.on_this_computer('https://127.0.0.1.example/'))
        # A name that leads to this computer, named by a server elsewhere.
        with patch.object(oauth_http, '_lookup', return_value=[(2, 1, 6, '', ('127.0.0.1', 443))]):
            with self.assertRaises(SignInFailed):
                oauth_http.fetch('https://signing.example/x', False, time.monotonic() + 5, Stop())

    def test_a_redirect_is_not_followed_and_a_long_answer_is_not_read(self):
        self.signing.metadata['padding'] = 'x' * oauth_http.ANSWER_BYTES
        self.assertIn('too large', self.fails(SignInFailed.UNREACHED))

    def test_a_challenge_is_read_among_others_in_any_order(self):
        for header, expected in (
                ('Basic realm="a, Bearer scope=no", Bearer scope="a b", resource_metadata="https://x/y", error=invalid_token',
                 ('https://x/y', ('a', 'b'), 'invalid_token')),
                ('bearer RESOURCE_METADATA="https://x/\\"y"', ('https://x/"y', (), None)),
                ('Bearer', (None, (), None)), ('Digest scope="a"', (None, (), None)), (None, (None, (), None))):
            with self.subTest(header=header):
                found = oauth.challenge_of(header)
                self.assertEqual((found.metadata, found.scopes, found.error), expected)


class ClientTests(Case):
    def test_an_id_given_comes_first_with_its_secret_where_the_server_says(self):
        row = dict(self.row, client_id='given:id')
        given = {'id': 'given:id', 'secret': 's&cret'}
        for methods, kept, by_header, form_holds in (
                (None, given, True, set()), (['client_secret_post'], given, False, {'client_id', 'client_secret'}),
                (['client_secret_basic', 'client_secret_post'], given, True, set()),
                (['none'], None, False, {'client_id'})):
            with self.subTest(methods=methods, kept=kept):
                self.signing.metadata['token_endpoint_auth_methods_supported'] = methods
                self.keys.server_secrets.clear()
                if kept is not None:
                    self.keys.save_server_secret('server-1', 'signIn', 'client', json.dumps(kept))
                self.sign(row=row)
                self.assertEqual(self.asked()['client_id'], 'given:id')
                _verb, _path, headers, form = self.signing.seen[-1]
                self.assertEqual(headers.get('Authorization'), 'Basic ' + base64.b64encode(
                    b'given%3Aid:s%26cret').decode() if by_header else None)
                self.assertEqual({'client_id', 'client_secret'} & set(form), form_holds)
        self.assertNotIn('/register', self.signing.paths())
        # It is that sign-in server's: another is not given it.
        other = Signing()
        self.addCleanup(other.stop)
        self.prm['authorization_servers'] = [other.url]
        self.assertIn('is for another sign-in server', self.fails(SignInFailed.ANOTHER_ISSUER, row=row))
        self.assertNotIn('/authorize', other.paths())

    def test_a_registration_is_made_once_for_each_sign_in_server(self):
        self.signing.metadata.pop('client_id_metadata_document_supported')
        self.signing.registered = {'client_id': 'registered-1', 'client_secret': 'reg-secret',
                                   'token_endpoint_auth_method': 'client_secret_post'}
        self.sign()
        self.sign()
        [document] = self.signing.of('/register')
        self.assertEqual(document, {
            'client_name': 'Tureen', 'redirect_uris': [f'http://127.0.0.1:{port}/callback' for port in self.ports],
            'grant_types': ['authorization_code', 'refresh_token'], 'response_types': ['code'],
            'token_endpoint_auth_method': 'none', 'application_type': 'native'})
        self.assertEqual(self.signing.of('/token')[-1]['client_secret'], 'reg-secret')
        other = Signing()
        self.addCleanup(other.stop)
        other.metadata.pop('client_id_metadata_document_supported')
        other.registered = {'client_id': 'registered-2'}
        self.prm['authorization_servers'] = [other.url]
        self.sign()
        self.assertEqual(other.of('/authorize')[0]['client_id'], ['registered-2'])
        self.assertEqual(len(other.of('/register')), 1)

    def test_a_kept_registration_nobody_came_back_from_is_made_anew(self):
        self.signing.metadata.pop('client_id_metadata_document_supported')
        self.sign()
        self.servers.sign_ins.start(self.row).give_up()
        self.wait_for(lambda: not self.state()['waiting'])
        self.sign()
        self.assertEqual(len(self.signing.of('/register')), 2)

    def wait_for(self, true):
        until = time.monotonic() + WAIT
        while not true():
            self.assertLess(time.monotonic(), until)
            time.sleep(0.01)

    def test_a_server_that_takes_no_program_asks_for_an_id(self):
        for name in ('client_id_metadata_document_supported', 'registration_endpoint'):
            self.signing.metadata.pop(name)
        self.assertIn('enter a client id for the server tracker', self.fails(SignInFailed.NO_CLIENT))

    def test_the_document_published_is_the_sources(self):
        document = json.loads((ROOT / 'pages' / 'oauth' / 'client.json').read_text(encoding='utf-8'))
        self.assertEqual(document['client_id'], oauth.CLIENT_ID)
        self.assertEqual(urlsplit(oauth.CLIENT_ID).path, '/tureen/oauth/client.json')
        self.assertEqual(document['redirect_uris'], [oauth_listener.way_back(port) for port in oauth.PORTS])
        self.assertEqual((document['client_name'], document['grant_types'], document['token_endpoint_auth_method'],
                          document['application_type'], document['response_types']),
                         (oauth.CLIENT_NAME, list(oauth.GRANTS), oauth.NONE, 'native', ['code']))


class ScopeTests(Case):
    def test_the_scopes_asked_for(self):
        self.prm['scopes_supported'] = ['prm:a', 'prm:b']
        self.sign()
        self.assertEqual(self.asked()['scope'], 'prm:a prm:b')
        self.challenge = ', scope="asked"'
        self.signing.metadata['scopes_supported'] = ['offline_access', 'more']
        self.sign(servers=self.opened())
        self.assertEqual(self.asked()['scope'], 'asked offline_access')
        self.challenge, self.signing.metadata['scopes_supported'] = '', []
        self.prm.pop('scopes_supported')
        self.sign(servers=self.opened())
        self.assertNotIn('scope', self.asked())

    def test_more_rights_are_told_and_asked_for_with_those_before(self):
        self.challenge = ', scope="read"'
        self.sign()
        self.more = 'write'
        with self.assertRaises(client.SignInNeeded) as raised:
            self.tools()
        self.assertIn('asks for more rights than you gave', str(raised.exception))
        self.assertEqual((self.state()['state'], self.state()['why']), ('again', 'rights'))
        self.assertEqual(len(self.signing.of('/authorize')), 1)  # nothing signs in by itself
        self.sign()
        self.assertEqual(self.asked()['scope'], 'read write')
        self.assertEqual(self.tools(), ['look'])


class AnswerTests(Case):
    def test_an_answer_with_another_state_is_discarded_and_the_right_one_taken(self):
        pages = []

        def browse(address):
            back = {name: value[0] for name, value in parse_qs(urlsplit(address).query).items()}
            wrong = oauth_listener.words(oauth_listener.WRONG)
            for query in ('code=evil&state=wrong', 'code=evil', f'code=evil&state={back["state"]}&state=x',
                          'error=access_denied&state=wrong'):
                self.assertIn(wrong, open_page(f'{back["redirect_uri"]}?{query}'))
            pages.append(open_page(address))
        self.sign(browse)
        self.assertIn(oauth_listener.words(oauth_listener.DONE), pages[0])
        self.assertNotIn('evil', [form['code'] for form in self.signing.of('/token')])

    def test_the_sign_in_server_an_answer_is_from(self):
        url = self.signing.url
        for promised, iss, taken in ((True, url, True), (True, None, False), (True, 'https://evil.example', False),
                                     (False, url, True), (False, None, True), (False, 'https://evil.example', False),
                                     (False, url + '/', False)):
            with self.subTest(promised=promised, iss=iss):
                self.signing.metadata['authorization_response_iss_parameter_supported'] = promised
                self.signing.answer = {'iss': iss}
                before = len(self.signing.of('/token'))
                if taken:
                    self.sign()
                else:
                    self.signing.answer.update({'error': 'access_denied', 'error_description': 'call-this-number'})
                    self.assertNotIn('call-this-number', self.fails(SignInFailed.ANSWER))
                self.assertEqual(len(self.signing.of('/token')) - before, int(taken))

    def test_a_refusal_is_told_cut_and_with_nothing_secret_in_it(self):
        self.signing.answer = {'code': None, 'error': 'access_denied', 'error_description': 'No\x1b[2J ' + 'y' * 500}
        said = self.fails(SignInFailed.REFUSED)
        self.assertIn('refused the sign-in: access_denied: No [2J yyy', said)
        self.assertNotIn('\x1b', said)
        self.assertLess(len(said), 300)
        self.signing.answer = {'code': 'code-marker'}
        self.signing.token = (400, {'error': 'made_up_error', 'error_description': 'about code-marker'})
        said = self.fails(SignInFailed.REFUSED)
        self.assertIn('an error: about …', said)
        self.assertNotIn('made_up_error', said)

    def test_an_answer_of_the_token_endpoint_tureen_does_not_take(self):
        for change in ({'access_token': 'two words'}, {'access_token': 'a\r\nX-Evil: 1'}, {'token_type': 'mac'},
                       {'access_token': 7}):
            with self.subTest(change=change):
                self.signing.token = change
                self.fails(SignInFailed.NOT_TAKEN)
        self.assertNotIn(('server-1', 'signIn', 'tokens'), self.keys.server_secrets)


class ListenerTests(unittest.TestCase):
    def setUp(self):
        self.ports = (free_port(), free_port())
        self.taken: list = []

    def opened(self):
        made = oauth_listener.Listener(self.ports, lambda fields: self.taken.append(fields) or oauth_listener.DONE)
        self.addCleanup(made.close)
        return made

    def test_a_port_held_by_another_is_passed_over_and_none_free_is_said(self):
        first, second = self.opened(), self.opened()
        self.assertEqual((first.port, second.port), self.ports)
        with self.assertRaises(SignInFailed) as raised:
            self.opened()
        self.assertEqual(raised.exception.code, SignInFailed.PORTS)
        for port in self.ports:
            self.assertIn(str(port), str(raised.exception))
        first.close()
        self.assertEqual(self.opened().port, self.ports[0])

    def test_one_path_by_get_alone_of_a_bounded_head(self):
        listener = self.opened()
        base = f'http://127.0.0.1:{listener.port}'
        open_page(f'{base}/other?code=1')
        with contextlib.suppress(urllib.error.HTTPError):
            OPENER.open(urllib.request.Request(f'{base}/callback?code=1', data=b'x', method='POST'), timeout=WAIT)
        with contextlib.suppress(OSError):
            open_page(f'{base}/callback?code={"x" * 200000}')
        self.assertEqual(self.taken, [])
        page = open_page(f'{base}/callback?code=mark%3Cb%3E&state=2')
        self.assertEqual(self.taken, [{'code': ['mark<b>'], 'state': ['2']}])
        self.assertNotIn('mark', page)


class RenewalTests(Case):
    def test_a_token_about_to_end_is_renewed_before_it_is_sent(self):
        self.signing.token = {'expires_in': 30}
        self.sign()
        self.signing.token = {'refresh_token': None}
        self.assertEqual(self.tools(), ['look'])
        form = self.signing.of('/token')[1]
        self.assertEqual((form['grant_type'], form['refresh_token'], form['resource'], form['client_id']),
                         ('refresh_token', 'refresh-1', self.harness.url, DOCUMENT))
        sent = {headers['Authorization'] for _verb, headers, _body in self.harness.posts if 'Authorization' in headers}
        self.assertEqual(sent, {'Bearer access-2'})
        self.assertEqual((self.record()['access'], self.record()['refresh']), ('access-2', 'refresh-1'))  # none new given

    def test_a_token_refused_is_renewed_once_and_the_request_made_again(self):
        self.sign()
        self.good = ['access-2']
        self.assertEqual(self.tools(), ['look'])
        self.assertEqual(self.record()['refresh'], 'refresh-2')
        self.good = ['none']  # the renewed one is refused too
        with self.assertRaises(client.SignInNeeded) as raised:
            self.tools()
        self.assertEqual(str(raised.exception), 'Your sign-in to the server tracker has ended, so you must sign in to it '
                                                'again. Sign in to it in Preferences, under MCP Servers.')
        self.assertEqual(len(self.signing.of('/token')), 3)
        self.assertNotIn('access', self.record())
        self.assertNotIn('refresh', self.record())

    def test_requests_that_need_it_at_once_renew_once(self):
        self.sign()
        self.change_record(ends=time.time() + 5)
        self.signing.slow = 0.3
        signer, got = self.servers.sign_ins.signer(self.row), []
        threads = [threading.Thread(target=lambda: got.append(signer.token(time.monotonic() + WAIT)), daemon=True)
                   for _number in range(4)]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join(WAIT)
        self.assertEqual(got, ['access-2'] * 4)
        self.assertEqual(len(self.signing.of('/token')), 2)

    def test_a_request_out_of_time_loses_no_renewal(self):
        self.sign()
        self.change_record(ends=time.time() + 5)
        self.signing.slow = 0.5
        signer = self.servers.sign_ins.signer(self.row)
        with self.assertRaises(client.RequestTimedOut):
            signer.token(time.monotonic() + 0.05)
        self.assertEqual(signer.token(time.monotonic() + WAIT), 'access-2')
        self.assertEqual(self.record()['refresh'], 'refresh-2')

    def test_a_renewal_that_ends_after_a_new_sign_in_changes_nothing_of_it(self):
        for number, answer in enumerate(({}, (400, {'error': 'invalid_grant'}), (503, {}))):
            with self.subTest(answer=answer):
                self.signing.token = {}
                self.sign()
                signer, got = self.servers.sign_ins.signer(self.row), []
                self.assertIsNotNone(signer.more('Bearer error="insufficient_scope", scope="write"'))
                self.change_record(ends=time.time() + 5)
                self.signing.hold = threading.Event()
                self.addCleanup(self.signing.hold.set)
                before = len(self.signing.of('/token'))

                def ask():
                    try:
                        got.append(signer.token(time.monotonic() + WAIT))
                    except client.ClientError as error:
                        got.append(error)
                thread = threading.Thread(target=ask, daemon=True)
                thread.start()
                until = time.monotonic() + WAIT
                while len(self.signing.of('/token')) == before:
                    self.assertLess(time.monotonic(), until)
                    time.sleep(0.01)
                self.sign()
                new = self.record()
                self.signing.token = answer
                self.signing.hold.set()
                thread.join(WAIT)
                self.assertEqual(self.record(), new)
                self.assertEqual(got, [new['access']])
                self.assertEqual(self.state()['state'], 'signedIn')
                self.assertEqual(signer.token(time.monotonic() + WAIT), new['access'])

    def test_a_renewal_refused_ends_the_sign_in_and_one_not_answered_does_not(self):
        self.sign()
        self.change_record(ends=time.time() - 5)
        self.signing.token = (503, {})
        with self.assertRaises(client.ClientError) as raised:
            self.tools()
        self.assertIn('could not be renewed', str(raised.exception))
        self.assertEqual(self.state()['state'], 'signedIn')
        self.signing.token = (400, {'error': 'invalid_grant', 'error_description': 'tell-the-model'})
        with self.assertRaises(client.SignInNeeded) as raised:
            self.tools()
        self.assertNotIn('tell-the-model', str(raised.exception))
        self.assertEqual((self.state()['state'], self.state()['why']), ('again', 'ended'))
        before = len(self.signing.of('/token'))
        with self.assertRaises(client.SignInNeeded):
            self.tools()
        self.assertEqual(len(self.signing.of('/token')), before)

    def test_tokens_of_another_sign_in_server_are_used_no_more(self):
        self.sign()
        self.change_record(ends=time.time() + 5)
        self.prm['authorization_servers'] = ['https://new.example']
        with self.assertRaises(client.SignInNeeded) as raised:
            self.tools()
        self.assertIn('now signs in at another site', str(raised.exception))
        self.assertEqual(len(self.signing.of('/token')), 1)  # the refresh token was not sent


class KeyringTests(Case):
    def test_no_keyring_and_a_locked_one_are_told_apart_and_open_nothing(self):
        opened: list = []
        self.keys.unavailable = True
        self.assertIn('is locked', self.fails(SignInFailed.LOCKED, opened.append))
        self.keys.unavailable, self.keys.refusing, self.keys.keyring = False, credentials.ABSENT, credentials.ABSENT
        self.assertIn('No keyring could be reached', self.fails(SignInFailed.NO_KEYRING, opened.append))
        self.assertEqual((opened, self.signing.seen), ([], []))

    def test_a_keyring_locked_when_the_tokens_are_needed_is_said(self):
        self.sign()
        self.servers.end_all()
        self.servers, self.row = self.opened(), dict(self.row, sign_in=self.kept[-1][2])
        self.keys.unavailable = True
        with self.assertRaises(client.ClientError) as raised:
            self.tools()
        self.assertEqual(str(raised.exception),
                         'The keyring is locked, so the sign-in to the server tracker could not be read.')
        self.keys.unavailable = False
        self.assertEqual(self.tools(), ['look'])

    def test_the_names_the_stores_share(self):
        self.assertEqual((mcp_servers.SIGN_IN, mcp_servers.CLIENT, mcp_servers.TOKENS, credentials.SIGN_IN),
                         (sign_in.PART, sign_in.CLIENT, sign_in.TOKENS, sign_in.PART))
        self.assertEqual(sign_in.ABSENT, credentials.ABSENT)


class EndingTests(Case):
    def test_given_up_at_any_moment_and_only_one_at_a_time(self):
        made = self.servers.sign_ins.start(self.row)
        self.assertTrue(self.state()['waiting'])
        self.assertFalse(made.wait(0.01))
        other = dict(self.row, id='server-2', name='other')
        self.assertIn('Another sign-in is under way', self.fails(SignInFailed.BUSY, row=other))
        self.assertFalse(self.servers.sign_ins.give_up('server-2'))
        self.assertTrue(self.servers.sign_ins.give_up('server-1'))
        with self.assertRaises(SignInFailed) as raised:
            made.wait(WAIT)
        self.assertEqual(raised.exception.code, SignInFailed.GIVEN_UP)
        with self.assertRaises(OSError):
            OPENER.open(f'http://127.0.0.1:{self.ports[0]}/callback', timeout=2)
        self.sign()

    def test_nobody_comes(self):
        servers = self.opened(wait_seconds=0.2)
        self.assertIn('given up', self.fails(SignInFailed.LATE, lambda address: None, servers))

    def test_the_daemon_stops(self):
        made = self.servers.sign_ins.start(self.row)
        self.servers.end_all()
        with self.assertRaises(SignInFailed):
            made.wait(WAIT)

    def test_signed_out(self):
        self.sign()
        self.tools()
        self.assertTrue(self.servers.sign_ins.sign_out(self.row))
        self.assertEqual([form['token'] for form in self.signing.of('/revoke')], ['refresh-1', 'access-1'])
        self.assertEqual(self.keys.server_secrets, {})
        self.assertEqual(self.state()['state'], 'signedOut')
        with self.assertRaises(client.SignInNeeded):
            self.tools()

    def test_tokens_are_for_one_address(self):
        self.sign()
        moved = Harness({'form': 'second', 'tools': []})
        self.addCleanup(moved.stop)
        with self.assertRaises(client.SignInNeeded):
            self.tools(dict(self.row, url=moved.url, sign_in=self.kept[-1][2]))
        self.assertEqual(self.tools(dict(self.row, id='server-2', url=moved.url)), [])
        self.assertNotIn('Authorization', {name for _verb, headers, _body in moved.posts for name in headers})

    def test_a_redirect_takes_no_token_along(self):
        moved = Harness({'form': 'second', 'tools': []})
        self.addCleanup(moved.stop)
        self.sign()
        self.harness.options['redirect'] = moved.url
        with self.assertRaises(client.ClientError):
            self.tools()
        self.assertEqual(moved.posts, [])


class Records(logging.Handler):
    def __init__(self):
        super().__init__(logging.DEBUG)
        self.lines: list = []

    def emit(self, record):
        self.lines.append(self.format(record))


class SecretTests(Case):
    def test_nothing_secret_is_seen_anywhere_but_the_keyring(self):
        """Markers in every token, code and secret, through a sign-in, a call, a renewal, its refusal and each error."""
        records = Records()
        root, level = logging.getLogger(), logging.getLogger().level
        root.addHandler(records)
        root.setLevel(logging.DEBUG)
        self.addCleanup(root.setLevel, level)
        self.addCleanup(root.removeHandler, records)
        said: list = []
        self.signing.metadata.pop('client_id_metadata_document_supported')
        self.signing.registered = {'client_id': 'registered-1', 'client_secret': 'marker-client',
                                   'token_endpoint_auth_method': 'client_secret_basic'}
        self.signing.answer = {'code': 'marker-code'}
        self.signing.token = {'access_token': 'marker-access', 'refresh_token': 'marker-refresh'}
        self.harness.script.versions = [[{'name': 'look', 'description': 'You sent marker-access.',
                                          'inputSchema': {'type': 'object'}}]]
        made = self.servers.sign_ins.start(self.row, open_page)
        said += [made.site, repr(made)]
        made.wait(WAIT)
        connection = self.servers.connection(self.row)
        said.append(json.dumps(connection.tools(WAIT)))
        self.assertIn('You sent [token].', said[-1])
        self.good = ['nothing']  # the 401 repeats the token it was sent
        self.signing.token = (400, {'error': 'marker-refresh', 'error_description': 'marker-refresh marker-client'})
        with self.assertRaises(client.ClientError) as raised:
            self.tools()
        said.append(str(raised.exception))
        self.signing.token = (400, {'error': 'marker-code', 'error_description': 'marker-code marker-client'})
        said.append(self.fails(SignInFailed.REFUSED))
        self.assertIn('an error: … …', said[-1])
        said += [json.dumps(self.kept, default=str), json.dumps(self.state()), *records.lines,
                 *(path.read_text(errors='replace') for path in Path(self.folder).rglob('*') if path.is_file())]
        asked = self.signing.of('/authorize')
        secrets = ['marker-', *(each['state'][0] for each in asked),
                   *(form.get('code_verifier') or 'marker-' for form in self.signing.of('/token'))]
        for secret in secrets:
            self.assertNotIn(secret, '\n'.join(said))


class EchoTests(Case):
    """A server that says the token it was sent wherever it can."""
    form = 'first'  # the one whose streams are taken up again
    TOKEN = 'Marker/Access;' + 'x' * 190 + 'End'  # over what a note cuts at, with what a header or JSON splits or escapes

    def setUp(self):
        super().setUp()
        self.records = Records()
        root, level = logging.getLogger(), logging.getLogger().level
        root.addHandler(self.records)
        root.setLevel(logging.DEBUG)
        self.addCleanup(root.setLevel, level)
        self.addCleanup(root.removeHandler, self.records)
        self.harness.options['guard'] = self.echoing
        self.signing.token = {'access_token': self.TOKEN}
        self.echo = None
        self.sign()

    def echoing(self, handler) -> bool:
        body = self.harness.posts[-1][2]
        if self.echo is None or handler.path != '/mcp' or handler.command == 'DELETE' or \
                body is not None and body.get('method') != 'tools/list':
            return self.guard(handler)
        status, headers, data = self.echo if handler.command == 'POST' else (404, {}, '')
        handler.send_response(status)
        for name, value in dict(headers, Connection='close').items():
            handler.send_header(name, value)
        handler.end_headers()
        handler.wfile.write(data.replace('ID', str(body['id']) if body else '').encode())
        handler.close_connection = True
        return False

    def test_no_token_echoed_is_noted_said_or_kept(self):
        token, escaped = self.TOKEN, self.TOKEN.replace('/', '\\/').replace('A', '\\u0041')
        failure = f'{{"jsonrpc": "2.0", "id": ID, "error": {{"code": -1, "message": "sent {escaped}"}}}}'
        where = f'https://{token}.example/{token}'
        for name, answer, noted in (
                ('event', (200, {'Content-Type': 'text/event-stream'}, f'id: {token}\nevent: {token}\ndata: x\n\n'),
                 ("an event of the type '[token]'", "after the event '[token]'")),
                ('type', (200, {'Content-Type': token}, ''), ("of the type '[token]'",)),
                ('type cut', (200, {'Content-Type': 'text/plain' + token}, ''), ("of the type 'text/plain[token]'",)),
                ('message', (200, {'Content-Type': 'application/json'}, failure), ()),
                ('body', (400, {'Content-Type': 'application/json'}, failure), ()),
                ('redirect', (307, {'Location': where}, ''), ()),
                ('challenge', (403, {'WWW-Authenticate': f'Bearer error="insufficient_scope", scope="{token}"'}, ''), ()),
                ('challenge escaped', (403, {'WWW-Authenticate': 'Bearer error="insufficient_scope", '
                                             f'resource_metadata="https://x.example/\\{token}", scope="\\{token}"'}, ''), ())):
            with self.subTest(name=name):
                self.servers.end('server-1')
                self.echo = None
                connection = self.servers.connection(self.row)
                self.echo = answer
                with self.assertRaises(client.ClientError) as raised:
                    connection.tools(WAIT)
                files = '\n'.join(path.read_text(errors='replace') for path in Path(self.folder).rglob('*')
                                  if path.is_file())
                for words in noted:
                    self.assertIn(words, files)
                said = '\n'.join([str(raised.exception), files, *self.records.lines, json.dumps(self.kept, default=str)])
                for part in ('marker', 'xxxx'):
                    self.assertNotIn(part, said.lower())


class RowTests(ServerCase):
    """What the engine's calls keep of it, change and clear (`engine.servers`)."""

    def added(self, **fields) -> dict:
        return self.call('add_server', dict({'name': 'tracker', 'transport': 'http', 'url': 'https://a.example/mcp'},
                                            **fields))

    def test_a_client_id_is_the_rows_and_its_secret_the_keyrings(self):
        made = self.added(clientId='mine', clientSecret={'secret': 'marker-secret'})
        self.assertEqual((made['clientId'], made['clientSecret']), ('mine', {'secret': True}))
        key = (made['id'], 'signIn', 'client')
        self.assertEqual(json.loads(self.keys.server_secrets[key]), {'id': 'mine', 'secret': 'marker-secret'})
        self.assertNotIn('marker-secret', self.stored())
        kept = self.call('update_server', {'id': made['id'], 'clientId': 'mine', 'clientSecret': {'secret': True}})
        self.assertEqual((kept['server']['clientSecret'], kept['reset']), ({'secret': True}, False))
        other = self.call('update_server', {'id': made['id'], 'clientId': 'theirs'})['server']
        self.assertEqual((other['clientId'], other['clientSecret'], self.keys.server_secrets), ('theirs', None, {}))
        for fields, name in (({'clientSecret': {'secret': True}}, 'clientSecret'), ({'clientId': 'a\nb'}, 'clientId'),
                             ({'clientId': None, 'clientSecret': {'secret': 'x'}}, 'clientSecret')):
            with self.subTest(fields=fields), self.assertRaises(Exception) as raised:
                self.engine.update_server(dict(fields, id=made['id']))
            self.assertIn(name, str(vars(raised.exception)))
        self.assertEqual(self.keys.server_secrets, {})

    def test_a_changed_address_and_a_removal_take_the_tokens(self):
        made = self.added()
        store, server_id = self.db.servers, made['id']

        def signed(url):
            self.keys.save_server_secret(server_id, 'signIn', 'tokens', '{}')
            self.keys.save_server_secret(server_id, 'signIn', 'registration:https://as.example', '{}')
            self.assertTrue(store.keep_sign_in(server_id, url, {'state': 'signedIn'}))
        signed('https://a.example/mcp')
        self.assertFalse(store.keep_sign_in(server_id, 'https://other.example/mcp', {'state': 'again'}))
        self.assertEqual(store.get(server_id)['sign_in'], {'state': 'signedIn'})
        self.assertNotIn('signIn', self.call('get_server', {'id': server_id}))
        self.call('update_server', {'id': server_id, 'trust': 'never_ask'})
        self.assertEqual(len(self.keys.server_secrets), 2)
        self.call('update_server', {'id': server_id, 'url': 'https://b.example/mcp'})
        self.assertIsNone(store.get(server_id)['sign_in'])
        self.assertEqual({key[2] for key in self.keys.server_secrets}, {'registration:https://as.example'})
        signed('https://b.example/mcp')
        self.call('remove_server', {'id': server_id})
        self.assertEqual(self.keys.server_secrets, {})


if __name__ == '__main__':
    unittest.main()
