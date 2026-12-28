"""What the tests of the views on hosts and models share: an engine for an application context made without a
runtime (the views reach hosts, models and settings through its calls), the host editor's types as `hosts/list`
gives them, and a store of keys in memory that never asks the desktop's keyring."""
from typing import Optional

from src.credentials import AVAILABLE, LOCKED, CredentialError, CredentialStore
from src.directory import HostType
from src.engine.engine import Engine
from src.engine.hosts import host_type
from src.providers import PROVIDERS


class MemoryKeys(CredentialStore):
    """Keys kept in a dictionary; `unavailable` makes it refuse as a locked keyring does. MCP over HTTP's token is
    kept in `token`; `refusing` (`credentials.LOCKED` or `ABSENT`) makes its reads and writes fail as a keyring found so
    does, saying so in `keyring`. An outside MCP server's secret values are kept in `server_secrets`, by (server id,
    part, name), and refused alike with `unavailable` or `refusing`; a granted folder's in `folder_secrets`, by (folder
    id as text, name), refused alike. SkillsMP's token is kept in `skillsmp`, and refused as MCP over HTTP's is; whether one is
    there is told while locked, as the keyring tells it.

    Every public method of `CredentialStore` that asks the keyring is overridden here (`test_skillsmp.KeyringTests` holds it):
    one that is not would reach the desktop's."""

    def __init__(self, saved=None):
        super().__init__()
        self.saved = saved if saved is not None else {}
        self.unavailable = False
        self.token: Optional[str] = None
        self.refusing: Optional[str] = None
        self.token_reads = 0
        self.server_secrets: dict = {}
        self.chatgpt: dict = {}
        self.folder_secrets: dict = {}
        self.skillsmp: Optional[str] = None

    def chatgpt_record(self, host_id, slot, cancellable=None):
        self._server_refused("read")
        return self.chatgpt.get((host_id, slot))

    def save_chatgpt_record(self, host_id, slot, value, cancellable=None):
        self._server_refused("save")
        self.chatgpt[host_id, slot] = value

    def clear_chatgpt_record(self, host_id, slot, cancellable=None):
        self._server_refused("clear")
        self.chatgpt.pop((host_id, slot), None)

    def http_token(self, cancellable=None):
        self.token_reads += 1
        if self.refusing:
            self.keyring = self.refusing
            raise CredentialError('The keyring could not be read')
        self.keyring = AVAILABLE
        return self.token

    def save_http_token(self, token, cancellable=None):
        if self.refusing:
            self.keyring = self.refusing
            raise CredentialError('The keyring could not keep the token')
        self.keyring = AVAILABLE
        self.token = token

    def _server_refused(self, message):
        if self.unavailable or self.refusing:
            self.keyring = self.refusing or LOCKED
            raise CredentialError(message)
        self.keyring = AVAILABLE

    def server_secret(self, server_id, part, name, cancellable=None):
        self._server_attributes(server_id, part, name)
        self._server_refused('The keyring could not be read')
        return self.server_secrets.get((server_id, part, name))

    def save_server_secret(self, server_id, part, name, value, cancellable=None):
        self._server_attributes(server_id, part, name)
        self._server_refused('The keyring could not keep the value')
        self.server_secrets[(server_id, part, name)] = value

    def clear_server_secrets(self, server_id, part=None, name=None, cancellable=None):
        self._server_attributes(server_id, part, name)
        self._server_refused('The keyring could not remove the values')
        for key in [key for key in self.server_secrets
                    if key[0] == server_id and part in (None, key[1]) and name in (None, key[2])]:
            del self.server_secrets[key]

    def folder_secret(self, folder_id, name, cancellable=None):
        self._server_refused('The keyring could not be read')
        return self.folder_secrets.get((str(folder_id), name))

    def save_folder_secret(self, folder_id, name, value, cancellable=None):
        self._server_refused('The keyring could not keep the value')
        self.folder_secrets[(str(folder_id), name)] = value

    def clear_folder_secrets(self, folder_id, name=None, cancellable=None):
        self._server_refused('The keyring could not remove the values')
        for key in [key for key in self.folder_secrets if key[0] == str(folder_id) and name in (None, key[1])]:
            del self.folder_secrets[key]

    def _skillsmp_refused(self, message):
        if self.refusing:
            self.keyring = self.refusing
            raise CredentialError(message)
        self.keyring = AVAILABLE

    def has_skillsmp_token(self, cancellable=None):
        if self.refusing != LOCKED:
            self._skillsmp_refused('The keyring could not be read')
        else:
            self.keyring = LOCKED
        return self.skillsmp is not None

    def skillsmp_token(self, cancellable=None):
        if self.has_skillsmp_token():
            self._skillsmp_refused('The keyring could not be read')
        return self.skillsmp

    def save_skillsmp_token(self, token, cancellable=None):
        self._skillsmp_refused('The keyring could not keep the token')
        self.skillsmp = token

    def clear_skillsmp_token(self, cancellable=None):
        self._skillsmp_refused('The keyring could not remove the token')
        self.skillsmp = None

    def save(self, reference, key, cancellable=None):
        if self.unavailable:
            raise CredentialError('Keyring unavailable')
        self.saved[reference] = self.validate(key)

    def clear(self, reference, cancellable=None):
        if reference and self.unavailable:
            raise CredentialError('Keyring unavailable')
        self.saved.pop(reference, None)

    def lookup(self, host_id, reference, cancellable=None):
        if self.has_session(host_id):
            return self._session[host_id]
        if self.unavailable:
            raise CredentialError('Keyring unavailable')
        if reference in self.saved:
            return self.saved[reference]
        raise CredentialError('An API key is required')


def with_engine(context, kinds=()):
    """Give `context` (an `AppContext`) an engine of its own, stopped as the context shuts down; the engine."""
    engine = Engine(context.storage, kinds, context=context).start()
    context.engine = engine
    shutdown = context.shutdown

    def stopping(*args, **kwargs):
        engine.stop()
        return shutdown(*args, **kwargs)
    context.shutdown = stopping
    return engine


def host_types():
    """The types a host may be, as the host editor is given them."""
    records = [host_type(kind) for kind in PROVIDERS.values()]
    suffixes = {record['provider']: record['optionalSuffix'] for record in records}
    return {record['provider']: HostType(record, suffixes) for record in records}


def shown(host, session=False):
    """A host record of the store as the window's directory gives it: what the host editor is opened with."""
    return {'id': host['id'], 'name': host['name'], 'hostname': host['hostname'],
            'provider': host.get('provider') or 'ollama', 'default': bool(host.get('default')),
            'has_key': bool(host.get('credential_id')) or session, 'session_key': session,
            'short_name': host.get('short_name'), 'paid': host.get('paid', True),
            'refusal_fallback': host.get('refusal_fallback', True), 'cache_hour': host.get('cache_hour', False),
            'keep_nothing': host.get('keep_nothing', False), 'no_training': host.get('no_training', False),
            'region': host.get('region'),
            'max_input_price': host.get('max_input_price'), 'max_output_price': host.get('max_output_price')}
