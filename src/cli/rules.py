"""`tureen rules`: the remembered answers to approvals, read from a terminal; a rule is removed in the window.
`rules list` makes the Read call `rules/list` and prints each rule as a row: when it was last used, whom it applies
to, and what it says, in the words Preferences has for it (`rule_words`: the tool by its title, `tools/list`, a host
by its name, `hosts/list`, and an outside MCP server by its name, `servers/list`). Those for everywhere come first; then those of
each project that has any, under **Project** its name (`projects/list`; “Project: Everywhere” is a project of that
name), and with what an allowance for a command says, the folders it holds in. With `--json`, the call's result as one JSON object, as the protocol gives it: the `rules` for everywhere, and only
where a project has rules `projects`, each its `id`, `name`, `archived` and its own `rules`, so that nothing that reads `rules`
takes one of a project for one that holds everywhere."""
from gettext import gettext as _

from . import statuses


def add(commands):
    rules = commands.add_parser('rules', help=_('List the remembered answers to approvals'),
                                description=_('The answers to approvals Tureen keeps, made with Always Allow or Never '
                                              'Allow, or with Add Never… on a project’s page. They are removed in '
                                              'Tureen’s window.'))
    actions = rules.add_subparsers(title=_('Commands'), metavar=_('COMMAND'))
    rules.set_defaults(run=None, parser=rules)
    listing = actions.add_parser('list', help=_('List the rules'),
                                 description=_('List the remembered answers to approvals: what each allows or '
                                               'refuses, whom it applies to, and when it was last used.'))
    listing.add_argument('--json', action='store_true', help=_('Print the call’s result as JSON'))
    listing.set_defaults(run=list_rules)


def profile_words(profile) -> str:
    """Whom a rule applies to (`rule_store.RULE_PROFILES`)."""
    return _('For MCP clients only') if profile == 'mcp' else _('Tabs, commands and agent runs')


def _of_projects(service) -> list:
    """The projects that have rules, in the order they are listed, each with its own."""
    held: dict = {}
    for rule in service.call(lambda engine: engine.list_rules({'ofProjects': True})).get('rules') or []:
        held.setdefault(rule['projectId'], []).append(rule)
    # Read after the rules: one that is not there any more took its rules with it.
    projects = service.call(lambda engine: engine.list_projects())['projects'] if held else []
    return [{'id': project['id'], 'name': project['name'], 'archived': project['archivedAt'] is not None, 'rules': held[project['id']]}
            for project in projects if project['id'] in held]


def list_rules(arguments, service) -> int:
    from ..hidden_text import visible_line
    from ..rule_words import folder_lines, rule_words
    from ..run_words import project_title, when
    output = service.output
    found = service.call(lambda engine: engine.list_rules())
    projects = _of_projects(service)
    if arguments.json:
        output.json({**found, 'projects': projects} if projects else found)
        return statuses.OK
    everywhere = found.get('rules') or []
    rules = [*((_('Everywhere'), rule) for rule in everywhere),
             *((project_title(project['name'], project['archived']), rule) for project in projects for rule in project['rules'])]
    if not rules:
        output.say(_('No answer to an approval is remembered.'))
        return statuses.OK
    titles = {tool.get('name'): tool.get('title') for tool in
              service.call(lambda engine: engine.list_tools()).get('tools') or []}
    hosts = {host.get('id'): host.get('name') for host in
             service.call(lambda engine: engine.list_hosts()).get('hosts') or []}
    servers = ({server.get('id'): server.get('name') for server in
                service.call(lambda engine: engine.list_servers()).get('servers') or []}
               if any(rule.get('kind') == 'mcp_tool' for _place, rule in rules) else {})

    def folders(rule) -> list:
        """Where a project's allowance holds, each folder whole, a character that works a terminal as its code point."""
        lines = folder_lines(rule, visible_line)
        return [lines[0].rstrip('.'), *lines[1:]] if lines and not rule['holdsIn'] else lines  # that sentence's own dot
    # What the rule says last: the one column that is wrapped to the terminal's width.
    output.table([_('Last used'), _('Applies to'), _('Project'), _('Rule')],
                 [[when(rule['lastUsedAt']) if rule.get('lastUsedAt') else _('Never used'),
                   profile_words(rule.get('profile')), place,
                   '; '.join([rule_words(rule, lambda name: titles.get(name) or name, lambda host: hosts.get(host) or host,
                                         server_name=servers.get), *folders(rule)])]
                  for place, rule in rules])
    return statuses.OK
