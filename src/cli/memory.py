"""`tureen memory`: the notes agents keep between sessions, read from a terminal; a note is written, corrected and forgotten
on the Memory page of Preferences (step 17, WP-375).

`memory list` makes the call `notes/list` and prints the notes as that page groups them: under each folder's path, then under each
project's name, then under Everywhere, the newest first; on a terminal each note's words whole with who wrote it and when under them, elsewhere a row a
note, its place first. `--folder` lists one folder's, `--everywhere` those for every folder. With `--json`, the call's result
as one JSON object. The daemon refuses the call to a command an agent runs, which ends with `statuses.REFUSED`: an agent
finds the notes of its own folder with its own tool."""
from gettext import gettext as _

from . import folders, statuses


def add(commands):
    memory = commands.add_parser('memory', help=_('List the notes agents keep between sessions'),
                                 description=_('The notes agents keep between sessions. They are written, corrected and '
                                               'forgotten in Tureen’s window, in Preferences.'))
    actions = memory.add_subparsers(title=_('Commands'), metavar=_('COMMAND'))
    memory.set_defaults(run=None, parser=memory)
    listing = actions.add_parser('list', help=_('List the notes'),
                                 description=_('List the notes agents keep, under the folder or the project each is for: '
                                               'its words, who wrote it, and when.'))
    which = listing.add_mutually_exclusive_group()
    which.add_argument('--folder', metavar=_('PATH'), help=_('Only the notes for this folder'))
    which.add_argument('--everywhere', action='store_true', help=_('Only the notes for every folder'))
    listing.add_argument('--json', action='store_true', help=_('Print the call’s result as JSON'))
    listing.set_defaults(run=list_notes)


def list_notes(arguments, service) -> int:
    from ..hidden_text import visible_line
    from ..run_words import note_origin_words, project_title
    from .output import INDENT, wrap
    output = service.output
    params: dict = {}
    if arguments.everywhere:
        params['everywhere'] = True
    elif arguments.folder is not None:
        if not arguments.folder or '\0' in arguments.folder:
            output.say(_('A folder is a path that is not empty.'))
            return statuses.USAGE
        params['folder'] = folders.resolved(arguments.folder, folders.views(service))
    found = service.call(lambda engine: engine.list_notes(params))
    if arguments.json:
        output.json(found)
        return statuses.OK
    if not found['notes']:
        if 'folder' in params:
            output.say(_('No note is kept for {folder}.').format(folder=visible_line(params['folder'])))
        else:
            output.say(_('No note is kept for every folder.') if params else _('No note is kept.'))
        return statuses.OK
    granted = {each['folder']: each['granted'] for each in found['folders']}
    begun = False
    # Each place as a note's record has it, its folder and its project: everywhere has neither.
    places = [*(((folder, None), visible_line(folder)) for folder in granted),
              *(((None, project['projectId']), project_title(project['name'], project['archived'])) for project in found['projects']),
              ((None, None), _('Everywhere'))]
    for key, place in places:
        folder = key[0]
        notes = [note for note in found['notes'] if (note['folder'], note['projectId']) == key]
        if not notes:
            continue
        if not output.terminal:
            output.table([], [[place, visible_line(note['words']), note_origin_words(note)] for note in notes])
            continue
        if begun:
            output.answer()
        begun = True
        output.answer(place)
        unused = [] if folder is None or granted[folder] else [
            _('This folder is no longer granted. Its notes are kept and are sent to no agent.')]
        width = output.width() - len(INDENT)
        for words in unused:
            for line in wrap(words, width):
                output.answer(INDENT + line)
        for note in notes:
            for line in wrap(visible_line(note['words']), width):
                output.answer(INDENT + line)
            for line in wrap(note_origin_words(note), width - len(INDENT)):
                output.answer(2 * INDENT + line)
    return statuses.OK
