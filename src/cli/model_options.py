"""The options that choose a model, defined once for every command that asks one (`decide`, `image`, `chat`):
`--host NAME --model NAME`, or `--role NAME`. `add(parser)` adds them; `read(arguments, service)` checks them and
gives them as `Chosen`, or None once what is wrong has been said (the command then ends with the status for bad
arguments). Light: the parser is built for `--version` and `--help` too, and this module imports nothing of the
engine.

**The command resolves nothing it can leave to the daemon.** A host is passed on as it was typed: the tools that ask
a model (`generate_text`, `decide`, `generate_image`) take `model: {host, name}` and find the host by its id, else its
name (case aside), else its short name; and they take `role`, and use the binding the run may use. An unknown host,
a role with no binding and a model not allowed are the run's error or refusal, in the tool's words.

**With neither,** the tool's own role for a command that reads them with `default=False` (`decide`, `image`);
otherwise the default model: the setting `default_model` (for the `cli` profile, `settings/get`) on the
default host (`hosts/list`'s `isDefault`), given by the host's id. `--model` alone is that model on the default host.
With no default host, or no default model, the command says how to name one, and asks nothing.

`Chosen.arguments()` is what a tool's arguments take: `{'model': {'host': …, 'name': …}}` or `{'role': …}`. A chat's
request names its `target` by the host's id, which a host as typed is not: `Chosen.target(service)` asks the daemon
(`models/resolve`, the tools' own lookup) for a host as typed and for a role, and takes the default host's id as it
is. An option given empty is bad arguments, in the command's words."""
from gettext import gettext as _
from typing import NamedTuple, Optional

# The setting that names the default model, on the default host (`settings_registry.DEFAULT_MODEL`).
DEFAULT_MODEL = 'default_model'
# The profile a command's run starts from, whose value of the setting is the command's.
PROFILE = 'cli'


class Chosen(NamedTuple):
    """The model a command asks: `host` and `model`, or `role`. `host` is as typed (an id, a name or a short name),
    or the default host's id; `host_id` is true when it is known to be an id (the default host's)."""
    host: Optional[str] = None
    model: Optional[str] = None
    role: Optional[str] = None
    host_id: bool = False

    def arguments(self) -> dict:
        """The tool's arguments that name the model: `model` (`{host, name}`) or `role`; none when nothing was
        chosen (`read` with `default=False`), and the tool uses its own role."""
        if self.role is not None:
            return {'role': self.role}
        if self.model is None:
            return {}
        return {'model': {'host': self.host, 'name': self.model}}

    def target(self, service) -> dict:
        """A chat's `target`, `{hostId, model}`: the default host's id as it is, else as the daemon finds the host as
        typed, or the role's binding in the settings table (`models/resolve`, which the tools' lookup answers),
        whether or not its model may be used: the run's policy says that, with its code. An unknown host or role,
        or a role with no binding, is said in the daemon's words and raises `service.Failed` with the status for bad
        arguments."""
        if self.host_id and self.model is not None:
            return {'hostId': self.host, 'model': self.model}
        params = {'role': self.role} if self.role is not None else {'model': {'host': self.host, 'name': self.model}}
        found = service.call(lambda engine: engine.resolve_model(params))
        return {'hostId': found['hostId'], 'model': found['model']}


def add(parser):
    """Add `--host`, `--model` and `--role` to a command's parser."""
    parser.add_argument('--host', metavar=_('NAME'),
                        help=_('The model’s host, by its name or its short name, as tureen hosts list gives them'))
    parser.add_argument('--model', metavar=_('NAME'),
                        help=_('The model, as tureen models lists it; without --host, on the default host'))
    parser.add_argument('--role', metavar=_('NAME'),
                        help=_('A role whose bound model to use, such as writer or judge, in place of --host and '
                               '--model'))


def read(arguments, service, default: bool = True) -> Optional[Chosen]:
    """The model the options choose (see the module); None once what is wrong has been said. Only the default is
    asked of the daemon (`service.call`, which raises `service.Failed` when it cannot answer). With `default` false
    and no option given, nothing is chosen (`Chosen()`, whose `arguments` are none): the tool uses its own role
    (`decide`'s judge, `generate_image`'s illustrator) and its binding, and nothing is asked of the daemon."""
    output = service.output
    host, model, role = arguments.host, arguments.model, arguments.role
    for flag, given in (('--host', host), ('--model', model), ('--role', role)):
        if given is not None and not given.strip():
            output.say(_('{0} cannot be empty.').format(flag))
            return None
    if not default and host is None and model is None and role is None:
        return Chosen()
    if role is not None:
        if host is not None or model is not None:
            output.say(_('--role cannot be given with --host or --model.'))
            return None
        return Chosen(role=role)
    if host is not None:
        if model is None:
            output.say(_('--host needs --model: the model to use on that host.'))
            return None
        return Chosen(host, model)
    default_host = next((found for found in service.call(lambda engine: engine.list_hosts()).get('hosts', [])
                            if found.get('isDefault')), None)
    if model is not None and default_host is None:
        output.say(_('There is no default host for --model alone. Name its host with --host, or make a host the '
                     'default in Tureen’s window.'))
        return None
    if model is None and default_host is not None:
        values = service.call(lambda engine: engine.get_settings({'keys': [DEFAULT_MODEL], 'profile': PROFILE}))
        model = ((values.get('values') or {}).get(DEFAULT_MODEL) or {}).get('value')
    if default_host is None or not isinstance(model, str) or not model:
        output.say(_('There is no default model. Name one with --host and --model, or a role with --role; tureen '
                     'models lists the models.'))
        return None
    return Chosen(default_host['id'], model, host_id=True)
