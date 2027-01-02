"""`--project NAME`, for `tureen chat`, `decide`, `image`, `run` and `recipe run` (step 23, WP-442): the project a command's new session
is made in, and what that session takes from it. Which project (`read`): its name, whatever its case, else its id. One there is none of
is bad arguments, said with the names that are near; an archived one is refused. A command Tureen's agent started, which may start nothing,
is refused there, before a folder, a question or a host (`marked`).

**Its defaults** (`taken`) are worked out by `project_giving.given`, which the window's tabs ask too, with the settings of a command
(the profile `cli`) as those no default asks the person less than. They are then laid on the request as a new tab in the project sends them:

- `chat`: the project's model for chats, and its instructions as the system prompt, as they stand in a new chat's own field. `--system` is
  put in their place.
- `decide` and `image`: the project's model for decisions, or for images, named in the call.
- `run`: its default agent as a saved agent is laid (`laid`, of `agent.laying`), its instructions as a part of their own beside the
  agent's (`projectInstructions`, `kept`), and its folders (`folders_of`).
- `recipe run`: nothing, as a recipe's tab takes none.

**What the command names itself wins**: a model, over the default one; `--agent`, over the default agent with all of its settings; `--folder`,
over the main folder, the project's further ones staying.

**A command never passes to another model by itself.** A default model that is not there, for the session or a role of its agent, is refused
before anything is sent (`usable`). One whose host now leads to a far or a paid place is refused before any host is asked anything (`judged`),
by the rule the engine has, which judges again as the message comes: what the default kept of its models goes with it (`Taken.led`, the
part `projectModels`). Either refusal is said by `models_refused`. The command sends no yes."""
import os
from gettext import gettext as _
from typing import Any, List, NamedTuple, Optional

from .. import flatpak
from . import folders, model_options, statuses

# The most names that are said to be near one that no project has.
NEAR = 5


class Taken(NamedTuple):
    """What a message says of the project its session is made in: its `id`, and what its defaults kept of the models the session uses
    (`led`, the part `projectModels`), None for none."""
    id: str
    led: Optional[dict] = None


def add(parser, words: Optional[str] = None) -> None:
    parser.add_argument('--project', metavar=_('NAME'),
                        help=words or _('The project the new session is made in, by its name, as tureen projects list gives it. What the command '
                               'names itself is used in place of the project’s defaults'))


def marked(project: dict) -> bool:
    """Whether this connection is a command's that Tureen's agent started: such a one alone is given no `description` of a project."""
    return 'description' not in project


def find(service, name: str, word: str, archived: bool = False) -> dict:
    """The project of this name, whatever its case, else of this id, as `projects/get` gives it. `service.Failed` once it is said that there is none, with the names near it, the
    `archived` ones' too where one of them will do. `word` is what the command calls it."""
    from ..hidden_text import visible_line
    from .service import Failed
    output = service.output
    if not name.strip():
        output.say(_('{0} cannot be empty.').format(word))
        raise Failed(statuses.USAGE)
    found = service.call(lambda engine: engine.get_project({'name': name})) or service.call(
        lambda engine: engine.get_project({'id': name}))
    if found is None:
        output.say(_('There is no project named {0}. tureen projects list gives the projects.').format(visible_line(name)))
        say_near(output, name, [project['name'] for project in service.call(lambda engine: engine.list_projects())['projects']
                                if archived or project['archivedAt'] is None])
        raise Failed(statuses.USAGE)
    return found


def read(arguments, service, starts: bool = True) -> Optional[dict]:
    """The project `--project` names, as `projects/get` gives it; None without it. `service.Failed` once what is wrong has been said,
    where the command `starts` a run too that it may not start (`marked`)."""
    from ..hidden_text import visible_line
    from .service import Failed, marked_words
    if arguments.project is None:
        return None
    output, found = service.output, find(service, arguments.project, '--project')
    if starts and marked(found):
        output.say(marked_words())
        raise Failed(statuses.REFUSED)
    if found['archivedAt'] is not None:
        output.say(_('The project {name} is archived. Make it active again first.').format(name=visible_line(found['name'])))
        raise Failed(statuses.REFUSED)
    return found


def say_near(output, given: str, names: List[str]) -> None:
    """Say which of `names` are near the one that was `given`; nothing where none is."""
    from ..hidden_text import visible_line
    close = near(given, names)
    if close:
        output.say(_('Near that name: {names}').format(names=', '.join(visible_line(each) for each in close)))


def near(given: str, names: List[str]) -> List[str]:
    """Those of `names` that hold every word of `given`, then those written much like it."""
    import difflib
    from ..tools import target
    folded = {name.casefold(): name for name in names}
    like = [folded[name] for name in difflib.get_close_matches(given.casefold(), list(folded), NEAR)]
    return list(dict.fromkeys([*target.near(given, names), *like]))[:NEAR]


def named_model(arguments) -> bool:
    """Whether the command names its model itself."""
    return any(given is not None for given in (arguments.host, arguments.model, arguments.role))


def taken(service, project: dict, kind: str, model: bool, agent: bool = False) -> tuple:
    """(what the project gives a session of this kind, as `project_giving.Given`; the `Taken` its message says), without what the command
    names itself: its `model`, its `agent`. What was left out is said; `service.Failed`, said, where a model leads elsewhere now, before any
    host is asked (`judged`), or is not there. With a `model` named, those of the default agent's roles are the default's still."""
    from .. import project_giving
    defaults = {name: value for name, value in project['defaults'].items() if name != 'agent' or not agent}
    given = service.call(lambda engine: project_giving.given(
        engine, {**project, 'defaults': defaults}, kind, model_options.PROFILE, model,
        lambda *found: judged(service, kind, *found)))
    usable(service, given, given.led)
    for words in project_giving.taken_words(given, None):
        service.output.say(words)
    return given, Taken(project['id'], given.led)


def judged(service, kind: str, led: Optional[dict], hosts: dict, types: dict, own: Optional[dict], roles: dict) -> None:
    """`service.Failed`, said, where a session of this kind would use a model its project's default did not mean: the default's `own` or one of
    its `roles`, by what it kept of them (`led`) and by the `hosts` as they are listed, with the engine's own look (`Asking.looks`). No host
    is asked anything."""
    if led is None:
        return
    from ..project_models import PART
    bound = {role['name']: role['binding'] for role in service.call(lambda engine: engine.list_roles())['roles']} if kind == 'agent' else {}
    looks = _listed(hosts, types, bound.get).looks(
        {PART: led, 'roles': roles}, {'kind': kind, **({'target': own} if own is not None else {})})
    _refused(service, looks, led['project'])


def judged_again(service, session_id: str, target: dict) -> None:
    """`service.Failed`, said, where a chat gone on with (`--continue`) would use its last model, `target`, and the engine would ask about it as the
    message comes (`sessions/get`'s `asks`). No host is asked anything."""
    session = service.call(lambda engine: engine.get_session({'contextId': session_id, 'asksOf': target})) or {}
    if session.get('asks'):
        from ..engine.errors import ProjectModelsError
        from .service import Failed, marked_words
        if any('was' not in item for item in session['asks']):  # this command was started by an agent, which is told no more
            service.output.say(marked_words())
            raise Failed(statuses.REFUSED)
        models_refused(service.output.say, ProjectModelsError('', {'project': None, 'models': session['asks']}), True)


def _listed(hosts: dict, types: dict, bound) -> Any:
    from ..engine.project_models import Asking
    from ..project_models import seen

    class Listed(Asking):
        """The engine's look, by what `hosts/list` gives: no provider's module is loaded in a command."""

        def facts(self, row: dict) -> dict:
            return seen({**row, 'hostname': row['url']}) or {}

        def type_name(self, provider: Any) -> str:
            return types.get(provider, str(provider))
    return Listed(hosts.get, lambda host_id: hosts[host_id]['paid'], bound)


def _refused(service, looks: list, project: Optional[str]) -> None:
    from ..engine.errors import ProjectModelsError
    from ..engine.project_models import check
    try:
        check(looks, [], project)
    except ProjectModelsError as error:
        models_refused(service.output.say, error)


def usable(service, given, led: Optional[dict]) -> None:
    """`service.Failed`, once it is said which, where a model the project's default means is not there: the session's own, a role's, or
    those a deleted agent had (`led`, what the default kept of them)."""
    from ..project_giving import host_words, line
    from .service import Failed
    said, ways = [], []
    if given.model_gone is not None:
        said.append(_('The project’s model {model} on {host} is gone.').format(model=given.model_gone[0], host=given.model_gone[1]))
        ways.append(name_model_words())
    for role, model, host in given.roles_gone:
        said.append(_('The project’s model for the role {role}, {model} on {host}, is gone.').format(role=role, model=model, host=host))
    if given.agent_gone is not None and led is not None:
        gone = {role for role, _model, _host in given.roles_gone}
        lost = [*([led['target']] if 'target' in led and given.model is None and given.model_gone is None and given.role_model is None
                  else ()), *(entry for role, entry in (led.get('roles') or {}).items() if role not in given.roles and role not in gone)]
        if lost:
            hosts = {host['id']: host for host in service.call(lambda engine: engine.list_hosts())['hosts']}
            for entry in lost:
                said.append(_('The project’s agent “{agent}” is gone, and with it its model {model} on {host}.').format(
                    agent=given.agent_gone, model=line(entry['model']), host=host_words(hosts.get(entry['hostId']), entry)))
    if len(said) > len(ways):
        ways.append(name_agent_words())
    if said:
        for words in (*said, *ways):
            service.output.say(words)
        raise Failed(statuses.REFUSED)


def name_model_words() -> str:
    return _('Name a model with --host and --model, or a role with --role, to go on.')


def name_agent_words() -> str:
    return _('Name an agent with --agent to go on, or change the project’s defaults in Tureen’s window.')


def models_refused(say, error, continued: bool = False) -> None:
    """Where the engine refused the message until the person says yes to a model whose host is another now (`error`), say what of
    it, and what a command can do, and raise `service.Failed` with the status for a refusal: a command says no yes. In a session gone on
    with (`continued`) a model named in the command goes on, and the window asks."""
    from ..engine.errors import ProjectModelsError
    from ..project_giving import line
    from ..project_models import body
    from .service import Failed
    if not isinstance(error, ProjectModelsError):
        return
    models = error.data['models']
    say(body(models, line))
    # Naming a model takes the place of the run's own alone, not of a role's, nor of one a setting or a recipe leads to.
    own, others = (any((item['role'] is None and not item.get('leads')) is each for item in models) for each in (True, False))
    if continued:
        if own and not others:
            say(name_model_words())
            say(_('Or continue this session in Tureen’s window, where you are asked.'))
        else:
            say(_('To go on, continue this session in Tureen’s window, where you are asked.'))
        raise Failed(statuses.REFUSED) from error
    if own:
        say(name_model_words())
    if others:
        say(name_agent_words())
    raise Failed(statuses.REFUSED) from error


# What `tureen run` takes besides.

def laid(given):
    """The project's default agent as a new run of it starts (`agent.laying.Laid`); None where the project has none."""
    from ..agent import laying
    if not given.has_agent:
        return None
    # The built-in Agent is no saved one: the session names none, as a tab's does not.
    found = {'id': None, 'name': None, 'updatedAt': None, **(given.agent or {}), 'document': given.document}
    made = laying.laid(found, lambda: [{'id': recipe_id, 'name': name, 'kind': 'prompt'} for recipe_id, name in given.names.items()])
    if given.agent is None:
        del made.session['agent']
    return made


def gone(path: str, granted: list) -> bool:
    """Whether a folder of the project is not there any more, as the window tells it (`project_page.folder_state`): in the Flatpak one
    that is not granted may be out of sight and there all the same."""
    from ..tools.paths import there
    held = folders.holder(granted, path)
    if held is not None:
        return not there(os.path.join(held.get('seen') or held['path'], os.path.relpath(path, held['path'])))
    return not flatpak.in_flatpak() and not there(path)


def folders_of(service, given, where: folders.Chosen) -> folders.Chosen:
    """The folders a run of the project works in: `where`, what the command names, before the project's, whose further ones stay. With no
    working folder there is none, as in a tab. `service.Failed`, said, where the main folder is to be used and is gone; a further one
    that is gone is left out, and said."""
    from ..hidden_text import visible_line
    from .service import Failed
    main, further = given.folders
    working = where.working or main
    if working is None:
        return where
    granted = folders.granted(service)
    if where.working is None and gone(working, granted):
        service.output.say(_('The project’s folder {path} is not there any more. Name another with --folder.').format(
            path=visible_line(working)))
        raise Failed(statuses.USAGE)
    allowed = list(where.allowed)
    for path in further:
        if path == working or path in allowed:
            continue
        if gone(path, granted):
            service.output.say(_('Left out, as it is not there any more: the project’s folder {path}').format(path=visible_line(path)))
        else:
            allowed.append(path)
    return folders.Chosen(working, tuple(allowed))


def kept(part: Optional[dict], given, where: folders.Chosen) -> Optional[dict]:
    """The new session's part `request`, `part` (`agents.request_part`) with the folders of the run and the project's instructions, as a
    tab of the project keeps them (`AgentTab._request_part`); None for nothing."""
    from ..project_words import FIELD
    from ..agent.request import KIND  # not `agents`' own: that module leads to the run's command, and `runner` loads this one
    made = {**(part or {'kind': KIND}), **({FIELD: given.instructions} if given.instructions is not None else {})}
    if where.working is not None:
        made['folder'] = where.working
        if where.allowed:
            made['allowedFolders'] = list(where.allowed)
    return made if len(made) > 1 else None
