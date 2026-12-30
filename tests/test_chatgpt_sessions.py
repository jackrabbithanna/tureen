"""Scripted ChatGPT sign-ins, token rotation and revocation against an in-memory keyring (WP-386)."""
import io
import json
import os
import tempfile
import threading
import unittest
from concurrent.futures import ThreadPoolExecutor
from contextlib import redirect_stderr, redirect_stdout
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch
from urllib.parse import parse_qs, urlsplit

import jwt
from cryptography.hazmat.primitives.asymmetric import rsa
from gi.repository import Gio, GLib

from host_kit import MemoryKeys
from src import chatgpt_oauth as oauth, chatgpt_sessions as sessions, credentials
from src.app_context import AppContext
from src.credentials import CredentialError, CredentialStore
from src.mcp.oauth_http import Answer
from test_chatgpt_sign_in import Clock, NOW

CLIENT = 'secret-registration-'
EMAIL = 'same@example.invalid'
SUB = 'secret-subject'
REVOKE = oauth.ISSUER + '/revoke'
JWKS = oauth.ISSUER + '/keys'


class SessionsTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.key = rsa.generate_private_key(65537, 2048)
        cls.jwk = dict(jwt.algorithms.RSAAlgorithm.to_jwk(cls.key.public_key(), as_dict=True),
                       alg='RS256', kid='one')

    def setUp(self):
        self.folder = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.keys = MemoryKeys({'reference': 'private-key-example'})
        self.now = NOW
        self.enterContext(patch.object(jwt.api_jwt, 'datetime', Clock))
        for module in (sessions, oauth):
            self.enterContext(patch.object(module, 'time', wraps=module.time)).time.side_effect = lambda: self.now
        self.fetch = self.enterContext(patch.object(oauth, 'fetch', side_effect=self.answer))
        self.refresh, self.revoked = [], []
        self.grant = oauth.SCOPES
        self.error = None
        self.status = self.remote = 200
        self.endpoint = REVOKE
        self.subject = SUB
        self.earliest = NOW + 90
        self.begin = threading.Event()
        self.release = threading.Event()
        self.release.set()
        self.open()
        self.addCleanup(lambda: self.context.shutdown(wait=True))
        for host in ('one', 'two'):
            self.storage.db.hosts.add_host(host, host, 'https://api.openai.com', False, 'chatgpt')
        self.storage.db.hosts.add_host('api', 'API', 'https://api.openai.com', False, 'openai_official', 'reference')

    def open(self):
        with patch.object(self.keys, 'chatgpt_record', side_effect=AssertionError('startup read')):
            self.context = AppContext(str(self.folder), credentials=self.keys)
        self.storage, self.sessions = self.context.storage, self.context.chatgpt

    def restart(self):
        self.context.shutdown(wait=True)
        self.open()

    def answer(self, url, local, until, stop, form=None):
        self.assertFalse(local)
        if url == oauth.DISCOVERY:
            body = dict(issuer=oauth.ISSUER, jwks_uri=JWKS, revocation_endpoint=self.endpoint)
        elif url == JWKS:
            body = {'keys': [self.jwk]}
        elif url == REVOKE:
            self.revoked.append(form)
            return Answer(self.remote, b'')
        else:
            self.assertEqual(url, oauth.TOKEN_URL)
            client = form['client_id']
            body = dict(token_type='Bearer', scope=self.grant, expires_in=100, earliest_refresh_at=self.earliest)
            if form['grant_type'] == 'authorization_code':
                claims = dict(iss=oauth.ISSUER, aud=client, sub=self.subject, email=EMAIL,
                              nonce=self.query['nonce'][0], exp=NOW+1000)
                self.identity = jwt.encode(claims, self.key, algorithm='RS256', headers={'kid': 'one'})
                body.update(id_token=self.identity, access_token='access-' + client, refresh_token='refresh-' + client)
            else:
                self.refresh.append(form)
                self.begin.set()
                self.assertTrue(self.release.wait(4))
                body.update(access_token='new-access-' + client, refresh_token='new-' + form['refresh_token'])
            if self.status != 200:
                return Answer(self.status, json.dumps(dict(error=self.error, error_description='secret-diagnostic')).encode())
        return Answer(200, json.dumps(body).encode())

    def browser(self, host='one', consent=False):
        attempt = self.sessions.start(host, consent)
        self.query = parse_qs(urlsplit(attempt.address).query)
        attempt._attempt._take(dict(state=self.query['state'], code=['secret-code'], client_id=[CLIENT + host]))
        return attempt

    def connect(self, host='one'):
        return self.browser(host).finish()

    def token(self, host='one', cancel=None):
        with self.sessions.authorization(host, cancel or Gio.Cancellable(), self.sessions.generation(host)) as token:
            return token

    def test_welcome_on_first_grant_only_across_sign_out_and_restart(self):
        self.grant = 'openid'
        first = self.browser()
        self.assertFalse(first.finish().plan)
        self.assertFalse(first.welcome)
        self.grant = oauth.SCOPES
        enabled = self.browser(consent=True)
        self.assertTrue(enabled.finish().plan)
        self.assertTrue(enabled.welcome)
        self.sessions.sign_out('one')
        self.restart()
        back = self.browser()
        self.assertTrue(back.finish().plan)
        self.assertFalse(back.welcome)
        second = self.browser('two')
        self.assertNotEqual(second.finish().label, self.sessions.state('one').label)
        self.assertTrue(second.welcome)

    def test_desktop_and_secret_portal_records_survive_failed_reauthorization(self):
        secret = credentials.Secret
        records = {}

        def save(schema, attrs, collection, label, value, cancel):
            self.assertEqual(schema.name, credentials.CHATGPT_SCHEMA)
            records[attrs['host'], attrs['slot']] = value
            return True

        def clear(schema, attrs, cancel):
            records.pop((attrs['host'], attrs['slot']), None)
            return True

        def lookup(schema, attrs, cancel):
            return records.get((attrs['host'], attrs['slot']))

        def search(schema, attrs, flags, cancel):
            return [item] if lookup(schema, attrs, cancel) else []

        class Native:
            def get_locked(self):
                return False

        collection = self.enterContext(patch.object(secret, 'Collection'))
        self.enterContext(patch.object(secret, 'Item', Native))
        for name, function in [('search', search), ('lookup', lookup), ('store', save), ('clear', clear)]:
            self.enterContext(patch.object(secret, 'password_' + name + '_sync', function))
        self.sessions._keys = CredentialStore()
        for host, item in [('one', Native()), ('two', object())]:
            collection.for_alias_sync.return_value = item if isinstance(item, Native) else None
            self.assertTrue(self.connect(host).plan)
            self.status, self.error = 400, 'invalid_grant'
            with self.assertRaisesRegex(oauth.Failed, 'invalidGrant'):
                self.browser(host, consent=True).finish()
            self.assertEqual(self.token(host), 'access-' + CLIENT + host)
            self.status = 200
            self.sessions.sign_out(host)
            self.assertFalse(self.sessions.state(host).plan)
        self.assertTrue(records)

    def test_overlapping_expiry_refreshes_each_once_and_survives_restart(self):
        one, two = self.connect(), self.connect('two')
        self.assertNotEqual(one.label, two.label)
        self.now += 85
        self.assertEqual(self.token(), 'access-' + CLIENT + 'one')
        self.assertFalse(self.refresh)
        self.now += 6
        with ThreadPoolExecutor(6) as pool:
            values = list(pool.map(self.token, ['one', 'two'] * 3, timeout=8))
        self.assertEqual(values, ['new-access-' + CLIENT + host for host in ['one', 'two'] * 3])
        self.assertCountEqual(self.refresh, [dict(grant_type='refresh_token', client_id=CLIENT + host,
                                                 refresh_token='refresh-' + CLIENT + host, resource=oauth.RESOURCE)
                                             for host in ('one', 'two')])
        self.restart()
        self.assertEqual(self.sessions.state('one').label, one.label)
        self.assertEqual(self.token(), values[0])
        self.assertEqual(len(self.refresh), 2)
        self.now += 101
        self.token()
        self.assertEqual(self.refresh[-1]['refresh_token'], 'new-refresh-' + CLIENT + 'one')

    def test_history_tag_survives_rotation_and_restart_until_new_sign_in(self):
        first = self.connect()
        tag = self.sessions.history_tag('one', first.generation)
        self.now += 91
        self.token()
        self.assertTrue(self.refresh)
        self.restart()
        self.assertEqual(self.sessions.history_tag('one', 0), tag)
        self.subject = 'different'
        with self.assertRaisesRegex(oauth.Failed, 'differentAccount'):
            self.browser(consent=True).finish()
        self.assertEqual(self.sessions.history_tag('one', 0), tag)
        self.subject = SUB
        newer = self.browser(consent=True).finish()
        self.assertNotEqual(self.sessions.history_tag('one', newer.generation), tag)
        self.assertRaises(oauth.Failed, self.sessions.history_tag, 'one', 0)

    def test_cancel_waiter_and_initiator_during_rotation(self):
        self.connect()
        self.now += 101
        self.release.clear()
        first, second = Gio.Cancellable(), Gio.Cancellable()
        with ThreadPoolExecutor(2) as pool:
            rotating = pool.submit(self.token, 'one', first)
            self.assertTrue(self.begin.wait(3))
            waiting = pool.submit(self.token, 'one', second)
            second.cancel()
            with self.assertRaisesRegex(oauth.Failed, 'cancelled'):
                waiting.result(2)
            first.cancel()
            self.release.set()
            with self.assertRaisesRegex(oauth.Failed, 'cancelled'):
                rotating.result(3)
        self.assertEqual(self.token(), 'new-access-' + CLIENT + 'one')
        self.assertEqual(len(self.refresh), 1)

    def test_pending_retry_wrong_account_and_failed_reauthorization_save(self):
        self.status, self.error = 400, 'invalid_grant'
        with self.assertRaisesRegex(oauth.Failed, 'invalidGrant'):
            self.connect()
        self.restart()
        self.assertEqual(self.sessions.state('one').status, 'pending')
        self.status = 200
        original = self.connect()
        self.assertEqual(self.query['client_id'], [CLIENT + 'one'])
        self.subject = 'someone-else'
        with self.assertRaisesRegex(oauth.Failed, 'differentAccount'):
            self.browser(consent=True).finish()
        self.subject = SUB
        other = self.browser()
        with patch.object(self.keys, 'save_chatgpt_record', side_effect=CredentialError('secret-save')):
            with self.assertRaisesRegex(oauth.Failed, 'keyringLocked'):
                other.finish()
        self.assertEqual(self.sessions.state('one'), original)
        self.restart()
        self.assertEqual(self.token(), 'access-' + CLIENT + 'one')

    def test_no_keyring_or_locked_before_browser_and_one_attempt_until_cancel(self):
        for why, code in [('absent', 'noKeyring'), ('locked', 'keyringLocked')]:
            self.keys.refusing = why
            with self.assertRaisesRegex(oauth.Failed, code):
                self.sessions.start('one')
        self.keys.refusing = None
        with patch.object(self.keys, 'save_chatgpt_record', side_effect=CredentialError()):
            self.assertRaises(oauth.Failed, self.sessions.start, 'one')
        self.assertFalse((self.folder / 'chatgpt-host-id').exists())
        pending = self.sessions.start('one')
        self.assertEqual(self.sessions.state('one').status, 'waiting')
        with self.assertRaisesRegex(oauth.Failed, 'busy'):
            self.sessions.start('two')
        pending.cancel()
        self.assertRaises(oauth.Failed, pending.finish)
        self.sessions.start('two').cancel()
        self.fetch.assert_not_called()

    def test_refresh_failure_keeps_credentials_but_terminal_errors_clear_tokens(self):
        self.connect()
        self.now += 101
        self.status = 503
        with self.assertRaisesRegex(oauth.Failed, 'unreached'):
            self.token()
        self.restart()
        self.assertTrue(self.sessions.state('one').plan)
        for error in (*oauth.UNUSABLE, 'invalid_client'):
            self.status, self.error = 400, error
            client = error == 'invalid_client'
            with self.assertRaisesRegex(oauth.Failed, 'invalidClient' if client else 'invalidGrant'):
                self.token()
            self.assertEqual(self.sessions.state('one').status, 'invalidClient' if client else 'reconnect')
            self.assertNotIn('refresh-', str(self.keys.chatgpt))
            self.status = 200
            self.connect()
            self.assertEqual(self.query['client_id'], [CLIENT + 'one'])
            self.now += 101

    def test_the_window_reads_a_sign_in_being_renewed_as_signed_in(self):
        before = self.connect()
        told = []
        self.sessions.changed = lambda host: told.append(self.sessions.snapshot(host).status)
        self.now += 101
        self.begin.clear()
        self.release.clear()
        with ThreadPoolExecutor(1) as pool:
            asked = pool.submit(self.token)
            try:
                self.assertTrue(self.begin.wait(4))
                self.assertEqual(self.sessions.snapshot('one'), before)
                marker = next(self.folder.glob('chatgpt-session-*')).read_text()
                self.assertEqual(marker.split()[1], 'reconnect')  # what a crash here would leave
            finally:
                self.release.set()
            self.assertEqual(asked.result(4), 'new-access-' + CLIENT + 'one')
        self.assertEqual(self.sessions.snapshot('one'), before)
        self.assertEqual(told, [])
        self.now += 101
        self.status, self.error = 400, 'invalid_grant'
        with self.assertRaisesRegex(oauth.Failed, 'invalidGrant'):
            self.token()
        self.assertEqual(told, ['reconnect'])

    def test_granted_plan_use_is_known_after_a_restart_without_the_keyring(self):
        first = self.connect()
        marker = next(self.folder.glob('chatgpt-session-*'))
        self.restart()
        self.keys.refusing = 'locked'
        self.assertEqual(self.sessions.snapshot('one'), replace(first, generation=0))
        self.assertTrue(self.sessions.connected('one', 0))
        with self.assertRaisesRegex(oauth.Failed, 'keyringLocked'):
            self.token()
        self.keys.refusing = None
        self.assertEqual(self.token(), 'access-' + CLIENT + 'one')
        # An earlier build reads 64 bytes and knows four words. What it writes says nothing of the grant.
        whole = marker.read_bytes()
        self.assertEqual((len(whole[:64].split()), whole[64:]), (4, b'plan unasked'))
        marker.write_bytes(whole[:64])
        self.restart()
        self.assertEqual(self.sessions.snapshot('one').status, 'unchecked')
        self.assertTrue(self.sessions.state('one').plan)
        self.now += 101
        self.token()
        self.assertTrue(self.refresh)
        self.restart()
        self.assertTrue(self.sessions.snapshot('one').plan)
        self.sessions.sign_out('one')
        self.assertNotIn(b'plan', marker.read_bytes())
        self.restart()
        self.assertEqual((self.sessions.snapshot('one').status, self.sessions.snapshot('one').plan), ('out', False))

    def test_the_choice_of_plan_use_stays_with_the_sign_in(self):
        def choice(host='one'):
            state = self.sessions.snapshot(host)
            return state.plan, state.ask, state.after_close
        self.connect()
        marker = next(self.folder.glob('chatgpt-session-*'))
        self.assertEqual(choice(), (True, False, False))
        head = marker.read_bytes()[:64]
        # As a build before this one wrote it, then each choice as it is written and read back, then words not known.
        for words, found in ((b'plan', (True, True, False)), (b'plan unasked', (True, False, False)),
                             (b'plan unasked after', (True, False, True)), (b'plan ask after', (True, True, True)),
                             (b'plan perhaps', (False, True, False)), (b'planned', (False, True, False))):
            with self.subTest(words=words):
                marker.write_bytes(head + words)
                self.restart()
                self.assertEqual(choice(), found)
                self.assertEqual(self.sessions.snapshot('one').status, 'signedIn' if found[0] else 'unchecked')
                if found[0]:
                    self.sessions.choose('one', 0, found[1], found[2])
                    self.assertEqual(marker.read_bytes(), head + words)
        self.assertTrue(self.sessions.state('one').plan)  # a grant found by a check, with no choice known: asked about
        self.assertEqual(choice(), (True, True, False))
        self.sessions.choose('one', self.sessions.generation('one'), False, True)
        self.now += 101
        self.token()
        self.assertEqual((len(self.refresh), choice()), (1, (True, False, True)))
        self.now += 101
        self.status, self.error = 400, 'invalid_grant'
        with self.assertRaisesRegex(oauth.Failed, 'invalidGrant'):
            self.token()
        self.restart()
        self.assertEqual(self.sessions.snapshot('one').status, 'reconnect')
        self.assertFalse(self.sessions.snapshot('one').plan)
        self.status, self.error = 200, None
        self.connect()
        self.assertEqual(choice(), (True, False, True))
        self.grant = 'openid'  # signed in again without plan use: the choice ends with the grant
        self.browser(consent=True).finish()
        self.assertFalse(self.sessions.snapshot('one').plan)
        self.restart()
        self.grant = oauth.SCOPES
        self.browser(consent=True).finish()
        self.assertEqual(choice(), (True, False, False))

    def test_a_remembered_grant_that_the_tokens_lack_is_forgotten(self):
        self.connect()
        records = self.sessions._entry('one').records
        saved = records.read()
        records.save(records.slot, replace(saved, tokens=replace(saved.tokens, scopes=('openid', 'offline_access'))))
        self.restart()
        self.assertTrue(self.sessions.snapshot('one').plan)
        told = []
        self.sessions.changed = lambda host: told.append(self.sessions.snapshot(host).plan)
        with self.assertRaisesRegex(oauth.Failed, 'planOff'):
            self.token()
        self.assertEqual(told, [False])
        self.assertFalse(self.sessions.connected('one', 0))
        self.restart()
        self.assertEqual(self.sessions.snapshot('one').status, 'unchecked')

    def test_grant_loss_disables_use_until_deliberate_consent(self):
        before = self.connect()
        self.now += 101
        self.grant = 'openid offline_access'
        self.assertRaises(oauth.Failed, self.token)
        after = self.sessions.state('one')
        self.assertFalse(after.plan)
        self.assertGreater(after.generation, before.generation)
        self.assertRaises(oauth.Failed, self.token)
        self.assertEqual(len(self.refresh), 1)
        self.grant = oauth.SCOPES
        self.assertTrue(self.browser(consent=True).finish().plan)
        self.assertEqual(self.query['prompt'], ['consent'])

    def test_failed_rotation_write_cannot_restore_old_token_on_restart(self):
        self.connect()
        self.now += 101
        with patch.object(self.keys, 'save_chatgpt_record', side_effect=CredentialError('secret-value')):
            with self.assertRaisesRegex(oauth.Failed, 'reconnect'):
                self.token()
        self.restart()
        self.assertEqual(self.sessions.state('one').status, 'reconnect')
        self.assertRaises(oauth.Failed, self.token)
        self.assertEqual(len(self.refresh), 1)
        self.assertTrue(self.connect().plan)

    def test_sign_out_cancels_active_and_pending_only_for_that_registration(self):
        a, b = self.connect(), self.connect('two')
        pending = self.browser()
        first, second = Gio.Cancellable(), Gio.Cancellable()
        with self.sessions.authorization('one', first, a.generation), self.sessions.authorization('two', second, b.generation):
            self.assertTrue(self.sessions.sign_out('one'))
            self.assertTrue(first.is_cancelled())
            self.assertFalse(second.is_cancelled())
        self.assertRaises(oauth.Failed, pending.finish)
        self.assertEqual(self.revoked, [dict(token='refresh-' + CLIENT + 'one', token_type_hint='refresh_token',
                                             client_id=CLIENT + 'one')])
        self.assertRaises(oauth.Failed, self.token)
        self.assertEqual(self.token('two'), 'access-' + CLIENT + 'two')
        self.storage.delete_host('one')
        self.assertFalse(any(host == 'one' for host, slot in self.keys.chatgpt))
        self.assertEqual(self.keys.lookup('api', 'reference'), 'private-key-example')
        self.assertEqual(self.token('two'), 'access-' + CLIENT + 'two')

    def test_revocation_temporary_failures_and_untrusted_endpoint_still_clear_locally(self):
        for endpoint, count in ((REVOKE, 3), ('https://example.invalid/other', 0)):
            self.connect()
            self.endpoint, self.remote = endpoint, 503
            self.revoked.clear()
            self.assertFalse(self.sessions.sign_out('one'))
            self.assertEqual(len(self.revoked), count)
            self.assertIn(CLIENT, str(self.keys.chatgpt))
            self.assertNotIn('refresh-', str(self.keys.chatgpt))
            self.assertEqual(self.sessions.state('one').status, 'out')

    def test_delete_failure_disables_host_across_restart_until_retry(self):
        self.connect()
        self.keys.refusing = 'locked'
        self.assertRaises(CredentialError, self.storage.delete_host, 'one')
        self.keys.refusing = None
        self.restart()
        self.assertEqual(self.sessions.state('one').status, 'cleanup')
        self.assertRaises(oauth.Failed, self.token)
        self.assertRaises(oauth.Failed, self.browser)
        self.storage.delete_host('one')
        self.assertIsNone(self.storage.get_host('one'))
        self.assertFalse(self.keys.chatgpt)

    def test_delete_while_exchange_finishes_cannot_restore_registration(self):
        self.connect()
        pending = self.browser()
        exchange = oauth.exchange
        self.release.clear()

        def blocked(*args):
            result = exchange(*args)
            self.begin.set()
            self.assertTrue(self.release.wait(4))
            return result

        with patch.object(oauth, 'exchange', side_effect=blocked), ThreadPoolExecutor(1) as pool:
            late = pool.submit(pending.finish)
            self.assertTrue(self.begin.wait(3))
            self.storage.delete_host('one')
            self.release.set()
            self.assertRaises(oauth.Failed, late.result, 4)
        self.assertFalse(self.keys.chatgpt)
        self.assertIsNone(self.storage.get_host('one'))

    def test_refresh_racing_sign_out_disables_before_revoking_rotated_token(self):
        before = self.connect()
        cancel = Gio.Cancellable()
        ended = threading.Event()
        cancel.connect(ended.set)
        with self.sessions.authorization('one', cancel, before.generation), ThreadPoolExecutor(2) as pool:
            self.now += 101
            self.release.clear()
            rotating = pool.submit(self.token)
            self.assertTrue(self.begin.wait(3))
            leaving = pool.submit(self.sessions.sign_out, 'one')
            self.assertTrue(ended.wait(3))
            self.assertEqual(self.sessions.state('one').status, 'cleanup')
            self.assertRaises(oauth.Failed, self.token)
            self.release.set()
            self.assertRaises(oauth.Failed, rotating.result, 4)
            self.assertTrue(leaving.result(4))
        self.assertEqual(self.revoked[0]['token'], 'new-refresh-' + CLIENT + 'one')
        self.restart()
        self.assertRaises(oauth.Failed, self.token)

    def test_shutdown_cancels_requests_and_waiting_browser(self):
        before = self.connect()
        pending = self.browser('two')
        cancel = Gio.Cancellable()
        with self.sessions.authorization('one', cancel, before.generation):
            self.context.cancel_requests()
            self.assertTrue(cancel.is_cancelled())
            self.assertRaises(oauth.Failed, pending.finish)
        self.assertRaises(oauth.Failed, self.token)

    def test_cancelling_during_keyring_write_discards_staged_replacement(self):
        self.connect()
        original = self.keys.chatgpt.copy()
        pending = self.browser()
        save = self.keys.save_chatgpt_record

        def cancel(*args, **kwargs):
            save(*args, **kwargs)
            pending.cancel()

        with patch.object(self.keys, 'save_chatgpt_record', side_effect=cancel):
            self.assertRaises(oauth.Failed, pending.finish)
        self.assertEqual(self.keys.chatgpt, original)
        self.restart()
        self.assertTrue(self.sessions.state('one').plan)

    def test_cleanup_after_committing_replacement_is_retryable(self):
        self.connect()
        attempt = self.browser()
        with patch.object(self.keys, 'clear_chatgpt_record', side_effect=CredentialError()):
            self.assertEqual(attempt.finish().status, 'cleanup')
        self.restart()
        self.assertRaises(oauth.Failed, self.token)
        self.assertTrue(self.sessions.sign_out('one'))
        self.assertFalse(self.sessions.sign_out('one'))
        self.assertNotIn('refresh-', str(self.keys.chatgpt))

    def test_marker_failure_cancels_and_blocks_requests_until_retry(self):
        before = self.connect()
        cancel = Gio.Cancellable()
        with self.sessions.authorization('one', cancel, before.generation):
            with patch('src.chatgpt_records.os.replace', side_effect=OSError()):
                self.assertRaises(oauth.Failed, self.sessions.sign_out, 'one')
            self.assertTrue(cancel.is_cancelled())
        self.assertRaises(oauth.Failed, self.token)
        self.sessions.sign_out('one')
        self.assertEqual(self.sessions.state('one').status, 'out')

    def test_no_secrets_in_records_errors_files_or_output(self):
        output = io.StringIO()
        with redirect_stdout(output), redirect_stderr(output), self.assertNoLogs():
            attempt = self.browser()
            state = attempt.finish()
            self.now += 101
            self.status, self.error = 400, 'invalid_grant'
            with self.assertRaises(oauth.Failed) as caught:
                self.token()
        text = repr((attempt, state, self.storage.get_all_hosts(), self.sessions.state('one'), caught.exception,
                     output.getvalue()))
        secrets = (CLIENT, SUB, EMAIL, self.identity, 'secret-diagnostic', 'secret-code', attempt.address,
                   self.query['state'][0], self.query['nonce'][0], 'private-key-example')
        for secret in secrets:
            self.assertFalse(secret in text or any(secret in value for value in os.environ.values()))
        for path in self.folder.rglob('*'):
            if path.is_file():
                self.assertLess(path.stat().st_size, 16 * 1024 * 1024)
                with path.open('rb') as stream:
                    content = stream.read(16 * 1024 * 1024)
                    self.assertFalse(any(secret.encode() in content for secret in secrets), path.name)


class LibsecretTests(unittest.TestCase):
    def test_separate_schema_locked_missing_absent_file_backend_and_incomplete_clear(self):
        store = CredentialStore()
        secret = credentials.Secret
        locked = SimpleNamespace(get_locked=lambda: True)
        collection = self.enterContext(patch.object(secret, 'Collection'))
        collection.for_alias_sync.return_value = locked
        search = self.enterContext(patch.object(secret, 'password_search_sync', return_value=[]))
        lookup = self.enterContext(patch.object(secret, 'password_lookup_sync', return_value='fake-secret'))
        save = self.enterContext(patch.object(secret, 'password_store_sync', return_value=True))
        self.enterContext(patch.object(secret, 'password_clear_sync'))
        self.assertRaises(CredentialError, store.chatgpt_record, 'one', 'a')
        self.assertEqual(store.keyring, 'locked')
        lookup.assert_not_called()
        search.side_effect = GLib.Error('fake-secret', 'g-dbus-error-quark', 0)
        with self.assertRaises(CredentialError) as caught:
            store.chatgpt_record('one', 'a')
        self.assertEqual(store.keyring, 'absent')
        self.assertNotIn('fake-secret', repr(caught.exception))
        search.side_effect = None
        search.return_value = [object()]
        store.save_chatgpt_record('one', 'a', 'fake-secret')
        schema, attrs = save.call_args.args[:2]
        self.assertEqual((schema.name, attrs), (credentials.CHATGPT_SCHEMA, {'host': 'one', 'slot': 'a'}))
        self.assertEqual(store.chatgpt_record('one', 'a'), 'fake-secret')
        self.assertRaises(CredentialError, store.clear_chatgpt_record, 'one', 'a')
        search.return_value = []
        store.clear_chatgpt_record('one', 'a')
