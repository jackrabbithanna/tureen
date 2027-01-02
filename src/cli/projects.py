"""`tureen projects`: the projects, listed from a terminal so that one can be named (`--project`, `cli.in_project`; step 23, WP-442), and
their plans, read there (step 25, WP-473). They are made and changed in the window, the plans by agents too.

Every action makes Read calls alone, so a command Tureen's agent started may make it: `projects/list` and, for how many sessions each has,
`projects/get`; and `projectPlans/list`, `projectPlans/get` and `projectPlans/version`, which the daemon refuses such a command for the plans
its agent is not given (`service.no_plans_words`). That refusal goes by the project, which is why the list is asked first, and a plan is
looked for in it alone.

`projects list` has the active projects first, then the archived, each marked so. **A project's description is printed by neither
form**: the calls give it, and it may say more of the work than a list in a terminal or a script needs.

`projects plans` lists a project's plans, and `projects plan` prints one (`show_plan`): its document as it is written, then its tasks. What a plan has for
the window alone (`names.PLAN_PERSON`: the list of who works on it, the person's comments and that a text of theirs is not saved) is printed by neither form,
whoever asks. A task in JSON names the session that has it. An archived project is read as any."""
from gettext import gettext as _
from typing import Optional

from . import statuses


def add(commands):
    projects = commands.add_parser('projects', help=_('List the projects and read their plans'),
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
    plans = actions.add_parser('plans', help=_('List the plans of a project'),
                               description=_('List the plans of a project that are not finished: each one’s number, name, where its document stands, '
                                             'and how many of its tasks are done. Nothing is changed: plans are written in Tureen’s window and '
                                             'by agents.'))
    _takes_project(plans)
    plans.add_argument('--all', action='store_true', help=_('List the finished plans too'))
    plans.add_argument('--json', action='store_true', help=_('Print the call’s result as JSON'))
    plans.set_defaults(run=list_plans)
    plan = actions.add_parser('plan', help=_('Print a plan of a project'),
                              description=_('Print a plan of a project: its document, in Markdown, and then its tasks, each with its mark and its '
                                            'result. Nothing is changed: plans are written in Tureen’s window and by agents.'))
    _takes_project(plan)
    plan.add_argument('plan', metavar=_('PLAN'), help=_('The plan, by its number or its name, as tureen projects plans gives them, or by its ID'))
    plan.add_argument('--version', type=int, metavar=_('N'), help=_('Print this version of the document alone, without the tasks'))
    plan.add_argument('--json', action='store_true', help=_('Print the call’s result as JSON'))
    plan.set_defaults(run=show_plan)


def _takes_project(parser) -> None:
    parser.add_argument('project', metavar=_('PROJECT'), help=_('The project, by its name or its ID, as tureen projects list gives it'))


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


# The plans.

def _plans(arguments, service) -> list:
    """The plans of the project the command names, as `projectPlans/list` gives them. `service.Failed`, said, where there is no such project, or this command may not read its plans."""
    from .in_project import find
    project = find(service, arguments.project, _('PROJECT'), archived=True)
    return service.call(lambda engine: engine.list_project_plans({'projectId': project['id']}))['plans']


def list_plans(arguments, service) -> int:
    from ..hidden_text import visible_line
    from ..task_states import document_words, done_words
    output, found = service.output, _plans(arguments, service)
    plans = [plan for plan in found if arguments.all or plan['finishedAt'] is None]
    if arguments.json:
        output.json({'plans': plans})
    elif plans:
        output.table([_('Plan'), _('Name'), _('Document'), _('Tasks')],
                     [[plan['number'], finished_words(visible_line(plan['name']), plan['finishedAt'] is not None), document_words(plan), done_words(plan)]
                      for plan in plans])
    elif found:
        output.say(_('Every plan of this project is finished. --all lists them.'))
    else:
        output.say(_('This project has no plan. Plans are written in Tureen’s window and by agents.'))
    return statuses.OK


def finished_words(name: str, finished: bool) -> str:
    # Translators: a plan of a project in a list, by its name, that is marked as finished.
    return _('{plan} (finished)').format(plan=name) if finished else name


def plan_of(plans: list, named: str) -> Optional[dict]:
    """The one of `plans` that is meant: by its number, else by its id, else by its name, whatever its case; None for none."""
    number, name = named.lstrip('0') if named.isascii() and named.isdigit() else '', named.strip().casefold()
    for meant in (lambda plan: str(plan['number']) == number, lambda plan: plan['id'] == named, lambda plan: plan['name'].casefold() == name):
        found = next(filter(meant, plans), None)
        if found is not None:
            return found
    return None


def show_plan(arguments, service) -> int:
    """`projects plan`: the newest text of the document as it stands, in Markdown, under which a named diagram is its name alone; then the tasks (`_say_tasks`). Of `--version` the
    text alone, for the tasks are of now. To a terminal a character that is not seen is shown by its code point; a pipe is given the text as it is."""
    from ..engine.names import PLAN_PERSON
    from ..hidden_text import visible, visible_line
    from .in_project import say_near
    output, plans = service.output, _plans(arguments, service)
    meant = plan_of(plans, arguments.plan)
    if meant is None:
        output.say(_('This project has no plan {0}. tureen projects plans --all gives its plans.').format(visible_line(arguments.plan)))
        say_near(output, arguments.plan, [plan['name'] for plan in plans])
        return statuses.USAGE
    plan, version = service.call(lambda engine: engine.get_project_plan({'id': meant['id']})), arguments.version
    asked = {'id': meant['id'], **({'version': version} if version is not None else {})}
    kept = version is None or any(row['version'] == version for row in plan['versions'])
    document = service.call(lambda engine: engine.project_plan_version(asked)) if kept else None
    if document is None and version is not None:
        output.say(_('This plan keeps no version {0}.').format(version))
        return statuses.USAGE
    if arguments.json:
        whole = {name: value for name, value in plan.items() if name not in PLAN_PERSON} if version is None else {}
        output.json({**whole, 'document': document})
        return statuses.OK
    text = document['text'] if document is not None else ''
    if text:
        output.answer((visible(text) if output.terminal else text).removesuffix('\n'))
    elif version is not None:
        output.say(_('The plan was cleared in this version, so it has no text.'))
    if version is None and plan['tasks']:
        if text:
            output.answer()
        _say_tasks(output, plan)
    elif version is None and not text:
        output.say(_('This plan has neither a document nor tasks.'))
    return statuses.OK


def _say_tasks(output, plan: dict) -> None:
    """The tasks, after how many are done: each its box, its number, its words and the state it is in, in words, and under it its result, set in."""
    from ..hidden_text import visible
    from ..run_words import COMPLETED, plan_mark
    from ..task_states import done_words, task_state
    from .output import INDENT

    def lines(text: str) -> str:
        return (visible(text) if output.terminal else text).replace('\n', '\n' + 2 * INDENT)
    output.answer(_('{0}: {1}').format(_('Tasks'), done_words(plan)))
    for task in plan['tasks']:
        state = task_state({**plan, 'workers': ()}, task)
        box = plan_mark(COMPLETED if task['status'] == 'done' else task['status'])
        output.answer(' · '.join([f'{box} {task["number"]}. {lines(task["text"])}', *(words for words in (state.words, state.ended) if words)]))
        if task['result'] is not None:
            output.answer(2 * INDENT + lines(task['result']['text']))
