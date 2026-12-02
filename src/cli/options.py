"""The options every command that starts a run takes, defined once: `add(parser)` adds them, and `read(arguments,
output)` checks them and gives them as `Options`, for the runner (`runner.run`). Light: a command's parser is built for
`--version` and `--help` too, and this module imports nothing of the engine."""
from gettext import gettext as _
from typing import NamedTuple, Optional


class Options(NamedTuple):
    """How a run is printed and what it may do unasked. `json`: its events on standard output, one a line; `trace`:
    reasoning, tool calls and their results on standard error; `stream`: the answer's text as it arrives, or whole at
    the end; `yes`: the risk classes not asked about for this run (the request's `yes`)."""
    json: bool = False
    trace: bool = False
    stream: bool = True
    yes: tuple = ()


def add(parser):
    """Add `--json`, `--trace`, `--no-stream` and `--yes CLASS` to a command's parser."""
    parser.add_argument('--json', action='store_true',
                        help=_('Print the run’s events as JSON, one a line, in place of the answer'))
    parser.add_argument('--trace', action='store_true',
                        help=_('Print the reasoning, the tool calls and their results on standard error'))
    parser.add_argument('--no-stream', dest='stream', action='store_false',
                        help=_('Print the answer whole at the end, not as it arrives'))
    parser.add_argument('--yes', action='append', default=[], metavar=_('CLASS'),
                        help=_('Do not ask about calls of this class for this run: paid, read, write or network. '
                               'May be given more than once'))


def read(arguments, output) -> Optional[Options]:
    """The options `add` added, as given; None once what is wrong has been said (a class `--yes` does not take)."""
    from ..settings_policy import SKIPPABLE
    yes: list = []
    for given in arguments.yes:
        if given == 'execute':
            output.say(_('--yes execute is not allowed: a call that runs a program is always asked about.'))
            return None
        if given not in SKIPPABLE:
            output.say(_('--yes takes paid, read, write or network, not “{0}”.').format(given))
            return None
        if given not in yes:
            yes.append(given)
    return Options(arguments.json, arguments.trace, arguments.stream, tuple(yes))
