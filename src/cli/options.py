"""The options every command that starts a run takes, defined once: `add(parser)` adds them, and `read(arguments,
output)` checks them and gives them as `Options`, for the runner (`runner.run`). Light: a command's parser is built for
`--version` and `--help` too, and this module imports nothing of the engine.

Where the run's session is kept, the request's `keep` (`approver.run` puts it there): `--save` in the history,
`--no-log` nowhere, the session deleted by the daemon once the run has ended and the command has gone, however it
ends; with neither, the daemon keeps it in the activity record, or not at all when the setting
`activity.record_commands` is off.

`--ask-window` (the request's `askWindow`): where the run would ask and there is no terminal to ask on, it waits for an
answer from Tureen's window, for `approval.wait_seconds`, in place of being refused at once (`approver.run`)."""
from gettext import gettext as _
from typing import NamedTuple, Optional


class Options(NamedTuple):
    """How a run is printed and what it may do unasked. `json`: its events on standard output, one a line; `trace`:
    reasoning, tool calls and their results on standard error; `stream`: the answer's text as it arrives, or whole at
    the end; `yes`: the risk classes not asked about for this run (the request's `yes`); `keep`: where its session is
    kept (the request's `keep`: `history` for `--save`, `none` for `--no-log`), or None for the daemon to choose;
    `ask_window`: a question may be answered in Tureen's window, and with no terminal the run waits for it there."""
    json: bool = False
    trace: bool = False
    stream: bool = True
    yes: tuple = ()
    keep: Optional[str] = None
    ask_window: bool = False


# The request's `keep` (`records.KEEPS`) for `--save` and `--no-log`.
SAVED, NOT_KEPT = 'history', 'none'


def add(parser):
    """Add `--json`, `--trace`, `--no-stream`, `--yes CLASS`, `--ask-window`, `--save` and `--no-log` to a command's
    parser."""
    parser.add_argument('--json', action='store_true',
                        help=_('Print the run’s events as JSON, one a line, in place of the answer'))
    parser.add_argument('--trace', action='store_true',
                        help=_('Print the reasoning, the tool calls and their results on standard error'))
    parser.add_argument('--no-stream', dest='stream', action='store_false',
                        help=_('Print the answer whole at the end, not as it arrives'))
    parser.add_argument('--yes', action='append', default=[], metavar=_('CLASS'),
                        help=_('Do not ask about calls of this class for this run: paid, read, write or network. '
                               'May be given more than once'))
    parser.add_argument('--ask-window', dest='ask_window', action='store_true',
                        help=_('With no terminal to ask on, wait for a question to be answered in Tureen’s window, '
                               'in place of refusing the call'))
    parser.add_argument('--save', action='store_true',
                        help=_('Keep this in the history, as the window’s own are kept, and not in the activity'))
    parser.add_argument('--no-log', dest='no_log', action='store_true',
                        help=_('Keep nothing of this once the command ends'))


def read(arguments, output) -> Optional[Options]:
    """The options `add` added, as given; None once what is wrong has been said (a class `--yes` does not take,
    `--save` with `--no-log`)."""
    from ..settings_policy import SKIPPABLE
    if arguments.save and arguments.no_log:
        output.say(_('--save and --no-log cannot be given together.'))
        return None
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
    keep = SAVED if arguments.save else NOT_KEPT if arguments.no_log else None
    return Options(arguments.json, arguments.trace, arguments.stream, tuple(yes), keep, arguments.ask_window)
