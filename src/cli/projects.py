"""`tureen projects`: the projects, listed from a terminal so that one can be named (`--project`, `cli.in_project`; step 23, WP-442). They
are made and changed in the window.

`projects list` makes Read calls alone, `projects/list` and, for how many sessions each has, `projects/get`; so a command Tureen's agent
started may make it. The active projects come first, then the archived, each marked so. **A project's description is printed by neither
form**: the calls give it, and it may say more of the work than a list in a terminal or a script needs."""
from gettext import gettext as _

from . import statuses


def add(commands):
    projects = commands.add_parser('projects', help=_('List the projects'),
                                   description=_('Tureen’s projects: each keeps together the sessions, the folders and the collections of one '
                                                 'piece of work. They are made and changed in Tureen’s window, and a new session is made in '
                                                 'one with --project.'))
    actions = projects.add_subparsers(title=_('Commands'), metavar=_('COMMAND'))
    projects.set_defaults(run=None, parser=projects)
    listing = actions.add_parser('list', help=_('List the projects'),
                                 description=_('List the projects, the archived last: each one’s name, main folder, how many sessions it has, and '
                                               'its ID. Their descriptions are left out.'))
    listing.add_argument('--json', action='store_true', help=_('Print the projects as JSON, without their descriptions'))
    listing.set_defaults(run=list_projects)


def list_projects(arguments, service) -> int:
    from ..hidden_text import visible_line
    output = service.output
    found = []
    for row in service.call(lambda engine: engine.list_projects())['projects']:
        project = service.call(lambda engine, row=row: engine.get_project({'id': row['id']}))
        if project is not None:  # deleted since it was listed
            found.append({'id': project['id'], 'name': project['name'], 'archived': project['archivedAt'] is not None,
                          'folder': project['folder'], 'folders': project['folders'], 'sessions': project['counts']['sessions']})
    found.sort(key=lambda project: project['archived'])
    if arguments.json:
        output.json({'projects': found})
    elif found:
        output.table([_('Name'), _('Folder'), _('Sessions'), _('ID')],
                     [[name_words(visible_line(project['name']), project['archived']), visible_line(project['folder'] or ''),
                       project['sessions'], project['id']] for project in found])
    else:
        output.say(_('There is no project. Projects are made in Tureen’s window.'))
    return statuses.OK


def name_words(name: str, archived: bool) -> str:
    return _('{project} (archived)').format(project=name) if archived else name
