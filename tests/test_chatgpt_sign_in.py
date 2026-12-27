"""ChatGPT browser handoff on real loopback, with a scripted issuer and local signing keys (WP-385)."""
import base64
import hashlib
import http.client
import json
import tempfile
import threading
import unittest
import uuid
from datetime import datetime
from pathlib import Path
from unittest.mock import patch
from urllib.parse import parse_qs, urlencode, urlsplit

import jwt
from cryptography.hazmat.primitives.asymmetric import rsa

from src import chatgpt_oauth as oauth, chatgpt_sign_in as sign_in
from src.mcp.oauth_http import Answer

NOW = 1900000000
ISSUER = 'https://auth.openai.com'
JWKS = ISSUER + '/.well-known/jwks.json'
CLIENT = 'registered-example'
SUB = 'subject-example'
CODE = 'secret-code-example'


class Clock(datetime):
    @classmethod
    def now(cls, tz=None):
        return cls.fromtimestamp(NOW, tz)


class SignInTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.keys = [rsa.generate_private_key(65537, 2048) for _ in range(2)]

    def setUp(self):
        self.folder = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.signs = self.manager()
        self.enterContext(patch.object(oauth, 'fetch', self.answer))
        self.enterContext(patch.object(jwt.api_jwt, 'datetime', Clock))
        self.enterContext(patch.object(oauth, 'time', wraps=oauth.time)).time.return_value = NOW
        self.pending = []
        self.seen = []
        self.status = 200
        self.claims = {}
        self.token = dict(access_token='secret-access-example', refresh_token='secret-refresh-example',
                          scope=oauth.SCOPES, expires_in=3600, token_type='Bearer', earliest_refresh_at=NOW+600)
        self.discovery = dict(issuer=ISSUER, jwks_uri=JWKS)
        self.rotate(0)
        self.sign = self.keys[0]

    def manager(self):
        made = sign_in.SignIns(self.folder)
        self.addCleanup(made.close)
        return made

    def rotate(self, index):
        self.kid = str(index)
        self.jwks = [dict(jwt.algorithms.RSAAlgorithm.to_jwk(self.keys[index].public_key(), as_dict=True),
                          kid=self.kid, use='sig', alg='RS256')]

    def answer(self, url, local, until, stop, form=None):
        self.seen.append((url, local, form))
        if url == oauth.TOKEN_URL:
            claims = dict(iss=ISSUER, aud=CLIENT, sub=SUB, nonce=self.query['nonce'], iat=NOW, exp=NOW+120)
            claims.update(self.claims)
            self.raw = jwt.encode(claims, self.sign, algorithm='RS256', headers={'kid': self.kid})
            return Answer(self.status, json.dumps({'id_token': self.raw, **self.token}).encode())
        if url == oauth.DISCOVERY:
            return Answer(200, json.dumps(self.discovery).encode())
        if url == JWKS:
            return Answer(200, json.dumps({'keys': self.jwks}).encode())
        raise AssertionError('unscripted request')

    def start(self, *args):
        self.attempt = self.signs.start(*args)
        parts = urlsplit(self.attempt.address)
        self.assertEqual(parts._replace(query='').geturl(), ISSUER + '/api/accounts/authorize')
        self.query = {key: value for key, (value,) in parse_qs(parts.query).items()}
        self.redirect = urlsplit(self.query['redirect_uri'])
        self.assertEqual((self.redirect.scheme, self.redirect.hostname, self.redirect.path),
                         ('http', '127.0.0.1', '/auth/callback'))
        return self.query

    def callback(self, host=None, path=None, **changes):
        fields = dict(state=self.query['state'], code=CODE, client_id=CLIENT)
        fields.update(changes)
        query = urlencode({k: v for k, v in fields.items() if v is not None}, doseq=True)
        connection = http.client.HTTPConnection('127.0.0.1', self.redirect.port, timeout=3)
        try:
            connection.request('GET', (path or self.redirect.path) + '?' + query, headers={'Host': host or self.redirect.netloc})
            response = connection.getresponse()
            self.page = response.read(4096).decode()
            return response.status
        finally:
            connection.close()

    def finish(self):
        return self.attempt.finish(self.pending.append)

    def failed(self, reason):
        with self.assertRaises(oauth.Failed) as caught:
            self.finish()
        self.assertEqual(caught.exception.code, reason)
        return caught.exception

    def test_new_registration_and_return_after_restart_and_key_rotation(self):
        first = self.start()
        self.assertEqual((first['response_type'], first['client_id'], first['agent_name_hint'], first['resource'],
                          first['scope'], first['code_challenge_method']),
                         ('code', 'dynamic_agent_client', 'Tureen', 'https://api.openai.com/v1',
                          'openid profile email offline_access resource.invoke chatgpt.tokens.use.direct', 'S256'))
        self.assertNotIn('prompt', first)
        host = first['ext_agent_host_id']
        self.assertEqual((uuid.UUID(host).version, uuid.UUID(host).urn), (4, host))
        self.assertEqual(self.callback(), 200)
        result = self.finish()
        self.assertEqual((result.issuer, result.subject, result.client_id), (ISSUER, SUB, CLIENT))
        self.assertTrue(result.tokens.plan)
        self.assertEqual((result.tokens.received_at, result.tokens.earliest_refresh_at), (NOW, NOW+600))
        self.assertEqual(self.pending, [CLIENT])
        self.assertEqual([(url, local) for url, local, form in self.seen],
                         [(ISSUER + '/api/accounts/oauth/token', False),
                          (ISSUER + '/.well-known/openid-configuration', False), (JWKS, False)])
        form = self.seen[0][2]
        verifier = form['code_verifier']
        digest = hashlib.sha256(verifier.encode()).digest()
        self.assertEqual(first['code_challenge'], base64.urlsafe_b64encode(digest).decode().rstrip('='))
        self.assertEqual(form, dict(grant_type='authorization_code', code=CODE, client_id=CLIENT, code_verifier=verifier,
                                    redirect_uri=self.redirect.geturl(), resource=first['resource']))
        files = [file.read_text() for file in self.folder.iterdir()]
        self.assertEqual(files, [host])
        public = repr((result, result.tokens, self.attempt, self.page, files))
        for secret in (verifier, first['state'], first['nonce'], CODE, self.raw, result.tokens.access_token,
                       result.tokens.refresh_token, self.attempt.address, CLIENT, SUB):
            self.assertNotIn(secret, public)
        self.signs.close()
        self.signs = self.manager()
        self.rotate(1)
        self.sign = self.keys[1]
        second = self.start(CLIENT, SUB)
        self.assertEqual((second['client_id'], second['ext_agent_host_id']), (CLIENT, host))
        self.assertNotIn('agent_name_hint', second)
        for field in ('state', 'nonce', 'code_challenge'):
            self.assertNotEqual(first[field], second[field])
        self.assertEqual(self.callback(client_id=None, code='new-code'), 200)
        self.assertEqual(self.finish().subject, SUB)
        self.assertEqual(self.pending, [CLIENT])

    def test_identity_only_then_explicit_consent(self):
        self.start()
        self.token.update(scope='openid profile email', earliest_refresh_at='2030-01-01T00:00:00Z')
        del self.token['refresh_token']
        self.callback()
        result = self.finish()
        self.assertFalse(result.tokens.plan)
        self.assertEqual(result.tokens.earliest_refresh_at, 1893456000)
        self.assertEqual(len(self.seen), 3)
        again = self.start(CLIENT, SUB, True)
        self.assertEqual((again['scope'], again['prompt'], again['client_id']), (oauth.SCOPES, 'consent', CLIENT))
        self.token.update(scope=oauth.SCOPES, refresh_token='replacement')
        self.callback(code='consent-code')
        self.assertTrue(self.finish().tokens.plan)

    def test_wrong_host_path_or_state_even_on_denial_then_exactly_one_answer(self):
        first = self.start()
        for change in (dict(host='localhost'), dict(path='/callback'), dict(state='wrong', error='denied'),
                       dict(state=[first['state']]*2), dict(state=None)):
            self.assertGreaterEqual(self.callback(**change), 400)
        self.assertEqual(self.callback(), 200)
        self.assertEqual(self.callback(), 400)
        self.finish()
        self.failed('used')
        self.assertEqual(len(self.seen), 3)

    def test_denied_missing_substituted_or_duplicate_fields_never_exchange(self):
        for args, change, reason in (
                ((), dict(error='access_denied', error_description=CODE), 'denied'),
                ((), dict(client_id=None), 'client'), ((), dict(client_id=oauth.DYNAMIC), 'client'),
                ((CLIENT, SUB), dict(client_id='other'), 'client'), ((), dict(code=None), 'answer'),
                ((), dict(code=[CODE, CODE]), 'answer'), ((), dict(extra=['a', 'b']), 'answer')):
            with self.subTest(change=change):
                self.start(*args)
                self.assertEqual(self.callback(**change), 400)
                self.assertNotIn(CODE, self.page + repr(self.failed(reason)))
        self.assertEqual((self.pending, self.seen), ([], []))

    def test_exchange_failure_retains_the_id_and_retry_uses_a_fresh_code(self):
        self.start()
        self.callback()
        self.status = 400
        self.token.update(error='invalid_grant', error_description=CODE)
        self.assertNotIn(CODE, repr(self.failed('invalidGrant')))
        self.assertEqual(self.pending, [CLIENT])
        self.status = 200
        del self.token['error']
        self.start(self.pending[0])
        self.callback(client_id=None, code='retry')
        self.assertEqual(self.finish().client_id, CLIENT)
        self.assertEqual([form['code'] for _, _, form in self.seen if form], [CODE, 'retry'])

    def test_wrong_signature_algorithm_or_claim_cannot_replace_a_working_account(self):
        self.start()
        self.callback()
        account = self.finish()
        for claim in (dict(iss='https://example.org'), dict(aud='other'), dict(azp='other'), dict(exp=NOW),
                      dict(nonce='other'), dict(sub=''), dict(sub=None), dict(sub='other'), dict(exp=None)):
            with self.subTest(claim=claim):
                self.claims = claim
                self.start(account.client_id, account.subject)
                self.callback()
                self.failed('differentAccount' if claim == {'sub': 'other'} else 'identity')
        self.claims = {}
        self.sign = self.keys[1]
        self.start(CLIENT, SUB)
        self.callback()
        self.failed('identity')
        self.token['id_token'] = jwt.encode({'sub': SUB}, 'x'*32, algorithm='HS256', headers={'kid': self.kid})
        self.start(CLIENT, SUB)
        self.callback()
        self.failed('identity')
        self.assertEqual(self.pending, [CLIENT])

    def test_discovery_is_pinned_and_never_follows_a_redirect(self):
        for field, value in (('issuer', 'https://other.example'), ('jwks_uri', 'http://auth.openai.com/keys'),
                             ('jwks_uri', ISSUER + '.example/keys')):
            self.start()
            self.callback()
            with patch.dict(self.discovery, {field: value}):
                self.failed('issuer')
        self.assertEqual(len(self.seen), 6)
        self.start()
        self.callback()
        self.status = 302
        self.failed('answer')
        self.assertEqual(len(self.seen), 7)

    def test_only_one_matching_signing_key(self):
        key, = self.jwks
        for keys in ([], [key, key], [dict(key, kid='other')], [dict(key, key_ops='verify')],
                     [dict(key, use='enc')], [dict(key, n='N'*2000)]):
            self.jwks = keys
            self.start()
            self.callback()
            self.failed('identity')

    def test_invalid_tokens(self):
        for field in (dict(expires_in=0), dict(scope=[oauth.PLAN]), dict(access_token='bad\nheader'),
                      dict(earliest_refresh_at='bad'), dict(refresh_token='')):
            with patch.dict(self.token, field):
                self.start()
                self.callback()
                self.failed('answer')
        del self.token['refresh_token']
        self.start()
        self.callback()
        self.failed('answer')

    def test_busy_cancel_late_callback_and_shutdown(self):
        first = self.start()
        with self.assertRaisesRegex(oauth.Failed, 'busy'):
            self.signs.start()
        self.attempt.cancel()
        self.failed('cancelled')
        with self.assertRaises(OSError):
            self.callback()
        self.start()
        self.assertEqual(self.callback(state=first['state']), 400)
        self.signs.close()
        self.failed('cancelled')
        with self.assertRaisesRegex(oauth.Failed, 'cancelled'):
            self.signs.start()
        self.assertEqual(self.seen, [])

    def test_timeout_without_a_waiter_and_immediate_retry(self):
        with patch.object(sign_in, 'time', wraps=sign_in.time) as clock:
            clock.monotonic.return_value = 10
            self.start()
            self.assertEqual(self.attempt._timer.interval, 600)
            clock.monotonic.return_value = 610
            self.assertEqual(self.callback(), 400)
            self.attempt._timer.function(*self.attempt._timer.args)
            with self.assertRaises(OSError):
                self.callback()
            self.failed('timeout')
            self.start()
            self.attempt.cancel()

    def test_cancel_during_pending_write_keeps_a_retry_from_losing_its_registration(self):
        self.start()
        self.callback(client_id='old-registration')
        original = self.attempt
        started, release = threading.Event(), threading.Event()
        failures = []

        def pending(client_id):
            started.set()
            if not release.wait(5):
                raise TimeoutError
            self.pending.append(client_id)

        def finish():
            try:
                original.finish(pending)
            except oauth.Failed as error:
                failures.append(error.code)

        worker = threading.Thread(target=finish, daemon=True)
        worker.start()
        try:
            self.assertTrue(started.wait(5))
            original.cancel()
            with self.assertRaises(OSError):
                self.callback()
            with self.assertRaisesRegex(oauth.Failed, 'busy'):
                self.signs.start()
        finally:
            release.set()
            worker.join(5)
        self.assertEqual(failures, ['cancelled'])
        self.assertEqual(self.seen, [])
        self.start()
        self.callback(code='new-code')
        self.assertEqual(self.finish().client_id, CLIENT)
        self.assertEqual(self.pending, ['old-registration', CLIENT])

    def test_cancel_during_exchange_cannot_yield_a_result(self):
        self.start()
        self.callback()
        original = self.attempt
        started = threading.Event()
        completed = []

        def held(url, local, until, stop, form=None):
            released = threading.Event()
            with stop.ending(released.set):
                started.set()
                if not released.wait(5):
                    raise TimeoutError
            return self.answer(url, local, until, stop, form)

        def finish():
            try:
                original.finish(self.pending.append)
            except oauth.Failed as error:
                self.signs.start().cancel()
                completed.append(error.code)

        with patch.object(oauth, 'fetch', held):
            worker = threading.Thread(target=finish, daemon=True)
            worker.start()
            self.assertTrue(started.wait(5))
            original.cancel()
            worker.join(5)
            self.assertFalse(worker.is_alive())
        self.assertEqual(completed, ['cancelled'])
        self.assertEqual(len(self.seen), 1)
