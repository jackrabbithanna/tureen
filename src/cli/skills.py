"""`tureen skills`: the skills outside a project from a terminal, and those of a folder's project (step 13, WP-296). A skill is a folder with a
`SKILL.md`, kept in one of `PLACES`; the daemon looks through them at each call (`skills/...`) and keeps what the
person said of each.

**Reading** (`list`, `show`) makes Read calls alone (`skills/list`, `skills/get`), so that a command Tureen's agent
started may make them. `on` and `off` (`skills/update`) write, and such a command is refused them. No command here lets
a skill's scripts run.

**Which skill.** A name, as it is written, and `--place`, a place's code or a further folder's path, where the name is
in several. `show` with none shows the skill an agent would be offered, on and hidden by no other, else the first in
the order a name is taken from, and says where the others are. `on` and `off` guess nothing: they are refused, with the
places listed.

**A project's** (WP-304) are listed after the others, and shown, with `--folder`, a folder of it: found by the daemon in
the granted folder that holds it, with what that folder's switch says of them, and, in a list on a terminal or beside one
in a pipe, what the folder keeps of skills by name (WP-305, `folders/list`). No command switches one, nor changes what is
kept: Preferences does.

**What is not known is not said:** whether a skill changed or has scripts is null where the engine had no time to look
at its files, and then no mark speaks of it.

**A skill's text is another's:** every control, invisible and direction-changing character of it is shown by its code
point (`hidden_text.visible`), wherever it is printed; only `SKILL.md`'s own text goes to a pipe as it is on disk.

**Bringing one in, and out** (WP-311): `add`, `update`, `remove`, `check` and `search`, whose arguments are here and whose work is
`cli.skill_imports`', loaded as one of them runs. A command Tureen's agent started is refused each."""
import json
import os
from gettext import gettext as _
from types import SimpleNamespace
from typing import Any, Optional

from ..hidden_text import visible, visible_line
from . import statuses
from .output import GAP, INDENT, NARROWEST, SHARE, cut, flat, pad, width_of, wrap

# The places' codes, in the order a name is taken from (`skills.places.CODES`), and the one whose path tells it apart.
PLACES = ('library', 'agents', 'claude', 'codex', 'system', 'folder', 'builtin')
FOLDER = 'folder'
# The place of a project's skills (`skills.places.PROJECT`), which `--folder` names a folder of.
PROJECT = 'project'
BETWEEN = ' · '


def add(commands):
    skills = commands.add_parser('skills', help=_('List, add, update and remove skills, and switch them on and off'),
                                 description=_('Skills: folders of instructions an agent reads when a task calls for '
                                               'them. These commands are for the skills outside a project: Tureen’s '
                                               'library, the folders other programs keep, each further folder, and '
                                               'the built-in ones.'))
    actions = skills.add_subparsers(title=_('Commands'), metavar=_('COMMAND'))
    skills.set_defaults(run=None, parser=skills)
    listing = actions.add_parser('list', help=_('List the skills'),
                                 description=_('List every skill outside a project, by the place it is kept in: its '
                                               'name, whether it is on, whether another hides it, and its '
                                               'description. With --folder, those of the project there too.'))
    _add_place(listing, PROJECT)
    _add_folder(listing)
    listing.add_argument('--json', action='store_true', help=_('Print the call’s result as JSON'))
    listing.set_defaults(run=list_skills)
    show = actions.add_parser('show', help=_('Show a skill'),
                              description=_('Show one skill: where it is, whether it is on, its files, what Tureen '
                                            'warns of, and the text of its SKILL.md.'))
    _add_name(show)
    _add_place(show, PROJECT)
    _add_folder(show)
    show.add_argument('--no-text', dest='no_text', action='store_true', help=_('Leave out the text of SKILL.md'))
    show.add_argument('--json', action='store_true', help=_('Print the call’s result as JSON'))
    show.set_defaults(run=show_skill)
    for name, on, brief, whole in (
            ('on', True, _('Switch a skill on'),
             _('Switch a skill on. Where skills in several places have its name, --place says which.')),
            ('off', False, _('Switch a skill off'),
             _('Switch a skill off. Where skills in several places have its name, --place says which.'))):
        switch = actions.add_parser(name, help=brief, description=whole)
        _add_name(switch)
        _add_place(switch)
        switch.add_argument('--json', action='store_true', help=_('Print the call’s result as JSON'))
        switch.set_defaults(run=switch_skill, on=on)
    _add_imports(actions)


def _add_imports(actions):
    """The commands whose work is `cli.skill_imports`'."""
    adding = actions.add_parser('add', help=_('Add skills from a zip, a folder or GitHub'), description=_(
        'Add skills to Tureen’s library from a zip or .skill file, a folder, or a public repository on GitHub. What each skill '
        'is, what the check found in it and its SKILL.md are printed first, then you are asked. Its scripts may not run until '
        'you let them in the Skill Manager.'))
    adding.add_argument('source', metavar=_('SOURCE'), help=_(
        'A file, a folder, or an address on GitHub such as owner/repo. What begins with ./, ../, / or ~, or is there under '
        'that name, is a file or a folder'))
    adding.add_argument('--from', dest='source_kind', choices=('zip', 'folder', 'github'), help=_(
        'What SOURCE is, where it could be more than one'))
    adding.add_argument('--skill', dest='skills', action='append', metavar=_('NAME'), help=_(
        'Only the skill of this name; give it again for another'))
    _add_review(adding, _('With --yes, also replace a skill of the same name in the library'))
    adding.set_defaults(run=_imports('add_skills'))
    updating = actions.add_parser('update', help=_('Update a skill from GitHub'), description=_(
        'Fetch a skill of Tureen’s library again from where on GitHub it came from. What would change and the whole review are '
        'printed first, then you are asked. An update switches off its scripts.'))
    _add_name(updating)
    _add_review(updating, _('With --yes, also replace a skill that was changed on this computer'))
    updating.set_defaults(run=_imports('update_skill'))
    removing = actions.add_parser('remove', help=_('Remove a skill'), description=_(
        'Move a skill of Tureen’s library to the trash. You are asked first.'))
    _add_name(removing)
    removing.add_argument('--yes', action='store_true', help=_('Remove it without asking'))
    removing.add_argument('--delete', action='store_true', help=_('Delete it for good where the trash does not take it'))
    removing.add_argument('--json', action='store_true', help=_('Print the call’s result as JSON'))
    removing.set_defaults(run=_imports('remove_skill'))
    checking = actions.add_parser('check', help=_('Check skills for updates'), description=_(
        'Ask GitHub whether the skills of Tureen’s library that came from there have anything newer. Nothing is updated.'))
    checking.add_argument('names', nargs='*', metavar=_('NAME'), help=_('Only these skills; every one from GitHub without it'))
    checking.add_argument('--json', action='store_true', help=_('Print the call’s result as JSON'))
    checking.set_defaults(run=_imports('check_skills'))
    searching = actions.add_parser('search', help=_('Search SkillsMP for skills'), description=_(
        'Search skillsmp.com for skills. Your words are sent there. Each result is shown with the address tureen skills add '
        'takes, where it has one.'))
    searching.add_argument('words', nargs='+', metavar=_('WORDS'), help=_('The words to search for'))
    searching.add_argument('--sort', choices=('stars', 'recent'), default='stars', help=_(
        'The order: most stars first, as without it, or most recent'))
    searching.add_argument('--page', type=int, metavar=_('N'), help=_('Which page of the results; the first without it'))
    searching.add_argument('--json', action='store_true', help=_('Print the call’s result as JSON'))
    searching.set_defaults(run=_imports('search_skills'))


def _add_review(parser, replace: str):
    """What `add` and `update` take beside what they bring in."""
    parser.add_argument('--yes', action='store_true', help=_('Install without asking, unless the check warns of a skill'))
    parser.add_argument('--replace', action='store_true', help=replace)
    parser.add_argument('--no-text', dest='no_text', action='store_true', help=_('Leave out the text of SKILL.md'))
    parser.add_argument('--json', action='store_true', help=_('Print the call’s result as JSON'))


def _imports(name: str):
    """The command `name` of `cli.skill_imports`, which is loaded as it runs."""
    def run(arguments, service) -> int:
        from . import skill_imports
        return getattr(skill_imports, name)(arguments, service)
    return run


def _add_name(parser):
    parser.add_argument('name', metavar=_('NAME'), help=_('The skill’s name, as tureen skills list gives it'))


def _add_folder(parser):
    parser.add_argument('--folder', metavar=_('PATH'),
                        help=_('Also the skills of the project in this folder, one a granted folder holds'))


def _add_place(parser, *more: str):
    parser.add_argument('--place', metavar=_('PLACE'),
                        help=_('Only this place: {0}, or the path of a further folder').format(', '.join((*PLACES, *more))))


# The places.

def key(record: dict) -> tuple:
    """What tells a record's place from another: its code, and a further folder's path."""
    return record['place'], record.get('path', '') if record['place'] == FOLDER else ''


def place_said(record: dict) -> str:
    from ..skills.words import place_words
    return visible_line(place_words(record))


def place_whole(record: dict) -> str:
    """A place of `skills/list`'s `places`, in words, Tureen's library with its path."""
    words = place_said(record)
    return _('{0} ({1})').format(words, visible_line(record['path'])) if record['place'] == 'library' else words


def place_given(record: dict) -> str:
    """What `--place` takes for a record's place."""
    return visible_line(record['path']) if record['place'] == FOLDER else \
        _('{0} ({1})').format(record['place'], place_said(record))


def folder_given(service, given: str) -> Optional[str]:
    """The folder `--folder` gives as the daemon's calls take one: absolute, resolved, the real path of one the Flatpak
    shows elsewhere; None once it has been said that it is none."""
    from . import folders
    if not given or '\0' in given:
        service.output.say(_('A folder is a path that is not empty.'))
        return None
    return folders.resolved(os.path.expanduser(given), folders.views(service))


def found_in(service, place: Optional[str], folder: Optional[str] = None) -> Optional[dict]:
    """`skills/list`'s result, of the place `--place` names alone where one is given, with the project's of `folder`
    (`folder_given`) where one is; None once it has been said that there is no such place, or no project."""
    if place == PROJECT and folder is None:
        service.output.say(_('--place project needs --folder: a folder of the project.'))
        return None
    found = service.call(lambda engine: engine.list_skills({'folder': folder}) if folder is not None
                         else engine.list_skills())
    if folder is not None and found.get('project') is None:
        service.output.say(_('No granted folder holds {0}, so no project’s skills are looked for there.').format(
            visible_line(folder)))
    if place is None:
        return found
    if place == PROJECT:
        return {**found, 'skills': [], 'unread': [], 'places': []}
    found.pop('project', None)
    path = os.path.abspath(os.path.expanduser(place))
    keys = {key(record) for record in found['places']
            if (record['place'] == place if place in PLACES else record['path'] == path)}
    if not keys and place not in PLACES:
        service.output.say(_('No skills are kept in {0}. Give one of these places, or the path of a further folder: '
                             '{1}').format(visible_line(place), ', '.join(PLACES)))
        return None
    return {**found, **{part: [record for record in found[part] if key(record) in keys]
                        for part in ('skills', 'unread', 'places')}}


# A skill in words.

def shown(value: Any) -> str:
    """A field of a skill on one line, what works a terminal shown by its code point."""
    return flat(visible(value))


def marks(skill: dict) -> list:
    """What there is to say of a skill beside on or off (`skills.words.marks`)."""
    from ..skills.words import marks as said
    return [visible_line(words) for words in said(skill)]


def listed_marks(skill: dict) -> list:
    """`marks` with what is kept of one Tureen installed (`skills.words.kept_marks`), as the Skill Manager's rows have them."""
    from ..skills.words import kept_marks
    return [*marks(skill), *(visible_line(words) for words in kept_marks(skill))]


def state(skill: dict, asked: bool = False) -> str:
    """Whether a skill is on; `asked`, that it is a project's a run asks about first."""
    from ..skills.words import state_words
    return state_words(skill, asked)


def lines_of(skills: list, width: int, asked: bool = False) -> list:
    """A place's skills for a terminal of `width`, `asked` as `state` takes it: a line each, its description cut to what is left; where less than
    `NARROWEST` is left, the marks and the description on lines of their own, no mark ever cut."""
    names = min(max(width_of(visible_line(skill['name'])) for skill in skills), max(8, width // SHARE))
    states = max(width_of(_('On')), width_of(_('Ask') if asked else _('Off')))
    further = INDENT * 2
    made = []
    for skill in skills:
        line = INDENT + pad(visible_line(skill['name']), names) + GAP + pad(state(skill, asked), states)
        said, description = BETWEEN.join(listed_marks(skill)), shown(skill['description'])
        whole = line + (GAP + said if said else '') + GAP
        if width - width_of(whole) >= NARROWEST:
            made.append(whole + cut(description, width - width_of(whole)))
            continue
        made.append(line.rstrip())
        if said:
            made += [further + part for part in wrap(said, width - len(further))]
        made.append(further + cut(description, max(NARROWEST, width - len(further))))
    return made


def about(skill: dict, others: list, text: bool, asked: bool = False) -> list:
    """The lines `show` prints of a skill (`skills/get`), but its `SKILL.md`; `others` are the rows of its name
    elsewhere, `text` whether its text follows, `asked` that a run asks first about its project's."""
    from ..skills.words import finding_words, note_words, source_words, update_words, where_words
    from .history import size_text

    def line(label: str, value: str) -> str:
        return _('{0}: {1}').format(label, value)
    made = [line(_('Name'), visible_line(skill['name'])), line(_('Place'), place_said(skill)),
            line(_('Folder'), visible_line(skill['folder'])), line(_('Description'), shown(skill['description'])),
            line(_('State'), BETWEEN.join([state(skill, asked and skill['place'] == PROJECT), *marks(skill)]))]
    made += [line(label, shown(value)) for label, value in (
        (_('Version'), skill['version']), (_('License'), skill['license']),
        (_('Compatibility'), skill['compatibility'])) if value]
    if skill['source']:
        made.append(line(_('Comes from') if skill['source']['kind'] == 'session' else _('Installed from'),
                         shown(source_words(skill['source']))))
        made.append(line(_('Updates'), shown(update_words(skill))))
    if skill['changedSinceInstall']:
        made.append(_('Its files have changed since it was installed.'))
    for other in others:
        made.append(line(_('Another folder of this name in the same place'), visible_line(other['folder']))
                    if key(other) == key(skill) else
                    line(_('Also in'), _('{0} ({1})').format(place_said(other), BETWEEN.join(
                        [state(other, asked and other['place'] == PROJECT), *marks(other)]))))
    if skill['unused']:
        made += ['', _('Other fields'), INDENT + _('Tureen acts on none of these.')]
        made += [INDENT + line(shown(name), shown(value if isinstance(value, str) else
                                                  json.dumps(value, ensure_ascii=False)))
                 for name, value in skill['unused'].items()]
    made += ['', _('Files'), *(INDENT + _('{0} ({1})').format(visible_line(file['name']), size_text(file['size']))
                               for file in skill['files'])]
    if skill['moreFiles'] or skill['fileCount'] > len(skill['files']):
        made.append(INDENT + _('The skill has more files than these.'))
    if skill['warnings']:
        made += ['', _('Warnings'), *(INDENT + shown(note_words(SimpleNamespace(**note)))
                                      for note in skill['warnings'])]
    if skill['findings']:
        made += ['', _('Found when it was installed')]
        for finding in skill['findings']:
            where, words = where_words(finding), finding_words(finding)
            made.append(INDENT + shown(line(where, words) if where else words))
    return made + (['', line(os.path.basename(skill['file']), '').rstrip()] if text else [])


# The commands.

def list_skills(arguments, service) -> int:
    from ..skills.words import left_out_words, note_words, place_state_words, switch_words
    output = service.output
    folder = None if arguments.folder is None else folder_given(service, arguments.folder)
    if folder is None and arguments.folder is not None:
        return statuses.USAGE
    found = found_in(service, arguments.place, folder)
    if found is None:
        return statuses.USAGE
    if arguments.json:
        output.json(found)
        return statuses.OK
    project = found.get('project')
    asked = asks(found)
    ours = project['skills'] if project else []
    kept = kept_said(service, project)
    if not output.terminal:
        output.table([], [[place_said(skill), visible_line(skill['name']),
                           state(skill, asked and skill['place'] == PROJECT), BETWEEN.join(listed_marks(skill)),
                           shown(skill['description'])] for skill in [*found['skills'], *ours]])
    else:
        width, begun = output.width(), False
        for place in found['places']:
            skills = [skill for skill in found['skills'] if key(skill) == key(place)]
            if skills:
                for line in [*([''] if begun else []), place_whole(place), *lines_of(skills, width)]:
                    output.answer(line)
                begun = True
        if project:
            for line in [*([''] if begun else []), _('{0} ({1})').format(_('The project'), visible_line(project['grant'])),
                         *(INDENT + part for words in (switch_words(project), *kept)
                           for part in wrap(shown(words), width - len(INDENT))),
                         *(lines_of(ours, width, asked) if ours else [])]:
                output.answer(line)
    output.flush()  # what follows is said on standard error, after the list
    if project:
        for words in [*([] if output.terminal else [switch_words(project), *kept]), *left_out_words(project)]:
            output.say(shown(words))
    if not found['skills'] and not ours and not (project and arguments.place == PROJECT):
        places = [place_whole(place) for place in found['places'] if place['place'] != 'builtin']
        output.say(_('No skill was found. Skills are looked for in: {0}').format(', '.join(places)) if places else
                   _('No skill was found.'))
    for folder in found['unread']:
        output.say(_('{0} holds no skill: {1}').format(visible_line(folder['folder']), shown(note_words(
            SimpleNamespace(**folder['reason'])))))
    for place in found['places']:
        if place['cut']:
            output.say(_('Not all of {0} was looked through, as it holds too much or took too long: a skill there may '
                         'be missing from this list.').format(place_whole(place)))
        if place['place'] == FOLDER and place['state'] != 'read':
            # Translators: {0} is a folder the person added, {1} why, a sentence.
            output.say(_('The further folder {0} was not read: {1}').format(place_said(place), place_state_words(place['state'])))
    return statuses.OK


def named(service, arguments) -> Optional[list]:
    """The skills of the name given, in the place given, as `skills/list` has them; None once it has been said that
    there is none."""
    return _named(service, arguments, found_in(service, arguments.place))


def _named(service, arguments, found: Optional[dict]) -> Optional[list]:
    """`named` in what `found_in` gave, the project's first; None for none of either."""
    if found is None:
        return None
    rows = [skill for skill in [*((found.get('project') or {}).get('skills') or ()), *found['skills']]
            if skill['name'] == arguments.name]
    if not rows:
        no_skill(service, arguments)
        return None
    return rows


def kept_said(service, project: Optional[dict]) -> list:
    """The line on what the granted folder of a listed project keeps of skills by name, in a list; empty for none."""
    from . import folders
    from ..skills.words import kept_words
    grant = folders.holder(folders.granted(service), project['grant']) if project else None
    said = kept_words((grant or {}).get('skillChoices') or {})
    # Translators: {0} is a granted folder; {1} is one or two sentences, such as “Off: a, b. Always loaded: c.”
    return [_('Runs in {0} start with these choices. {1}').format(grant['path'], said)] if grant and said else []


def asks(found: dict) -> bool:
    """Whether a run asks first about the project's skills of `skills/list`'s result."""
    return (found.get('project') or {}).get('state') == 'ask'


def no_skill(service, arguments):
    name = visible_line(arguments.name)
    service.output.say(
        _('There is no skill named {0}. tureen skills list gives the skills.').format(name) if arguments.place is None
        else _('There is no skill named {0} in {1}. tureen skills list gives the skills.').format(
            name, visible_line(arguments.place)))


def naming(skill: dict, folder: Optional[str] = None) -> dict:
    """What the engine's calls find a skill by; `folder`, the one a project's was found in."""
    return {'place': skill['place'], 'name': skill['name'],
            **({'path': skill['path']} if skill['place'] == FOLDER else {}),
            **({'folder': folder} if skill['place'] == PROJECT else {})}


def show_skill(arguments, service) -> int:
    output = service.output
    folder = None if arguments.folder is None else folder_given(service, arguments.folder)
    if folder is None and arguments.folder is not None:
        return statuses.USAGE
    listed = found_in(service, arguments.place, folder)
    rows = _named(service, arguments, listed)
    if listed is None or rows is None:
        return statuses.USAGE
    chosen = next((skill for skill in rows if skill['on'] and skill['hiddenBy'] is None), rows[0])
    found = service.call(lambda engine: engine.get_skill(naming(chosen, folder)))
    if found is None:  # gone since the list
        no_skill(service, arguments)
        return statuses.USAGE
    if arguments.json:
        output.json(found)
        return statuses.OK
    for line in about(found, [skill for skill in rows if skill['folder'] != found['folder']], not arguments.no_text,
                      asks(listed)):
        output.answer(line)
    if not arguments.no_text:
        text = visible(found['text']) if output.terminal else found['text']
        output.put(text if text.endswith('\n') else text + '\n', terminal=False)
    return statuses.OK


def switch_skill(arguments, service) -> int:
    output = service.output
    if arguments.place == PROJECT:  # refused, in the engine's words
        service.call(lambda engine: engine.update_skill({'place': PROJECT, 'name': arguments.name, 'on': arguments.on}))
    rows = named(service, arguments)
    if rows is None:
        return statuses.USAGE
    places = {key(skill): skill for skill in rows}
    if len(places) > 1:
        output.say(_('{0} is in more than one place. Give --place with one of these: {1}').format(
            visible_line(arguments.name), ', '.join(place_given(skill) for skill in places.values())))
        return statuses.USAGE
    made = service.call(lambda engine: engine.update_skill({**naming(rows[0]), 'on': arguments.on}))
    if arguments.json:
        output.json(made)
        return statuses.OK
    skill = made['skill']
    output.answer((_('{0} in {1} is on.') if skill['on'] else _('{0} in {1} is off.')).format(
        visible_line(skill['name']), place_said(skill)))
    if arguments.on and skill['hiddenBy'] is not None:
        output.answer(_('It is hidden by the skill of the same name in {0}.').format(place_said(skill['hiddenBy'])))
    if arguments.on and skill['hasScripts'] and not skill['scriptsAllowed']:
        output.answer(_('It has scripts, and they may not run.'))
    return statuses.OK
