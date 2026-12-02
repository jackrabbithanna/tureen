"""`tureen tools`: Tureen's tools. `tools list` makes one Read call, `tools/list`, and prints each tool's name, title
and description, or with `--json` the call's result as the protocol gives it."""
from gettext import gettext as _

from . import statuses


def add(commands):
    tools = commands.add_parser('tools', help=_('List Tureen’s tools'), description=_('Tureen’s tools.'))
    actions = tools.add_subparsers(title=_('Commands'), metavar=_('COMMAND'))
    tools.set_defaults(run=None, parser=tools)
    listing = actions.add_parser('list', help=_('List the tools, with what each does'),
                                 description=_('List Tureen’s tools: the name to call each by, its title and what it '
                                               'does.'))
    listing.add_argument('--json', action='store_true', help=_('Print the call’s result as JSON'))
    listing.set_defaults(run=list_tools)


def list_tools(arguments, service) -> int:
    result = service.call(lambda engine: engine.list_tools())
    if arguments.json:
        service.output.json(result)
        return statuses.OK
    service.output.table([_('Name'), _('Title'), _('Description')],
                         [[tool.get('name'), tool.get('title') or '', tool.get('description') or '']
                          for tool in result.get('tools', [])])
    return statuses.OK
