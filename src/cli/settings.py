"""`tureen settings`: Tureen's settings, read from a terminal; they are changed in the window (SS6). `settings list`
and `settings get KEY` make one Read call, `settings/get`, and print each setting as a row: its key, its value in
words, where the value comes from (the layer the call names) and its title, as the descriptors give them
(`settings_registry`). The values are those a profile gets from the built-in defaults, the value set for every
profile and its own, as Preferences shows them; `--profile` names the profile, the command line's (`cli`) without it. A key no
part declares is bad arguments, said in words.

No setting holds a secret: a host's key is kept in the keyring, never among the settings. With `--json`, the call's
result as one JSON object, as the protocol gives it."""
import json
from gettext import gettext as _

from . import statuses

# The profiles a value may be asked for (`settings_descriptors.PROFILES`), and the one asked without `--profile`.
PROFILES = ('tab', 'cli', 'mcp', 'agent')
PROFILE = 'cli'


def add(commands):
    settings = commands.add_parser('settings', help=_('List and read the settings'),
                                   description=_('Tureen’s settings. They are changed in Tureen’s window.'))
    actions = settings.add_subparsers(title=_('Commands'), metavar=_('COMMAND'))
    settings.set_defaults(run=None, parser=settings)
    listing = actions.add_parser('list', help=_('List the settings with their values'),
                                 description=_('List Tureen’s settings: each one’s key, its value, where the value '
                                               'comes from, and what it is.'))
    _common(listing)
    listing.set_defaults(run=list_settings, key=None)
    get = actions.add_parser('get', help=_('Read one setting'),
                             description=_('Read one of Tureen’s settings: its value, where the value comes from, and '
                                           'what it is.'))
    get.add_argument('key', metavar=_('KEY'), help=_('The setting’s key, as tureen settings list gives it'))
    _common(get)
    get.set_defaults(run=list_settings)


def _common(parser):
    parser.add_argument('--profile', choices=PROFILES, default=PROFILE, metavar=_('PROFILE'),
                        help=_('The values a profile gets: {0}; cli, the command line’s, without it').format(
                            ', '.join(PROFILES)))
    parser.add_argument('--json', action='store_true', help=_('Print the call’s result as JSON'))


def layer_words(layer) -> str:
    """Where a value comes from, in words."""
    words = {'default': _('Built in'), 'profile_default': _('Built in for this profile'),
             'global': _('Set for every profile'), 'profile': _('Set for this profile')}.get(layer)
    return words if words is not None else str(layer or '')


def value_words(descriptor, value) -> str:
    """A value in words, as its descriptor shows it: a switch on or off, a choice by its label."""
    if value is None:
        return _('Not set')
    if descriptor is not None and descriptor.kind == 'switch' and isinstance(value, bool):
        return _('On') if value else _('Off')
    if descriptor is not None and descriptor.choice_labels is not None and value in descriptor.choices:
        return descriptor.choice_labels()[descriptor.choices.index(value)]
    if isinstance(value, float) and value.is_integer():
        return str(int(value))
    return value if isinstance(value, str) else json.dumps(value, ensure_ascii=False)


def list_settings(arguments, service) -> int:
    from ..engine.connection import ConnectionClosed
    from ..engine.errors import SettingRefusedError
    from ..settings_registry import default_registry
    output = service.output
    params: dict = {'profile': arguments.profile}
    if arguments.key is not None:
        params['keys'] = [arguments.key]

    def asked(engine):
        try:
            return engine.get_settings(params)
        except ConnectionClosed:
            raise
        except SettingRefusedError:
            return None  # a key no part declares
    found = service.call(asked)
    if found is None:
        output.say(_('There is no setting “{0}”. Run tureen settings list for the settings there are.').format(
            arguments.key))
        return statuses.USAGE
    if arguments.json:
        output.json(found)
        return statuses.OK
    registry = default_registry()
    rows = []
    for key, value in (found.get('values') or {}).items():
        descriptor = registry.get(key) if key in registry else None
        rows.append([key, value_words(descriptor, value.get('value')), layer_words(value.get('layer')),
                     descriptor.label() if descriptor is not None else ''])
    output.table([_('Setting'), _('Value'), _('From'), _('What it is')], rows)
    return statuses.OK
