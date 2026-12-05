"""MCP over HTTP's token (step 5, WP-140): how the keyring keeps it (`credentials.CredentialStore.http_token`,
`save_http_token`, with libsecret's calls patched: no test reaches the desktop's keyring), and how the daemon holds it
(`mcp.http_token.HttpToken`, over keys in memory): made once from the system's random source, read once, made anew in
place of the old, none while the keyring is locked or absent and read again at the next look, each change of the
keyring said once, and the token in no log line."""
import logging
import re
import unittest
from unittest.mock import patch

from gi.repository import GLib

from host_kit import MemoryKeys
from src import credentials
from src.credentials import CredentialError, CredentialStore
from src.mcp import http_token
from src.mcp.http_token import HttpToken

LOCKED = GLib.Error('Cannot get secret of a locked object', 'secret-error', credentials.Secret.Error.IS_LOCKED)
ABSENT = GLib.Error('The name is not activatable', 'g-dbus-error-quark', 2)


class KeyringTests(unittest.TestCase):
    def test_the_token_is_read_under_its_own_schema_and_none_when_none_is_kept(self):
        store = CredentialStore()
        with patch.object(credentials.Secret, 'password_lookup_sync', return_value='kept') as lookup:
            self.assertEqual(store.http_token(), 'kept')
        schema, attributes, _cancellable = lookup.call_args.args
        self.assertIs(schema, store.token_schema)
        self.assertIsNot(schema, store.schema)  # no host's key is taken for it
        self.assertEqual((schema.name, attributes), (credentials.TOKEN_SCHEMA, {'listener': 'mcp-http'}))
        with patch.object(credentials.Secret, 'password_lookup_sync', return_value=None):
            self.assertIsNone(store.http_token())
        self.assertEqual(store.keyring, credentials.AVAILABLE)

    def test_a_locked_or_absent_keyring_is_told_apart_and_named_in_no_message(self):
        store = CredentialStore()
        for error, state in ((LOCKED, credentials.LOCKED), (ABSENT, credentials.ABSENT)):
            with self.subTest(state=state):
                with patch.object(credentials.Secret, 'password_lookup_sync', side_effect=error), \
                        self.assertRaises(CredentialError) as refused:
                    store.http_token()
                self.assertEqual(store.keyring, state)
                self.assertEqual(str(refused.exception), 'The keyring could not be read')
                with patch.object(credentials.Secret, 'password_store_sync', side_effect=error), \
                        self.assertRaises(CredentialError) as refused:
                    store.save_http_token('a-secret-token')
                self.assertEqual(store.keyring, state)
                self.assertNotIn('a-secret-token', str(refused.exception))

    def test_a_token_is_kept_or_said_locked_when_the_keyring_declines(self):
        store = CredentialStore()
        with patch.object(credentials.Secret, 'password_store_sync', return_value=True) as kept:
            store.save_http_token('a-secret-token')
        schema, attributes, collection, _label, token, _cancellable = kept.call_args.args
        self.assertEqual((schema, attributes, collection, token),
                         (store.token_schema, {'listener': 'mcp-http'}, credentials.Secret.COLLECTION_DEFAULT,
                          'a-secret-token'))
        with patch.object(credentials.Secret, 'password_store_sync', return_value=False), \
                self.assertRaises(CredentialError):
            store.save_http_token('a-secret-token')
        self.assertEqual(store.keyring, credentials.LOCKED)


class HttpTokenTests(unittest.TestCase):
    def setUp(self):
        self.keys = MemoryKeys()
        self.changes = 0
        self.token = HttpToken(self.keys, self.changed)
        # Every record of the token's module and the daemon's, whatever its level.
        self.records: list = []
        handler = logging.Handler(logging.DEBUG)
        handler.emit = self.records.append  # type: ignore[method-assign]
        root = logging.getLogger()
        root.addHandler(handler)
        level = root.level
        root.setLevel(logging.DEBUG)
        self.addCleanup(root.setLevel, level)
        self.addCleanup(root.removeHandler, handler)

    def changed(self):
        self.changes += 1

    def logged(self) -> list:
        return [record.getMessage() for record in self.records]

    def assertNowhere(self, *tokens):
        for token in tokens:
            self.assertFalse([line for line in self.logged() if token in line])

    def test_one_is_made_from_the_random_source_once_and_read_once(self):
        self.assertIsNone(self.token.value())
        self.assertIsNone(self.token.load(make_one=False))
        self.assertIsNone(self.token.value())  # shown only, none is made
        with patch.object(http_token.secrets, 'token_urlsafe', wraps=http_token.secrets.token_urlsafe) as random:
            self.assertIsNone(self.token.load())
        random.assert_called_once_with(32)
        made = self.keys.token
        self.assertRegex(made, re.compile(r'^[A-Za-z0-9_-]{43}$'))
        self.assertEqual(self.token.value(), made)
        self.assertEqual(self.changes, 1)
        reads = self.keys.token_reads
        for _ in range(3):
            self.assertIsNone(self.token.load())
        self.assertEqual((self.keys.token_reads, self.token.value(), self.changes), (reads, made, 1))
        # One kept from before is the one held: none is made.
        again = HttpToken(MemoryKeys())
        again.credentials.token = made
        self.assertIsNone(again.load())
        self.assertEqual(again.value(), made)
        self.assertNowhere(made)

    def test_a_new_one_replaces_the_old_at_once(self):
        self.token.load()
        old = self.token.value()
        new = self.token.renew()
        self.assertNotEqual(new, old)
        self.assertEqual((self.token.value(), self.keys.token, self.changes), (new, new, 2))
        self.assertNowhere(old, new)

    def test_a_locked_keyring_gives_none_said_once_and_is_read_again_at_the_next_look(self):
        self.keys.refusing = credentials.LOCKED
        for _ in range(3):
            self.assertEqual(self.token.load(), credentials.LOCKED)
        self.assertEqual((self.token.value(), self.token.keyring, self.keys.token_reads), (None, 'locked', 3))
        self.keys.refusing = credentials.ABSENT
        self.assertEqual(self.token.load(), credentials.ABSENT)
        self.keys.refusing = None
        self.assertIsNone(self.token.load())
        made = self.keys.token
        self.assertEqual((self.token.value(), self.token.keyring), (made, 'available'))
        said = [line for line in self.logged() if 'keyring' in line.lower()]
        self.assertEqual(said, ['The keyring is locked: MCP over HTTP has no token and stays off',
                                'No keyring could be reached: MCP over HTTP has no token and stays off',
                                'The keyring answers again: MCP over HTTP can have its token',
                                'A token for MCP over HTTP was made and kept in the keyring'])
        self.assertEqual(self.changes, 3)  # locked, absent, then made
        # A new one the keyring cannot keep: refused, the one held kept and still the keyring's.
        self.keys.refusing = credentials.LOCKED
        with self.assertRaises(CredentialError):
            self.token.renew()
        self.assertEqual((self.token.value(), self.keys.token, self.token.keyring), (made, made, 'locked'))
        self.assertIsNone(self.token.load())  # the token held still serves
        self.assertNowhere(made)


if __name__ == '__main__':
    unittest.main()
