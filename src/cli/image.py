"""`tureen image PROMPT [-o PATH]`: a run of kind `tool` of `generate_image` (`approver.run`; the call the person typed,
so it is not asked about, on a paid host too). Each image is written to a file (`files.write_results`) and its path
printed on standard output, a line each; with `--json`, the run's events, and each path on standard error. What the
model wrote beside its images is said on standard error.

Where the files go is checked before anything is sent (`files.target`): `-o` names a file or a folder; without it,
the current folder when standard output is a terminal, and otherwise the command asks for `-o`. The model is chosen
as `decide`'s is: with no option, the tool's own role, `illustrator`; with `--project`, the project's model for images
(`in_project`)."""
from gettext import gettext as _

from . import files, in_project, model_options, options, statuses

# The pattern of a file's name when `-o` names none: `tureen-image-<date>-<time>.png`.
PREFIX = 'tureen-image'


def add(commands):
    image = commands.add_parser('image', help=_('Make images from a prompt and write them to files'),
                                description=_('Ask an image model for images from a prompt, write each to a file and '
                                              'print its path. A file that is there already is never replaced: a '
                                              'name that is taken gets a number.'))
    image.add_argument('prompt', metavar=_('PROMPT'), help=_('What the image shows'))
    files.add_output(image, _('A file or a folder to write to. Without it, the current folder, when standard output '
                              'is a terminal'))
    image.add_argument('--count', type=int, metavar=_('N'), help=_('How many images to ask for, from 1 to 4'))
    model_options.add(image)
    in_project.add(image)
    options.add(image)
    image.set_defaults(run=make_image)


def make_image(arguments, service) -> int:
    output = service.output
    chosen = options.read(arguments, output)
    if chosen is None:
        return statuses.USAGE
    target = files.target(arguments.to, output)
    if target is None:
        return statuses.USAGE
    place, project = in_project.read(arguments, service), None
    model = model_options.read(arguments, service, default=False)
    if model is None:
        return statuses.USAGE
    if place is not None:
        given, project = in_project.taken(service, place, 'image', in_project.named_model(arguments))
        if given.model is not None:
            model = model_options.Chosen(given.model.host_id, given.model.model, host_id=True)
    from ..engine import records as rec
    from . import approver
    given = {'prompt': arguments.prompt, **model.arguments()}
    if arguments.count is not None:
        given['count'] = arguments.count
    record = rec.request_record('tool', name='generate_image', arguments=given, yes=list(chosen.yes) or None)
    kept: list = []
    status = approver.run(service, record, [rec.text_part('generate_image')], chosen,
                          answer=lambda result: said(result, output), result=kept.append, project=project)
    if status != statuses.OK or not kept:
        return status
    return files.write_results(service, kept[0], target, PREFIX, chosen.json)


def said(result, output) -> str:
    """What the model wrote beside its images, said on standard error; standard output is for the files' paths."""
    structured = (result.get('structured') if isinstance(result, dict) else None) or {}
    if isinstance(structured.get('text'), str) and structured['text'].strip():
        output.say(structured['text'])
    return ''
