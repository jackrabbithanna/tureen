"""A skill's reasons and warnings (`skills.reading`'s `Note`) in the words a person reads, one sentence each, for the
Skill Manager and `tureen skills show` (WP-296 on). The codes are English, and are what a test and a `--json` answer
hold. The facts are given as the file had them: whoever shows the words in a widget makes them plain there. The places
outside a project (`skills.places`) are named here too, for both, and a run's project (`places.PROJECT`); and how a skill
stands (`state_words`, `marks`). No widgets."""
from gettext import gettext as _, ngettext
from typing import Callable, Iterable, Mapping


# The skills a question, the note at a run's head, and a list of a project's name.
NAMED = 20
# Those named of each state of what a granted folder keeps, which is a row's few lines.
KEPT_NAMED = 8


def named(names: Iterable[str], most: int = NAMED) -> str:
    """Skills by name, in a person's words: the first `most` in their order, and how many more."""
    from ..cli.output import clean
    names = [clean(name) for name in names]
    said = ', '.join(names[:most])
    return _('{0} and {1} more').format(said, len(names) - most) if len(names) > most else said


def kept_words(choices: Mapping) -> str:
    """What a granted folder keeps of skills by name (`skillChoices` of `folders/list`), a sentence a state; '' for
    nothing."""
    # Translators: {0} is the names of skills, with commas between them.
    states = (('off', _('Off: {0}.')), ('always', _('Always loaded: {0}.')))
    found = [(words, [name for name, kept in choices.items() if kept == state]) for state, words in states]
    return ' '.join(words.format(named(names, KEPT_NAMED)) for words, names in found if names)


def _listed(items) -> str:
    return ', '.join(str(item) for item in items or ())


def size_words(size) -> str:
    """A file's size; what is no number, as it is."""
    from ..cli.history import size_text
    return size_text(size) if isinstance(size, int) else str(size)


def _yaml_error(facts: dict) -> str:
    if facts.get('line') is not None:
        return _('The header of SKILL.md is not valid YAML, at line {0}: {1}').format(facts['line'],
                                                                                        facts.get('problem', ''))
    return _('The header of SKILL.md is not valid YAML: {0}').format(facts.get('problem', ''))


# Each code of `reading.REASONS` and `reading.WARNINGS`, and its words from its facts.
WORDS: dict[str, Callable[[dict], str]] = {
    # Why a folder holds no skill.
    'no_folder': lambda facts: _('This folder does not exist.'),
    'not_a_folder': lambda facts: _('This is not a folder.'),
    'no_file': lambda facts: _('This folder has no SKILL.md.'),
    'file_is_folder': lambda facts: _('SKILL.md here is a folder, not a file.'),
    'file_is_special': lambda facts: _('SKILL.md here is a device, a pipe or a socket, not a file.'),
    'link_out': lambda facts: _('SKILL.md is a link that leads out of the skill’s folder, to {0}.').format(
        facts.get('target', '')),
    'unreadable': lambda facts: _('The skill cannot be read: {0}.').format(facts.get('error', '')),
    'no_header': lambda facts: _('SKILL.md does not begin with a header: its first line is not ---.'),
    'header_unclosed': lambda facts: _('The header of SKILL.md has no closing --- line.'),
    'header_too_long': lambda facts: _('The header of SKILL.md is longer than 8,192 characters.'),
    'header_too_deep': lambda facts: _('The header of SKILL.md is nested too deeply to read.'),
    'yaml_error': _yaml_error,
    'header_value': lambda facts: _('The header of SKILL.md holds a value that cannot be read: {0}').format(
        facts.get('problem', '')),
    'header_not_map': lambda facts: _('The header of SKILL.md does not hold named fields.'),
    'no_description': lambda facts: _('The skill has no description.'),
    'description_empty': lambda facts: _('The skill’s description is empty.'),
    'description_not_text': lambda facts: _('The skill’s description is not text.'),
    'name_refused': lambda facts: _('The skill’s name holds {0}, a character a name may not hold.').format(
        facts.get('character', '')),
    'folder_name_refused': lambda facts: _('The folder’s name holds {0}, a character a name may not hold.').format(
        facts.get('character', '')),
    'no_usable_name': lambda facts: _('The skill has no usable name: neither its name nor its folder’s name, {0}, is '
                                      'one a skill may have.').format(facts.get('folder', '')),
    # What a skill read carries.
    'lowercase_file': lambda facts: _('The file is named skill.md, not SKILL.md.'),
    'not_utf8': lambda facts: _('SKILL.md holds bytes that are not UTF-8; they were replaced.'),
    'file_too_long': lambda facts: _('SKILL.md is {0}; only its first 256 KiB were read.').format(
        size_words(facts.get('size'))),
    'header_mended': lambda facts: _('The header is valid YAML only once a value that holds a colon is put in quotes, '
                                     'at line {0}.').format(_listed(facts.get('lines'))),
    'description_made_text': lambda facts: _('The description is a number, a date or a yes or no, not text; it is '
                                             'read as text.'),
    'description_hidden': lambda facts: _('Characters that cannot be seen, controls and direction marks were taken '
                                          'out of the description: {0}.').format(_listed(facts.get('characters'))),
    'description_too_long': lambda facts: _('The description is longer than 1,024 characters.'),
    'name_missing': lambda facts: _('The header has no name; the folder’s name, {0}, is used.').format(
        facts.get('used', '')),
    'name_not_text': lambda facts: _('The name is not text; the folder’s name, {0}, is used.').format(
        facts.get('used', '')),
    'name_empty': lambda facts: _('The name is empty; the folder’s name, {0}, is used.').format(facts.get('used', '')),
    'name_too_long': lambda facts: _('The name is longer than 64 characters; the folder’s name, {0}, is used.').format(
        facts.get('used', '')),
    'name_uppercase': lambda facts: _('The name has capital letters; the folder’s name, {0}, is used.').format(
        facts.get('used', '')),
    'name_characters': lambda facts: _('The name holds characters other than letters, digits and hyphens; the '
                                       'folder’s name, {0}, is used.').format(facts.get('used', '')),
    'name_hyphen_end': lambda facts: _('The name begins or ends with a hyphen; the folder’s name, {0}, is '
                                       'used.').format(facts.get('used', '')),
    'name_double_hyphen': lambda facts: _('The name has two hyphens in a row; the folder’s name, {0}, is '
                                          'used.').format(facts.get('used', '')),
    'name_not_folder': lambda facts: _('The name {0} is not the folder’s name, {1}.').format(
        facts.get('name', ''), facts.get('folder', '')),
    'compatibility_not_text': lambda facts: _('The compatibility field is not text.'),
    'compatibility_too_long': lambda facts: _('The compatibility field is longer than 500 characters.'),
    'license_not_text': lambda facts: _('The license field is not text.'),
    'metadata_not_map': lambda facts: _('The metadata field does not hold named values; it is left out.'),
    'metadata_not_text': lambda facts: _('Values of the metadata field that are not text are read as text: '
                                         '{0}.').format(_listed(facts.get('keys'))),
    'unknown_fields': lambda facts: _('The header has fields the standard does not have, kept to be shown and acted '
                                      'on by nothing: {0}.').format(_listed(facts.get('fields'))),
    'field_too_long': lambda facts: _('The value of {0} is too long to keep, and is left out.').format(
        _listed(facts.get('fields'))),
}


def note_words(note) -> str:
    """A reason or a warning (`reading.Note`) in words; its code, for one these do not know."""
    words = WORDS.get(note.code)
    return words(note.facts or {}) if words is not None else note.code


# The places other programs and an administrator keep skills in, which are their paths in every language.
PATHS = {'agents': '~/.agents/skills', 'claude': '~/.claude/skills', 'codex': '~/.codex/skills',
         'system': '/etc/codex/skills'}


def place_state_words(state: str) -> str:
    """Why nothing was read of a place (`skills.places.STATES`), in words; its code, for one these do not know."""
    return {'missing': _('This folder does not exist.'), 'not_a_folder': _('This is not a folder.'),
            'unreadable': _('This folder cannot be read.'),
            'not_absolute': _('This is not a full path, nor one that begins with ~.')}.get(state, state)


def left_out_words(project: Mapping) -> list:
    """What of a project's skills is not offered to a run and why, a sentence each: `hidden`, `reserved`, `above` and `cut`
    of what was found (`skills.project.Project`), as a run's list keeps them and `skills/list` gives them."""
    said = []
    if project['hidden']:
        # Translators: {0} is the names of skills, with commas between them.
        said.append(_('Hidden by a skill of the same name nearer the working folder: {0}.').format(named(project['hidden'])))
    if project['reserved']:
        # Translators: {0} is the names of skills, with commas between them.
        said.append(_('Left out of the project’s, as the names are kept for Tureen’s built-in skills: {0}.').format(
            named(project['reserved'])))
    if project['above']:
        said.append(ngettext('{0} folder farther up was not looked in for skills.',
                             '{0} folders farther up were not looked in for skills.', project['above']).format(
                                 project['above']))
    if project['cut']:
        from .project import SKILLS_MOST
        said.append(_('Some of the project’s skills were not read: there are more than {0}, or reading them took too '
                      'long.').format(SKILLS_MOST))
    return said


def switch_words(project: Mapping) -> str:
    """What the switch of a project's folder says of its skills, from `skills/list`'s `project`."""
    said = {'yes': _('Runs in {0} are offered the skills of its project.'),
            'ask': _('A run in {0} asks first whether to read the skills of its project.'),
            'no': _('Runs in {0} do not read the skills of its project.')}[project['state']]
    return said.format(project['grant'])


def doubled(skill: Mapping) -> bool:
    """Whether a skill, a row of `skills/list`, is a second folder of its name in its place, which is never on."""
    hidden = skill['hiddenBy']
    return hidden is not None and (hidden['place'], hidden.get('path')) == (skill['place'], skill.get('path'))


def marks(skill: Mapping) -> list:
    """What there is to say of a skill, a row of `skills/list`, beside on or off; nothing of what is null, which was not
    looked at."""
    made = []
    if skill['reserved']:
        made.append(_('name kept for Tureen’s built-in skills'))
    if skill['hiddenBy'] is not None:
        made.append(_('hidden by another folder of this name in the same place') if doubled(skill)
                    else _('hidden by {0}').format(place_words(skill['hiddenBy'])))
    if skill['changed']:
        made.append(_('changed'))
    if skill['hasScripts']:
        made.append(_('has scripts, which may run') if skill['scriptsAllowed']
                    else _('has scripts, which may not run'))
    return made


def state_words(skill: Mapping, asked: bool = False) -> str:
    """Whether a skill is on; `asked`, that it is a project's a run asks about first."""
    return _('On') if skill['on'] else _('Ask') if asked else _('Off')


def place_words(place: Mapping) -> str:
    """A place in words, from any record of the engine's that names one (`place`, and a further folder's `path`): a
    further folder is its path; a code these do not know, itself."""
    code = place['place']
    if code == 'library':
        return _('Tureen’s library')
    if code == 'builtin':
        return _('Built in')
    if code == 'project':
        return _('The project')
    return str(place.get('path') or code) if code == 'folder' else PATHS.get(code, code)
