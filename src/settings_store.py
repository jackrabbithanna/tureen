"""The settings store: single values, allowed models, roles, values on hosts and models, and the layering rule.

A value is found from the bottom of the seven layers up
(`settings_descriptors.LAYERS`); above the global layers only some keys may be set (Rule 1), and above the
session a policy value may only be tightened (Rule 2). Rules and lists are read live: nothing here is cached.

Subscribers are called after a committed change, on the thread that wrote it.
"""
import json
import re
import threading
import time
import traceback
import unicodedata
from dataclasses import dataclass
from gettext import gettext as _
from typing import Any, NamedTuple, Optional

from . import settings_policy
from .allowed_entries import merged
from .project_models import PART, reads
from .providers.registry import provider_class
from .records import is_ceiling
from .settings_descriptors import (PROFILES, LooserValue, MalformedSettings, NotOverridable, NotPerProfile, SettingRefused,
                                   validate)
from .settings_registry import default_registry
from .store_common import Repository

SET_BY = ('preferences', 'approval', 'command', 'import', 'default')
# The built-in roles: among them the orchestrator, the model an agent's loop asks (`agent`), and the planner, the model it
# asks while a run plans first (`agent.plan_first`, WP-289).
ORCHESTRATOR = 'orchestrator'
PLANNER = 'planner'
BUILTIN_ROLES = (('writer', 'chat'), ('judge', 'decision'), ('illustrator', 'image'), ('researcher', 'embedding'),
                 (ORCHESTRATOR, 'chat'), (PLANNER, 'chat'))
ROLE_KINDS = ('chat', 'decision', 'image', 'embedding')
# The profiles given "any configured host" when the database is made; `mcp` allows nothing until the user adds some.
ANY_HOST_PROFILES = ('tab', 'cli', 'agent')
# The parts of a session's settings, and of a recipe's or a request's values. A session's `agent` names the saved
# agent its settings were taken from (step 11, WP-271): `{id, name, updatedAt}`, when the agent was last changed as the
# session took it; kept as it is when that agent changes or is deleted. `projectModels` is what its project's default kept of its
# models (step 23, WP-436, `project_models`), which the engine alone changes.
PARTS = {'session': ('request', 'overrides', 'allowedModels', 'roles', 'agent', PART),
         'recipe': ('overrides', 'allowedModels', 'roles'),
         'request': ('overrides', 'allowedModels', 'roles')}

SHORT_NAME = re.compile(r'[a-z0-9]+(?:-[a-z0-9]+)*')
SHORT_NAME_LENGTH = 32

# `hosts.refusal_fallback`: whether a host lets another of its models answer a request its model declines, where its type can
# (`Capabilities.refusal_fallback`). The approval rules' table is `rule_store`'s.
SCHEMA = '''
CREATE TABLE settings(
    key TEXT NOT NULL,
    profile TEXT NOT NULL DEFAULT '' CHECK(profile IN ('', 'tab', 'cli', 'mcp', 'agent')),
    value TEXT NOT NULL,
    set_by TEXT NOT NULL CHECK(set_by IN ('preferences', 'approval', 'command', 'import', 'default')),
    set_ref TEXT,
    updated_at REAL NOT NULL,
    PRIMARY KEY(key, profile)) WITHOUT ROWID;
ALTER TABLE hosts ADD COLUMN is_paid INTEGER;
ALTER TABLE hosts ADD COLUMN short_name TEXT;
ALTER TABLE hosts ADD COLUMN refusal_fallback INTEGER NOT NULL DEFAULT 1;
CREATE UNIQUE INDEX hosts_short_name ON hosts(short_name);
CREATE TABLE allowed_models(
    id INTEGER PRIMARY KEY,
    profile TEXT NOT NULL CHECK(profile IN ('tab', 'cli', 'mcp', 'agent')),
    host_id TEXT REFERENCES hosts(id) ON DELETE CASCADE,
    model TEXT,
    added_by TEXT NOT NULL CHECK(added_by IN ('preferences', 'approval', 'command', 'import', 'default')),
    added_ref TEXT,
    added_at REAL NOT NULL,
    CHECK(host_id IS NOT NULL OR model IS NULL));
CREATE UNIQUE INDEX allowed_models_key ON allowed_models(profile, ifnull(host_id, ''), ifnull(model, ''));
CREATE TABLE roles(
    name TEXT PRIMARY KEY,
    kind TEXT NOT NULL CHECK(kind IN ('chat', 'decision', 'image', 'embedding')),
    host_id TEXT REFERENCES hosts(id) ON DELETE SET NULL,
    model TEXT,
    is_builtin INTEGER NOT NULL DEFAULT 0,
    updated_at REAL NOT NULL) WITHOUT ROWID;
CREATE TABLE mcp_servers(
    id TEXT PRIMARY KEY,
    name TEXT NOT NULL UNIQUE,
    transport TEXT NOT NULL CHECK(transport IN ('stdio', 'http')),
    command TEXT,
    arguments TEXT NOT NULL DEFAULT '[]',
    working_folder TEXT,
    environment TEXT NOT NULL DEFAULT '{}',
    url TEXT,
    headers TEXT NOT NULL DEFAULT '{}',
    is_enabled INTEGER NOT NULL DEFAULT 1,
    trust TEXT NOT NULL DEFAULT 'ask' CHECK(trust IN ('ask', 'ask_writes', 'never_ask')),
    start_seconds REAL,
    call_seconds REAL,
    protocol_form TEXT,
    protocol_probed_at REAL,
    added_by TEXT NOT NULL CHECK(added_by IN ('preferences', 'approval', 'command', 'import', 'default')),
    added_ref TEXT,
    added_at REAL NOT NULL,
    updated_at REAL NOT NULL,
    is_required INTEGER NOT NULL DEFAULT 0,
    model_answers INTEGER NOT NULL DEFAULT 0,
    contained INTEGER NOT NULL DEFAULT 0,
    contained_folders TEXT NOT NULL DEFAULT '[]',
    contained_network INTEGER NOT NULL DEFAULT 1,
    roots INTEGER NOT NULL DEFAULT 0,
    CHECK((transport = 'stdio' AND command IS NOT NULL AND url IS NULL)
       OR (transport = 'http' AND url IS NOT NULL AND command IS NULL)));
CREATE TABLE mcp_server_tools(
    server_id TEXT NOT NULL REFERENCES mcp_servers(id) ON DELETE CASCADE,
    tool TEXT NOT NULL,
    is_enabled INTEGER NOT NULL DEFAULT 1,
    trust TEXT CHECK(trust IN ('ask', 'ask_writes', 'never_ask')),
    PRIMARY KEY(server_id, tool)) WITHOUT ROWID;
CREATE TABLE agent_folders(
    id INTEGER PRIMARY KEY,
    path TEXT NOT NULL UNIQUE,
    trust TEXT NOT NULL DEFAULT 'ask' CHECK(trust IN ('read_only', 'ask', 'trusted')),
    network INTEGER NOT NULL DEFAULT 0,
    environment TEXT NOT NULL DEFAULT '{}',
    added_by TEXT NOT NULL CHECK(added_by IN ('preferences', 'approval', 'command', 'import', 'default')),
    added_ref TEXT,
    added_at REAL NOT NULL,
    repositories TEXT,
    git_held TEXT NOT NULL DEFAULT '[]',
    show_secrets INTEGER NOT NULL DEFAULT 0,
    seen TEXT,
    instructions TEXT NOT NULL DEFAULT 'ask' CHECK(instructions IN ('ask', 'yes', 'no')),
    skills TEXT NOT NULL DEFAULT 'ask' CHECK(skills IN ('ask', 'yes', 'no')),
    skill_choices TEXT NOT NULL DEFAULT '{}');
CREATE TABLE agent_folder_binds(
    folder_id INTEGER NOT NULL REFERENCES agent_folders(id) ON DELETE CASCADE,
    path TEXT NOT NULL,
    PRIMARY KEY(folder_id, path)) WITHOUT ROWID;
CREATE TABLE model_settings(
    host_id TEXT NOT NULL REFERENCES hosts(id) ON DELETE CASCADE,
    model TEXT NOT NULL,
    key TEXT NOT NULL,
    value TEXT NOT NULL,
    updated_at REAL NOT NULL,
    PRIMARY KEY(host_id, model, key)) WITHOUT ROWID;
CREATE INDEX draft_artifacts_by_artifact ON draft_artifacts(artifact_id);
CREATE INDEX message_artifacts_by_artifact ON message_artifacts(artifact_id);
CREATE INDEX drafts_by_session ON drafts(session_id);
CREATE UNIQUE INDEX artifacts_handle ON artifacts(session_id, name) WHERE name IS NOT NULL;
'''

def short_name_for(name, taken=()):
    """The name typed after `--host`, made from a host's name: lower case, plain letters and digits, words
    joined by `-`, at most 32 characters, `host` if nothing is left; `-2`, `-3`… where it is already taken."""
    text = unicodedata.normalize('NFKD', name or '').encode('ascii', 'ignore').decode().lower()
    base = '-'.join(re.findall(r'[a-z0-9]+', text))[:SHORT_NAME_LENGTH].strip('-') or 'host'
    taken = set(taken)
    candidate, number = base, 2
    while candidate in taken:
        suffix = f'-{number}'
        candidate = base[:SHORT_NAME_LENGTH - len(suffix)].rstrip('-') + suffix
        number += 1
    return candidate


def first_rows(conn):
    """What the new tables begin with (`database.migrate_engine`): each host's short name, any configured host allowed to
    the profiles that have it, and the built-in roles, unbound."""
    taken: list = []
    for row in conn.execute('SELECT id, name FROM hosts ORDER BY rowid').fetchall():
        taken.append(short_name_for(row[1], taken))
        conn.execute('UPDATE hosts SET short_name=? WHERE id=?', (taken[-1], row[0]))
    at = time.time()
    conn.executemany("INSERT INTO allowed_models(profile, host_id, model, added_by, added_at) VALUES (?, NULL, NULL, 'default', ?)",
                     [(profile, at) for profile in ANY_HOST_PROFILES])
    conn.executemany('INSERT INTO roles(name, kind, is_builtin, updated_at) VALUES (?, ?, 1, ?)',
                     [(name, kind, at) for name, kind in BUILTIN_ROLES])


class Resolved(NamedTuple):
    """A value and the layer that supplied it."""
    value: Any
    layer: Optional[str]


@dataclass(frozen=True)
class SettingsChange:
    """What a committed change touched: the table, and the key, profile or row within it."""
    table: str
    key: Optional[str] = None
    profile: Optional[str] = None
    row: Any = None


class SkipRefused(SettingRefused):
    """`--yes` given for a class or a profile it never applies to."""


def _dump(value):
    return json.dumps(value, separators=(',', ':'), sort_keys=True)


def _check_profile(profile, every=False):
    if profile not in PROFILES and not (every and profile == ''):
        raise ValueError(f'Unknown profile {profile!r}')


def _check_set_by(set_by):
    if set_by not in SET_BY:
        raise ValueError(f'Unknown origin {set_by!r}')


def _malformed(part, layer):
    return MalformedSettings(_('The {part} part of these settings is malformed.').format(part=part), layer=layer)


def _named(value):
    return isinstance(value, str) and bool(value)


def check_settings(registry, values, layer='session'):
    """Check a session's settings, or a recipe's or a request's values, and return them.

    Refuses an unknown part, an override that is unknown, that only the global layers may set, that a recipe may not
    bring (an imported agent's settings are checked as a recipe's), or that fails its descriptor, a malformed allowed-models entry or role binding, and a session's `agent` that is not its id, name
    and `updatedAt`, each text, and a `projectModels` that is not one (`project_models.reads`). A session's `request` is not checked here.
    """
    if not isinstance(values, dict):
        raise MalformedSettings(_('These settings are malformed.'), layer=layer)
    for part in values:
        if part not in PARTS[layer]:
            raise MalformedSettings(_('Settings have no part named {part}.').format(part=part), layer=layer)
    overrides = values.get('overrides', {})
    if not isinstance(overrides, dict):
        raise _malformed('overrides', layer)
    for key, value in overrides.items():
        descriptor = registry.get(key, layer)
        if not descriptor.session:
            raise NotOverridable(_('{key} can only be set in Preferences.').format(key=key), key, layer)
        if layer == 'recipe' and not descriptor.brought:
            raise NotOverridable(_('{key} is yours alone to set: a recipe or an imported agent may not bring it.')
                                 .format(key=key), key, layer)
        validate(descriptor, value, layer)
    if 'allowedModels' in values:
        entries = values['allowedModels']
        if not isinstance(entries, list) or not all(
                isinstance(entry, dict) and set(entry) == {'hostId', 'model'}
                and (entry['hostId'] is None or _named(entry['hostId']))
                and (entry['model'] is None or _named(entry['model']))
                and (entry['hostId'] is not None or entry['model'] is None) for entry in entries):
            raise _malformed('allowedModels', layer)
    if 'roles' in values:
        roles = values['roles']
        if not isinstance(roles, dict) or not all(
                _named(name) and (binding is None or isinstance(binding, dict) and set(binding) == {'hostId', 'model'}
                                  and _named(binding['hostId']) and _named(binding['model']))
                for name, binding in roles.items()):
            raise _malformed('roles', layer)
    if 'agent' in values:
        agent = values['agent']
        if not isinstance(agent, dict) or set(agent) != {'id', 'name', 'updatedAt'} or not all(
                _named(part) for part in agent.values()):
            raise _malformed('agent', layer)
    if PART in values and not reads(values[PART]):
        raise _malformed(PART, layer)
    return values


def _matches(entry_host, entry_model, host_id, model):
    if entry_host is None:
        return True
    return entry_host == host_id and (entry_model is None or entry_model == model)


def entries_of(values):
    """The allowed-models list of a session's settings, or a recipe's or a request's values, as entries; None
    where they have none."""
    found = (values or {}).get('allowedModels')
    return None if found is None else [(entry['hostId'], entry['model']) for entry in found]


class SettingsDatabase(Repository):
    """The settings tables and the layering rule over them. Callers write on the writer thread."""

    def __init__(self, connections, registry=None):
        super().__init__(connections)
        self.registry = registry or default_registry()
        self._subscribers: list = []
        self._lock = threading.Lock()

    # Change notices.

    def subscribe(self, callback):
        """Call `callback(SettingsChange)` after each committed change, on the writing thread. Returns the unsubscriber."""
        with self._lock:
            self._subscribers.append(callback)

        def unsubscribe():
            with self._lock:
                if callback in self._subscribers:
                    self._subscribers.remove(callback)
        return unsubscribe

    def tell(self, change):
        """Tell every subscriber of a change another store committed whose changes are told with these (the rules,
        `rule_store`)."""
        self._notify(change)

    def _notify(self, change):
        with self._lock:
            subscribers = list(self._subscribers)
        for callback in subscribers:
            try:
                callback(change)
            except Exception:
                traceback.print_exc()

    def _write(self, work, change):
        """Run `work(conn)` in one transaction; notify `change` if it reports a change."""
        with self._get_conn() as conn:
            conn.execute('BEGIN IMMEDIATE')
            changed = work(conn)
            conn.commit()
        if changed:
            self._notify(change)
        return changed

    # Single values.

    def set(self, key, value, profile='', set_by='preferences', set_ref=None, at=None):
        """Set a global value, for every profile or for one. Returns whether it changed."""
        layer = 'profile' if profile else 'global'
        descriptor = self.registry.get(key, layer)
        _check_profile(profile, every=True)
        if profile and not descriptor.per_profile:
            raise NotPerProfile(_('{key} is the same for every profile.').format(key=key), key, layer)
        _check_set_by(set_by)
        text = _dump(validate(descriptor, value, layer))
        at = time.time() if at is None else at

        def work(conn):
            old = conn.execute('SELECT value FROM settings WHERE key=? AND profile=?', (key, profile)).fetchone()
            if old is not None and old[0] == text:
                return False
            conn.execute('''INSERT INTO settings(key, profile, value, set_by, set_ref, updated_at) VALUES (?, ?, ?, ?, ?, ?)
                            ON CONFLICT(key, profile) DO UPDATE SET value=excluded.value, set_by=excluded.set_by,
                            set_ref=excluded.set_ref, updated_at=excluded.updated_at''',
                         (key, profile, text, set_by, set_ref, at))
            return True
        return self._write(work, SettingsChange('settings', key, profile))

    def clear(self, key, profile=''):
        """Remove a global value, so the layer below supplies it. Returns whether there was one."""
        _check_profile(profile, every=True)
        return self._write(lambda conn: conn.execute('DELETE FROM settings WHERE key=? AND profile=?',
                                                     (key, profile)).rowcount > 0,
                           SettingsChange('settings', key, profile))

    def rows(self, key=None):
        """The stored values, each with how it was last set."""
        with self._get_conn() as conn:
            found = conn.execute('SELECT * FROM settings WHERE ? IS NULL OR key=? ORDER BY key, profile',
                                 (key, key)).fetchall()
        return [dict(row, value=json.loads(row['value'])) for row in found]

    # The layering rule.

    def _stored(self, conn, profile, key=None):
        found: dict = {}
        for row in conn.execute("SELECT key, profile, value FROM settings WHERE profile IN ('', ?) AND (? IS NULL OR key=?)",
                                (profile, key, key)):
            found.setdefault(row['key'], {})[row['profile']] = json.loads(row['value'])
        return found

    @staticmethod
    def _below_session(descriptor, profile, stored):
        """Layers 1 to 4. A stored value its descriptor no longer allows is passed over."""
        value, layer = descriptor.default, 'default'
        rows = [('global', '')]
        if descriptor.per_profile:
            if profile in descriptor.profile_defaults:
                value, layer = descriptor.profile_defaults[profile], 'profile_default'
            rows.append(('profile', profile))
        for name, row in rows:
            if row in stored:
                try:
                    value, layer = validate(descriptor, stored[row]), name
                except SettingRefused:
                    pass
        return value, layer

    def _skipped(self, profile, yes):
        yes = set(yes or ())
        if yes and profile == 'mcp':
            raise SkipRefused(_('--yes does not apply to outside MCP clients.'), layer='request')
        for name in sorted(yes):
            if name not in settings_policy.SKIPPABLE:
                raise SkipRefused(_('--yes cannot stop the asking for {name}.').format(name=name), f'approval.{name}', 'request')
        return {f'approval.{name}' for name in yes}

    def _above(self, descriptor, value, layer, layers, skipped):
        """Layers 5 to 7, with Rule 2 for the recipe and the request, and `--yes` last."""
        key = descriptor.key
        for name, values in layers:
            overrides = (values or {}).get('overrides') or {}
            if key not in overrides:
                continue
            given = overrides[key]
            if name != 'session' and descriptor.looser(given, value):
                raise LooserValue(_('{key} can only be made stricter here.').format(key=key), key, name)
            value, layer = given, name
        if key in skipped:
            value, layer = 'never', 'request'
        return Resolved(value, layer)

    def _layers(self, session, recipe, request):
        layers = (('session', session), ('recipe', recipe), ('request', request))
        for name, values in layers:
            if values is not None:
                check_settings(self.registry, values, name)
        return layers

    def resolve(self, key, profile, session=None, recipe=None, request=None, yes=()):
        """The value of `key` for a run in `profile`, and the layer that supplied it.

        `session` is the session's settings; `recipe` and `request` are values in the same shape. `yes` is the
        set of risk classes whose asking `--yes` stops for this one request.
        """
        _check_profile(profile)
        descriptor = self.registry.get(key)
        layers = self._layers(session, recipe, request)
        skipped = self._skipped(profile, yes)
        with self._get_conn() as conn:
            stored = self._stored(conn, profile, key).get(key, {})
        value, layer = self._below_session(descriptor, profile, stored)
        return self._above(descriptor, value, layer, layers, skipped)

    def resolve_global(self, key, profile):
        """Layers 1 to 3: what `profile` gets from its built-in defaults and the value for every profile, as
        Preferences shows it. The layer is `global` only where that value is set."""
        _check_profile(profile)
        descriptor = self.registry.get(key)
        with self._get_conn() as conn:
            stored = self._stored(conn, profile, key).get(key, {})
        every = {'': stored['']} if '' in stored else {}
        return Resolved(*self._below_session(descriptor, profile, every))

    def resolve_all(self, profile, session=None, recipe=None, request=None, yes=()):
        """Every value a run starts with, as {key: {'value', 'layer'}}, for its request record."""
        _check_profile(profile)
        layers = self._layers(session, recipe, request)
        skipped = self._skipped(profile, yes)
        with self._get_conn() as conn:
            stored = self._stored(conn, profile)
        found = {}
        for descriptor in self.registry:
            value, layer = self._below_session(descriptor, profile, stored.get(descriptor.key, {}))
            found[descriptor.key] = self._above(descriptor, value, layer, layers, skipped)._asdict()
        return found

    # A session's settings, and a recipe's values.

    def check_session(self, values):
        return check_settings(self.registry, values, 'session')

    def check_recipe(self, values, profile, session=None):
        """Check a recipe's values when it is loaded: their shape, then Rule 2 against the layers below."""
        check_settings(self.registry, values, 'recipe')
        for key in values.get('overrides', {}):
            self.resolve(key, profile, session=session, recipe=values)
        return values

    # Allowed models. A model must be allowed by every list that is given: the intersection, never the union.

    def allowed_models(self, profile):
        _check_profile(profile)
        with self._get_conn() as conn:
            return [dict(row) for row in conn.execute('SELECT * FROM allowed_models WHERE profile=? ORDER BY id', (profile,))]

    def add_allowed_model(self, profile, host_id=None, model=None, added_by='preferences', added_ref=None, at=None):
        """Allow a model on a host, any model on a host (`model` None), or any configured host (both None)."""
        _check_profile(profile)
        _check_set_by(added_by)
        if model is not None and (host_id is None or not _named(model)):
            raise ValueError('A model is allowed only on a host')
        at = time.time() if at is None else at

        def work(conn):
            if host_id is not None and not conn.execute('SELECT 1 FROM hosts WHERE id=?', (host_id,)).fetchone():
                raise KeyError(host_id)
            return conn.execute('INSERT OR IGNORE INTO allowed_models(profile, host_id, model, added_by, added_ref, added_at) '
                                'VALUES (?, ?, ?, ?, ?, ?)', (profile, host_id, model, added_by, added_ref, at)).rowcount > 0
        return self._write(work, SettingsChange('allowed_models', profile=profile, row=(host_id, model)))

    def remove_allowed_model(self, profile, host_id=None, model=None):
        _check_profile(profile)
        return self._write(lambda conn: conn.execute(
            'DELETE FROM allowed_models WHERE profile=? AND host_id IS ? AND model IS ?', (profile, host_id, model)).rowcount > 0,
            SettingsChange('allowed_models', profile=profile, row=(host_id, model)))

    def set_allowed_models(self, profile, entries, added_by='preferences', added_ref=None, at=None):
        """Make the profile's list `entries`, each (host id or None, model or None): rows not among them go, new ones
        are added, those kept keep how they arrived. KeyError for a host that does not exist. Returns whether it
        changed."""
        _check_profile(profile)
        _check_set_by(added_by)
        wanted = list(dict.fromkeys((host_id, model) for host_id, model in entries))
        for host_id, model in wanted:
            if model is not None and (host_id is None or not _named(model)):
                raise ValueError('A model is allowed only on a host')
        at = time.time() if at is None else at

        def work(conn):
            for host_id in {host_id for host_id, _model in wanted if host_id is not None}:
                if not conn.execute('SELECT 1 FROM hosts WHERE id=?', (host_id,)).fetchone():
                    raise KeyError(host_id)
            stored = {(row[0], row[1]) for row in conn.execute(
                'SELECT host_id, model FROM allowed_models WHERE profile=?', (profile,))}
            changed = False
            for host_id, model in stored - set(wanted):
                conn.execute('DELETE FROM allowed_models WHERE profile=? AND host_id IS ? AND model IS ?',
                             (profile, host_id, model))
                changed = True
            for host_id, model in wanted:
                if (host_id, model) not in stored:
                    conn.execute('INSERT INTO allowed_models(profile, host_id, model, added_by, added_ref, added_at) '
                                 'VALUES (?, ?, ?, ?, ?, ?)', (profile, host_id, model, added_by, added_ref, at))
                    changed = True
            return changed
        return self._write(work, SettingsChange('allowed_models', profile=profile))

    def allowed(self, profile, session=None, recipe=None, request=None):
        """The models a run of `profile` may use, as entries (host id or None, model or None; None for any): the
        profile's list narrowed by the session's, the recipe's and the request's lists that are given (`merged`),
        on hosts that exist. The one list the policy checks (`is_allowed`) and an agent's prompt names."""
        _check_profile(profile)
        with self._get_conn() as conn:
            hosts = {row[0] for row in conn.execute('SELECT id, provider FROM hosts')
                     if profile != 'mcp' or row[1] != 'chatgpt'}
            rows = conn.execute('SELECT host_id, model FROM allowed_models WHERE profile=? ORDER BY id',
                                (profile,)).fetchall()
        found = merged([(row[0], row[1]) for row in rows], *(entries_of(values) for values in (session, recipe, request)))
        return [entry for entry in found if entry[0] is None or entry[0] in hosts]

    def is_allowed(self, profile, host_id, model, session=None, recipe=None, request=None):
        """Whether a configured host's model is allowed by the profile's list and each narrowing list given."""
        with self._get_conn() as conn:
            row = conn.execute('SELECT provider FROM hosts WHERE id=?', (host_id,)).fetchone()
            if row is None or profile == 'mcp' and row[0] == 'chatgpt':
                _check_profile(profile)
                return False
        return any(_matches(entry[0], entry[1], host_id, model)
                   for entry in self.allowed(profile, session, recipe, request))

    # Roles.

    def roles(self):
        with self._get_conn() as conn:
            return [dict(row) for row in conn.execute('SELECT * FROM roles ORDER BY is_builtin DESC, name')]

    def role(self, name):
        with self._get_conn() as conn:
            row = conn.execute('SELECT * FROM roles WHERE name=?', (name,)).fetchone()
        return None if row is None else dict(row)

    @staticmethod
    def _role_name(name):
        if not isinstance(name, str) or not name.strip():
            raise SettingRefused(_('Enter a name for the role.'))
        return name.strip()

    @staticmethod
    def _builtin(conn, name):
        row = conn.execute('SELECT is_builtin FROM roles WHERE name=?', (name,)).fetchone()
        if row is None:
            raise KeyError(name)
        if row[0]:
            raise SettingRefused(_('A built-in role cannot be removed or renamed.'))

    @staticmethod
    def _role_free(conn, name):
        if conn.execute('SELECT 1 FROM roles WHERE name=?', (name,)).fetchone():
            raise SettingRefused(_('There is already a role named {name}.').format(name=name))

    def add_role(self, name, kind, at=None):
        name = self._role_name(name)
        if kind not in ROLE_KINDS:
            raise ValueError(f'Unknown role kind {kind!r}')
        at = time.time() if at is None else at

        def work(conn):
            self._role_free(conn, name)
            conn.execute('INSERT INTO roles(name, kind, updated_at) VALUES (?, ?, ?)', (name, kind, at))
            return True
        return self._write(work, SettingsChange('roles', name))

    def remove_role(self, name):
        def work(conn):
            self._builtin(conn, name)
            return conn.execute('DELETE FROM roles WHERE name=?', (name,)).rowcount > 0
        return self._write(work, SettingsChange('roles', name))

    def rename_role(self, name, new_name, at=None):
        new_name = self._role_name(new_name)
        at = time.time() if at is None else at

        def work(conn):
            self._builtin(conn, name)
            if new_name == name:
                return False
            self._role_free(conn, new_name)
            conn.execute('UPDATE roles SET name=?, updated_at=? WHERE name=?', (new_name, at, name))
            return True
        return self._write(work, SettingsChange('roles', name, row=new_name))

    def bind_role(self, name, host_id, model, at=None):
        if not _named(model):
            raise ValueError('A role is bound to a model by name')
        return self._set_binding(name, host_id, model, at)

    def unbind_role(self, name, at=None):
        return self._set_binding(name, None, None, at)

    def _set_binding(self, name, host_id, model, at):
        at = time.time() if at is None else at

        def work(conn):
            if host_id is not None and not conn.execute('SELECT 1 FROM hosts WHERE id=?', (host_id,)).fetchone():
                raise KeyError(host_id)
            row = conn.execute('SELECT host_id, model FROM roles WHERE name=?', (name,)).fetchone()
            if row is None:
                raise KeyError(name)
            if (row[0], row[1] if row[0] else None) == (host_id, model):
                return False
            conn.execute('UPDATE roles SET host_id=?, model=?, updated_at=? WHERE name=?', (host_id, model, at, name))
            return True
        return self._write(work, SettingsChange('roles', name))

    def resolve_role(self, name, profile, session=None, recipe=None, request=None):
        """A role's binding as {'hostId', 'model'} and its layer: the request's, the recipe's, the session's, then
        the table's. The nearest binding decides; one to a model that is not allowed counts as no binding."""
        found = self.role_binding(name, session, recipe, request)
        if found.value is None:
            return found
        if not self.is_allowed(profile, found.value['hostId'], found.value['model'], session, recipe, request):
            return Resolved(None, None)
        return found

    def role_binding(self, name, session=None, recipe=None, request=None):
        """A role's binding as `resolve_role` finds it, whether or not its model may be used (that is the policy's to
        say when a run names it): `models/resolve`'s."""
        layers = self._layers(session, recipe, request)
        found = None
        for layer, values in reversed(layers):
            binding = ((values or {}).get('roles') or {}).get(name)
            if binding:
                found = Resolved(dict(binding), layer)
                break
        if found is None:
            row = self.role(name)
            if row is None or row['host_id'] is None:
                return Resolved(None, None)
            found = Resolved({'hostId': row['host_id'], 'model': row['model']}, 'global')
        return found

    # Values on a thing: a host's `is_paid` over its type's, a model's own setting over the default.

    def _host(self, conn, host_id):
        row = conn.execute('SELECT provider, is_paid, short_name FROM hosts WHERE id=?', (host_id,)).fetchone()
        if row is None:
            raise KeyError(host_id)
        return row

    def is_paid(self, host_id):
        """The user's answer for the host, else its type's. A type Tureen does not know counts as paid."""
        with self._get_conn() as conn:
            row = self._host(conn, host_id)
        if row['provider'] == 'chatgpt':
            return True
        if row['is_paid'] is not None:
            return bool(row['is_paid'])
        try:
            return provider_class(row['provider']).is_paid
        except ValueError:
            return True

    def set_paid(self, host_id, paid):
        """Record whether the host is paid; None goes back to its type's answer."""
        if paid is not None and not isinstance(paid, bool):
            raise ValueError('paid is True, False or None')
        stored = None if paid is None else int(paid)

        def work(conn):
            row = self._host(conn, host_id)
            return row['provider'] != 'chatgpt' and row['is_paid'] != stored and conn.execute(
                'UPDATE hosts SET is_paid=? WHERE id=?', (stored, host_id)).rowcount > 0
        return self._write(work, SettingsChange('hosts', 'is_paid', row=host_id))

    def set_refusal_fallback(self, host_id, on):
        """Record whether the host lets another of its models answer a request its model declines."""
        if not isinstance(on, bool):
            raise ValueError('refusal_fallback is True or False')

        def work(conn):
            row = conn.execute('SELECT refusal_fallback FROM hosts WHERE id=?', (host_id,)).fetchone()
            if row is None:
                raise KeyError(host_id)
            return row[0] != int(on) and conn.execute('UPDATE hosts SET refusal_fallback=? WHERE id=?',
                                                      (int(on), host_id)).rowcount > 0
        return self._write(work, SettingsChange('hosts', 'refusal_fallback', row=host_id))

    def set_cache_hour(self, host_id, on):
        """Record whether what an agent's run caches on the host is kept an hour, not five minutes."""
        if not isinstance(on, bool):
            raise ValueError('cache_hour is True or False')

        def work(conn):
            row = conn.execute('SELECT cache_hour FROM hosts WHERE id=?', (host_id,)).fetchone()
            if row is None:
                raise KeyError(host_id)
            return row[0] != int(on) and conn.execute('UPDATE hosts SET cache_hour=? WHERE id=?',
                                                      (int(on), host_id)).rowcount > 0
        return self._write(work, SettingsChange('hosts', 'cache_hour', row=host_id))

    def set_keep_nothing(self, host_id, on):
        """Record whether the host's requests go only to providers that keep nothing of them."""
        if not isinstance(on, bool):
            raise ValueError('keep_nothing is True or False')
        return self._set_routing(host_id, 'keep_nothing', int(on))

    def set_no_training(self, host_id, on):
        """Record whether the host's requests go only to providers that do not train on them."""
        if not isinstance(on, bool):
            raise ValueError('no_training is True or False')
        return self._set_routing(host_id, 'no_training', int(on))

    def set_region(self, host_id, region):
        """Record the region the host's models run in; None for any."""
        if region is not None and not (isinstance(region, str) and region):
            raise ValueError('region is a name or None')
        return self._set_routing(host_id, 'region', region)

    def set_price_ceiling(self, host_id, part, price):
        """Record the most US dollars a million tokens of a chat model may cost on the host, of `part`, 'input' or 'output';
        None for no ceiling."""
        if part not in ('input', 'output'):
            raise ValueError('part is input or output')
        if price is not None and not is_ceiling(price):
            raise ValueError('a price is a number over 0 or None')
        return self._set_routing(host_id, f'max_{part}_price', None if price is None else float(price))

    def _set_routing(self, host_id, column, stored):
        def work(conn):
            row = conn.execute(f'SELECT {column} FROM hosts WHERE id=?', (host_id,)).fetchone()
            if row is None:
                raise KeyError(host_id)
            return row[0] != stored and conn.execute(f'UPDATE hosts SET {column}=? WHERE id=?',
                                                     (stored, host_id)).rowcount > 0
        return self._write(work, SettingsChange('hosts', column, row=host_id))

    def has_host(self, host_id):
        """Whether a host of this id is configured."""
        with self._get_conn() as conn:
            return conn.execute('SELECT 1 FROM hosts WHERE id=?', (host_id,)).fetchone() is not None

    def short_name(self, host_id):
        with self._get_conn() as conn:
            return self._host(conn, host_id)['short_name']

    def host_by_short_name(self, name):
        """The id of the host typed as `name` after `--host`, or None."""
        with self._get_conn() as conn:
            row = conn.execute('SELECT id FROM hosts WHERE short_name=?', (name,)).fetchone()
        return None if row is None else row[0]

    def set_short_name(self, host_id, name):
        """Give a host the short name the user chose. A duplicate, or a name hard to type, is refused."""
        if not isinstance(name, str) or len(name) > SHORT_NAME_LENGTH or not SHORT_NAME.fullmatch(name):
            raise SettingRefused(_('A short name may hold only lowercase letters, digits and hyphens.'))

        def work(conn):
            if self._host(conn, host_id)['short_name'] == name:
                return False
            if conn.execute('SELECT 1 FROM hosts WHERE short_name=? AND id<>?', (name, host_id)).fetchone():
                raise SettingRefused(_('Another host already has the short name {name}.').format(name=name))
            conn.execute('UPDATE hosts SET short_name=? WHERE id=?', (name, host_id))
            return True
        return self._write(work, SettingsChange('hosts', 'short_name', row=host_id))

    def model_setting(self, host_id, model, key, default=None):
        """A model's own value for `key`, or `default` where it has none."""
        with self._get_conn() as conn:
            row = conn.execute('SELECT value FROM model_settings WHERE host_id=? AND model=? AND key=?',
                               (host_id, model, key)).fetchone()
        return default if row is None else json.loads(row[0])

    def set_model_setting(self, host_id, model, key, value, at=None):
        if not (_named(model) and _named(key)):
            raise ValueError('A model setting needs a model and a key')
        text = _dump(value)
        at = time.time() if at is None else at

        def work(conn):
            self._host(conn, host_id)
            old = conn.execute('SELECT value FROM model_settings WHERE host_id=? AND model=? AND key=?',
                               (host_id, model, key)).fetchone()
            if old is not None and old[0] == text:
                return False
            conn.execute('''INSERT INTO model_settings(host_id, model, key, value, updated_at) VALUES (?, ?, ?, ?, ?)
                            ON CONFLICT(host_id, model, key) DO UPDATE SET value=excluded.value, updated_at=excluded.updated_at''',
                         (host_id, model, key, text, at))
            return True
        return self._write(work, SettingsChange('model_settings', key, row=(host_id, model)))

    def clear_model_setting(self, host_id, model, key):
        return self._write(lambda conn: conn.execute('DELETE FROM model_settings WHERE host_id=? AND model=? AND key=?',
                                                     (host_id, model, key)).rowcount > 0,
                           SettingsChange('model_settings', key, row=(host_id, model)))
