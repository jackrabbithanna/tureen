"""`tureen rules`: the remembered answers to approvals, read from a terminal; a rule is removed in the window.
`rules list` makes the Read call `rules/list` and prints each rule as a row: when it was last used, whom it applies
to, and what it says, in the words Preferences has for it (`rule_words`: the tool by its title, `tools/list`, a host
by its name, `hosts/list`, and an outside MCP server by its name, `servers/list`). With `--json`, the call's result
as one JSON object, as the protocol gives it."""
from gettext import gettext as _

from . import statuses


def add(commands):
    rules = commands.add_parser('rules', help=_('List the remembered answers to approvals'),
                                description=_('The answers to approvals Tureen keeps, made with Always Allow or Never '
                                              'Allow. They are removed in Tureen’s window.'))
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


def list_rules(arguments, service) -> int:
    from ..rule_words import rule_words
    from ..run_words import when
    output = service.output
    found = service.call(lambda engine: engine.list_rules())
    if arguments.json:
        output.json(found)
        return statuses.OK
    rules = found.get('rules') or []
    if not rules:
        output.say(_('No answer to an approval is remembered.'))
        return statuses.OK
    titles = {tool.get('name'): tool.get('title') for tool in
              service.call(lambda engine: engine.list_tools()).get('tools') or []}
    hosts = {host.get('id'): host.get('name') for host in
             service.call(lambda engine: engine.list_hosts()).get('hosts') or []}
    servers = ({server.get('id'): server.get('name') for server in
                service.call(lambda engine: engine.list_servers()).get('servers') or []}
               if any(rule.get('kind') == 'mcp_tool' for rule in rules) else {})
    # What the rule says last: the one column that is wrapped to the terminal's width.
    output.table([_('Last used'), _('Applies to'), _('Rule')],
                 [[when(rule['lastUsedAt']) if rule.get('lastUsedAt') else _('Never used'),
                   profile_words(rule.get('profile')),
                   rule_words(rule, lambda name: titles.get(name) or name, lambda host: hosts.get(host) or host,
                              server_name=servers.get)]
                  for rule in rules])
    return statuses.OK
