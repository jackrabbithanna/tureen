"""Tureen's own calls on settings, as the engine makes them in process: the values a profile gets from the
defaults and the value for every profile, and from its own value when the call names the profile, as Preferences
shows them, and setting or clearing either value.

Each change the store commits, made here or anywhere else, is told to every listener of `listen_changes`:
`notifications/settings/changed` with its key, or for a rule (`rule_store`) with its id in `rules`, for a role's
binding with its name in `roles`, for a profile's allowed models with the profile in `allowedModels`; for a host's
short name or whether it is paid, `notifications/hosts/list_changed` with the host."""
from typing import Any

from ..settings_descriptors import SettingRefused
from . import own
from .errors import SettingRefusedError

# The profile Preferences shows: the one a tab of the window has.
SHOWN_PROFILE = 'tab'


class SettingCalls(own.Part):
    """The engine's calls on settings (`Engine` is made of this)."""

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
            lambda: self.settings_store.set(params['key'], params['value'], params.get('profile', '')),
            params['key'])})

    def clear_setting(self, params: Any) -> dict:
        """`settings/clear`: remove the value for every profile, or for `profile`; whether there was one."""
        params = own.params('settings/clear', self._in(params))
        return self._out({'changed': self._setting_write(
            lambda: self.settings_store.clear(params['key'], params.get('profile', '')), params['key'])})

    def _setting_write(self, job, key) -> bool:
        try:
            return bool(self.write(job))
        except SettingRefused as exc:
            raise SettingRefusedError(str(exc), {'key': key}) from None
