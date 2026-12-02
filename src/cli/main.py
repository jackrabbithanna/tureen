"""`tureen COMMAND …`: the parser and the start of every command. The launcher calls `main` before anything loads
`gi`; a command reaches the daemon through `service`, which is imported only when a command runs.

A command is a module of this package named in `names.COMMANDS`, with `add(commands)`: it adds its parser to
`commands` (the subparsers' action), and sets `run` on each parser that does something, as `run(arguments,
service)`, which returns the exit status; `service.call(make)` reaches the daemon, and when it cannot, says why and
raises `service.Failed`, which ends the command with its status. A parser that only groups others (`tureen tools`)
sets `run` to None and `parser` to itself, and prints its help on standard error, with the status for bad
arguments.

Every word the parser prints is translated: the usage line, the headings, every option's help. Only the messages
`argparse` itself composes for arguments it cannot read (an unknown option, a missing argument, a choice it does not
know) are its own, in English: their wording differs from one release of Python to the next."""
import argparse
import importlib
from gettext import gettext as _
from typing import Optional, Sequence

from . import names, statuses
from .output import PROGRAM, Output


class Stop(Exception):
    """The parser is done: it printed help, the version or what is wrong, and the command ends with `status`."""

    def __init__(self, status: int):
        super().__init__(status)
        self.status = status


class Formatter(argparse.HelpFormatter):
    def add_usage(self, usage, actions, groups, prefix=None):
        super().add_usage(usage, actions, groups, _('Usage: ') if prefix is None else prefix)


class Parser(argparse.ArgumentParser):
    """argparse's parser with Tureen's words, which ends by raising `Stop` and not by exiting the process."""

    def __init__(self, *args, output: Optional[Output] = None, **named):
        named['add_help'] = False  # its own, in Tureen's words
        named.setdefault('formatter_class', Formatter)
        super().__init__(*args, **named)
        self.output = output
        self._positionals.title = _('Arguments')
        self._optionals.title = _('Options')
        self.add_argument('-h', '--help', action='help', default=argparse.SUPPRESS, help=_('Show this help and exit'))

    def error(self, message):
        self.print_usage(self._output().err)
        self._output().say(message)
        raise Stop(statuses.USAGE)

    def exit(self, status=0, message=None):
        if message:
            self._output().err.write(message)
        raise Stop(status)

    def _output(self) -> Output:
        return self.output or Output()


def parser(version: str, output: Optional[Output] = None) -> Parser:
    """The parser of every command in `names.COMMANDS`."""
    made = Parser(prog=PROGRAM, output=output,
                  description=_('Tureen from a terminal or a script. With no arguments, tureen opens its window.'),
                  epilog=_('Run tureen COMMAND --help for what a command takes.'))
    made.add_argument('--version', action='version', version=f'{PROGRAM} {version}', help=_('Show the version and exit'))
    commands = made.add_subparsers(title=_('Commands'), metavar=_('COMMAND'), parser_class=Parser)
    for name in names.COMMANDS:
        importlib.import_module(f'{__package__}.{name}').add(commands)
    made.set_defaults(run=None, parser=made)
    return made


def main(argv: Sequence[str], version: str, launcher: Optional[str] = None, **options) -> int:
    """Run the command in `argv` (the arguments after the program's name); its exit status. `launcher` is the
    launcher the build installed, which starts the daemon (`attach.LAUNCHER`); `options` go to
    `engine.client.attached` when the command reaches the daemon (tests name their folders and daemon)."""
    output = Output()
    try:
        return _main(list(argv), version, output, launcher, options)
    except BrokenPipeError:
        # Standard output closed early (`| head`): nothing more is said.
        return statuses.FAILED
    finally:
        try:
            output.flush()
        except BrokenPipeError:
            pass


def _main(argv: list, version: str, output: Output, launcher: Optional[str], options: dict) -> int:
    first = argv[0] if argv else None
    if first is None:
        parser(version, output).print_help(output.err)
        return statuses.USAGE
    if first not in names.COMMANDS and (first == '-' or not first.startswith('-')):
        if names.looks_like_command(first):
            output.say(_('There is no command “{0}”. Run tureen --help for the commands there are.').format(first))
        else:
            output.say(_('A question needs a command first: tureen chat followed by the question.'))
        return statuses.USAGE
    made = parser(version, output)
    try:
        arguments = made.parse_args(argv)
    except Stop as stop:
        return stop.status
    if arguments.run is None:
        arguments.parser.print_help(output.err)
        return statuses.USAGE
    from .service import Failed, Service
    service = Service(version, output, options, launcher)
    try:
        return arguments.run(arguments, service)
    except Failed as failed:
        return failed.status
    finally:
        service.close()
