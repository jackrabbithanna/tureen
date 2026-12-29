"""Settings described as data: what each part declares about its keys, and the one check every write goes through.

A descriptor holds a key's type, its built-in defaults, its label and help, which layers may set it, and,
for a policy setting, which way is tighter. A registry gathers the parts' descriptors when the store is made.
A descriptor also says where Preferences places it and whether it is shown there yet: a setting is shown only
once something reads it, so declaring one never puts a control in the dialog.
"""
import math
import os
from dataclasses import dataclass, field
from gettext import gettext as _, ngettext
from typing import Any, Callable, Mapping, Optional

PROFILES = ('tab', 'cli', 'mcp', 'agent')
# The layering rule's seven layers, from the bottom up.
LAYERS = ('default', 'profile_default', 'global', 'profile', 'session', 'recipe', 'request')
# `names` is a list of names or ids, each a text, none twice (`mcp_server.tools`), at most `most` of them where it is
# given (`mcp_server.collections`); a `text` with a `most` is at most that many bytes of UTF-8 and holds no character a
# person would not see (`agent.own_instructions`); `numbers` a list of whole numbers, each
# within `minimum` and `maximum`, none twice, at most `most` of them (`agent.network_ports`); `agents` the saved agents
# outside MCP clients may start (`mcp_server.agents`), each with where it works (`_agent_entry`), none twice, at most
# `most` of them.
KINDS = ('switch', 'number', 'text', 'choice', 'model', 'names', 'numbers', 'agents')
# The most other folders an entry of `agents` may name.
MOST_AGENT_FOLDERS = 16
# What an entry of `agents` keeps as allowed (`agent.allowance`): its lists of names, the most names of each and the most
# characters of one.
ALLOWED_LISTS = ('tools', 'runs', 'models', 'skills', 'recipes')
MOST_ALLOWED, ALLOWED_NAME = 512, 200
# Which way a policy setting is tighter: a smaller number, a choice later in its order, or a switch on (a layer may
# switch it on and not off, step 12, WP-285).
DIRECTIONS = ('smaller', 'later', 'on')
# What an import of the settings file (step 9, WP-228, `settings_changes`) does with a value of the setting: sets it at
# once (`apply`), or lists it with what it would change, to be applied only when a window confirms it (`confirm`).
IMPORTS = ('apply', 'confirm')


class SettingRefused(ValueError):
    """A value the settings refuse, naming the key and the layer it was given in, where there is one."""

    def __init__(self, message, key=None, layer=None):
        super().__init__(message)
        self.key, self.layer = key, layer


class UnknownSetting(SettingRefused):
    """No part declared the key."""


class InvalidValue(SettingRefused):
    """The value fails its descriptor."""


class NotPerProfile(SettingRefused):
    """A value for one profile, for a key that is the same for every profile."""


class NotOverridable(SettingRefused):
    """Rule 1: a value above the global layers for a key only the global layers may set."""


class LooserValue(SettingRefused):
    """Rule 2: a recipe's or a request's policy value looser than what the layers below give."""


class MalformedSettings(SettingRefused):
    """A session's, a recipe's or a request's settings that are not in the shape the store keeps."""


def _no_text():
    return ''


@dataclass(frozen=True)
class Page:
    """A page of Preferences. `title` and `description` are called when it is shown."""
    id: str
    title: Callable[[], str] = _no_text
    icon: str = ''
    description: Callable[[], str] = _no_text


@dataclass(frozen=True)
class Group:
    """A group of rows on a page of Preferences. `title` and `description` are called when it is shown."""
    id: str
    page: Page
    title: Callable[[], str] = _no_text
    description: Callable[[], str] = _no_text


GENERAL = Page('general', lambda: _('General'), 'preferences-system-symbolic')
# What commands leave behind (`activity.*`): kept apart from the history, and removed after a time.
ACTIVITY = Group('activity', GENERAL, lambda: _('Command Line'),
                 lambda: _('What commands run from a terminal do is kept apart from the history.'))
# What the desktop is told (`notify.*`, step 4, WP-109): a run that waits for an answer, runs and replies that end, and what an agent sends.
NOTIFICATIONS = Group('notifications', GENERAL, lambda: _('Notifications'))


def _desktop_search_words() -> str:
    """The Desktop Search group's description: in the Flatpak, GNOME's own switch for Tureen is off to begin with
    (Flatpak's export of the search provider's file says `DefaultDisabled=true`, WP-237), so it says to switch it
    on; natively it is on, and the sentence says it can switch Tureen off."""
    from .flatpak import in_flatpak  # light: os and gettext alone
    if in_flatpak():
        return _('The titles of the sessions in the sidebars appear in the Activities overview as you type. With '
                 'message text included, lines of what you and the model wrote appear too. In the Flatpak, Tureen '
                 'must also be switched on in GNOME’s Settings, under Search, where it is off to begin with.')
    return _('The titles of the sessions in the sidebars appear in the Activities overview as you type. With message '
             'text included, lines of what you and the model wrote appear too. GNOME’s Settings, under Search, can '
             'also switch Tureen off.')


# What the Activities overview finds (`search.*`, step 8, WP-203): the sidebar's sessions, by title or by text.
DESKTOP_SEARCH = Group('desktop_search', GENERAL, lambda: _('Desktop Search'), _desktop_search_words)
# The policy's page: when to ask (`approval.*`), the limits on a run, and the remembered answers (`preferences`).
TOOLS = Page('tools', lambda: _('Tools'), 'applications-engineering-symbolic')
APPROVALS = Group('approvals', TOOLS, lambda: _('When to Ask'))
# The person's own words to every agent (`agent.own_instructions`, step 17, WP-373; `widgets.own_instructions`).
OWN_WORDS = Group('own_instructions', TOOLS, lambda: _('Your Instructions'),
                  lambda: _('Sent to every agent, before the agent’s own. Words change no permission: a rule or a folder’s '
                            'trust is what stops an action.'))
# The limits (step 14, WP-328), in five groups; their rows and the order they stand in, here and on the agent's tab, are
# `settings_registry.LIMIT_ROWS`.
RUN_LIMITS = Group('run_limits', TOOLS, lambda: _('Run Limits'))
REPLY_LIMITS = Group('reply_limits', TOOLS, lambda: _('Reply Limits'))
RESULT_LIMITS = Group('result_limits', TOOLS, lambda: _('Tool Result Limits'))
SKILL_LIMITS = Group('skill_limits', TOOLS, lambda: _('Skill and Instruction Limits'))
SUMMARY_LIMITS = Group('summary_limits', TOOLS, lambda: _('Compact Limits'))
RULES = Group('rules', TOOLS, lambda: _('Rules'),
              lambda: _('Answers kept with Always Allow or Never Allow. Remove one to be asked again.'))

# The notes agents keep between sessions (step 17, WP-375): whether they have them (`agent.memory`), then the notes
# themselves, `preferences.NOTES`.
MEMORY_PAGE = Page('memory', lambda: _('Memory'), 'accessories-text-editor-symbolic')
MEMORY_SWITCH = Group('memory', MEMORY_PAGE)


def reach_words() -> str:
    """What the agent can reach and what it cannot, for a person meeting the folders first (WP-183): the Folders
    page's description, and the agent's tab until a folder is granted."""
    return _('The agent works in the folders you grant it. In them its file tools list, search and read files without '
             'asking, and change files as each folder’s trust level says; anything outside them they ask about every '
             'time. They ask every time before reading Tureen’s own data and settings, even inside a granted folder, '
             'and never change them, nor a repository’s .git, which only the git tool changes. Whether its commands '
             'run, and what they can reach, depends on this computer and your settings, as Preferences says under '
             'Folders, at the head of Commands.')


# The agent's folders (step 7, WP-183): where its commands run and why (CF6), with the settings of commands; the
# granted folders (`widgets.agent_folders`); the command prefixes allowed; and the files that hold secrets.
FOLDERS = Page('folders', lambda: _('Folders'), 'folder-symbolic', reach_words)
FOLDER_COMMANDS = Group('folder_commands', FOLDERS, lambda: _('Commands'))
FOLDER_LIST = Group('folder_list', FOLDERS, lambda: _('Granted Folders'),
                    lambda: _('Choose one to change its trust level, its network, its variables and what is bound '
                              'back for its tools.'))
FOLDER_RULES = Group('folder_rules', FOLDERS, lambda: _('Command Rules'),
                     lambda: _('Commands that begin with these words run without asking where they would ask (Allow), '
                               'or are refused without asking (Never), kept with Always Allow or Never Allow on a '
                               'command’s card. Remove one to be asked again.'))
FOLDER_FILES = Group('folder_files', FOLDERS, lambda: _('Files'))


@dataclass(frozen=True)
class Descriptor:
    """One setting. `label` and `help` are called when they are shown, so they are translated then. `imports`, which
    every descriptor names and none has by default, is what an import of the settings file does with its value
    (`IMPORTS`)."""
    key: str
    kind: str
    default: Any = None
    profile_defaults: Mapping[str, Any] = field(default_factory=dict)
    label: Callable[[], str] = _no_text
    help: Callable[[], str] = _no_text
    minimum: Optional[float] = None
    maximum: Optional[float] = None
    integer: bool = False
    nullable: bool = False
    choices: tuple = ()
    per_profile: bool = False
    session: bool = False
    tighter: Optional[str] = None
    # A choice's labels, in the order of `choices`, called when shown; without them the values are shown.
    choice_labels: Optional[Callable[[], tuple]] = None
    group: Optional[Group] = None
    shown: bool = False
    # The most items a `numbers` or an `agents` list may hold, and a `names` list where it is given; of a `text`, where
    # it is given, the most bytes.
    most: Optional[int] = None
    # A word for a nullable setting left empty, called when shown, which Preferences draws on its empty row.
    empty: Optional[Callable[[], str]] = None
    # Whether a recipe, or a saved agent from elsewhere, may bring it; one that may not is the person's alone to set.
    brought: bool = True
    # Named by keyword, and never left out: a setting declared without it is refused as it is made.
    imports: str = field(kw_only=True)

    def __post_init__(self):
        if self.kind not in KINDS:
            raise ValueError(f'{self.key}: unknown kind {self.kind!r}')
        if self.imports not in IMPORTS:
            raise ValueError(f'{self.key}: an import does {self.imports!r}, neither apply nor confirm')
        if self.tighter is not None and self.tighter not in DIRECTIONS:
            raise ValueError(f'{self.key}: unknown direction {self.tighter!r}')
        if (self.tighter == 'smaller' and self.kind != 'number' or self.tighter == 'later' and self.kind != 'choice'
                or self.tighter == 'on' and self.kind != 'switch'):
            raise ValueError(f'{self.key}: {self.tighter} does not apply to a {self.kind}')
        if self.profile_defaults and not self.per_profile:
            raise ValueError(f'{self.key}: a default per profile needs a value per profile')
        if set(self.profile_defaults) - set(PROFILES):
            raise ValueError(f'{self.key}: unknown profile in {sorted(self.profile_defaults)}')
        if self.choice_labels is not None and self.kind != 'choice':
            raise ValueError(f'{self.key}: labels for choices on a {self.kind}')
        if self.kind == 'numbers' and None in (self.minimum, self.maximum, self.most):
            raise ValueError(f'{self.key}: a list of numbers needs its bounds and its most')
        if self.kind == 'agents' and self.most is None:
            raise ValueError(f'{self.key}: a list of agents needs its most')
        if self.empty is not None and not self.nullable:
            raise ValueError(f'{self.key}: a word for an empty value on a setting that needs one')
        if self.shown and self.group is None:
            raise ValueError(f'{self.key}: shown in Preferences with no group to be shown in')

    @property
    def is_policy(self):
        return self.tighter is not None

    def looser(self, value, than):
        """Whether `value` allows more than `than`. Both have passed `validate`."""
        if self.tighter == 'smaller':
            if value is None or than is None:
                return value is None and than is not None
            return value > than
        if self.tighter == 'later':
            return self.choices.index(value) < self.choices.index(than)
        if self.tighter == 'on':
            return not value and bool(than)
        return False


def _number(value):
    return isinstance(value, (int, float)) and not isinstance(value, bool)


def finite_number(value) -> bool:
    """Whether `value` is a number a setting or a recipe's variable may hold: an int of any size, or a float that is
    neither NaN nor infinite (`math.isfinite` alone overflows on an int too large for a float)."""
    return _number(value) and (isinstance(value, int) or math.isfinite(value))


def _path(value) -> bool:
    return isinstance(value, str) and os.path.isabs(value) and '\0' not in value


def _allowance(value) -> bool:
    """Whether `value` is what an agent was allowed with (`agent.allowance`): `{tools, runs, models, skills,
    recipes, subagents}`, each list sorted and without doubles."""
    return (isinstance(value, dict) and set(value) == {*ALLOWED_LISTS, 'subagents'}
            and isinstance(value['subagents'], bool)
            and all(isinstance(value[kind], list) and len(value[kind]) <= MOST_ALLOWED
                    and all(isinstance(name, str) and 0 < len(name) <= ALLOWED_NAME for name in value[kind])
                    and value[kind] == sorted(set(value[kind])) for kind in ALLOWED_LISTS))


def _agent_entry(value) -> bool:
    """Whether `value` is an entry of `agents`: `{agent, folder, folders, allowed}`, a saved agent's id, the folder its
    runs work in, the others they may reach, and what the agent had as the person allowed it (`_allowance`).
    That the id is a saved agent's is the engine's to look at, as it is set (`engine.settings`)."""
    return (isinstance(value, dict) and set(value) == {'agent', 'folder', 'folders', 'allowed'}
            and isinstance(value['agent'], str) and bool(value['agent']) and _allowance(value['allowed'])
            and _path(value['folder']) and isinstance(value['folders'], list)
            and len(value['folders']) <= MOST_AGENT_FOLDERS and all(_path(path) for path in value['folders'])
            and len(set(value['folders'])) == len(value['folders']))


def _hidden(text: str) -> Optional[str]:
    """The first character of a person's own words that they would not see (`agent.recipe.hidden`, the check a recipe's
    text gets), or None. Text of printable ASCII and line breaks holds none, and does not load the recipes: the defaults
    are such, and every process that reads the settings registers them."""
    if text.isascii() and text.replace('\n', '').replace('\t', '').isprintable():
        return None
    from .agent.recipe import hidden
    return hidden(text, letters=True)  # a joiner between two letters is writing


def validate(descriptor, value, layer=None):
    """Return `value` if its descriptor allows it; otherwise raise `InvalidValue`. Every write path calls this."""
    key = descriptor.key

    def refuse(message, **names):
        raise InvalidValue(message.format(key=key, **names), key, layer)
    if value is None:
        if not descriptor.nullable:
            refuse(_('{key} needs a value.'))
        return value
    kind = descriptor.kind
    if kind == 'switch' and not isinstance(value, bool):
        refuse(_('{key} must be on or off.'))
    if kind == 'text' and not isinstance(value, str):
        refuse(_('{key} must be text.'))
    if kind == 'text' and descriptor.most is not None and value:
        size = len(value.encode('utf-8', 'surrogatepass'))
        if size > descriptor.most:
            refuse(_('{key} must be at most {most} bytes of text; this is {size}.'), most=descriptor.most, size=size)
        character = _hidden(value)
        if character is not None:
            refuse(_('{field}: holds a hidden character, U+{code}. Remove it.'), field=key, code=f'{ord(character):04X}')
    if kind == 'choice' and (not isinstance(value, str) or value not in descriptor.choices):
        refuse(_('{key} must be one of: {choices}.'), choices=', '.join(descriptor.choices))
    if kind == 'model' and not (isinstance(value, dict) and set(value) == {'hostId', 'model'}
                                and all(isinstance(value[k], str) and value[k] for k in value)):
        refuse(_('{key} must name a host and a model.'))
    if kind == 'names' and not (isinstance(value, list) and all(isinstance(name, str) and name for name in value)
                                and len(set(value)) == len(value)):
        refuse(_('{key} must be a list of names, none twice.'))
    if kind == 'names' and descriptor.most is not None and len(value) > descriptor.most:
        refuse(_('{key} must be a list of at most {most} names, none twice.'), most=descriptor.most)
    if kind == 'numbers' and not (
            isinstance(value, list) and all(isinstance(item, int) and not isinstance(item, bool) for item in value)
            and all((descriptor.minimum is None or item >= descriptor.minimum)
                    and (descriptor.maximum is None or item <= descriptor.maximum) for item in value)
            and len(set(value)) == len(value) and (descriptor.most is None or len(value) <= descriptor.most)):
        raise InvalidValue(ngettext('{key} must be a list of at most {most} whole number from {minimum} to {maximum}, '
                                    'none twice.',
                                    '{key} must be a list of at most {most} whole numbers from {minimum} to {maximum}, '
                                    'none twice.', descriptor.most or 0)
                           .format(key=key, most=descriptor.most, minimum=descriptor.minimum,
                                   maximum=descriptor.maximum), key, layer)
    if kind == 'agents' and not (isinstance(value, list) and len(value) <= (descriptor.most or 0)
                                 and all(_agent_entry(entry) for entry in value)
                                 and len({entry['agent'] for entry in value}) == len(value)):
        refuse(_('{key} must be a list of at most {most} saved agents, none twice, each with the folders it works in.'),
               most=descriptor.most)
    if kind == 'number':
        if not finite_number(value):
            refuse(_('{key} must be a number.'))
        if descriptor.integer and not isinstance(value, int):
            refuse(_('{key} must be a whole number.'))
        if descriptor.minimum is not None and value < descriptor.minimum:
            refuse(_('{key} must be at least {minimum}.'), minimum=descriptor.minimum)
        if descriptor.maximum is not None and value > descriptor.maximum:
            refuse(_('{key} must be at most {maximum}.'), maximum=descriptor.maximum)
    return value


class Registry:
    """The descriptors the parts declared, by key. Declaring a key twice is an error."""

    def __init__(self, *groups):
        self._descriptors: dict = {}
        for group in groups:
            self.register(*group)

    def register(self, *descriptors):
        for descriptor in descriptors:
            if descriptor.key in self._descriptors:
                raise ValueError(f'The setting {descriptor.key} is declared twice')
            validate(descriptor, descriptor.default)
            for value in descriptor.profile_defaults.values():
                validate(descriptor, value)
            self._descriptors[descriptor.key] = descriptor

    def get(self, key, layer=None):
        try:
            return self._descriptors[key]
        except (KeyError, TypeError):
            raise UnknownSetting(_('There is no setting named {key}.').format(key=key), key, layer) from None

    def __contains__(self, key):
        return key in self._descriptors

    def __iter__(self):
        return iter(self._descriptors.values())
