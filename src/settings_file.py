"""The settings file (step 9, WP-227): one JSON document that carries what the user set of Tureen to another computer,
or back to this one, as `settings/export` writes it and `settings/import` (WP-228) reads it; and the check a file is
given before anything is read from it.

**The document.** `{"format": "tureen-settings", "version": 1, "exported", "tureen"}`, then seven members, each a list
and each always there: `settings` (each value stored for every profile or for one, never a default), `rules` (the
remembered answers to approvals), `allowedModels` (each profile's list, whole), `roles` (each role and its binding for
every session; a built-in role only when it is bound), `hosts`, `mcpServers` and `folders`. `exported` is when it was
made, in RFC 3339 and UTC as every record's time; `tureen` the version that made it (None from an engine no daemon
runs). Its shape is a JSON Schema kept beside AG-UI's (`engine/schema/settings-file.schema.json`); each member's fields
are named as the engine's own calls name them.

**Nothing of this computer's own.** No row's id, no credential's and no keyring entry: where one thing names another,
a host is named by its name and its type (`host_named`), the pair an import matches a host by; a server by its name;
a folder by its real path; a rule is its whole content. Nothing a computer found out for itself: no server's tool
list, fingerprints or switches kept for its tools; no folder's repositories, remotes or path as seen in the Flatpak;
no time a thing was added, used or tested; no capability of a host's type. A session's own settings and a model's own
(`model_settings`, kept by a host's id) are not carried. Two values alone hold ids: `mcp_server.agents` names
the saved agents outside clients may start by theirs, and `mcp_server.collections` the collections shared with them. The
file carries no agent and no collection, so each is taken where what it names is and refused in words on another
computer, or once one is gone (`Engine._set_checked`), whatever else the file changes. A setting, a rule, an allowed model
or a binding whose host or server is no longer there is left out, as it names nothing. So is every approval
rule of a project (`rule_store`): the file carries no project, and as one for everywhere it would allow more than was said.

**A secret is never written.** `SECRET`, `{"secret": true}`, stands in its place, as a server's row holds one: a host's
key (`apiKey`), a server's secret header or environment value or its client secret, a folder's secret environment value. An address that
holds a user and a password (a host's, a server's over HTTP) is written without them, and `urlCredentials` beside it
is the marker. No setting is a secret: Tureen's own token for MCP over HTTP is the keyring's, not a setting's.

**The check** (`check`) before anything else is read of a file: one that is not an object, or of another `format`, is
not a settings file; a `version` above `VERSION` is refused whole, as a recipe of a newer format is (`agent.recipe`);
then the schema, whose first fault is named by its path (`hosts[2].apiKey`), an unknown member or field by its own
name. A refusal is `FileRefused`, in words a person reads.
"""
import json
from datetime import datetime, timezone
from functools import lru_cache
from gettext import gettext as _
from pathlib import Path
from typing import Any, Iterable, Mapping, Optional

from jsonschema import Draft202012Validator
from jsonschema.exceptions import best_match

from .agent.recipe import shown
from .providers import public_url

FORMAT = 'tureen-settings'
VERSION = 1
MEMBERS = ('settings', 'rules', 'allowedModels', 'roles', 'hosts', 'mcpServers', 'folders')
MEDIA_TYPE = 'application/json'
SECRET = {'secret': True}
PATH = Path(__file__).parent / 'engine' / 'schema' / 'settings-file.schema.json'
# The file itself, as a refusal names it where no field is at fault.
WHOLE = 'file'
# The profiles whose allowed models are kept (`settings_descriptors.PROFILES`), in the order they are written.
PROFILES = ('tab', 'cli', 'mcp', 'agent')
# A server's fields as the file names them, from its row's columns: those `servers/add` takes
# (`engine.servers.FIELDS`, written out here, since that module starts servers; a test holds the two together).
SERVER_FIELDS = {'name': 'name', 'transport': 'transport', 'command': 'command', 'arguments': 'arguments',
                 'workingFolder': 'working_folder', 'environment': 'environment', 'url': 'url', 'headers': 'headers',
                 'isEnabled': 'is_enabled', 'isRequired': 'is_required', 'modelAnswers': 'model_answers',
                 'trust': 'trust', 'startSeconds': 'start_seconds', 'callSeconds': 'call_seconds',
                 'contained': 'contained', 'containedFolders': 'contained_folders',
                 'containedNetwork': 'contained_network', 'roots': 'roots', 'resources': 'resources',
                 'clientId': 'client_id', 'clientSecret': 'client_secret'}


class FileRefused(ValueError):
    """A file that is not a settings file this version reads: the words say why, `field` names where."""

    def __init__(self, field: str, message: str):
        super().__init__(message)
        self.field = field


@lru_cache(maxsize=None)
def schema() -> dict:
    """The document's JSON Schema."""
    with PATH.open(encoding='utf-8') as file:
        return json.load(file)


@lru_cache(maxsize=None)
def _validator() -> Draft202012Validator:
    return Draft202012Validator(schema())


# Making the document.

def host_named(host: Mapping) -> dict:
    """A host as the file names it, from its row or its record: its name and its type."""
    return {'name': host['name'], 'provider': host.get('provider') or 'ollama'}


def _values(values: Mapping) -> dict:
    """Environment values or headers, each a text or the marker of a secret the keyring keeps."""
    return {name: value if isinstance(value, str) else dict(SECRET) for name, value in values.items()}


def setting(row: Mapping, descriptor, hosts: Mapping) -> Optional[dict]:
    """A stored value (`settings_store.rows`) of `descriptor`'s setting; one of kind `model` names its host by
    `host_named`. None for a model whose host is gone."""
    value = row['value']
    if descriptor.kind == 'model' and isinstance(value, dict):
        host = hosts.get(value.get('hostId'))
        if host is None:
            return None
        value = {'host': host_named(host), 'model': value.get('model')}
    return {'key': row['key'], 'profile': row['profile'], 'value': value}


def rule(row: Mapping, hosts: Mapping, servers: Mapping) -> Optional[dict]:
    """A rule (`rule_store`) as what it names, whole; None for one whose host or server is gone."""
    made: dict = {'kind': row['kind'], 'effect': row['effect'], 'profile': row['profile']}
    kind = row['kind']
    if kind == 'tool':
        host = None
        if row['host_id'] is not None:
            host = hosts.get(row['host_id'])
            if host is None:
                return None
        made.update({'tool': row['tool'], 'host': None if host is None else host_named(host),
                     'model': None if host is None else row['model']})
    elif kind == 'mcp_tool':
        if row['server_id'] not in servers:
            return None
        made.update({'tool': row['tool'], 'server': servers[row['server_id']]})
    elif kind == 'command':
        made['prefix'] = list(row['prefix'])
    else:
        made.update({'tool': row['tool'], 'site': row['site']})
    return made


def allowed(profile: str, rows: Iterable[Mapping], hosts: Mapping) -> dict:
    """A profile's allowed models (`settings_store.allowed_models`), whole."""
    models: list = []
    for row in rows:
        if row['host_id'] is None:
            models.append({'host': None, 'model': None})
        elif row['host_id'] in hosts:
            models.append({'host': host_named(hosts[row['host_id']]), 'model': row['model']})
    return {'profile': profile, 'models': models}


def role(row: Mapping, hosts: Mapping) -> Optional[dict]:
    """A role (`settings_store.roles`) and its binding for every session; None for a built-in role with none."""
    host = hosts.get(row['host_id']) if row['host_id'] is not None else None
    binding = None if host is None or not row['model'] else {'host': host_named(host), 'model': row['model']}
    if row['is_builtin'] and binding is None:
        return None
    return {'name': row['name'], 'kind': row['kind'], 'binding': binding}


def host(record: Mapping) -> dict:
    """A host from its record as `hosts/list` gives it: its address with no user or password in it (the record's
    own), the markers of those and of its key where it had them."""
    made: dict = {'name': record['name'], 'shortName': record['shortName'], 'provider': record['provider'],
                  'url': record['url']}
    if record['urlHasCredentials']:
        made['urlCredentials'] = dict(SECRET)
    made.update({'isDefault': record['isDefault'], 'paid': record['paid'],
                 'refusalFallback': record['refusalFallback'], 'cacheHour': record['cacheHour'],
                 'keepNothing': record['keepNothing'], 'noTraining': record['noTraining'],
                 'region': record['region'], 'maxInputPrice': record['maxInputPrice'],
                 'maxOutputPrice': record['maxOutputPrice']})
    if record['hasKey']:
        made['apiKey'] = dict(SECRET)
    return made


def server(row: Mapping) -> dict:
    """An outside MCP server from its row (`mcp_servers`): its address with no user or password in it, and the
    marker of those where it had them; a secret value is the row's own marker."""
    made: dict = {}
    for name, column in SERVER_FIELDS.items():
        value = row[column]
        if name in ('environment', 'headers'):
            value = _values(value)
        elif name == 'arguments':
            value = list(value)
        elif name == 'containedFolders':
            value = [{'path': item['path'], 'write': item['write']} for item in value]
        made[name] = value
        if name == 'url' and isinstance(value, str):
            made['url'] = public_url(value)
            if made['url'] != value:
                made['urlCredentials'] = dict(SECRET)
    return made


def folder(row: Mapping) -> dict:
    """A granted folder from its row (`agent_folders`), by its real path."""
    return {'path': row['path'], 'trust': row['trust'], 'network': row['network'],
            'environment': _values(row['environment']), 'binds': list(row['binds']),
            'showSecrets': row['show_secrets']}


def members(registry, settings: Iterable[Mapping], rules: Iterable[Mapping], allowed_models: Mapping,
            roles: Iterable[Mapping], hosts: Iterable[Mapping], servers: Iterable[Mapping],
            folders: Iterable[Mapping]) -> dict:
    """The seven members from what the stores hold: the stored settings (`settings_store.rows`, those `registry`
    declares), the rules, each profile's allowed models by profile, the roles, the hosts as `hosts/list` gives them,
    the servers' rows and the folders' rows. Hosts are written by name and type, servers by name, folders by path."""
    hosts = list(hosts)
    servers = list(servers)
    by_id = {record['id']: record for record in hosts}
    server_names = {row['id']: row['name'] for row in servers}
    made_settings = [setting(row, registry.get(row['key']), by_id) for row in settings if row['key'] in registry]
    made_rules = [rule(row, by_id, server_names) for row in rules]
    made_roles = [role(row, by_id) for row in sorted(roles, key=lambda row: row['name'])]
    return {
        'settings': [made for made in made_settings if made is not None],
        'rules': [made for made in made_rules if made is not None],
        'allowedModels': [allowed(profile, allowed_models.get(profile, ()), by_id) for profile in PROFILES],
        'roles': [made for made in made_roles if made is not None],
        'hosts': [host(record) for record in sorted(
            hosts, key=lambda record: (record['name'].lower(), record['name'], record['provider']))],
        'mcpServers': [server(row) for row in sorted(servers, key=lambda row: (row['name'].lower(), row['name']))],
        'folders': [folder(row) for row in sorted(folders, key=lambda row: row['path'])],
    }


def document(made: Mapping, tureen: Optional[str], at: float) -> dict:
    """The whole document: its head, made at `at` (seconds since the epoch) by Tureen `tureen`, and the members."""
    exported = datetime.fromtimestamp(at, timezone.utc).isoformat(timespec='milliseconds').replace('+00:00', 'Z')
    return {'format': FORMAT, 'version': VERSION, 'exported': exported, 'tureen': tureen,
            **{name: made[name] for name in MEMBERS}}


def dumps(made: Mapping) -> str:
    """The document as its file holds it, as a chat's JSON export is written."""
    return json.dumps(made, ensure_ascii=False, indent=2) + '\n'


# Checking a file.

def check(made: Any) -> None:
    """Refuse, with `FileRefused`, a document this version does not read: not an object, another format, a newer
    version (refused whole: nothing more is judged), then the first fault the schema finds, by its path."""
    if not isinstance(made, dict):
        raise FileRefused(WHOLE, _('{field}: must be a JSON object.').format(field=WHOLE))
    if made.get('format') != FORMAT:
        raise FileRefused('format', _('{field}: this is not a Tureen settings file.').format(field='format'))
    if 'version' not in made:
        raise FileRefused('version', _('{field}: this field is needed.').format(field='version'))
    version = made['version']
    if not isinstance(version, int) or isinstance(version, bool) or version < 1:
        raise FileRefused('version', _('{field}: must be a whole number: 1 for this version of Tureen.').format(
            field='version'))
    if version > VERSION:
        raise FileRefused('version', _('{field}: this file was made by a newer version of Tureen (version {version}). '
                                       'Update Tureen to import it.').format(
            field='version', version=version if version < 10 ** 9 else '…'))
    fault = best_match(_validator().iter_errors(made))
    if fault is not None:
        raise _refusal(fault)


def _field(path: Iterable) -> str:
    """A place in the document as a refusal names it: `hosts[2].apiKey`, a list's items counted from 1."""
    text = ''
    for step in path:
        text += f'[{step + 1}]' if isinstance(step, int) else ('.' if text else '') + shown(step)
    return text or WHOLE


def _refusal(fault) -> FileRefused:
    """The words for a fault the schema found: a field the document has no place for, or one it needs, by its own
    name; a value of the wrong type by the type it must be; anything else as not fitting."""
    path = list(fault.absolute_path)
    instance, validator = fault.instance, fault.validator
    if validator == 'additionalProperties' and isinstance(instance, dict):
        # Those the object has no place for: of the schema the fault is of, whose `properties` are what it allows (a
        # rule's kind allows a part of the rule's fields).
        known = fault.schema.get('properties', {}) if isinstance(fault.schema, dict) else {}
        path.append(sorted(name for name in instance if name not in known)[0])
        words = _('{field}: there is no such field here.')
    elif validator == 'required' and isinstance(instance, dict):
        path.append(next(name for name in fault.validator_value if name not in instance))
        words = _('{field}: this field is needed.')
    elif validator == 'type':
        expected = fault.validator_value
        kind = next((name for name in ([expected] if isinstance(expected, str) else expected) if name != 'null'), '')
        words = {'object': _('{field}: must be an object.'), 'array': _('{field}: must be a list.'),
                 'string': _('{field}: must be text.'), 'boolean': _('{field}: must be true or false.'),
                 'number': _('{field}: must be a number.'), 'integer': _('{field}: must be a number.')}.get(
            kind, _('{field}: does not fit what a settings file holds here.'))
    else:
        words = _('{field}: does not fit what a settings file holds here.')
    field = _field(path)
    return FileRefused(field, words.format(field=field))
