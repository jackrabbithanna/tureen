"""Per-host secrets, isolated from host records and conversation persistence."""
from gettext import gettext as _
from threading import RLock

import gi

gi.require_version('Secret', '1')
from gi.repository import GLib, Secret

from .keys import CredentialError, check_key

__all__ = ['AVAILABLE', 'ABSENT', 'CredentialError', 'CredentialStore', 'LOCKED']

# What the keyring was found to be the last time it was asked (`CredentialStore.keyring`): it answered; it is
# there and locked (or the person dismissed its unlock prompt); or no keyring service could be reached.
AVAILABLE, LOCKED, ABSENT = 'available', 'locked', 'absent'
# MCP over HTTP's one token (step 5, WP-140), kept under a schema of its own: no host's key is ever taken for it.
TOKEN_SCHEMA = 'io.github.jackrabbithanna.Tureen.HttpToken'
TOKEN_ATTRIBUTES = {'listener': 'mcp-http'}


def _state(error):
    """The keyring's state as a GLib.Error from it shows it."""
    if error.domain == 'secret-error' and error.code == Secret.Error.IS_LOCKED:
        return LOCKED
    return ABSENT if error.domain in ('g-dbus-error-quark', 'g-io-error-quark') else LOCKED


class CredentialStore:
    def __init__(self):
        self._session = {}
        self._lock = RLock()
        # Learnt from the keyring's answers, never by asking it for nothing: until it is first asked, available.
        self.keyring = AVAILABLE
        self.schema = Secret.Schema.new(
            'io.github.jackrabbithanna.Tureen.ApiKey', Secret.SchemaFlags.NONE,
            {'credential': Secret.SchemaAttributeType.STRING})
        self.token_schema = Secret.Schema.new(TOKEN_SCHEMA, Secret.SchemaFlags.NONE,
                                              {'listener': Secret.SchemaAttributeType.STRING})

    validate = staticmethod(check_key)

    def has_session(self, host_id):
        with self._lock:
            return host_id in self._session

    def set_session(self, host_id, key):
        with self._lock:
            self._session[host_id] = self.validate(key)

    def forget_session(self, host_id):
        with self._lock:
            self._session.pop(host_id, None)

    def lookup(self, host_id, reference, cancellable=None):
        with self._lock:
            key = self._session.get(host_id)
        if key:
            return key
        if reference:
            try:
                key = Secret.password_lookup_sync(self.schema, {'credential': reference}, cancellable)
                self.keyring = AVAILABLE
            except GLib.Error as error:
                self.keyring = _state(error)
                raise CredentialError(_('Could not access the keyring. Edit this host to retry or enter a session-only key.')) from None
        if not key:
            raise CredentialError(_('An API key is required. Edit this host to enter one.'))
        return self.validate(key)

    def save(self, reference, key, cancellable=None):
        key = self.validate(key)
        try:
            saved = Secret.password_store_sync(self.schema, {'credential': reference},
                                               Secret.COLLECTION_DEFAULT, 'Tureen API key',
                                               key, cancellable)
            self.keyring = AVAILABLE if saved else LOCKED
            if saved:
                return
        except GLib.Error as error:
            self.keyring = _state(error)
        raise CredentialError(_('Could not save the API key in the keyring. Retry or use it for this session.'))

    def clear(self, reference, cancellable=None):
        if reference:
            try:
                attributes = {'credential': reference}
                Secret.password_clear_sync(self.schema, attributes, cancellable)
                # clear() only removes unlocked items. Search without retrieving
                # secrets so a locked item cannot be orphaned by deleting its host.
                remaining = Secret.password_search_sync(self.schema, attributes,
                                                        Secret.SearchFlags.ALL, cancellable)
                self.keyring = LOCKED if remaining else AVAILABLE
                if remaining:
                    raise CredentialError(_('Could not remove the saved API key. Unlock the keyring and retry.'))
            except GLib.Error as error:
                self.keyring = _state(error)
                raise CredentialError(_('Could not remove the saved API key. Unlock the keyring and retry.')) from None

    def http_token(self, cancellable=None):
        """MCP over HTTP's token as the keyring keeps it, or None when it keeps none. CredentialError when the keyring
        could not be read, `keyring` then saying whether it is locked or absent. The token is in no message."""
        try:
            found = Secret.password_lookup_sync(self.token_schema, dict(TOKEN_ATTRIBUTES), cancellable)
        except GLib.Error as error:
            self.keyring = _state(error)
            raise CredentialError('The keyring could not be read') from None
        self.keyring = AVAILABLE
        return found or None

    def save_http_token(self, token, cancellable=None):
        """Keep `token` as MCP over HTTP's, in place of any kept before; CredentialError when the keyring could not
        keep it, `keyring` saying why."""
        try:
            saved = Secret.password_store_sync(self.token_schema, dict(TOKEN_ATTRIBUTES), Secret.COLLECTION_DEFAULT,
                                               'Tureen MCP over HTTP token', token, cancellable)
            self.keyring = AVAILABLE if saved else LOCKED
            if saved:
                return
        except GLib.Error as error:
            self.keyring = _state(error)
        raise CredentialError('The keyring could not keep the token')
