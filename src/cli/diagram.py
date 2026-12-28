"""`tureen diagram [FILE] [-o PATH] [--dark] [--check]`: a Mermaid source drawn, by the call `diagrams/draw` (step 20,
WP-400). The daemon draws, in the process it keeps for that; a Read call, so a command Tureen's agent started may make it.

**The source** is a file's or standard input's (`-`, or no FILE where standard input is no terminal): UTF-8, at most
`diagrams.settings.SOURCE_LIMIT` characters, no more than that much read, and refused here where it is longer.

**What it gives:** the diagram's text form on standard output; with `-o`, a picture file in its place, SVG or PNG by the
name's ending, which `diagrams.files.made` makes as it does the agent's tool's and the window's, written as `tureen image`
writes its own (`files.write`: a file that is there is never replaced, a name that is taken gets a number), its path
printed; with `--check`, nothing, for a script. With `--json` the call's answer as one JSON object, without the SVG, which
`-o` writes: a faulty diagram's too.

**A faulty diagram** is said on standard error as a compiler says it, so that an editor finds the place:
`FILE:LINE:COLUMN: message` with no `tureen:` before it, the hint on the next line, both in English as everywhere; the
command ends with `statuses.FAILED`. That status is a faulty diagram's, and a picture's that could not be written: with
`--check`, whatever else goes wrong has another. A diagram past a limit or its time is `LIMIT`; none drawn on this
installation, or by a daemon that did not answer, is `NO_SERVICE`."""
import sys
from gettext import gettext as _
from typing import Any, Optional

from . import files, statuses

# The name a source of standard input has where a fault is said, as compilers have it.
STDIN = '<stdin>'
# The endings of a picture's name, and its media type.
ENDINGS = {'.svg': ('svg', 'image/svg+xml'), '.png': ('png', 'image/png')}
# The reasons `diagrams/draw` gives that are the diagram's own fault, and those of a limit.
FAULTY = ('syntax', 'unsupported')
LIMITED = ('limit', 'timeout')


def add(commands):
    diagram = commands.add_parser('diagram', help=_('Draw a Mermaid diagram as text or as a picture'),
                                  description=_('Draw a Mermaid diagram and print it in characters, or write it to an '
                                                'SVG or PNG file. A faulty diagram is said with its line. No model is '
                                                'asked, and nothing is fetched from the web.'))
    diagram.add_argument('file', nargs='?', metavar=_('FILE'),
                         help=_('The file with the Mermaid text, without a Markdown fence. With - or without it, '
                                'standard input'))
    does = diagram.add_mutually_exclusive_group()
    files.add_output(does, _('Write a picture to this new file, SVG or PNG by the ending of its name, .svg or .png'))
    does.add_argument('--check', action='store_true',
                      help=_('Only check the diagram, and print nothing where it can be drawn'))
    diagram.add_argument('--dark', action='store_true', help=_('Draw the picture in the dark colours'))
    diagram.add_argument('--json', action='store_true', help=_('Print the call’s result as JSON, without the picture'))
    diagram.set_defaults(run=draw)


def _read(given: Optional[str], output) -> tuple:
    """(the source, None), or (None, the status) once what is wrong has been said."""
    from ..diagrams.settings import SOURCE_LIMIT
    most = 4 * SOURCE_LIMIT + 3  # a character has four bytes at most, and a byte order mark three
    if given is not None and given != '-':
        found = files.read(given, output, most, whole=False)
        if found is None:
            return None, statuses.USAGE
        data = found.data
    else:
        stream: Any = sys.stdin
        try:
            if stream is None or given is None and stream.isatty():
                output.say(_('Give a diagram: a file, or its text on standard input.'))
                return None, statuses.USAGE
            data = getattr(stream, 'buffer', stream).read(most + 1)
        except (OSError, ValueError) as error:
            output.say(_('Standard input could not be read: {0}').format(getattr(error, 'strerror', None) or error))
            return None, statuses.USAGE
    try:
        source = data.decode('utf-8-sig') if len(data) <= most else None
    except UnicodeDecodeError as error:
        output.say(_('Standard input is not UTF-8 text: {0}').format(error) if given in (None, '-') else
                   _('{0} is not UTF-8 text: {1}').format(given, error))
        return None, statuses.USAGE
    if source is None or len(source) > SOURCE_LIMIT:
        output.say(_('The diagram has more than {0} characters, the most Tureen draws.').format(SOURCE_LIMIT))
        return None, statuses.LIMIT
    return source, None


def fault_lines(name: str, error: dict) -> str:
    """What is wrong with a diagram, as a compiler says it: `name:line:column: message`, and the hint on a line of its own."""
    from .output import INDENT, flat, visible_line
    place = [visible_line(name), *(str(error[key]) for key in ('line', 'column') if key in error)]
    lines = [f'{":".join(place)}: {visible_line(flat(error["message"]))}']
    if error.get('hint'):
        lines.append(INDENT + visible_line(flat(error['hint'])))
    return '\n'.join(lines) + '\n'


def draw(arguments, service) -> int:
    from .service import Failed
    output = service.output
    target = ending = None
    if arguments.to is not None:
        target = files.target(arguments.to, output)
        if target is None:
            return statuses.USAGE
        ending = next((each for each in ENDINGS if (target.name or '').lower().endswith(each)), None)
        if ending is None:
            output.say(_('-o needs a file whose name ends in .svg or .png, not {0}.').format(arguments.to))
            return statuses.USAGE
    source, status = _read(arguments.file, output)
    if source is None:
        return status
    scheme = 'dark' if arguments.dark else 'light'
    params = {'source': source, 'scheme': scheme, **({'check': True} if arguments.check else {})}
    try:
        found = service.call(lambda engine: engine.draw_diagram(params))
    except Failed as failed:
        # No answer: `FAILED` is a faulty diagram's.
        raise Failed(statuses.NO_SERVICE if failed.status == statuses.FAILED else failed.status) from failed
    if arguments.json:
        output.json({key: value for key, value in found.items() if key != 'svg'})
    error = found.get('error')
    if error is not None:
        if error['reason'] in FAULTY:
            output.tell(fault_lines(arguments.file if arguments.file not in (None, '-') else STDIN, error))
            return statuses.FAILED
        output.say(_('The diagram could not be drawn. {0}').format(error['message']))
        return statuses.LIMIT if error['reason'] in LIMITED else statuses.NO_SERVICE
    if target is not None and ending is not None:
        return _write(found, target, ending, scheme, arguments.json, output)
    if arguments.check or arguments.json:
        return statuses.OK
    if 'text' in found:
        output.answer(found['text'])
    else:
        output.say(_('This diagram has no text form.'))
    return statuses.OK


def _write(found: dict, target: files.Target, ending: str, scheme: str, json: bool, output) -> int:
    from ..diagrams import files as pictures
    from ..diagrams.raster import Unavailable
    kind, media_type = ENDINGS[ending]
    try:
        with files.interruptible():
            path, _number = files.write(target, pictures.made(found, kind, scheme).data, media_type, '', '')
    except files.Interrupted as stopped:
        output.say(_('Stopped before every file was written.'))
        return 128 + stopped.number
    except Unavailable as error:
        output.say(_('The diagram could not be drawn. {0}').format(error))
        return statuses.NO_SERVICE
    except Exception as error:
        output.say(_('A file could not be written: {0}').format(getattr(error, 'strerror', None) or error))
        return statuses.FAILED
    if json:
        output.say(_('Written: {0}').format(path))
    else:
        output.answer(path)
    return statuses.OK
