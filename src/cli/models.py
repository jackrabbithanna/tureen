"""`tureen models [--kind chat|decision|image]`: a run of kind `tool` of `list_models` (`approver.run`; a call of the
read class, which the person typed, so it is not asked about). The tool lists only the models a command's run may
use (the `cli` profile's allowed models), so this does too: printed as a table, a row a model, grouped by host, with
whether its host is paid, the roles bound to it and what it takes. A host that did not answer is said on standard
error. With `--json`, the run's events."""
from gettext import gettext as _

from . import options, statuses

KINDS = ('chat', 'decision', 'image')


def add(commands):
    models = commands.add_parser('models', help=_('List the models a command may use, by host'),
                                 description=_('List the models of one kind that Tureen’s commands may use, grouped '
                                               'by host. Only the models allowed for commands are listed.'))
    models.add_argument('--kind', choices=KINDS, default='chat',
                        help=_('The kind of model: chat (without it), decision or image'))
    options.add(models)
    models.set_defaults(run=list_models)


def list_models(arguments, service) -> int:
    chosen = options.read(arguments, service.output)
    if chosen is None:
        return statuses.USAGE
    from ..engine import records as rec
    from . import approver
    record = rec.request_record('tool', name='list_models', arguments={'kind': arguments.kind},
                                yes=list(chosen.yes) or None)
    return approver.run(service, record, [rec.text_part('list_models')], chosen,
                        answer=lambda result: table(result, service.output))


def takes(model: dict) -> str:
    """What a model takes, in words: images, tools and JSON for a chat model; images and the kinds of question for a
    decision model."""
    said = []
    if model.get('vision') or model.get('images'):
        said.append(_('images'))
    if model.get('tools'):
        said.append(_('tools'))
    if model.get('structuredOutput'):
        said.append('JSON')
    said.extend(str(kind) for kind in model.get('questionTypes') or [])
    return ', '.join(said)


def table(result, output) -> str:
    """The text printed for the tool's result: the models as a table (`Output.table_lines`), each host's together,
    its name only on its first row on a terminal; what did not answer, and that there are none, said on standard
    error."""
    structured = (result.get('structured') if isinstance(result, dict) else None) or {}
    models = [model for model in structured.get('models') or [] if isinstance(model, dict)]
    unavailable = [str(name) for name in structured.get('unavailable') or []]
    if unavailable:
        output.say(_('These hosts did not answer: {0}').format(', '.join(unavailable)))
    if not models:
        output.say(_('No model of this kind may be used, or no host listed one.'))
        return ''
    order: dict = {}
    for model in models:
        order.setdefault(model.get('hostId'), []).append(model)
    rows, terminal = [], output.terminal
    for group in order.values():
        for number, model in enumerate(group):
            rows.append(['' if number and terminal else model.get('host'), model.get('name'),
                         _('Yes') if model.get('paid') else _('No'), ', '.join(map(str, model.get('roles') or [])),
                         takes(model)])
    lines = output.table_lines([_('Host'), _('Model'), _('Paid'), _('Roles'), _('Takes')], rows)
    return '\n'.join(lines) + '\n'
