"""`tureen models [--kind chat|decision|image|embedding]`: a run of kind `tool` of `list_models` (`approver.run`; a
call of the read class, which the person typed, so it is not asked about). The tool lists only the models a command's
run may use (the `cli` profile's allowed models), so this does too: printed as a table, a row a model, grouped by host,
with whether its host is paid, the roles bound to it and what it takes. A host that did not answer is said on standard
error. With `--json`, the run's events.

`--kind embedding` is no run: the tool lists no embedding models, and a collection, not a run, uses one. It makes plain
Read calls (`embedding_models`): `hosts/list`, then `models/list` of kind `embedding` for each host whose type can
embed, as `collections create` checks a host, so the daemon asks each such host, as `hosts test` does. Every model a
host lists is printed (no profile's allowed models apply to a collection's model): its host, its name, which
`collections create --model` takes as printed, and whether its host is paid; roles and what a model takes are left
out. With `--json`, one object, `{hosts: [{id, name, paid, models}], unavailable: [name]}`, each host's `models` as
`models/list` gives them. The options of a run mean nothing here, and are bad arguments with it, said in words."""
from gettext import gettext as _

from . import options, statuses

KINDS = ('chat', 'decision', 'image', 'embedding')
EMBEDDING = 'embedding'
# The options of a run, by their flag and as `options.read` would find them given.
RUN_ONLY = (('--trace', lambda arguments: arguments.trace), ('--no-stream', lambda arguments: not arguments.stream),
            ('--yes', lambda arguments: bool(arguments.yes)), ('--ask-window', lambda arguments: arguments.ask_window),
            ('--save', lambda arguments: arguments.save),
            ('--no-log', lambda arguments: arguments.no_log))


def add(commands):
    models = commands.add_parser('models', help=_('List the models a command may use, by host'),
                                 description=_('List the models of one kind that Tureen’s commands may use, grouped '
                                               'by host. Only the models allowed for commands are listed. Embedding '
                                               'models, which a collection uses, are listed from each host that can '
                                               'embed, with no run: --json then prints one JSON object.'))
    models.add_argument('--kind', choices=KINDS, default='chat',
                        help=_('The kind of model: chat (without it), decision, image or embedding'))
    options.add(models)
    models.set_defaults(run=list_models)


def list_models(arguments, service) -> int:
    if arguments.kind == EMBEDDING:
        return embedding_models(arguments, service)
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


def embedding_models(arguments, service) -> int:
    """`models --kind embedding`: see the module."""
    from ..engine.connection import ConnectionClosed
    from ..engine.errors import EngineError
    output = service.output
    for flag, given in RUN_ONLY:
        if given(arguments):
            output.say(_('{0} does not apply to --kind embedding, which starts no run.').format(flag))
            return statuses.USAGE
    known = service.call(lambda engine: engine.list_hosts())
    kinds = {kind.get('provider'): kind.get('capabilities') or {} for kind in known.get('types') or []}
    listed, unavailable = [], []
    for host in known.get('hosts') or []:
        if not kinds.get(host.get('provider'), {}).get('embeddings'):
            continue
        try:
            found = service.engine().list_models({'hostId': host['id'], 'kind': EMBEDDING})
        except ConnectionClosed as error:
            raise service.failure(error) from error
        except (EngineError, TimeoutError):  # the host did not answer, or answered with an error
            unavailable.append(str(host.get('name')))
            continue
        models = [model for model in found.get('models') or [] if isinstance(model, dict) and model.get('name')]
        listed.append({'id': host.get('id'), 'name': host.get('name'), 'paid': bool(host.get('paid')),
                       'models': models})
    if arguments.json:
        output.json({'hosts': listed, 'unavailable': unavailable})
        return statuses.OK
    if unavailable:
        output.say(_('These hosts did not answer: {0}').format(', '.join(unavailable)))
    rows, terminal = [], output.terminal
    for host in listed:
        for number, model in enumerate(host['models']):
            rows.append(['' if number and terminal else host['name'], model['name'],
                         _('Yes') if host['paid'] else _('No')])
    if rows:
        output.table([_('Host'), _('Model'), _('Paid')], rows)
    else:
        output.say(_('No host that can embed documents listed an embedding model.'))
    return statuses.OK
