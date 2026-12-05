"""Tureen's own calls on roles and allowed models, as the engine makes them in process: each role with its binding,
and the models a profile may use, for every session of the profile or for one session's own.

A role is bound for every profile in the store's table (`roles`); a session's own binding, and its narrowing of the
allowed models, are its settings' (`roles`, `allowedModels`) and win over the table's for its runs, as the layering
rule has them (`settings_store`). Setting or clearing a value for every session is the window's alone; a session's own
by a window for any session and by a command for a session a command made (`sessions.settings_refusal`; the server
refuses a marked one), so a command may set its own session's and not a window's.
A binding chooses among allowed models: one to a model the profile (and the session) may not use is refused, and so is
one to a model of the wrong kind, where the host's list of that kind is held already and nothing need be asked.

A change for every session is told as `notifications/settings/changed` with the role's name in `roles` or the
profile in `allowedModels` (`engine.settings`); a session's own as a change of the session."""
from gettext import gettext as _
from typing import Any, Callable, Optional

from ..settings_descriptors import SettingRefused
from ..settings_store import BUILTIN_ROLES, entries_of
from . import names, own
from .errors import ClientNotPermittedError, HostNotFoundError, SessionNotFoundError, SettingRefusedError
from .sessions import settings_refusal

# The profile a call means when it names none: the one a tab of the window has, as `settings/get`'s.
SHOWN_PROFILE = 'tab'


def _binding(host_id, model) -> Optional[dict]:
    return {'hostId': host_id, 'model': model} if host_id and model else None


def _entry(entry) -> dict:
    return {'hostId': entry[0], 'model': entry[1]}


class RoleCalls(own.Part):
    """The engine's calls on roles and allowed models (`Engine` is made of this)."""

    _sessions_changed: Callable[[list], None]

    def _window_only(self, params: dict, caller) -> None:
        """A value for every session is the window's to set: a caller of another kind is refused. In process there
        is no caller: the window's own engine."""
        if 'contextId' not in params and caller is not None and caller.kind != 'window':
            raise ClientNotPermittedError('Only the window may make this call')

    @staticmethod
    def _profile_of(params: dict, session: Optional[dict], caller=None) -> str:
        """The profile a binding or a list is checked against: with a session, the one its runs get, from the
        caller's kind and the session's (`names.run_profile`: a window's agent session's is `agent`), never a
        parameter; without, `profile` (the tab's when not given)."""
        if session is not None:
            return names.run_profile(caller.profile if caller is not None else SHOWN_PROFILE, session['kind'])
        return params.get('profile', SHOWN_PROFILE)

    def _session_of(self, context_id: str) -> dict:
        session = self.run_store.get_session(context_id)
        if session is None:
            raise SessionNotFoundError(_('Conversation no longer exists.'), {'contextId': context_id})
        return session

    def _write_own(self, context_id: str, change, caller) -> bool:
        """Change the session's own settings on the writer, in one transaction, when `caller` may
        (`settings_refusal`, looked at on the writer too); tell the session's change."""
        def job():
            session = self.run_store.get_session(context_id)
            if session is None:
                return None
            refusal = settings_refusal(caller, session)
            return refusal if refusal is not None else self.run_store.change_session_settings(context_id, change)
        try:
            found = self.write(job)
        except SettingRefused as exc:
            raise SettingRefusedError(str(exc), {'contextId': context_id}) from None
        if isinstance(found, ClientNotPermittedError):
            raise found
        if found is None:
            raise SessionNotFoundError(_('Conversation no longer exists.'), {'contextId': context_id})
        if found:
            self._sessions_changed([context_id])
        return bool(found)

    def list_roles(self, params: Any = None) -> dict:
        """`roles/list`: every role, the built-in first: its `kind`, whether it is `builtin`, its `binding` for every
        session (the table's), and the binding that `applies` for `profile` (the tab's without) with the layer it
        comes from, or null where none the profile may use is found. With `contextId`, the session's `own` binding
        too, which wins over the table's, and the profile is the one the session's runs get (`_profile_of`)."""
        params = own.params('roles/list', self._in(params or {}))
        found = self._session_of(params['contextId']) if 'contextId' in params else None
        profile = self._profile_of(params, found)
        session = found['settings'] if found is not None else None
        store = self.settings_store
        roles = []
        order = [name for name, _kind in BUILTIN_ROLES]
        for row in sorted(store.roles(), key=lambda row: (order.index(row['name']) if row['name'] in order
                                                          else len(order), row['name'])):
            made = {'name': row['name'], 'kind': row['kind'], 'builtin': bool(row['is_builtin']),
                    'binding': _binding(row['host_id'], row['model'])}
            if session is not None:
                found = (session.get('roles') or {}).get(row['name'])
                made['own'] = dict(found) if found else None
            applies = store.resolve_role(row['name'], profile, session=session)
            made['applies'] = dict(applies.value, layer=applies.layer) if applies.value else None
            roles.append(made)
        return self._out({'roles': roles})

    def _checked_binding(self, params: dict, session: Optional[dict], profile: str) -> None:
        """Refuse, in words, a binding of a role there is not, to a host there is not, to a model the profile (and
        the session) may not use, or to a model of another kind than the role's where the host's list of that kind
        is held already."""
        name, host_id, model = params['name'], params['hostId'], params['model']
        role = self.settings_store.role(name)
        if role is None:
            raise own.invalid(_('There is no role named {0}.').format(name), ('name',))
        row = self.storage.get_host(host_id)
        if row is None:
            raise HostNotFoundError(_('This host was removed.'), {'id': host_id})
        if not self.settings_store.is_allowed(profile, host_id, model, session=session):
            raise SettingRefusedError(_('{0} on {1} is not among the allowed models.').format(model, row['name']),
                                      {'role': name})
        listed = self._held_list(row, role['kind'])
        if listed is not None and model not in listed:
            words = {'chat': _('{0} is not a chat model of {1}.'), 'decision': _('{0} is not a decision model of {1}.'),
                     'image': _('{0} is not an image model of {1}.')}[role['kind']]
            raise SettingRefusedError(words.format(model, row['name']), {'role': name})

    def _held_list(self, row: dict, kind: str) -> Optional[list]:
        """The names in the host's list of models of `kind` as the catalog holds it now; None when it holds none,
        or the kind has no such list: nothing is asked of the host."""
        context = self.context
        if context is None:
            return None
        try:
            return context.services.catalog.cached_kind(context.connection(row), kind)
        except Exception:
            return None

    def set_role(self, params: Any, caller=None) -> dict:
        """`roles/set`: bind a role to a host's model, for every session (the window's alone) or, with `contextId`,
        the session's own; whether it changed."""
        params = own.params('roles/set', self._in(params))
        self._window_only(params, caller)
        name, binding = params['name'], {'hostId': params['hostId'], 'model': params['model']}
        if 'contextId' in params:
            context_id = params['contextId']
            found = self._session_of(context_id)
            refusal = settings_refusal(caller, found)
            if refusal is not None:
                raise refusal
            self._checked_binding(params, found['settings'], self._profile_of(params, found, caller))

            def change(settings):
                settings['roles'] = dict(settings.get('roles') or {}, **{name: binding})
                return settings
            return self._out({'changed': self._write_own(context_id, change, caller)})
        self._checked_binding(params, None, self._profile_of(params, None))
        return self._out({'changed': self._store_write(lambda: self.settings_store.bind_role(
            name, binding['hostId'], binding['model']), name)})

    def clear_role(self, params: Any, caller=None) -> dict:
        """`roles/clear`: the role bound to no model for every session (the window's alone) or, with `contextId`,
        the session's own binding removed, so the table's applies; whether it changed."""
        params = own.params('roles/clear', self._in(params))
        self._window_only(params, caller)
        name = params['name']
        if self.settings_store.role(name) is None:
            raise own.invalid(_('There is no role named {0}.').format(name), ('name',))
        if 'contextId' in params:
            def change(settings):
                roles = {key: value for key, value in (settings.get('roles') or {}).items() if key != name}
                if roles:
                    settings['roles'] = roles
                else:
                    settings.pop('roles', None)
                return settings
            return self._out({'changed': self._write_own(params['contextId'], change, caller)})
        return self._out({'changed': self._store_write(lambda: self.settings_store.unbind_role(name), name)})

    def list_allowed_models(self, params: Any = None) -> dict:
        """`allowedModels/list`: the models `profile` (the tab's without) may use, as its list holds them
        (`allowed`), each `{hostId, model}`, null for any; with `contextId`, the session's own narrowing (`own`, null
        when it has none) too. `applies` is what a run of the profile in the session may use: the lists' intersection
        (`settings_store.allowed`). With `contextId` the profile is the one the session's runs get (`_profile_of`)."""
        params = own.params('allowedModels/list', self._in(params or {}))
        found = self._session_of(params['contextId']) if 'contextId' in params else None
        profile = self._profile_of(params, found)
        store = self.settings_store
        made: dict = {'allowed': [{'hostId': row['host_id'], 'model': row['model']}
                                  for row in store.allowed_models(profile)]}
        session = None
        if found is not None:
            session = found['settings']
            own_entries = entries_of(session)
            made['own'] = None if own_entries is None else [_entry(entry) for entry in own_entries]
        made['applies'] = [_entry(entry) for entry in store.allowed(profile, session=session)]
        return self._out(made)

    def set_allowed_models(self, params: Any, caller=None) -> dict:
        """`allowedModels/set`: the models `profile` may use (the window's alone), or, with `contextId`, the
        session's own narrowing, null for none (the profile's list as it is); whether it changed. A host there is not
        is refused."""
        params = own.params('allowedModels/set', self._in(params))
        self._window_only(params, caller)
        models = params['models']
        for entry in models or ():
            if entry['hostId'] is not None and self.storage.get_host(entry['hostId']) is None:
                raise HostNotFoundError(_('This host was removed.'), {'id': entry['hostId']})
        if 'contextId' in params:
            def change(settings):
                if models is None:
                    settings.pop('allowedModels', None)
                else:
                    settings['allowedModels'] = [dict(entry) for entry in models]
                return settings
            return self._out({'changed': self._write_own(params['contextId'], change, caller)})
        if models is None:
            raise own.invalid(_('A profile’s list of allowed models cannot be cleared; an empty list allows nothing.'),
                              ('models',))
        profile = params.get('profile', SHOWN_PROFILE)
        return self._out({'changed': self._store_write(lambda: self.settings_store.set_allowed_models(
            profile, [(entry['hostId'], entry['model']) for entry in models]), profile)})

    def _store_write(self, job, named) -> bool:
        try:
            return bool(self.write(job))
        except KeyError:
            raise HostNotFoundError(_('This host was removed.'), {'id': str(named)}) from None
        except SettingRefused as exc:
            raise SettingRefusedError(str(exc), {'role': str(named)}) from None

