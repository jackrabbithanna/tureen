"""What an import of the settings file would change, in the words a person reads (step 9, WP-229): each change
`settings/import` and `settings/imports` answer (`own.ImportChange`) as a title, one line saying what it does and what
it names, and as detail lines: each field that differs, `label: now → becomes` (of a thing added, `label: value`), a
secret said as kept secret and never as a value; then its notes, what it names that is not here, and why it cannot be
imported here. The window's confirmation shows the title as a row's title and the detail lines under it; `tureen
settings import` prints the title and the lines indented under it. Headless.

The words are the pages' own: a setting by its descriptor's label and its value as the descriptor shows it
(`value_words`), a value that replaces another as a recipe's form and `tureen recipe` say it (`was_words`), a rule as
Preferences' list and `tureen rules list` say it (`rule_words`), a server's and a folder's fields by the titles of
their rows in Preferences, and the choices of those rows by the labels the rows offer (`server_trust_words`,
`transport_words`, `access_words`, `folder_trust_titles`, which the pages take from here). Everything that came from
the file is given as it is: whoever shows it in a widget makes it plain there."""
import json
import shlex
from gettext import gettext as _, ngettext
from typing import Any, Callable, Iterable, Mapping, Optional

from .rule_words import rule_words

# The kinds of change, in the order a confirmation applies them (`settings_changes.KINDS`, written out here so that
# neither the window nor a command loads the file's check or the engine's calls; a test holds the two together).
KINDS = ('host', 'server', 'folder', 'setting', 'rule', 'allowedModels', 'role')
# The most a settings file holds (`settings_changes.MOST_BYTES`, written out for the same reason): a larger file is
# refused by the window and the command before anything is sent, in the engine's words (`too_large_words`).
MOST_BYTES = 1024 * 1024
SECRET = {'secret': True}
# A server's ways of being reached, and how much it is asked about, as its row in Preferences offers them.
TRANSPORTS = ('stdio', 'http')
SERVER_TRUST = ('ask', 'ask_writes', 'never_ask')
# A granted folder's trust levels, in the order the Folders page offers them. Each is the store's own, written out
# here (`mcp_servers.TRANSPORTS` and `TRUST`, `tools.paths.TRUST`); a test holds them together.
FOLDER_TRUST = ('read_only', 'ask', 'trusted')


def server_trust_words() -> list:
    """`SERVER_TRUST` in words, in its order."""
    return [_('Ask Every Time'), _('Ask for Writes'), _('Allow Without Asking')]


def transport_words() -> list:
    """`TRANSPORTS` in words, in its order."""
    return [_('A Program on This Computer (stdio)'), _('An Address (HTTP)')]


def access_words() -> list:
    """A server's sandbox folder read only, and not, in words."""
    return [_('Read Only'), _('Read and Write')]


def folder_trust_titles() -> list:
    """`FOLDER_TRUST` in words, in its order."""
    return [_('Read Only'), _('Ask Before Writing'), _('Write Without Asking')]


def verbosity_words(value: Any) -> str:
    """A saved agent's Reply Detail (`verbosity`) in words; Automatic where it names none."""
    return {'low': _('Low'), 'medium': _('Medium'), 'high': _('High')}.get(value if isinstance(value, str) else '',
                                                                           _('Automatic'))


def thinking_labels() -> list:
    """`records.THINKING` in words, in its order, as the lists of Thinking offer them."""
    return [_('Model default'), _('Off'), _('On'), _('Low'), _('Medium'), _('High'), _('Max')]


def thinking_words(value: Any) -> str:
    """An agent's Thinking (`thinking`) in words; Model default where it says so or says nothing."""
    from .records import THINKING, chosen_thinking
    return thinking_labels()[THINKING.index(chosen_thinking(value))]


def thinking_line(value: Any) -> str:
    """An agent's Thinking with its name, as a sub-agent's heading and the question of its start say it."""
    return _('{0}: {1}').format(_('Thinking'), thinking_words(value))


def kind_title(kind: str) -> str:
    """A kind of change, as the confirmation's group of them is titled."""
    return {'host': lambda: _('Hosts'), 'server': lambda: _('Servers'), 'folder': lambda: _('Granted Folders'),
            'setting': lambda: _('Settings'), 'rule': lambda: _('Rules'),
            'allowedModels': lambda: _('Allowed Models'), 'role': lambda: _('Roles')}.get(kind, lambda: kind)()


# Values.

def value_words(descriptor, value) -> str:
    """A setting's value in words, as its descriptor shows it: a switch on or off, a choice by its label, an empty
    value by the descriptor's word for it (`Descriptor.empty`) where it has one."""
    if value is None:
        return descriptor.empty() if descriptor is not None and descriptor.empty is not None else _('Not set')
    if descriptor is not None and descriptor.kind == 'switch' and isinstance(value, bool):
        return _('On') if value else _('Off')
    if descriptor is not None and descriptor.choice_labels is not None and value in descriptor.choices:
        return descriptor.choice_labels()[descriptor.choices.index(value)]
    if descriptor is not None and descriptor.kind == 'model' and isinstance(value, dict) and 'host' in value:
        return model_words(value)
    if isinstance(value, float) and value.is_integer():
        return str(int(value))
    return value if isinstance(value, str) else json.dumps(value, ensure_ascii=False)


def was_words(value: str, was: str) -> str:
    """A value that replaces another, each in words already: `12, was 30`."""
    return _('{0}, was {1}').format(value, was)


def secret_words() -> str:
    return _('(kept secret)')


def host_words(named: Optional[Mapping]) -> str:
    """A host as the file names it: its name and its type."""
    if not named:
        return _('None')
    return _('{0} ({1})').format(named.get('name'), named.get('provider'))


def model_words(entry: Optional[Mapping]) -> str:
    """A model as the file names it (`{host, model}`), a binding's or an allowed model's: no host allows any."""
    if not entry:
        return _('None')
    if entry.get('host') is None:
        return _('Any model on any host')
    if entry.get('model') is None:
        return _('Every model of {0}').format(host_words(entry['host']))
    return _('{0} on {1}').format(entry['model'], host_words(entry['host']))


def profile_words(profile: str) -> str:
    """A profile, as what it is the settings of."""
    return {'tab': lambda: _('the window’s tabs'), 'cli': lambda: _('commands'), 'mcp': lambda: _('MCP clients'),
            'agent': lambda: _('agent runs')}.get(profile, lambda: profile)()


def skills_words(value: Mapping) -> tuple:
    """What a saved agent chooses of skills (`skill_choice`): (whether its runs have any; each skill it chooses for and
    the choice, by the choice's label)."""
    from .skill_choice import ALWAYS, CHOOSE, OFF, choices, is_on
    words = {OFF: _('Off'), CHOOSE: _('Model Chooses'), ALWAYS: _('Always Loaded')}
    return (_('On') if is_on(value) else _('Off'),
            [_('{0}: {1}').format(name, words[choice]) for name, choice in choices(value).items()])


def not_on_words(names: Iterable[str]) -> str:
    """What an import says of the skills its document names that are not on here (WP-303)."""
    return _('Names skills that are not on here, and runs without them: {0}.').format(', '.join(names))


def _plain(value: Any) -> str:
    """A field's value in words: yes or no, none, a secret as kept secret, a list or values joined."""
    if value == SECRET:
        return secret_words()
    if isinstance(value, bool):
        return _('Yes') if value else _('No')
    if value is None:
        return _('None')
    if isinstance(value, dict):
        return ', '.join(f'{name}={_plain(item)}' for name, item in value.items())
    if isinstance(value, list):
        return ', '.join(_plain(item) for item in value)
    return str(value)


def _choice(value, values: tuple, words: Callable[[], list]) -> str:
    return words()[values.index(value)] if value in values else _plain(value)


def _contained(folders) -> str:
    """A server's sandbox folders: each path, read only or not."""
    return ', '.join(_('{0} ({1})').format(item.get('path'), access_words()[1 if item.get('write') else 0])
                     for item in folders or () if isinstance(item, dict))


# Each kind's fields: (its label, how its value is said), in the order they are shown.

def _region(value: Any) -> str:
    from .records import region_words
    return region_words(value)


def _dollars(value: Any) -> str:
    return _('None') if value is None else f'${value:g}'


def _host_fields() -> dict:
    from .records import keep_nothing_title, max_input_title, max_output_title, no_training_title
    return {'shortName': (_('Short name'), _plain), 'url': (_('Server address'), _plain),
            'isDefault': (_('Default Host'), _plain), 'paid': (_('Paid'), _plain),
            'refusalFallback': (_('Let another model answer a declined request'), _plain),
            'cacheHour': (_('Keep an Agent Run’s Cache for an Hour'), _plain),
            'keepNothing': (keep_nothing_title(), _plain), 'noTraining': (no_training_title(), _plain),
            'region': (_('Region'), _region), 'maxInputPrice': (max_input_title(), _dollars),
            'maxOutputPrice': (max_output_title(), _dollars)}


def _server_fields() -> dict:
    return {'transport': (_('Started As'), lambda value: _choice(value, TRANSPORTS, transport_words)),
            'command': (_('Command'), _plain),
            'arguments': (_('Arguments, separated by spaces'),
                          lambda value: shlex.join(value) if isinstance(value, list) else _plain(value)),
            'workingFolder': (_('Working Folder'), _plain), 'url': (_('Address'), _plain),
            'environment': (_('Environment'), _plain), 'headers': (_('Headers'), _plain),
            'isEnabled': (_('Switched on'), _plain), 'isRequired': (_('Required'), _plain),
            'modelAnswers': (_('Let an Agent’s Model Answer Its Questions'), _plain),
            'trust': (_('When to Ask'), lambda value: _choice(value, SERVER_TRUST, server_trust_words)),
            'startSeconds': (_('Time to Start (seconds; empty for the default)'), _plain),
            'callSeconds': (_('Time for a Call (seconds; empty for the default)'), _plain),
            'contained': (_('Run in a Sandbox'), _plain), 'containedFolders': (_('Folders'), _contained),
            'containedNetwork': (_('Network'), _plain),
            'roots': (_('Tell This Server the Agent’s Folders'), _plain),
            'resources': (_('Resources and Prompts'), _plain),
            'clientId': (_('Client ID'), _plain), 'clientSecret': (_('Client Secret'), _plain)}


def _folder_fields() -> dict:
    return {'trust': (_('Trust Level'), lambda value: _choice(value, FOLDER_TRUST, folder_trust_titles)),
            'network': (_('Network'), _plain), 'environment': (_('Variables'), _plain),
            'binds': (_('Bound Back for Tools'), _plain), 'showSecrets': (_('Let Commands Read Secret Files'), _plain)}


def _empty(value) -> bool:
    return value is None or value == '' or value == [] or value == {}


def _field_lines(fields: dict, now: Optional[Mapping], becomes: Mapping) -> list:
    """`label: now → becomes` for each field that changes, or `label: value` for each of a thing added that says
    something, in the order of `fields`; a field these do not know by its own name."""
    lines = []
    names = [name for name in fields if name in becomes] + [name for name in becomes if name not in fields]
    for name in names:
        label, said = fields.get(name, (name, _plain))
        if now is None:
            if not _empty(becomes[name]):
                lines.append(_('{0}: {1}').format(label, said(becomes[name])))
        else:
            lines.append(_('{0}: {1} → {2}').format(label, said(now.get(name)), said(becomes[name])))
    return lines


# Settings.

def setting_name(key: str, registry) -> str:
    """A setting by its label and its key; one the registry does not declare by its key."""
    if registry is not None and key in registry:
        return _('{0} ({1})').format(registry.get(key).label(), key)
    return key


def _descriptor(key: Optional[str], registry):
    return registry.get(key) if registry is not None and key in registry else None


def applied_words(entry: Mapping, registry) -> str:
    """A setting an import set at once (`ImportApplied`): its name and the value it has now."""
    return _('{0}: {1}').format(setting_name(entry['key'], registry),
                                value_words(_descriptor(entry['key'], registry), entry.get('value')))


def _default(descriptor, profile: str):
    if descriptor is None:
        return None
    return descriptor.profile_defaults.get(profile, descriptor.default) if profile else descriptor.default


# Titles and detail lines.

def _rule(entry: Mapping, tool_title: Callable[[str], str]) -> str:
    """A rule as the file names it, in Preferences' words: its host and its server by their names."""
    made = dict(entry)
    if made.get('host') is not None:
        made['hostId'] = made['host']
    if made.get('server') is not None:
        made['serverId'] = made['server']
    return rule_words(made, tool_title, host_words, server_name=lambda name: name)


def title(change: Mapping, registry=None, tool_title: Callable[[str], str] = str) -> str:
    """What a change does and what it names, in one line. `registry` gives a setting's label, `tool_title` a tool's
    title by its name."""
    kind, add, named = change['kind'], change['action'] == 'add', change.get('named') or {}
    if kind == 'host':
        words = _('Add the host {name} ({provider})') if add else _('Change the host {name} ({provider})')
        return words.format(name=named.get('name'), provider=named.get('provider'))
    if kind == 'server':
        return (_('Add the server {name}') if add else _('Change the server {name}')).format(name=named.get('name'))
    if kind == 'folder':
        return (_('Grant the folder {path}') if add else _('Change the folder {path}')).format(path=named.get('path'))
    if kind == 'setting':
        key, profile = named.get('key'), named.get('profile') or ''
        label = registry.get(key).label() if registry is not None and key in registry else key
        if profile:
            return _('Set {label} ({key}) for {profile}').format(label=label, key=key, profile=profile_words(profile))
        return _('Set {label} ({key})').format(label=label, key=key)
    if kind == 'rule':
        rule = dict(named, effect=(change.get('becomes') or {}).get('effect'))
        return (_('Add a rule: {rule}') if add else _('Change a rule: {rule}')).format(rule=_rule(rule, tool_title))
    if kind == 'allowedModels':
        count = len(added_models(change))
        return ngettext('Allow {count} more model for {profile}', 'Allow {count} more models for {profile}',
                        count).format(count=count, profile=profile_words(named.get('profile') or ''))
    if kind == 'role':
        return (_('Add the role {name}') if add else _('Bind the role {name}')).format(name=named.get('name'))
    return str(change.get('id'))


def added_models(change: Mapping) -> list:
    """The models a change of allowed models adds: those it becomes that it is not now."""
    now = (change.get('now') or {}).get('models') or []
    return [model for model in (change.get('becomes') or {}).get('models') or [] if model not in now]


def _change_lines(change: Mapping, registry, tool_title) -> list:
    kind, now, becomes = change['kind'], change.get('now'), change.get('becomes') or {}
    named = change.get('named') or {}
    if kind == 'host':  # its name and its type are in its title
        return _field_lines(_host_fields(), now,
                            {name: value for name, value in becomes.items() if name not in ('name', 'provider')})
    if kind == 'server':
        return _field_lines(_server_fields(), now, {name: value for name, value in becomes.items() if name != 'name'})
    if kind == 'folder':
        return _field_lines(_folder_fields(), now, {name: value for name, value in becomes.items() if name != 'path'})
    if kind == 'setting':
        descriptor = _descriptor(named.get('key'), registry)
        was = now.get('value') if now is not None else _default(descriptor, named.get('profile') or '')
        return [was_words(value_words(descriptor, becomes.get('value')), value_words(descriptor, was))]
    if kind == 'rule':
        lines = []
        if now is not None:
            rule = dict(named)
            lines.append(was_words(_rule(dict(rule, effect=becomes.get('effect')), tool_title),
                                   _rule(dict(rule, effect=now.get('effect')), tool_title)))
        if named.get('profile') == 'mcp':
            lines.append(_('For MCP clients only'))
        return lines
    if kind == 'allowedModels':
        return [model_words(model) for model in added_models(change)]
    if kind == 'role':
        if now is None:
            return [_('{0}: {1}').format(_('Model'), model_words(becomes.get('binding')))] \
                if becomes.get('binding') else []
        return [was_words(model_words(becomes.get('binding')), model_words(now.get('binding')))]
    return []


def needs_words(found: Mapping) -> str:
    """What a change names that is not here: one the file adds too, or one that is nowhere."""
    if 'host' in found:
        words = (_('It names the host {name} ({provider}), which this file adds: accept that too.')
                 if found.get('inFile') else _('It names the host {name} ({provider}), which is not here.'))
        return words.format(name=found['host'].get('name'), provider=found['host'].get('provider'))
    words = (_('It names the server {name}, which this file adds: accept that too.') if found.get('inFile')
             else _('It names the server {name}, which is not here.'))
    return words.format(name=found.get('server'))


def details(change: Mapping, registry=None, tool_title: Callable[[str], str] = str) -> list:
    """The detail lines of a change, in order (see the module): its fields, its notes, what it needs, and why it
    cannot be imported here."""
    lines = _change_lines(change, registry, tool_title)
    lines += [str(note) for note in change.get('notes') or ()]
    lines += [needs_words(found) for found in change.get('needs') or () if isinstance(found, Mapping)]
    if not change.get('importable', True):
        lines.append(_('{0}: {1}').format(_('Cannot Be Imported'), change.get('reason') or _('Error occurred.')))
    return lines


def grouped(changes: Iterable[Mapping]) -> list:
    """(kind, its changes) for each kind that has any, in the order a confirmation applies them."""
    changes = list(changes)
    return [(kind, [change for change in changes if change.get('kind') == kind]) for kind in KINDS
            if any(change.get('kind') == kind for change in changes)]


def waiting_words(count: int) -> str:
    """How many changes wait, as a command says it."""
    return ngettext('{count} change waits for confirmation in Tureen’s window',
                    '{count} changes wait for confirmation in Tureen’s window', count).format(count=count)


def too_large_words(name: str) -> str:
    """A file larger than `MOST_BYTES`, named, in the engine's own words."""
    return _('{field}: a settings file is at most 1 MiB; this one is larger.').format(field=name)


def nothing_words() -> str:
    return _('The file changes nothing here.')


def no_secret_words() -> str:
    """Said where an export was written."""
    return _('No key or other secret is in the file.')


def project_rules_words(count: int) -> str:
    """Said beside it: how many approval rules the export left out as a project's; '' for none."""
    return ngettext('{n} approval rule of a project is not in the file.', '{n} approval rules of projects are not in the file.',
                    count).format(n=count) if count else ''
