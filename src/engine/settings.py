"""Tureen's own calls on settings, as the engine makes them in process: the values a profile gets from the
defaults and the value for every profile, and from its own value when the call names the profile, as Preferences
shows them, and setting or clearing either value.

Each change the store commits, made here or anywhere else, is told to every listener of `listen_changes`:
`notifications/settings/changed` with its key, or for a rule (`rule_store`) with its id in `rules`, for a role's
binding with its name in `roles`, for a profile's allowed models with the profile in `allowedModels`; for a host's
short name or whether it is paid, `notifications/hosts/list_changed` with the host.

A model's own settings (`model_settings`) are read and written by host and model: its edit format (step 7, WP-181,
`agent.blocks`), `tool` unless the model is set apart, which `block` does; setting it back to `tool` removes its row;
the context size the person gave it (step 14, WP-323, `agent.context`), whose row null removes; and the models a gateway
may ask in its place (step 16, WP-353, `fallbacks`), whose row an empty list removes.

`settings/export` (step 9, WP-227) writes the settings file (`settings_file`) of what the stores hold now, checks it
against the file's own schema, and stores it as an artifact no run takes, kept as a chat's export is
(`sessions/export`): removed once read to its end, after `sessions.EXPORT_SECONDS`, or when the engine stops. A Read
call: anyone may make it, a command the agent started included, since the file holds nothing the Read calls on hosts,
servers, folders, rules, roles and settings do not give, and less: no secret, no user or password in an address."""
import logging
import time
from gettext import gettext as _
from typing import Any, Optional

from .. import fallbacks, settings_file
from ..agent import blocks
from ..agent import context as contexts
from ..providers import provider_class
from ..settings_descriptors import SettingRefused, validate
from ..settings_registry import MCP_AGENTS, MCP_COLLECTIONS
from . import own
from .errors import EngineError, SettingRefusedError
from .sessions import EXPORT_SECONDS

log = logging.getLogger(__name__)

# The profile Preferences shows: the one a tab of the window has.
SHOWN_PROFILE = 'tab'


class SettingCalls(own.Part):
    """The engine's calls on settings (`Engine` is made of this)."""

    _host_row: Any
    _host_record: Any
    _catalog: Any
    version: Optional[str]

    def _init_settings(self):
        self._unsubscribe_settings = self.settings_store.subscribe(self._setting_changed)

    def _setting_changed(self, change):
        if change.table == 'settings' and change.key:
            self._changed(own.SETTINGS_CHANGED, {'keys': [change.key]})
        elif change.table == 'approval_rules':
            self._changed(own.SETTINGS_CHANGED, {'rules': [str(change.row)]})
        elif change.table == 'roles' and change.key:
            self._changed(own.SETTINGS_CHANGED, {'roles': [change.key]})
        elif change.table == 'allowed_models' and change.profile:
            self._changed(own.SETTINGS_CHANGED, {'allowedModels': [change.profile]})
        elif change.table == 'hosts' and isinstance(change.row, str):
            self._changed(own.HOSTS_CHANGED, {'hostIds': [change.row]})

    def get_settings(self, params: Any = None) -> dict:
        """`settings/get`: for each of `keys` (every key without), its `value` and the `layer` it comes from, for
        `profile`: the profile's own value counts (layer `profile`, as Preferences' MCP clients page writes it for
        `mcp`). Without `profile`, the window's tab's from the defaults and the value for every profile alone, as
        Preferences' rows for every profile show them."""
        params = own.params('settings/get', self._in(params or {}))
        store = self.settings_store
        profile = params.get('profile')
        keys = params.get('keys') or [descriptor.key for descriptor in store.registry]
        values = {}
        try:
            for key in keys:
                value, layer = (store.resolve_global(key, SHOWN_PROFILE) if profile is None
                                else store.resolve(key, profile))
                values[key] = {'value': value, 'layer': layer}
        except SettingRefused as exc:
            raise SettingRefusedError(str(exc), {'key': key}) from None
        return self._out({'values': values})

    def set_setting(self, params: Any) -> dict:
        """`settings/set`: the value for every profile, or for `profile`; whether it changed."""
        params = own.params('settings/set', self._in(params))
        return self._out({'changed': self._setting_write(
            lambda: self._set_checked(params['key'], params['value'], params.get('profile', '')), params['key'])})

    def clear_setting(self, params: Any) -> dict:
        """`settings/clear`: remove the value for every profile, or for `profile`; whether there was one."""
        params = own.params('settings/clear', self._in(params))
        return self._out({'changed': self._setting_write(
            lambda: self.settings_store.clear(params['key'], params.get('profile', '')), params['key'])})

    def export_settings(self, params: Any = None) -> dict:
        """`settings/export`: the settings file of what the stores hold now (`settings_file`), stored as an artifact
        no run takes; its `artifactId`, `mediaType` and `size`, as `sessions/export` answers, and `projectRules`, how many
        approval rules are a project's: the file carries no project, and none of them. A file that does not
        hold to its own schema is the engine's fault: it is not stored, and the call fails."""
        own.params('settings/export', self._in(params or {}))
        store, of_projects = self.settings_store, self.rule_store.in_projects()
        made = settings_file.document(settings_file.members(
            store.registry, store.rows(), self.rule_store.rules(),
            {profile: store.allowed_models(profile) for profile in settings_file.PROFILES}, store.roles(),
            [self._host_record(row) for row in self.storage.get_all_hosts()], self.server_store.servers(),
            self.folder_store.folders()), self.version, time.time())
        try:
            settings_file.check(made)
        except settings_file.FileRefused as exc:
            log.error('The settings file made here does not hold to its schema at %s', exc.field)
            raise EngineError(f'The settings file made here does not hold to its schema at {exc.field}') from None
        file = self.artifact_store.write(settings_file.dumps(made).encode('utf-8'), settings_file.MEDIA_TYPE)
        try:
            row = self.write(lambda: self.artifact_store.add(file))
        except BaseException:
            self.artifact_store.remove_files([file.id])
            raise
        with self._lock:
            self._exports.add(row['id'])
        self.later(EXPORT_SECONDS, lambda: self._drop_export(row['id']))
        return self._out({'artifactId': row['id'], 'mediaType': settings_file.MEDIA_TYPE, 'size': row['size'],
                          'projectRules': of_projects})

    def get_model_settings(self, params: Any) -> dict:
        """`modelSettings/get`: a model's edit format, with `layer` `model` where it is its own (else null), and the
        context size the person gave it (`contextSize`), null for none, and its fallback models by name (`fallbacks`)."""
        params = own.params('modelSettings/get', self._in(params))
        self._host_row(params['hostId'])
        found = self.settings_store.model_setting(params['hostId'], params['model'], blocks.KEY)
        return self._out({'editFormat': blocks.form_of(found), 'layer': 'model' if found in blocks.FORMS else None,
                          'contextSize': contexts.given_context(self.settings_store, params['hostId'],
                                                                params['model']),
                          'fallbacks': fallbacks.kept(self.settings_store, params['hostId'], params['model'])})

    def set_model_settings(self, params: Any) -> dict:
        """`modelSettings/set`: a model's edit format, its row removed for `tool`, its context size, its row removed
        for null, its fallback models, their row removed for none, or any of these; whether anything changed. What is
        refused writes nothing: a size out of bounds; fallbacks on a host whose type takes none, too many, the model itself,
        one twice, or one the host does not list among its chat models, for which the host is asked. One kept already is
        not looked for: it may be gone from the host, and the others be changed all the same."""
        params = own.params('modelSettings/set', self._in(params))
        row = self._host_row(params['hostId'])
        store, model = self.settings_store, (params['hostId'], params['model'])
        values: dict = {}
        if 'contextSize' in params:
            try:
                values[contexts.KEY] = contexts.check_size(params['contextSize'])
            except SettingRefused as exc:
                raise SettingRefusedError(str(exc), {'key': contexts.KEY}) from None
        if 'editFormat' in params:
            values[blocks.KEY] = None if params['editFormat'] == blocks.TOOL else params['editFormat']
        if 'fallbacks' in params:
            values[fallbacks.KEY] = self._checked_fallbacks(row, params['model'], params['fallbacks']) or None

        def write():
            return [store.clear_model_setting(*model, key) if value is None
                    else store.set_model_setting(*model, key, value) for key, value in values.items()]
        return self._out({'changed': any(self.write(write))})

    def _checked_fallbacks(self, row, model, names) -> list:
        """`names` where they may be the fallbacks of `model` on the host `row` (`fallbacks.check`); else refused in words."""
        kind = provider_class(row['provider'])
        try:
            fallbacks.check(names, model, kind.capabilities.fallback_models, kind.label)
            new = set(names) - set(fallbacks.kept(self.settings_store, row['id'], model))
            if new:
                context = self._needs_context()
                listed = self._catalog(context.services.catalog.request_models, context.connection(row))
                fallbacks.check_listed([name for name in names if name in new], [entry['name'] for entry in listed])
        except SettingRefused as exc:
            raise SettingRefusedError(str(exc), {'key': fallbacks.KEY}) from None
        return names

    def _set_checked(self, key: str, value: Any, profile: str = '', **by) -> bool:
        """Set a value, looked at first for what its descriptor cannot know: each saved agent `mcp_server.agents` comes to
        name is one there is, and so is each collection of `mcp_server.collections`; one it names already may be gone since,
        and does not keep the others from being changed. On the writer's thread, so none goes between the look and the
        write."""
        if key == MCP_AGENTS:
            held = {entry['agent'] for entry in self.settings_store.resolve(key, SHOWN_PROFILE).value or ()}
            for entry in validate(self.settings_store.registry.get(key), value):
                if entry['agent'] not in held and self.agent_store.get(entry['agent']) is None:
                    raise SettingRefused(_('{key}: no saved agent here has the id {id}.').format(
                        key=key, id=entry['agent']), key)
        if key == MCP_COLLECTIONS:
            shared = set(self.settings_store.resolve(key, SHOWN_PROFILE).value or ())
            for collection_id in validate(self.settings_store.registry.get(key), value):
                if collection_id not in shared and self.storage.library.knowledge_collection(collection_id) is None:
                    raise SettingRefused(_('{key}: no collection here has the id {id}.').format(
                        key=key, id=collection_id), key)
        return self.settings_store.set(key, value, profile, **by)

    def _setting_write(self, job, key) -> bool:
        try:
            return bool(self.write(job))
        except SettingRefused as exc:
            raise SettingRefusedError(str(exc), {'key': key}) from None
