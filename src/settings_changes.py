"""What an import of the settings file (step 9, WP-228) does, as data: a file read and checked whole, and each thing it
names, against what the stores hold, either applied at once or listed as a change that waits for a window. Headless and
pure: the engine (`engine.settings_import`) hands in what the stores hold (`Held`) and applies what comes back, each
change through its own calls.

**Reading a file** (`read`): at most `MOST_BYTES`, text in UTF-8, JSON with no `NaN` or `Infinity`,
`settings_file.check` (the schema and the version rule), then what a schema cannot say (`check`): no member with more
than `MOST_ENTRIES` entries, no allowed list with more than `MOST_MODELS` models, no list inside an entry (a server's
arguments or sandbox folders, a folder's binds, a rule's prefix, a setting's value) with more than `MOST_ITEMS`; no
address of a host or a server that holds a user or a password; each setting's key declared, its profile one it may
hold and its value one its descriptor takes (`settings_descriptors.validate`, every write's own check; a model's value
names its host by name and type, never by an id); and nothing named twice (a host by name and type, a server by name,
case aside, a folder by path, a setting by key and profile, a profile's allowed models, a role by name), nor two hosts
the default. A refusal is `settings_file.FileRefused`, in words, by the field's path, never quoting a value. What a
rule, an allowed model, a binding or a model's setting names that is neither in the file nor here is no fault of the
file's: its change says what it `needs`, and a confirmation refuses it by name if it is still not here.

**What matches what:** a host by its name and its type; a server by its name, case aside, as the store's own names are
unique; a folder by its real path (`place_of`), which is what a change shows; a rule by its whole content but its
effect; a role by its name; a profile's allowed models by the profile.

**What is applied at once:** a setting whose descriptor says `imports='apply'` (the notifications' switches) and whose
value differs from the one stored for its key and profile. **Everything else that differs is a change** (`Change`),
kept by its place in the file (`hosts[2]`, as a refusal names it), which stays its id when it is worked out again
against the stores as they are later (`plan` again). A thing the file names as it is here is no change, and in neither
list.

**Nothing is removed** by what the file says. What the file does not name is left; of what it names, only the fields it
gives are compared. A setting is set to the file's value. A rule is added, or a rule that allows is made one that
refuses; a rule here that refuses is never made one that allows (not importable: it is removed in Preferences first). A
profile's allowed models are added to, never replaced: the change lists the whole list now and as it would become, the
file's entries that are not there put after it (an empty list allows nothing, so adding to it allows only what is
added; an entry of no host and no model allows any host). A role not here is added, with its binding; a binding of none
changes nothing. Environment values and headers of a server or a folder, a server's sandbox folders and a folder's binds
are joined with what is here, the file's value winning for a name both have. A host's `isDefault` is a change only
towards true: false never takes the default away.

**A server here** is never switched on by an import, and a change of one switches it off in the same update where it is
on (`isEnabled` true to false, with a note). A change of its transport is not importable: it is another thing under the
same name. Where it keeps a secret (a header or an environment value in the keyring), a change of its command,
arguments or working folder, or of its address to another server (`providers.base.same_origin`), is not importable:
a file cannot send its secrets to another address or give them to another program. A change that makes it another
program (`resets`, the servers' own test, S21) says so in a note: what it earned, its approval rules among it, is
removed.

**Secrets:** a marker stays a marker, and no value is ever here to leak. A host's `apiKey` marker adds no key (a host of
a type that needs one cannot be added without it: not importable, with why); a changed host's key is kept or dropped by
the host's own rule (`providers.keeps_key`), which a note says where the address moves to another server. An address's
`urlCredentials` marker is said in a note. A secret environment value or header marked in the file is kept where the
thing here already holds a secret of that name, and is otherwise left out, with a note that names it: no store can hold
a secret not yet given. A server's client secret is so too, and one kept here goes with its client id: a file that gives
another id removes it.

**What cannot be imported here** (`importable` false, with `reason`): a host of a type Tureen does not have, or one that
needs a key; a host the file names that two hosts here match; a role of another kind than the one here; a rule that
allows where one here refuses; a server change as above; every folder in the Flatpak, where a grant is the file dialog's
to give; a folder whose path is not there or not a folder, or that `folders/add` would refuse (`place_of`), or that
holds the home folder, which only Preferences grants, after its second confirmation."""
import copy
import json
import os
from dataclasses import dataclass, field
from gettext import gettext as _
from typing import Any, Callable, Iterable, Mapping, Optional
from urllib.parse import urlsplit

from . import settings_file
from .providers.base import routing_refusal, same_origin
from .settings_descriptors import SettingRefused, validate
from .settings_file import FileRefused

# The most a settings file may hold: bytes; entries of one member; models of one allowed list; items of a list inside
# an entry.
MOST_BYTES = 1024 * 1024
MOST_ENTRIES = 1000
MOST_MODELS = 1000
MOST_ITEMS = 1000
# The kinds of change, in the order a confirmation applies them, so that what names a host or a server finds it; and
# the member of the file each comes from.
KINDS = ('host', 'server', 'folder', 'setting', 'rule', 'allowedModels', 'role')
MEMBERS = {'host': 'hosts', 'server': 'mcpServers', 'folder': 'folders', 'setting': 'settings', 'rule': 'rules',
           'allowedModels': 'allowedModels', 'role': 'roles'}
ADD, CHANGE = 'add', 'change'
SECRET = settings_file.SECRET
# A server's and a folder's fields that are joined with what is there, not replaced.
JOINED = ('environment', 'headers')
# A folder's fields as the file names them, and as its call does.
FOLDER_FIELDS = ('trust', 'network', 'environment', 'binds', 'showSecrets')
# What of a server that keeps a secret a file may not change: the program it is given to.
PROGRAM_FIELDS = ('command', 'arguments', 'workingFolder')
# The lists inside an entry, by member.
LISTS = {'mcpServers': ('arguments', 'containedFolders'), 'folders': ('binds',), 'rules': ('prefix',)}


@dataclass
class Held:
    """What the stores hold, as plain data: the stored settings (`settings_store.rows`), the rules' rows, each profile's
    allowed models' rows, the roles' rows, the hosts as `hosts/list` gives them, the servers' and the folders' rows, and
    each host type (its `label`, `requires_key`, `key_optional` and `capabilities`) by its name."""
    settings: list
    rules: list
    allowed: Mapping[str, list]
    roles: list
    hosts: list
    servers: list
    folders: list
    types: Mapping[str, Any]


@dataclass
class Change:
    """One thing that would change: its id (its place in the file), kind, `action` (`add` or `change`), what it
    `named`, how it is `now` (None for an add) and what it `becomes`, in the file's own fields and forms, only those
    that differ for a change; whether it is `importable` here and why not (`reason`); `notes` a person should read; what
    it `needs` that is not here. `given` is what its call is given, `target` what it changes here (an id, or a role's
    row); neither is shown. Nothing in it is the document's own: an answer may be changed by whoever reads it."""
    id: str
    kind: str
    action: str
    named: dict
    now: Optional[dict]
    becomes: dict
    importable: bool = True
    reason: Optional[str] = None
    notes: list = field(default_factory=list)
    needs: list = field(default_factory=list)
    given: dict = field(default_factory=dict)
    target: Any = None

    def public(self) -> dict:
        """The change as `settings/import` answers it, a copy."""
        made: dict = {'id': self.id, 'kind': self.kind, 'action': self.action, 'named': self.named, 'now': self.now,
                      'becomes': self.becomes, 'importable': self.importable}
        if self.reason:
            made['reason'] = self.reason
        if self.notes:
            made['notes'] = self.notes
        if self.needs:
            made['needs'] = self.needs
        return copy.deepcopy(made)


@dataclass
class Plan:
    """What an import does: the settings it sets at once (each `{id, key, profile, value, stored}`, `value` in the
    file's form, `stored` in the store's) and the changes that wait, in the order of `KINDS`."""
    apply: list
    changes: list

    def __post_init__(self):
        self._by_id = {change.id: change for change in self.changes}

    def change(self, change_id: str) -> Optional[Change]:
        return self._by_id.get(change_id)


# Reading a file.

def _constant(name: str):
    raise ValueError(name)


def read(data: bytes) -> dict:
    """The document a file's bytes hold, checked by the schema and the version rule (`settings_file.check`); refused,
    with `FileRefused`, when larger than `MOST_BYTES`, not UTF-8 or not JSON (`NaN` and `Infinity` are not)."""
    whole = settings_file.WHOLE
    if len(data) > MOST_BYTES:
        raise FileRefused(whole, _('{field}: a settings file is at most 1 MiB; this one is larger.').format(
            field=whole))
    try:
        text = data.decode('utf-8')
    except UnicodeDecodeError:
        raise FileRefused(whole, _('{field}: this is not text in UTF-8.').format(field=whole)) from None
    try:
        document = json.loads(text, parse_constant=_constant)
    except json.JSONDecodeError as exc:
        raise FileRefused(whole, _('{field}: this is not JSON (line {line}, column {column}).').format(
            field=whole, line=exc.lineno, column=exc.colno)) from None
    except ValueError as exc:
        raise FileRefused(whole, _('{field}: this is not JSON: {constant} is no number JSON has.').format(
            field=whole, constant=str(exc))) from None
    except RecursionError:
        raise FileRefused(whole, _('{field}: does not fit what a settings file holds here.').format(field=whole)) \
            from None
    settings_file.check(document)
    return document


def _place(member: str, index: int) -> str:
    return f'{member}[{index + 1}]'


def _host_shaped(value) -> bool:
    return (isinstance(value, dict) and set(value) == {'name', 'provider'}
            and all(isinstance(value[key], str) and value[key] for key in value))


def _model_shaped(value) -> bool:
    """Whether a model's value is as the file writes it: `{host: {name, provider}, model}`."""
    return isinstance(value, dict) and set(value) == {'host', 'model'} and _host_shaped(value['host'])


def _too_many(place: str, found: list, most: int) -> None:
    if len(found) > most:
        raise FileRefused(place, _('{field}: more than {most}; a settings file holds at most {most} here.').format(
            field=place, most=most))


def _holds_credentials(url) -> bool:
    if not isinstance(url, str):
        return False
    try:
        parts = urlsplit(url.strip())
        return parts.username is not None or parts.password is not None
    except ValueError:
        return '@' in url


def _bounds(document: Mapping) -> None:
    """The bounds of `check` (see the module), and no user or password in an address."""
    for member in settings_file.MEMBERS:
        _too_many(member, document[member], MOST_ENTRIES)
    for member, names in LISTS.items():
        for index, entry in enumerate(document[member]):
            for name in names:
                if isinstance(entry.get(name), list):
                    _too_many(f'{_place(member, index)}.{name}', entry[name], MOST_ITEMS)
    for index, entry in enumerate(document['settings']):
        if isinstance(entry['value'], list):
            _too_many(f'{_place("settings", index)}.value', entry['value'], MOST_ITEMS)
    for index, entry in enumerate(document['allowedModels']):
        _too_many(f'{_place("allowedModels", index)}.models', entry['models'], MOST_MODELS)
    for member in ('hosts', 'mcpServers'):
        for index, entry in enumerate(document[member]):
            if _holds_credentials(entry.get('url')):
                place = f'{_place(member, index)}.url'
                raise FileRefused(place, _('{field}: holds a user or a password, which a settings file never '
                                           'holds.').format(field=place))


def check(document: Mapping, registry) -> None:
    """What the schema cannot say of a document that passed it (see the module): `FileRefused` for the first fault."""
    _bounds(document)
    named: dict = {}

    def once(member: str, index: int, key) -> None:
        place = _place(member, index)
        earlier = named.setdefault((member, key), place)
        if earlier != place:
            raise FileRefused(place, _('{field}: the same as {other}, earlier in the file.').format(
                field=place, other=earlier))
    for index, entry in enumerate(document['settings']):
        place = _place('settings', index)
        try:
            descriptor = registry.get(entry['key'])
        except SettingRefused as exc:
            raise FileRefused(f'{place}.key', f'{place}.key: {exc}') from None
        if entry['profile'] and not descriptor.per_profile:
            raise FileRefused(f'{place}.profile', f'{place}.profile: ' + _('{key} is the same for every profile.')
                              .format(key=entry['key']))
        value = entry['value']
        try:
            if descriptor.kind == 'model' and value is not None:
                # Named by its host's name and type: a value of the store's own form (a host's id) is refused too.
                validate(descriptor, {'hostId': 'named', 'model': value['model']} if _model_shaped(value) else [])
            else:
                validate(descriptor, value)
        except SettingRefused as exc:
            raise FileRefused(f'{place}.value', f'{place}.value: {exc}') from None
        once('settings', index, (entry['key'], entry['profile']))
    default = None
    for index, entry in enumerate(document['hosts']):
        once('hosts', index, (entry['name'], entry['provider']))
        if entry['isDefault']:
            if default is not None:
                place = _place('hosts', index)
                raise FileRefused(f'{place}.isDefault', _('{field}: only one host is the default, and {other} is '
                                                          'too.').format(field=f'{place}.isDefault', other=default))
            default = _place('hosts', index)
    for index, entry in enumerate(document['mcpServers']):
        once('mcpServers', index, entry['name'].lower())
    for index, entry in enumerate(document['folders']):
        once('folders', index, os.path.normpath(entry['path']))
    for index, entry in enumerate(document['allowedModels']):
        once('allowedModels', index, entry['profile'])
    for index, entry in enumerate(document['roles']):
        once('roles', index, entry['name'])


# What the stores hold, as the file names it.

def _model_key(model: Mapping) -> tuple:
    host = model['host']
    return (None if host is None else (host['name'], host['provider']), model['model'])


class _Here:
    """`Held`, and the file's own hosts and servers, looked up as the file names things."""

    def __init__(self, held: Held, document: Mapping):
        self.held = held
        self.hosts = {record['id']: record for record in held.hosts}
        self.servers = {row['id']: row['name'] for row in held.servers}
        self._servers_named = {row['name'].lower(): row for row in held.servers}
        self._hosts_named: dict = {}
        for record in held.hosts:
            self._hosts_named.setdefault((record['name'], record['provider']), []).append(record)
        self.settings = {(row['key'], row['profile']): row for row in held.settings}
        self.roles = {row['name']: row for row in held.roles}
        self.folders: dict = {}
        for row in held.folders:
            self.folders.setdefault(row['path'], row)
        # The rules here as the file writes them, by what each names (`_rule_key`); each server's rules, counted.
        self.rules: dict = {}
        self.server_rules: dict = {}
        for row in held.rules:
            made = settings_file.rule(row, self.hosts, self.servers)
            if made is not None:
                self.rules.setdefault(_rule_key(made), made)
            if row.get('server_id') is not None:
                self.server_rules[row['server_id']] = self.server_rules.get(row['server_id'], 0) + 1
        self.file_hosts = {(entry['name'], entry['provider']) for entry in document['hosts']}
        self.file_servers = {entry['name'].lower() for entry in document['mcpServers']}

    def hosts_named(self, named: Mapping) -> list:
        return self._hosts_named.get((named['name'], named['provider']), [])

    def host_id(self, named: Optional[Mapping]) -> Optional[str]:
        """The id of the one host here of that name and type; None for none, or two."""
        found = self.hosts_named(named) if named is not None else []
        return found[0]['id'] if len(found) == 1 else None

    def server(self, name: str) -> Optional[dict]:
        return self._servers_named.get(name.lower())


def _needs(here: _Here, hosts: Iterable = (), servers: Iterable = ()) -> list:
    """What a change names that is not here: each host `{host, inFile}`, each server `{server, inFile}`, once."""
    made: list = []
    seen: set = set()
    for named in hosts:
        if named is None:
            continue
        key = (named['name'], named['provider'])
        if key not in seen and here.host_id(named) is None:
            seen.add(key)
            made.append({'host': {'name': named['name'], 'provider': named['provider']},
                         'inFile': key in here.file_hosts})
    for name in servers:
        if name is not None and name.lower() not in seen and here.server(name) is None:
            seen.add(name.lower())
            made.append({'server': name, 'inFile': name.lower() in here.file_servers})
    return made


def _secret_note(names: Iterable[str]) -> str:
    return _('The file holds no value for {names}, kept secret where it was exported: enter them once this is '
             'imported.').format(names=', '.join(sorted(names)))


def _credentials_note() -> str:
    return _('Its address had a user and a password, which the file does not hold: edit the address to enter them.')


def _joined_values(now: Mapping, given: Mapping, left_out: list) -> dict:
    """Environment values or headers `given` joined with those `now` (see the module): a marker keeps a secret kept, or
    a value here of that name; one for a name with none here is left out, its name added to `left_out`."""
    made = dict(now)
    for name, value in given.items():
        if value == SECRET:
            if name not in now:
                left_out.append(name)
        else:
            made[name] = value
    return made


def _bare_values(given: Mapping, left_out: list) -> dict:
    """Environment values or headers for a thing not here: a marker's name is left out."""
    made = {}
    for name, value in given.items():
        if value == SECRET:
            left_out.append(name)
        else:
            made[name] = value
    return made


def _call_values(values: Mapping) -> dict:
    """Values as a call takes them: a secret kept as `{"secret": true}`, which keeps it."""
    return {name: dict(SECRET) if value == SECRET else value for name, value in values.items()}


# Each kind of change.

def _setting(here: _Here, registry, index: int, entry: dict, apply: list) -> Optional[Change]:
    descriptor = registry.get(entry['key'])
    key, profile, value = entry['key'], entry['profile'], copy.deepcopy(entry['value'])
    stored = here.settings.get((key, profile))
    now = settings_file.setting(stored, descriptor, here.hosts) if stored is not None else None
    if now is not None and now['value'] == value:
        return None
    host = value['host'] if descriptor.kind == 'model' and value is not None else None
    host_id = here.host_id(host) if host is not None else None
    store_value = {'hostId': host_id, 'model': value['model']} if host is not None else copy.deepcopy(value)
    place = _place('settings', index)
    if descriptor.imports == 'apply' and (host is None or host_id is not None):
        apply.append({'id': place, 'key': key, 'profile': profile, 'value': value, 'stored': store_value})
        return None
    return Change(place, 'setting', ADD if now is None else CHANGE, {'key': key, 'profile': profile},
                  None if now is None else {'value': copy.deepcopy(now['value'])}, {'value': value},
                  needs=_needs(here, hosts=[host]), given={'key': key, 'profile': profile, 'value': store_value})


def _rule_key(rule: Mapping) -> tuple:
    """What a rule names, as one value: everything but its effect, a site as the store keeps it."""
    site = rule.get('site')
    host = rule.get('host')
    return (rule['kind'], rule['profile'], rule.get('tool'), None if host is None else (host['name'], host['provider']),
            rule.get('model'), None if rule.get('server') is None else rule['server'].lower(),
            None if rule.get('prefix') is None else tuple(rule['prefix']),
            None if site is None else site.strip().lower())


def _rule(here: _Here, index: int, entry: dict) -> Optional[Change]:
    named = copy.deepcopy({name: value for name, value in entry.items() if name != 'effect'})
    found = here.rules.get(_rule_key(entry))
    if found is not None and found['effect'] == entry['effect']:
        return None
    server = here.server(entry['server']) if entry.get('server') is not None else None
    given = {'kind': entry['kind'], 'effect': entry['effect'], 'profile': entry['profile'], 'tool': entry.get('tool'),
             'host_id': here.host_id(entry.get('host')), 'model': entry.get('model'),
             'server_id': server['id'] if server is not None else None,
             'prefix': list(entry['prefix']) if entry.get('prefix') is not None else None, 'site': entry.get('site')}
    needs = _needs(here, hosts=[entry.get('host')], servers=[entry.get('server')])
    place = _place('rules', index)
    if found is None:
        return Change(place, 'rule', ADD, named, None, copy.deepcopy(entry), needs=needs, given=given)
    change = Change(place, 'rule', CHANGE, named, {'effect': found['effect']}, {'effect': entry['effect']},
                    needs=needs, given=given)
    if found['effect'] == 'deny':
        change.importable, change.reason = False, _('A rule here refuses this: a settings file never makes it '
                                                    'allowed. Remove that rule in Preferences first.')
    return change


def _allowed(here: _Here, index: int, entry: dict) -> Optional[Change]:
    profile = entry['profile']
    rows = here.held.allowed.get(profile, ())
    now = settings_file.allowed(profile, rows, here.hosts)['models']
    there = {_model_key(model) for model in now}
    added = []
    for model in entry['models']:
        key = _model_key(model)
        if key not in there:
            there.add(key)
            added.append(copy.deepcopy(model))
    if not added:
        return None
    entries: Optional[list] = [(row['host_id'], row['model']) for row in rows]
    for model in added:
        host_id = here.host_id(model['host']) if model['host'] is not None else None
        if model['host'] is not None and host_id is None:
            entries = None  # it names a host not here: never "any host" in its place; refused by what it `needs`
            break
        assert entries is not None
        entries.append((host_id, model['model']))
    return Change(_place('allowedModels', index), 'allowedModels', CHANGE, {'profile': profile},
                  {'models': now}, {'models': copy.deepcopy(now) + added},
                  needs=_needs(here, hosts=[model['host'] for model in added]),
                  given={'profile': profile, 'entries': entries})


def _role(here: _Here, index: int, entry: dict) -> Optional[Change]:
    name, binding = entry['name'], copy.deepcopy(entry['binding'])
    row = here.roles.get(name)
    place = _place('roles', index)
    given: dict = {'name': name, 'kind': entry['kind']}
    if binding is not None:
        given.update(hostId=here.host_id(binding['host']), model=binding['model'])
    needs = _needs(here, hosts=[binding['host']] if binding is not None else [])
    if row is None:
        return Change(place, 'role', ADD, {'name': name, 'kind': entry['kind']}, None,
                      {'binding': binding}, needs=needs, given=dict(given, add=True))
    if binding is None:
        return None
    host = here.hosts.get(row['host_id']) if row['host_id'] is not None else None
    now = ({'host': settings_file.host_named(host), 'model': row['model']} if host is not None and row['model']
           else None)
    if now == binding:
        return None
    change = Change(place, 'role', CHANGE, {'name': name, 'kind': entry['kind']}, {'binding': now},
                    {'binding': binding}, needs=needs, given=given, target=row)
    if row['kind'] != entry['kind']:
        change.importable = False
        change.reason = _('A role named {name} is here already, of another kind.').format(name=name)
    return change


def _host(here: _Here, index: int, entry: dict) -> Optional[Change]:
    named = {'name': entry['name'], 'provider': entry['provider']}
    found = here.hosts_named(named)
    place = _place('hosts', index)
    kind = here.held.types.get(entry['provider'])
    credentials = 'urlCredentials' in entry
    if kind and entry['provider'] == 'chatgpt':
        if credentials or 'apiKey' in entry or entry['url'] != kind.fixed_url or not entry['paid']:
            return Change(place, 'host', CHANGE if found else ADD, named, None, {}, False,
                          _('ChatGPT requires its fixed address, paid approvals and no API key.'))
    if len(found) > 1:
        return Change(place, 'host', CHANGE, named, None, {}, False,
                      _('Two hosts here have this name and type, so the file’s cannot be matched to one.'))
    taken = {record['shortName']: record['id'] for record in here.held.hosts if record['shortName']}
    short = entry['shortName']
    # A gateway's switch or region on a type that does not have it: refused here as the call would refuse it.
    unoffered = routing_refusal(kind, entry) if kind is not None else None
    notes: list = []
    if not found:
        becomes = {name: copy.deepcopy(entry[name]) for name in entry if name not in ('apiKey', 'urlCredentials')}
        given = {name: entry[name] for name in ('name', 'url', 'provider', 'isDefault', 'paid', 'refusalFallback',
                                                 'cacheHour', 'keepNothing', 'noTraining', 'region', 'maxInputPrice',
                                                 'maxOutputPrice')
                 if name in entry}
        if short:
            if short in taken:
                notes.append(_('The short name {name} is another host’s here, so this one is given its own.')
                             .format(name=short))
                becomes.pop('shortName')
            else:
                given['shortName'] = short
        if credentials:
            notes.append(_credentials_note())
        change = Change(place, 'host', ADD, named, None, becomes, notes=notes, given=given)
        if kind is None:
            change.importable, change.reason = False, _('Tureen has no host type {provider}.').format(
                provider=entry['provider'])
        elif unoffered:
            change.importable, change.reason = False, unoffered[1]
        elif kind.requires_key:
            change.importable, change.reason = False, _('A host of this type needs an API key, which a settings file '
                                                        'never holds: add it in the host manager, with its key.')
        elif 'apiKey' in entry and kind.key_optional:
            notes.append(_('Its API key is not in the file: edit the host to enter it.'))
        return change
    record = found[0]
    now: dict = {}
    becomes = {}
    if entry['url'] != record['url']:
        now['url'], becomes['url'] = record['url'], entry['url']
        if credentials or record['urlHasCredentials']:
            notes.append(_credentials_note())
        if record['hasKey'] and not same_origin(record['url'], entry['url']):
            notes.append(_('Its saved API key is removed, since the new address names another server.'))
    if short and short != record['shortName']:
        if taken.get(short, record['id']) != record['id']:
            notes.append(_('The short name {name} is another host’s here, so this one keeps its own.').format(
                name=short))
        else:
            now['shortName'], becomes['shortName'] = record['shortName'], short
    if entry['paid'] != record['paid']:
        now['paid'], becomes['paid'] = record['paid'], entry['paid']
    # A file made before a switch was kept says nothing of it: the host keeps its own.
    for switch in ('refusalFallback', 'cacheHour', 'keepNothing', 'noTraining', 'region', 'maxInputPrice',
                   'maxOutputPrice'):
        if switch in entry and entry[switch] != record[switch]:
            now[switch], becomes[switch] = record[switch], entry[switch]
    if entry['isDefault'] and not record['isDefault']:
        now['isDefault'], becomes['isDefault'] = False, True
    if not becomes:
        return None
    return Change(place, 'host', CHANGE, named, now, becomes, not unoffered, unoffered[1] if unoffered else None,
                  notes=notes, given={'id': record['id'], **becomes}, target=record['id'])


def _server_added(index: int, entry: dict) -> Change:
    left_out: list = []
    notes: list = []
    becomes: dict = {'name': entry['name']}
    for name in entry:
        if name not in ('name', 'isEnabled', 'urlCredentials'):
            becomes[name] = (_bare_values(entry[name], left_out) if name in JOINED else copy.deepcopy(entry[name]))
    if becomes.pop('clientSecret', None) is not None:
        left_out.append(_('Client Secret'))
    if left_out:
        notes.append(_secret_note(left_out))
    if 'urlCredentials' in entry:
        notes.append(_credentials_note())
    return Change(_place('mcpServers', index), 'server', ADD, {'name': entry['name']}, None, becomes, notes=notes,
                  given=copy.deepcopy(becomes))


def _server(here: _Here, resets: Callable[[dict, dict], bool], index: int, entry: dict) -> Optional[Change]:
    row = here.server(entry['name'])
    if row is None:
        return _server_added(index, entry)
    named = {'name': entry['name']}
    place = _place('mcpServers', index)
    if entry.get('transport', row['transport']) != row['transport']:
        return Change(place, 'server', CHANGE, named, {'transport': row['transport']},
                      {'transport': entry['transport']}, False,
                      _('A server named {name} is here already, reached another way: a settings file cannot make it '
                        'another server. Change it in Preferences.').format(name=row['name']), target=row['id'])
    left_out: list = []
    notes: list = []
    shown = settings_file.server(row)
    now: dict = {}
    becomes: dict = {}
    given: dict = {'id': row['id']}
    for name in entry:
        if name in ('name', 'transport', 'isEnabled', 'urlCredentials'):
            continue
        value = entry[name]
        if name == 'clientSecret':  # the file has none to give: one here stays, unless its id goes
            if value is not None and shown[name] is None:
                left_out.append(_('Client Secret'))
            continue
        if name in JOINED:
            value = _joined_values(shown[name], value, left_out)
        elif name == 'containedFolders':
            joined = {item['path']: dict(item) for item in shown[name]}
            joined.update({item['path']: dict(item) for item in value})
            value = list(joined.values())
        if value != shown[name]:
            now[name], becomes[name] = copy.deepcopy(shown[name]), copy.deepcopy(value)
            given[name] = _call_values(value) if name in JOINED else copy.deepcopy(value)
    if not becomes:
        return None
    if 'clientId' in becomes and shown['clientSecret'] is not None:
        now['clientSecret'], becomes['clientSecret'], given['clientSecret'] = copy.deepcopy(SECRET), None, None
    kept = sorted({name for part in JOINED for name, value in shown[part].items() if value == SECRET})
    if shown['clientSecret'] is not None:
        kept.append(_('Client Secret'))
    moved = [name for name in PROGRAM_FIELDS if name in becomes]
    if 'url' in becomes and not same_origin(row['url'] or '', entry['url'] or ''):
        moved.append('url')
    if kept and moved:
        return Change(place, 'server', CHANGE, named, now, becomes, False,
                      _('{server} keeps secret values ({names}), which a settings file cannot send to another '
                        'address or give to another program: change its address or program in Preferences.')
                      .format(server=row['name'], names=', '.join(kept)), target=row['id'])
    if 'url' in becomes and ('urlCredentials' in entry or 'urlCredentials' in shown):
        notes.append(_credentials_note())
    if left_out:
        notes.append(_secret_note(left_out))
    if resets(row, given):
        if here.server_rules.get(row['id']):
            notes.append(_('It becomes another program, so what it earned is removed: its approval rules and its '
                           'tools’ settings, and its tools are to be accepted again.'))
        else:
            notes.append(_('It becomes another program, so its tools’ settings are removed and its tools are to be '
                           'accepted again.'))
    if row['is_enabled']:
        now['isEnabled'], becomes['isEnabled'], given['isEnabled'] = True, False, False
        notes.append(_('The import switches this server off; switch it on again in Preferences.'))
    return Change(place, 'server', CHANGE, named, now, becomes, notes=notes, given=given, target=row['id'])


def _folder(here: _Here, place_of: Callable[[str], tuple], flatpak: bool, index: int,
            entry: dict) -> Optional[Change]:
    real, refusal = place_of(entry['path'])
    row = here.folders.get(real)
    place = _place('folders', index)
    left_out: list = []
    notes: list = []
    if real != entry['path']:
        notes.append(_('The file names {path}, which leads here.').format(path=entry['path']))
    if row is None:
        becomes: dict = {'path': real}
        for name in FOLDER_FIELDS:
            if name in entry:
                becomes[name] = (_bare_values(entry[name], left_out) if name == 'environment'
                                 else copy.deepcopy(entry[name]))
        if left_out:
            notes.append(_secret_note(left_out))
        # Granted as the folder dialog grants: the path as the file names it, refused where it no longer leads to the
        # folder shown.
        given = dict(copy.deepcopy(becomes), path=entry['path'], shown=real)
        change = Change(place, 'folder', ADD, {'path': real}, None, becomes, notes=notes, given=given)
        if refusal:
            change.importable, change.reason = False, refusal
    else:
        shown = settings_file.folder(row)
        now: dict = {}
        becomes = {}
        given_change: dict = {'id': str(row['id'])}
        for name in FOLDER_FIELDS:
            if name not in entry:
                continue
            value = entry[name]
            if name == 'environment':
                value = _joined_values(shown[name], value, left_out)
            elif name == 'binds':
                there = set(shown[name])
                value = shown[name] + [bind for bind in value if bind not in there]
            if value != shown[name]:
                now[name], becomes[name] = copy.deepcopy(shown[name]), copy.deepcopy(value)
                given_change[name] = _call_values(value) if name == 'environment' else copy.deepcopy(value)
        if left_out:
            notes.append(_secret_note(left_out))
        if not becomes:
            return None
        change = Change(place, 'folder', CHANGE, {'path': real}, now, becomes, notes=notes, given=given_change,
                        target=row['id'])
    if flatpak:
        change.importable, change.reason = False, _('In the Flatpak a folder is granted by choosing it in '
                                                    'Preferences, where the file dialog gives Tureen access to it.')
    return change


def _never_resets(_row: dict, _given: dict) -> bool:
    return False


def plan(document: Mapping, registry, held: Held, place_of: Callable[[str], tuple], flatpak: bool = False,
         resets: Callable[[dict, dict], bool] = _never_resets) -> Plan:
    """What importing `document` (one `read` and `check` passed) does to the stores `held` describes: the settings set
    at once and the changes that wait (see the module). `place_of(path)` is a folder's real path here and, where
    `folders/add` would refuse it, why (None where it would not); `flatpak`, whether Tureen runs in the Flatpak;
    `resets(row, given)`, whether a server's row changed by what its change gives becomes another program (S21)."""
    here = _Here(held, document)
    apply: list = []
    made: dict = {kind: [] for kind in KINDS}
    for index, entry in enumerate(document['hosts']):
        made['host'].append(_host(here, index, entry))
    for index, entry in enumerate(document['mcpServers']):
        made['server'].append(_server(here, resets, index, entry))
    for index, entry in enumerate(document['folders']):
        made['folder'].append(_folder(here, place_of, flatpak, index, entry))
    for index, entry in enumerate(document['settings']):
        made['setting'].append(_setting(here, registry, index, entry, apply))
    for index, entry in enumerate(document['rules']):
        made['rule'].append(_rule(here, index, entry))
    for index, entry in enumerate(document['allowedModels']):
        made['allowedModels'].append(_allowed(here, index, entry))
    for index, entry in enumerate(document['roles']):
        made['role'].append(_role(here, index, entry))
    return Plan(apply, [change for kind in KINDS for change in made[kind] if change is not None])


def needs_words(needs: Iterable[Mapping]) -> str:
    """Why a change is refused that names what is not here: the first host or server it names, in words."""
    for found in needs:
        if 'host' in found:
            return _('It names the host {name} ({provider}), which is not here.').format(**found['host'])
        return _('It names the server {name}, which is not here.').format(name=found['server'])
    return ''
