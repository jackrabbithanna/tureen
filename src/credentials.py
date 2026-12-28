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
# An outside MCP server's secret values (step 6, WP-150): each environment value or header marked secret, under a
# schema of its own, named by the server's id, the part of its row (`environment` or `headers`) and the value's name.
SERVER_SCHEMA = 'io.github.jackrabbithanna.Tureen.McpServerSecret'
SERVER_PARTS = ('environment', 'headers')
# And the part of a sign-in to it (step 16, WP-357), which its row does not hold: the tokens, the secret of a client id the
# person gave, and Tureen's registrations (`mcp.sign_in`).
SIGN_IN = 'signIn'
# A granted folder's secret environment values (step 7, WP-175), given to the commands run in it: under a schema of
# their own, named by the folder's id and the value's name.
FOLDER_SCHEMA = 'io.github.jackrabbithanna.Tureen.FolderSecret'
# SkillsMP's one token (step 13, WP-309), the person's own, for its searches alone: under a schema of its own too.
SKILLSMP_SCHEMA = 'io.github.jackrabbithanna.Tureen.SkillsMPToken'
SKILLSMP_ATTRIBUTES = {'service': 'skillsmp'}
CHATGPT_SCHEMA = 'io.github.jackrabbithanna.Tureen.ChatGPT'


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
        self.chatgpt_schema = Secret.Schema.new(CHATGPT_SCHEMA, Secret.SchemaFlags.NONE,
                                                {key: Secret.SchemaAttributeType.STRING for key in ("host", "slot")})
        self.schema = Secret.Schema.new(
            'io.github.jackrabbithanna.Tureen.ApiKey', Secret.SchemaFlags.NONE,
            {'credential': Secret.SchemaAttributeType.STRING})
        self.token_schema = Secret.Schema.new(TOKEN_SCHEMA, Secret.SchemaFlags.NONE,
                                              {'listener': Secret.SchemaAttributeType.STRING})
        self.server_schema = Secret.Schema.new(SERVER_SCHEMA, Secret.SchemaFlags.NONE,
                                               {'server': Secret.SchemaAttributeType.STRING,
                                                'part': Secret.SchemaAttributeType.STRING,
                                                'name': Secret.SchemaAttributeType.STRING})
        self.folder_schema = Secret.Schema.new(FOLDER_SCHEMA, Secret.SchemaFlags.NONE,
                                               {'folder': Secret.SchemaAttributeType.STRING,
                                                'name': Secret.SchemaAttributeType.STRING})
        self.skillsmp_schema = Secret.Schema.new(SKILLSMP_SCHEMA, Secret.SchemaFlags.NONE,
                                                 {'service': Secret.SchemaAttributeType.STRING})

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

    @staticmethod
    def _server_attributes(server_id, part=None, name=None) -> dict:
        if part is not None and part not in (*SERVER_PARTS, SIGN_IN):
            raise ValueError(f'No part {part!r} of a server keeps secrets')
        attributes = {'server': server_id}
        if part is not None:
            attributes['part'] = part
        if name is not None:
            attributes['name'] = name
        return attributes

    def server_secret(self, server_id, part, name, cancellable=None):
        """The value an outside MCP server's row marks secret, in `part` (`environment` or `headers`) under `name`, or a
        part of its sign-in (`SIGN_IN`), or None when the keyring keeps none. CredentialError when the keyring could not be read, `keyring` then saying
        whether it is locked or absent. No value is in a message."""
        try:
            found = Secret.password_lookup_sync(self.server_schema, self._server_attributes(server_id, part, name),
                                                cancellable)
        except GLib.Error as error:
            self.keyring = _state(error)
            raise CredentialError('The keyring could not be read') from None
        self.keyring = AVAILABLE
        return found or None

    def save_server_secret(self, server_id, part, name, value, cancellable=None):
        """Keep a server's secret value, in place of any kept under the same names; CredentialError when the keyring
        could not keep it, `keyring` saying why."""
        try:
            saved = Secret.password_store_sync(self.server_schema, self._server_attributes(server_id, part, name),
                                               Secret.COLLECTION_DEFAULT, f'Tureen MCP server {part}: {name}', value,
                                               cancellable)
            self.keyring = AVAILABLE if saved else LOCKED
            if saved:
                return
        except GLib.Error as error:
            self.keyring = _state(error)
        raise CredentialError('The keyring could not keep the value')

    def clear_server_secrets(self, server_id, part=None, name=None, cancellable=None):
        """Remove a server's secret values: every one, those of `part`, or the one under `name` in `part`.
        CredentialError when the keyring could not remove them all (a locked item stays), `keyring` saying why."""
        attributes = self._server_attributes(server_id, part, name)
        try:
            Secret.password_clear_sync(self.server_schema, attributes, cancellable)
            # As for a host's key: clear() only removes unlocked items, so look for what is left without reading it.
            remaining = Secret.password_search_sync(self.server_schema, attributes, Secret.SearchFlags.ALL,
                                                    cancellable)
        except GLib.Error as error:
            self.keyring = _state(error)
            raise CredentialError('The keyring could not remove the values') from None
        self.keyring = LOCKED if remaining else AVAILABLE
        if remaining:
            raise CredentialError('The keyring could not remove the values')

    @staticmethod
    def _folder_attributes(folder_id, name=None) -> dict:
        attributes = {'folder': str(folder_id)}
        if name is not None:
            attributes['name'] = name
        return attributes

    def folder_secret(self, folder_id, name, cancellable=None):
        """The environment value a granted folder's row marks secret under `name`, or None when the keyring keeps
        none. CredentialError when the keyring could not be read, `keyring` then saying whether it is locked or
        absent. No value is in a message."""
        try:
            found = Secret.password_lookup_sync(self.folder_schema, self._folder_attributes(folder_id, name),
                                                cancellable)
        except GLib.Error as error:
            self.keyring = _state(error)
            raise CredentialError('The keyring could not be read') from None
        self.keyring = AVAILABLE
        return found or None

    def save_folder_secret(self, folder_id, name, value, cancellable=None):
        """Keep a folder's secret value, in place of any kept under the same name; CredentialError when the keyring
        could not keep it, `keyring` saying why."""
        try:
            saved = Secret.password_store_sync(self.folder_schema, self._folder_attributes(folder_id, name),
                                               Secret.COLLECTION_DEFAULT, f'Tureen folder environment: {name}', value,
                                               cancellable)
            self.keyring = AVAILABLE if saved else LOCKED
            if saved:
                return
        except GLib.Error as error:
            self.keyring = _state(error)
        raise CredentialError('The keyring could not keep the value')

    def clear_folder_secrets(self, folder_id, name=None, cancellable=None):
        """Remove a folder's secret values: every one, or the one under `name`. CredentialError when the keyring could
        not remove them all (a locked item stays), `keyring` saying why."""
        attributes = self._folder_attributes(folder_id, name)
        try:
            Secret.password_clear_sync(self.folder_schema, attributes, cancellable)
            remaining = Secret.password_search_sync(self.folder_schema, attributes, Secret.SearchFlags.ALL,
                                                    cancellable)
        except GLib.Error as error:
            self.keyring = _state(error)
            raise CredentialError('The keyring could not remove the values') from None
        self.keyring = LOCKED if remaining else AVAILABLE
        if remaining:
            raise CredentialError('The keyring could not remove the values')

    def has_skillsmp_token(self, cancellable=None):
        """Whether the keyring keeps a token of SkillsMP's, told without reading it, so that no unlock is asked for.
        `keyring` then says whether that one is locked, or, where there is none, the collection it would be kept in.
        CredentialError when the keyring could not be asked."""
        try:
            found = Secret.password_search_sync(self.skillsmp_schema, dict(SKILLSMP_ATTRIBUTES), Secret.SearchFlags.NONE,
                                                cancellable)
        except GLib.Error as error:
            self.keyring = _state(error)
            raise CredentialError('The keyring could not be read') from None
        # An item of the keyring's service says whether it is locked; one of the portal's own file has no such state.
        locked = isinstance(found[0], Secret.Item) and found[0].get_locked() if found else self._default_locked(cancellable)
        self.keyring = LOCKED if locked else AVAILABLE
        return bool(found)

    @staticmethod
    def _default_locked(cancellable):
        """Whether the keyring's default collection is locked, asked without an unlock. No for one that cannot be asked, as the
        portal's own file, or that is not made yet: a save then says how it is."""
        try:
            found = Secret.Collection.for_alias_sync(None, Secret.COLLECTION_DEFAULT, Secret.CollectionFlags.NONE, cancellable)
        except GLib.Error:
            return False
        return found is not None and found.get_locked()

    def skillsmp_token(self, cancellable=None):
        """SkillsMP's token as the keyring keeps it, or None when it keeps none. CredentialError when the keyring could not
        be read, `keyring` then saying whether it is locked or absent; a locked one is not asked to be unlocked, as a search
        goes on without the token. The token is in no message."""
        if not self.has_skillsmp_token(cancellable):
            return None
        if self.keyring == LOCKED:
            raise CredentialError('The keyring could not be read')
        try:
            found = Secret.password_lookup_sync(self.skillsmp_schema, dict(SKILLSMP_ATTRIBUTES), cancellable)
        except GLib.Error as error:
            self.keyring = _state(error)
            raise CredentialError('The keyring could not be read') from None
        return found or None

    def save_skillsmp_token(self, token, cancellable=None):
        """Keep `token` as SkillsMP's, in place of any kept before; CredentialError when the keyring could not keep it,
        `keyring` saying why."""
        try:
            saved = Secret.password_store_sync(self.skillsmp_schema, dict(SKILLSMP_ATTRIBUTES), Secret.COLLECTION_DEFAULT,
                                               'Tureen SkillsMP token', token, cancellable)
            self.keyring = AVAILABLE if saved else LOCKED
            if saved:
                return
        except GLib.Error as error:
            self.keyring = _state(error)
        raise CredentialError('The keyring could not keep the token')

    def clear_skillsmp_token(self, cancellable=None):
        """Remove SkillsMP's token. CredentialError when the keyring could not (a locked item stays), `keyring` saying
        why."""
        try:
            Secret.password_clear_sync(self.skillsmp_schema, dict(SKILLSMP_ATTRIBUTES), cancellable)
            remaining = Secret.password_search_sync(self.skillsmp_schema, dict(SKILLSMP_ATTRIBUTES), Secret.SearchFlags.ALL,
                                                    cancellable)
        except GLib.Error as error:
            self.keyring = _state(error)
            raise CredentialError('The keyring could not remove the token') from None
        self.keyring = LOCKED if remaining else AVAILABLE
        if remaining:
            raise CredentialError('The keyring could not remove the token')

    def chatgpt_record(self, host_id, slot, cancellable=None):
        """Read one ChatGPT record. A locked or ambiguous entry must never look like a new registration."""
        attributes = {'host': host_id, 'slot': slot}
        try:
            found = Secret.password_search_sync(self.chatgpt_schema, attributes, Secret.SearchFlags.ALL, cancellable)
            if not found:
                if not self._default_locked(cancellable):
                    self.keyring = AVAILABLE
                    return None
            elif len(found) == 1 and not (isinstance(found[0], Secret.Item) and found[0].get_locked()):
                value = Secret.password_lookup_sync(self.chatgpt_schema, attributes, cancellable)
                if value:
                    self.keyring = AVAILABLE
                    return value
            self.keyring = LOCKED
        except GLib.Error as error:
            self.keyring = _state(error)
        raise CredentialError(self.keyring)

    def save_chatgpt_record(self, host_id, slot, value, cancellable=None):
        attributes = {'host': host_id, 'slot': slot}
        try:
            if Secret.password_store_sync(self.chatgpt_schema, attributes, Secret.COLLECTION_DEFAULT,
                                          'Tureen ChatGPT', value, cancellable):
                self.keyring = AVAILABLE
                return
            self.keyring = LOCKED
        except GLib.Error as error:
            self.keyring = _state(error)
        raise CredentialError(self.keyring)

    def clear_chatgpt_record(self, host_id, slot, cancellable=None):
        attributes = {'host': host_id, 'slot': slot}
        try:
            Secret.password_clear_sync(self.chatgpt_schema, attributes, cancellable)
            remaining = Secret.password_search_sync(self.chatgpt_schema, attributes, Secret.SearchFlags.ALL, cancellable)
            self.keyring = LOCKED if remaining else AVAILABLE
            if not remaining:
                return
        except GLib.Error as error:
            self.keyring = _state(error)
        raise CredentialError(self.keyring)
