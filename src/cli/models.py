"""`tureen models [--kind chat|decision|image|embedding] [--host NAME] [--query WORDS] [--limit N]`: a run of kind
`tool` of `list_models` (`approver.run`; a call of the read class, which the person typed, so it is not asked about),
`--host`, `--query` and `--limit` its arguments. The tool lists only the models a command's run may use (the `cli`
profile's allowed models), so this does too: printed as a table, a row a model, grouped by host, with whether its host
is paid, the roles bound to it and what it takes. Where the tool lists fewer than met the call, standard error says
how many of how many and how to narrow the list; where it gave each host's count in place of its models (too many to
list, and no `--limit`), the counts too, as a small table. A host that did not answer is said on standard error. With
`--json`, the run's events. A specifically named ChatGPT host uses private discovery instead (the tool never sees
one). Its JSON is the structured list itself, or one RUN_ERROR.

`--kind embedding` is no run: the tool lists no embedding models, and a collection, not a run, uses one. It makes plain
Read calls (`embedding_models`): `hosts/list`, then `models/list` of kind `embedding` for each host whose type can
embed, as `collections create` checks a host, so the daemon asks each such host, as `hosts test` does. Every model a
host lists is printed (no profile's allowed models apply to a collection's model): its host, its name, which
`collections create --model` takes as printed, and whether its host is paid; roles and what a model takes are left
out. With `--json`, one object, `{hosts: [{id, name, paid, models}], unavailable: [name]}`, each host's `models` as
`models/list` gives them. The options of a run, and the tool's `--host`, `--query` and `--limit`, mean nothing here,
and are bad arguments with it, said in words."""
from gettext import gettext as _

from . import options, statuses

KINDS = ('chat', 'decision', 'image', 'embedding')
EMBEDDING = 'embedding'
# The options of a run, by their flag and as `options.read` would find them given.
RUN_ONLY = (('--trace', lambda arguments: arguments.trace), ('--no-stream', lambda arguments: not arguments.stream),
            ('--yes', lambda arguments: bool(arguments.yes)), ('--ask-window', lambda arguments: arguments.ask_window),
            ('--save', lambda arguments: arguments.save),
            ('--no-log', lambda arguments: arguments.no_log))
# The tool's own options, as `list_models` takes them, and the most `--limit` may be (`tureen.LIMIT_MOST`).
TOOL_ONLY = (('--host', lambda arguments: arguments.host is not None),
             ('--query', lambda arguments: arguments.query is not None),
             ('--limit', lambda arguments: arguments.limit is not None))
LIMIT_MOST = 500


def add(commands):
    models = commands.add_parser('models', help=_('List the models a command may use, by host'),
                                 description=_('List the models of one kind that Tureen’s commands may use, grouped '
                                               'by host. Only the models allowed for commands are listed. Where there '
                                               'are too many to list, each host’s count and the models bound to roles '
                                               'are printed: --host and --query narrow the list, --limit lists its '
                                               'first models. Embedding models, which a collection uses, are listed '
                                               'from each host that can embed, with no run: --json then prints one '
                                               'JSON object.'))
    models.add_argument('--kind', choices=KINDS, default='chat',
                        help=_('The kind of model: chat (without it), decision, image or embedding'))
    models.add_argument('--host', metavar=_('NAME'), help=_('Only the models of this host: its name, short name or id'))
    models.add_argument('--query', metavar=_('WORDS'),
                        help=_('Only the models whose name holds each of these words, case aside'))
    models.add_argument('--limit', type=int, metavar=_('N'),
                        help=_('The most models to list, from 1 to {0}').format(LIMIT_MOST))
    options.add(models)
    models.set_defaults(run=list_models)


def list_models(arguments, service) -> int:
    if arguments.kind == EMBEDDING:
        return embedding_models(arguments, service)
    if arguments.limit is not None and not 1 <= arguments.limit <= LIMIT_MOST:
        service.output.say(_('--limit is a number from 1 to {0}.').format(LIMIT_MOST))
        return statuses.USAGE
    chosen = options.read(arguments, service.output)
    if chosen is None:
        return statuses.USAGE
    from ..engine import records as rec
    from . import approver
    if arguments.host:
        from .hosts import find
        hosts = service.call(lambda engine: engine.list_hosts())['hosts']
        host, _wrong = find(hosts, arguments.host)
        if host and host['provider'] == 'chatgpt':
            return plan_models(arguments, service, host)
    given = {'kind': arguments.kind}
    for key in ('host', 'query', 'limit'):
        if getattr(arguments, key) is not None:
            given[key] = getattr(arguments, key)
    record = rec.request_record('tool', name='list_models', arguments=given, yes=list(chosen.yes) or None)
    return approver.run(service, record, [rec.text_part('list_models')], chosen,
                        answer=lambda result: table(result, service.output, counts=arguments.limit is None))


def plan_models(arguments, service, host) -> int:
    from . import chatgpt
    from .service import Failed
    from ..engine import events as ev
    found = []
    if arguments.kind == 'chat':
        try:
            listed = chatgpt.discover(service, host, 'list')
        except Failed as failure:
            if arguments.json:
                code = 'limit' if failure.status == statuses.LIMIT else 'refused'
                service.output.json(ev.run_error(_('Error occurred.'), code))
            return failure.status
        roles = service.call(lambda engine: engine.list_roles({'profile': 'cli'}))['roles']
        query = (arguments.query or '').casefold().split()
        for model in listed['models']:
            name = model['name']
            if all(word in name.casefold() for word in query):
                bound = [role['name'] for role in roles if (role.get('applies') or {}).get('hostId') == host['id']
                         and role['applies']['model'] == name]
                found.append(dict(model, roles=bound, tools=listed['capabilities'][name].get('tools'),
                                  vision='vision' in listed['details'][name].get('capabilities', [])))
    shown = found[:arguments.limit]
    group = dict(host=host['name'], hostId=host['id'], paid=True, count=len(found), models=shown)
    result = dict(kind=arguments.kind, count=len(found), listed=len(shown), hosts=[group])
    if arguments.json:
        service.output.json(result)
    else:
        service.output.put(table({'structured': result}, service.output, counts=False))
    return statuses.OK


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


def table(result, output, counts=True) -> str:
    """The text printed for the tool's result (`{kind, count, listed, hosts: [{host, paid, count, models}]}`): the
    models as a table (`Output.table_lines`), each host's together, its name only on its first row on a terminal; what
    did not answer, and that there are none, said on standard error. Where fewer are listed than met the call, how
    many of how many and how to narrow it, said on standard error; with `counts` (no `--limit` was given, so the tool
    gave each host's count in place of its models), each host's count before it, as a small table."""
    structured = (result.get('structured') if isinstance(result, dict) else None) or {}
    hosts = [host for host in structured.get('hosts') or [] if isinstance(host, dict)]
    unavailable = [str(name) for name in structured.get('unavailable') or []]
    if unavailable:
        output.say(_('These hosts did not answer: {0}').format(', '.join(unavailable)))
    count, listed = structured.get('count') or 0, structured.get('listed') or 0
    if not count:
        output.say(_('No model of this kind may be used, or no host listed one.'))
        return ''
    rows, terminal = [], output.terminal
    for host in hosts:
        for number, model in enumerate(model for model in host.get('models') or [] if isinstance(model, dict)):
            rows.append(['' if number and terminal else host.get('host'), model.get('name'),
                         _('Yes') if host.get('paid') else _('No'), ', '.join(map(str, model.get('roles') or [])),
                         takes(model)])
    if listed < count:
        if counts:
            lines = output.table_lines([_('Host'), _('Models')],
                                       [[host.get('host'), str(host.get('count'))] for host in hosts])
            output.tell(''.join(line + '\n' for line in lines))
        output.say(_('{0} of {1} models are listed. To list a part, give --host or --query; --limit lists the first '
                     'of them.').format(listed, count))
    if not rows:
        return ''
    lines = output.table_lines([_('Host'), _('Model'), _('Paid'), _('Roles'), _('Takes')], rows)
    return '\n'.join(lines) + '\n'


def embedding_models(arguments, service) -> int:
    """`models --kind embedding`: see the module."""
    from ..engine.connection import ConnectionClosed
    from ..engine.errors import EngineError
    output = service.output
    for flag, given in (*RUN_ONLY, *TOOL_ONLY):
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
