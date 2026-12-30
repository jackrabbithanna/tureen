"""`tureen COMMAND …`: the parser and the start of every command. The launcher calls `main` before anything loads
`gi`; a command reaches the daemon through `service`, which is imported only when a command runs.

A command is a module of this package named in `names.COMMANDS`, with `add(commands)`: it adds its parser to
`commands` (the subparsers' action), and sets `run` on each parser that does something, as `run(arguments,
service)`, which returns the exit status; `service.call(make)` reaches the daemon, and when it cannot, says why and
raises `service.Failed`, which ends the command with its status. A parser that only groups others (`tureen tools`)
sets `run` to None and `parser` to itself, and prints its help on standard error, with the status for bad
arguments. The hidden `tureen complete` (`names.COMPLETE`) goes to `complete` before the parser is built.

Every word the parser prints is translated: the usage line, the headings, every option's help. Only the messages
`argparse` itself composes for arguments it cannot read (an unknown option, a missing argument, a choice it does not
know) are its own, in English: their wording differs from one release of Python to the next.

Whatever ends a command, it ends with words and a status and never with a traceback: a failure nothing caught is
said in one line, its class and message, with the status for a failure (the traceback only with `TUREEN_DEBUG` set);
Ctrl+C where no run is followed ends with 130. The streams write a character they cannot hold as an escape
(`output.prepare`), and what the modules log is dropped, or said with `TUREEN_DEBUG` (`_log_to`)."""
import argparse
import importlib
import os
import sys
from gettext import gettext as _
from typing import Optional, Sequence

from . import names, statuses
from .output import PROGRAM, Output, prepare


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
        if getattr(sys.exc_info()[1], 'argument_name', None) == '--project':  # it got no name, or one that reads as an option
            self._output().say(_('A name that begins with a dash is given with an equals sign: {0}').format('--project=-x'))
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
                  description=' '.join((_('Tureen from a terminal or a script. With no arguments, tureen opens its '
                                          'window.'),
                                        _('tureen quick-ask opens quick ask alone: a small window to ask a model a '
                                          'question.'))),
                  epilog=_('Run tureen COMMAND --help for what a command takes.'))
    made.add_argument('--version', action='version', version=f'{PROGRAM} {version}', help=_('Show the version and exit'))
    commands = made.add_subparsers(title=_('Commands'), metavar=_('COMMAND'), parser_class=Parser)
    for name in names.COMMANDS:
        importlib.import_module(f'{__package__}.{name}').add(commands)
    made.set_defaults(run=None, parser=made)
    return made


def main(argv: Sequence[str], version: str, launcher: Optional[str] = None, build: Optional[str] = None,
         **options) -> int:
    """Run the command in `argv` (the arguments after the program's name); its exit status. `launcher` is the
    launcher the build installed, which starts the daemon (`attach.LAUNCHER`), `build` that build's stamp
    (`attach.BUILD`); `options` go to
    `engine.client.attached` when the command reaches the daemon (tests name their folders and daemon)."""
    for stream in (sys.stdout, sys.stderr):
        prepare(stream)  # a character the terminal cannot show is written as an escape, never a failure
    output = Output()
    try:
        return _main(list(argv), version, output, launcher, build, options)
    except BrokenPipeError:
        # Standard output closed early (`| head`): nothing more is said.
        return statuses.FAILED
    except KeyboardInterrupt:
        return statuses.INTERRUPTED  # Ctrl+C where no run was being followed: nothing was under way
    except Exception as error:  # the last resort: words, and never a traceback unless asked for
        try:
            output.unexpected(error)
        except (OSError, ValueError):
            pass
        return statuses.FAILED
    finally:
        try:
            output.flush()
        except (OSError, ValueError):
            pass


def _main(argv: list, version: str, output: Output, launcher: Optional[str], build: Optional[str],
          options: dict) -> int:
    first = argv[0] if argv else None
    if first == names.COMPLETE:
        from . import complete  # before the parser, whose commands it does not need
        return complete.main(argv[1:], version, options)
    if first is None:
        parser(version, output).print_help(output.err)
        return statuses.USAGE
    if first == names.QUICK_ASK:
        # Alone, the window's (`names.branch`); with anything after it, refused here and sent nowhere.
        output.say(_('tureen quick-ask takes no arguments.'))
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
    service = Service(version, output, options, launcher, build)
    logs = _log_to(output)
    try:
        return arguments.run(arguments, service)
    except Failed as failed:
        return failed.status
    finally:
        try:
            service.close()
        finally:
            logs()


def _log_to(output: Output):
    """What the modules a command runs log (the reader's warnings): dropped, as the command says in its own words
    what went wrong; with `TUREEN_DEBUG` set in the environment, every line from WARNING up said on standard error,
    cleaned like the rest. Gives the function that undoes it."""
    import logging

    class Said(logging.Handler):
        def emit(self, record):
            try:
                output.say(f'{record.levelname.lower()}: {record.name}: {record.getMessage()}')
            except Exception:
                pass

    made = Said(logging.WARNING) if os.environ.get('TUREEN_DEBUG') else logging.NullHandler()
    root = logging.getLogger()
    root.addHandler(made)
    return lambda: root.removeHandler(made)
