"""`tureen tools`: Tureen's tools. `tools list` makes one Read call, `tools/list`, and prints each tool's name, title
and description, or with `--json` the call's result as the protocol gives it. `tools call NAME` calls one tool, as a
run of kind `tool` (`approver.run`: a question it asks is asked on the terminal, or refused with none): its
result's text is printed, or with `--json` the run's events.

The arguments of a call are `--args`, given once: JSON text, `@FILE` for a file's, or `-` for standard input's (read
only once the other options are found right); none, `{}`. They are read and checked before anything is sent: at most
the wire's limit of bytes (`wire.LINE_LIMIT`, of which no more than one byte over is read), UTF-8, one JSON object, no
NaN or Infinity, nested at most `DEPTH` deep; anything else is bad arguments, said in words. A result that is a file
(an image) prints its handle, as the result's text says it; with `-o`, each file the tool stored is written too, as
`tureen image` writes its images (`files.write_results`), its name the command's own and never the tool's, and its
path printed after the text (with `--json`, on standard error). Where `-o` points is checked before anything is
sent.

**`--folder PATH`** (step 7, WP-184) is the folder the call works in, and `--allow-folder PATH` further ones (the
request's `folder` and `allowedFolders`), each resolved as typed and one a grant holds, or the call is refused in words
that say how to grant it (`folders`): nothing is asked, since typing the call is its approval (decision 6). A typed
`shell` needs `--folder`. Without them an OS tool's call has no folder: a relative path has nothing to be taken
against, and a path is outside the run's folders, which a typed call may name all the same."""
import argparse
import json
import sys
from gettext import gettext as _

from . import files, folders, options, statuses

# The pattern of a file's name that `-o` writes when it names a folder: `tureen-file-<date>-<time>.<ext>`.
PREFIX = 'tureen-file'
# How deep the arguments may nest: well within what the daemon reads of a line (`wire.DEPTH_SURE`), with the
# message around them.
DEPTH = 32
# The command tool (`tools.os_shell.Shell.name`), which a typed call names only with `--folder`.
SHELL = 'shell'


def add(commands):
    tools = commands.add_parser('tools', help=_('List and call Tureen’s tools'), description=_('Tureen’s tools.'))
    actions = tools.add_subparsers(title=_('Commands'), metavar=_('COMMAND'))
    tools.set_defaults(run=None, parser=tools)
    listing = actions.add_parser('list', help=_('List the tools, with what each does'),
                                 description=_('List Tureen’s own tools and the tools of outside MCP servers that '
                                               'are accepted and on: the name to call each by, its title and what it '
                                               'does.'))
    listing.add_argument('--json', action='store_true', help=_('Print the call’s result as JSON'))
    listing.set_defaults(run=list_tools)
    call = actions.add_parser('call', help=_('Call a tool by its name'),
                              description=_('Call a tool by its name, as tureen tools list gives it, and print its '
                                            'result. A call that reads, reaches the network or uses a paid host runs '
                                            'without being asked about, as does any call of an outside MCP server’s '
                                            'tool; one that changes something, runs a program or reaches this '
                                            'computer or the local network is asked about on the terminal, or '
                                            'refused when there is none, unless --yes allows its class.'))
    call.add_argument('name', metavar=_('NAME'), help=_('The tool’s name'))
    call.add_argument('--args', dest='arguments', metavar=_('JSON'), action=_Once,
                      help=_('The arguments, a JSON object; @FILE reads them from a file, and - from standard input. '
                             'Without it, the tool is given none'))
    files.add_output(call, _('A file or a folder to write each file the tool stored to. Without it, nothing is '
                             'written'))
    folders.add(call, _('The folder the call works in, one a grant holds: where a command runs, and what a relative '
                        'path is taken against. A typed shell call needs it'),
                _('A further granted folder the call may use; may be given more than once. Needs --folder'))
    options.add(call)
    call.set_defaults(run=call_tool)


def list_tools(arguments, service) -> int:
    result = service.call(lambda engine: engine.list_tools())
    if arguments.json:
        service.output.json(result)
        return statuses.OK
    service.output.table([_('Name'), _('Title'), _('Description')],
                         [[tool.get('name'), tool.get('title') or '', tool.get('description') or '']
                          for tool in result.get('tools', [])])
    return statuses.OK


class _Once(argparse.Action):
    """An option that may be given once: given again, it is bad arguments."""

    def __call__(self, parser, namespace, values, option_string=None):
        if getattr(namespace, self.dest, None) is not None:
            parser.error(_('{0} may be given only once.').format(option_string))
        setattr(namespace, self.dest, values)


def _refuse_constant(name):
    raise ValueError(_('{0} is not a number JSON can hold').format(name))


def _depth(value) -> int:
    """How deep `value` nests, without recursion."""
    deepest, stack = 0, [(value, 1)]
    while stack:
        value, depth = stack.pop()
        if isinstance(value, (dict, list)):
            deepest = max(deepest, depth)
            stack.extend((item, depth + 1) for item in (value.values() if isinstance(value, dict) else value))
    return deepest


def read_arguments(given, output):
    """The arguments `--args` gives, as a dict; None once what is wrong has been said. At most `wire.LINE_LIMIT`
    bytes are read, UTF-8, one JSON object with no NaN or Infinity, nested at most `DEPTH` deep."""
    from ..engine.wire import LINE_LIMIT
    if given is None:
        return {}
    text = given
    if given == '-' or given.startswith('@'):
        source = _('standard input') if given == '-' else given[1:]
        try:
            if given == '-':
                stream = getattr(sys.stdin, 'buffer', sys.stdin)
                read = stream.read(LINE_LIMIT + 1)
            else:
                with open(given[1:], 'rb') as file:
                    read = file.read(LINE_LIMIT + 1)
        except OSError as error:
            output.say(_('The arguments could not be read from {0}: {1}').format(source, error.strerror or error))
            return None
        if len(read) > LINE_LIMIT:
            output.say(_('The arguments in {0} are more than {1} bytes, the most a call can carry.').format(
                source, LINE_LIMIT))
            return None
        try:
            text = read.decode('utf-8') if isinstance(read, bytes) else read
        except UnicodeDecodeError as error:
            output.say(_('The arguments are not UTF-8 text: {0}').format(error))
            return None
    try:
        text.encode('utf-8')
    except UnicodeEncodeError as error:
        output.say(_('The arguments are not UTF-8 text: {0}').format(error))
        return None
    try:
        found = json.loads(text, parse_constant=_refuse_constant)
    except RecursionError:
        output.say(_('The arguments nest more than {0} deep.').format(DEPTH))
        return None
    except ValueError as error:
        output.say(_('The arguments are not JSON: {0}').format(error))
        return None
    if not isinstance(found, dict):
        output.say(_('The arguments are not a JSON object.'))
        return None
    if _depth(found) > DEPTH:
        output.say(_('The arguments nest more than {0} deep.').format(DEPTH))
        return None
    try:
        json.dumps(found, ensure_ascii=False).encode('utf-8')
    except UnicodeEncodeError as error:  # a lone surrogate, written as an escape
        output.say(_('The arguments are not UTF-8 text: {0}').format(error))
        return None
    return found


def call_tool(arguments, service) -> int:
    chosen = options.read(arguments, service.output)
    if chosen is None:
        return statuses.USAGE  # standard input is not read for arguments that will not be sent
    target = files.target(arguments.to, service.output) if arguments.to is not None else None
    if arguments.to is not None and target is None:
        return statuses.USAGE
    where = folders.read(arguments, service.output, service)
    if where is None:
        return statuses.USAGE
    if arguments.name == SHELL and where.working is None:
        service.output.say(_('A typed shell call needs --folder: the folder its command runs in, one a grant holds.'))
        return statuses.USAGE
    given = read_arguments(arguments.arguments, service.output)
    if given is None:
        return statuses.USAGE
    refused = folders.must_be_granted(service, where)
    if refused is not None:
        return refused
    from ..engine import records as rec
    from . import approver
    try:
        record = rec.request_record('tool', name=arguments.name, arguments=given, yes=list(chosen.yes) or None,
                                    folder=where.working, allowed_folders=list(where.allowed) or None)
    except rec.InvalidRecord as error:
        service.output.say(_('The call cannot be made: {0}').format(error))
        return statuses.USAGE
    kept: list = []
    status = approver.run(service, record, [rec.text_part(arguments.name)], chosen, answer=_result_text,
                          result=kept.append)
    if target is None or status != statuses.OK or not kept:
        return status
    return files.write_results(service, kept[0], target, PREFIX, chosen.json)


def _result_text(result):
    return result.get('text') if isinstance(result, dict) and isinstance(result.get('text'), str) else None
