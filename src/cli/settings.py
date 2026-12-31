"""`tureen settings`: Tureen's settings, read from a terminal; they are changed in the window (SS6), but for a
model's context size and its fallback models (`settings model`, below). `settings list`
and `settings get KEY` make one Read call, `settings/get`, and print each setting as a row: its key, its value in
words, where the value comes from (the layer the call names) and its title, as the descriptors give them
(`settings_registry`). The values are those a profile gets from the built-in defaults, the value set for every
profile and its own, as Preferences shows them; `--profile` names the profile, the command line's (`cli`) without it. A key no
part declares is bad arguments, said in words.

No setting holds a secret: a host's key is kept in the keyring, never among the settings. With `--json`, the call's
result as one JSON object, as the protocol gives it.

**A model's own settings** (step 14, WP-323). `settings model --host NAME --model NAME` prints them
(`modelSettings/get`): its context size, the number the person gave it, its edit format, and the models a
gateway may ask in its place (`fallbacks`, WP-353). The model is named as every
command names one (`model_options`), and not looked for on its host, which may be off. `--context-size N` sets the size
first, and `--context-size none` removes it (`modelSettings/set`, a Write call, which a command Tureen's agent started
is refused in the words and with the status of every call it may not make). A size out of bounds is said in the engine's
own words, before anything is sent, with status 2. `--fallback NAME`, once for each in the order they are asked, sets the
fallback models in the same call, and `--fallback none` removes them; what the engine refuses of them, for which it asks
the host's list, is said in its words, with status 2.

**The settings file** (step 9, WP-229). `settings export` makes a Read call, `settings/export`, which a command
Tureen's agent started may make too, reads the artifact it answers in pieces (`files.read_artifact`) and prints the
document, or with `-o` writes it to a new file, never one that is there (`files.write`: a name taken is numbered), or
to a folder as `FILE_NAME`; where it wrote is said on standard error, with the words that no key is in the file.
`settings import FILE` reads the file (`files.read`, a regular file of at most `settings_changes.MOST_BYTES`: a larger
one is refused in the engine's words before anything is sent), writes it as an artifact (`artifacts/write`) and makes
the Write call `settings/import` with its name. It prints what was set at once, then how many changes wait for Tureen's
window and each change's title, its detail lines indented under it (`import_words`), or that the file changes nothing
here; its status is 0 either way. A file the engine refuses (`ImportRefusedError`: not a settings file this version
reads, or as many imports wait already as are kept) is said in the engine's words with status 2, as bad arguments. A
command the agent started is refused the import, in the words and with the status of every call it may not make."""
import os
from gettext import gettext as _

from . import files, statuses
from .output import INDENT

# The profiles a value may be asked for (`settings_descriptors.PROFILES`), and the one asked without `--profile`.
PROFILES = ('tab', 'cli', 'mcp', 'agent')
PROFILE = 'cli'
# The name an export written to a folder takes, the window's too.
FILE_NAME = 'tureen-settings.json'
MEDIA_TYPE = 'application/json'
# The word that takes a model's context size away, and its fallback models.
NONE = 'none'


def add(commands):
    settings = commands.add_parser('settings', help=_('List, read, export and import the settings'),
                                   description=_('Tureen’s settings. They are changed in Tureen’s window, but for a '
                                                 'model’s context size and its fallback models, which tureen '
                                                 'settings model sets.'))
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
    model = actions.add_parser('model', help=_('Read a model’s own settings, or set its context size or fallbacks'),
                               description=_('Print a model’s own settings: its context size, where you gave it one, '
                                             'its edit format, and its fallback models. The model is not looked for '
                                             'on its host, which may be off.'))
    model.add_argument('--host', metavar=_('NAME'),
                       help=_('The model’s host, by its name or its short name, as tureen hosts list gives them'))
    model.add_argument('--model', metavar=_('NAME'), required=True,
                       help=_('The model, as tureen models lists it; without --host, on the default host'))
    model.add_argument('--context-size', metavar=_('N'),
                       help=_('Set the model’s context size first, in tokens; none removes it'))
    model.add_argument('--fallback', metavar=_('NAME'), action='append',
                       help=_('Set a model of the same host that a gateway may ask in this one’s place; up to three, '
                              'given in order. none removes them'))
    model.add_argument('--json', action='store_true', help=_('Print the call’s result as JSON'))
    model.set_defaults(run=model_settings, role=None)
    exporting = actions.add_parser('export', help=_('Write the settings out as a JSON file'),
                                   description=_('Write what you set of Tureen out as a JSON file, to carry to another '
                                                 'computer: the settings, rules, allowed models, roles, hosts, servers '
                                                 'and folders, with no key or other secret. To standard output, or to '
                                                 'a new file with -o.'))
    files.add_output(exporting, _('A new file, or a folder to write it to as {0}').format(FILE_NAME))
    exporting.set_defaults(run=export_settings)
    importing = actions.add_parser('import', help=_('Import settings from a file'),
                                   description=_('Import a settings file: what notifies you is set at once; every '
                                                 'other change waits to be confirmed in Tureen’s window.'))
    importing.add_argument('file', metavar=_('FILE'), help=_('The settings file'))
    importing.add_argument('--json', action='store_true', help=_('Print the call’s result as JSON'))
    importing.set_defaults(run=import_settings)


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


def list_settings(arguments, service) -> int:
    from ..engine.connection import ConnectionClosed
    from ..engine.errors import SettingRefusedError
    from ..import_words import value_words  # a setting's value in words, the settings file's import's too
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


# A model's own settings.

def model_settings(arguments, service) -> int:
    from ..engine.errors import SettingRefusedError
    from ..settings_descriptors import SettingRefused
    from . import model_options
    output = service.output
    change: dict = {}
    if arguments.context_size is not None:
        from ..agent.context import check_size
        given = arguments.context_size.strip()
        try:
            change['contextSize'] = None if given == NONE else check_size(
                int(given) if given.isascii() and given.isdigit() and len(given) < 20 else given)
        except SettingRefused as refused:
            output.say(str(refused))
            return statuses.USAGE
    if arguments.fallback is not None:
        change['fallbacks'] = [] if arguments.fallback == [NONE] else arguments.fallback
    chosen = model_options.read(arguments, service)
    if chosen is None:
        return statuses.USAGE
    target = chosen.target(service)
    if change:
        def write(engine):
            try:
                engine.set_model_settings({**target, **change})
            except SettingRefusedError as exc:
                return str(exc)
            return None
        refusal = service.call(write)
        if refusal is not None:
            output.say(refusal)
            return statuses.USAGE
    found = service.call(lambda engine: engine.get_model_settings(target))
    if arguments.json:
        output.json(found)
        return statuses.OK
    size = found.get('contextSize')
    forms = {'tool': _('Edit tool'), 'block': _('Search/replace blocks')}
    output.table([_('Setting'), _('Value')], [
        [_('Context Size (tokens)'), _('None given') if size is None else str(size)],
        [_('Edit Format'), forms.get(found.get('editFormat'), str(found.get('editFormat')))],
        [_('Fallback Models'), ', '.join(found.get('fallbacks') or ()) or _('None given')]])
    return statuses.OK


# The settings file.

def export_settings(arguments, service) -> int:
    from ..import_words import no_secret_words, project_rules_words
    output = service.output
    target = None
    if arguments.to is not None:
        target = files.target(arguments.to, output)
        if target is None:
            return statuses.USAGE
    made = service.call(lambda engine: engine.export_settings())
    try:
        with files.interruptible():
            try:
                data, _media_type = files.read_artifact(service, made['artifactId'])
                if target is None:
                    output.put(data.decode('utf-8', 'replace'), terminal=False)
                    return statuses.OK
                if target.name is None:
                    target = files.Target(target.folder, FILE_NAME)
                path, _number = files.write(target, data, MEDIA_TYPE, 'tureen-settings', '')
            except (OSError, ValueError) as error:
                output.say(_('The settings could not be written out: {0}').format(
                    getattr(error, 'strerror', None) or error))
                return statuses.FAILED
    except files.Interrupted as stopped:
        output.say(_('Stopped before the settings were written out.'))
        return 128 + stopped.number
    output.say(_('Written: {0}').format(path))
    output.say(no_secret_words())
    if made['projectRules']:
        output.say(project_rules_words(made['projectRules']))
    return statuses.OK


def import_settings(arguments, service) -> int:
    from ..artifact_ids import parse_artifact_url
    from ..engine.errors import ImportRefusedError
    from ..import_words import (MOST_BYTES, applied_words, details, nothing_words, title, too_large_words,
                                waiting_words)
    from ..settings_registry import default_registry
    from .output import cell_text
    output = service.output
    made = files.read(arguments.file, output, MOST_BYTES, whole=False)
    if made is None:
        return statuses.USAGE
    if len(made.data) > MOST_BYTES:  # in the engine's words, before anything is sent
        output.say(too_large_words(arguments.file))
        return statuses.USAGE
    try:
        with files.interruptible():
            artifact_id = parse_artifact_url(files.upload(service, files.File(made.path, made.data, MEDIA_TYPE)))
    except files.Interrupted as stopped:
        output.say(_('Stopped before anything was sent.'))
        return 128 + stopped.number
    params = {'artifactId': artifact_id, 'filename': os.path.basename(arguments.file)}

    def asked(engine):
        try:
            return engine.import_settings(params)
        except ImportRefusedError as error:
            return error  # a file this version does not read, or no room for another import that waits
    found = service.call(asked)
    if isinstance(found, ImportRefusedError):
        output.say(str(found))
        return statuses.USAGE
    if arguments.json:
        output.json(found)
        return statuses.OK
    registry = default_registry()
    applied, waiting = found.get('applied') or [], found.get('waiting') or []
    if applied:
        output.answer(_('Applied'))
        for entry in applied:
            output.answer(INDENT + cell_text(applied_words(entry, registry)))
    titles: dict = {}
    if any(change.get('kind') == 'rule' for change in waiting):  # a rule's tool by its title, as rules list says it
        titles = {tool.get('name'): tool.get('title') for tool in
                  service.call(lambda engine: engine.list_tools()).get('tools') or []}

    def tool_title(name):
        return titles.get(name) or name
    if waiting:
        output.answer(waiting_words(len(waiting)))
        for change in waiting:
            output.answer(cell_text(title(change, registry, tool_title)))
            for line in details(change, registry, tool_title):
                output.answer(INDENT + cell_text(line))
    if not applied and not waiting:
        output.answer(nothing_words())
    return statuses.OK
