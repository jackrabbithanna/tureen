"""What a project gives a tab (step 23, WP-436), worked out from the project as `projects/get` gives it: which of its defaults can be
used here, and what is said of one that cannot. No widgets, nothing of the engine's own side: `engine` is a client's or the one in
process, and its calls block, so `given` is called on a worker.

**`given` is the one place where a default's agent and each of its models is resolved** (`agent_of`, `model_of`): a saved agent that
was deleted gives the built-in one its default names, else Agent, with what differed from it; a host that was removed and a model its
host does not have give none, and the tab's own is what any other tab begins with. A sentence says each (`taken_words`; `kept_words` in a
tab moved in that keeps its own settings). A host that does not answer is not one that is gone, nor is one that takes longer than
`LOOK_SECONDS`, in which every host is asked at once (`look`): its model is chosen all the same, and nothing is sent until the host
has listed it. A host the person is to be asked about first is asked nothing at all (`held`), and its model is chosen as it was kept. What was kept beside a model as the default was set (`KEPT`: the host's type and address, whether it was near and
whether paid) is in `Model.kept`, of the model chosen in `Given.model`, of each role's in `Given.roles`. It is empty where the agent
was changed since to lead to another model. A host with another type or address since is said (`elsewhere`), one renamed is not.

**What the engine asks by** is `Given.led` (`project_models`): what the default kept of the session's own model and of each role's, those
that are gone too, since what takes their place is judged by it. Where a deleted agent named a model of its own, that is among them.
The tab hands it on with the message that makes its session; nothing here decides whether the person is asked.

A folder that is gone is no matter of this module: the window looks (`folder_state`), says so, and holds Run off in the project's
tab. In a tab of no project a working folder that is granted and gone stops nothing: the run starts, and each tool says that there
is no such file or folder.

**No default has a new session ask the person less** than their own settings would (`asking_no_less`): of what the default leads to,
its agent's settings with its own over them key by key, an `approval.*` setting is taken only where it is not looser than the
person's own value, and `agent.summary_model` only where it is the person's own. What is left out is named in `Given.left`. The
built-in agent in a deleted one's place has none of these: it asks what the person's own settings say.

**An agent's default** is its agent's document as it is now with what the default says in its place (`document`), and without the
fields and the settings it names in `without`. It never holds what is asked first (`project_words.guarded`), so a tab where asking is
looser or stricter than its agent's saves none of that. `differing` makes the two of a tab's settings and its agent's document, by what each field means
(`meanings`)."""
import threading
import time
from dataclasses import dataclass, field
from gettext import gettext as _
from typing import Any, Callable, List, NamedTuple, Optional, Tuple

from . import project_models, project_words, skill_choice
from .agent import presets, saved
from .notifications import plain
from .records import chosen_thinking
from .settings_registry import default_registry

KEPT = project_models.FACTS
# The kinds of tab that take a project's defaults.
KINDS = ('agent', 'chat', 'decision', 'image')
# The fields of an agent's document whose absence no value of theirs says: named in a default's `without`.
ABSENT = ('speed', 'verbosity', 'system', 'allowedModels')
# The fields a default holds, in the order `meanings` gives them.
FIELDS = ('target', 'thinking', 'speed', 'verbosity', 'system', 'tools', 'agentRecipes', 'skills', 'memory', 'roles',
          'allowedModels', 'settings')
# How `without` names a setting.
SETTING = 'settings.'
# The profile whose settings an agent's tab begins with; a command's run has its own (`given`, `profile`).
PROFILE = 'agent'
# The most seconds the hosts are asked for in all whether they have the models, while the tab's Run waits.
LOOK_SECONDS = 4.0


def line(text: Any) -> str:
    """A name in a sentence: one line of plain text."""
    return ' '.join(plain(str(text or '')).split())


def joined(words: List[str]) -> str:
    """Names in a sentence, one after another."""
    made = ''
    for word in words:
        # Translators: this joins the names of a list, two at a time, such as "Reading, Writing files".
        made = _('{first}, {second}').format(first=made, second=word) if made else word
    return made


def system_of(text: Any) -> Optional[str]:
    """Instructions as they are kept: None for none, or for only spaces."""
    return text if isinstance(text, str) and text.strip() else None


def bound(roles: Any) -> dict:
    """The roles an agent binds, a role left unbound (null) not among them."""
    return {name: dict(binding) for name, binding in roles.items() if isinstance(binding, dict)} \
        if isinstance(roles, dict) else {}


def meanings(fields: dict, default: list) -> tuple:
    """A saved agent's fields (its document, or a tab's as `AgentTab.agent_fields` gives them) as they are compared, in the order
    of `FIELDS`: what each means, not how it is written. `default`, the names of the one default's tools, which no `tools`
    means; Thinking at the model's default as none, and off as off, Standard speed and Automatic detail as none, a recipe's name
    whatever its case, a role left unbound as none."""
    tools = fields.get('tools')
    allowed = fields.get('allowedModels')
    return (fields.get('target'), chosen_thinking(fields.get('thinking')), fields.get('speed') == presets.FAST,
            fields.get('verbosity'), system_of(fields.get('system')),
            frozenset(tools if isinstance(tools, list) else default),
            frozenset(name.casefold() for name in fields.get('agentRecipes') or () if isinstance(name, str)),
            (skill_choice.is_on(fields.get('skills')), skill_choice.choices(fields.get('skills'))),
            skill_choice.is_on(fields.get('memory')),
            {name: (binding.get('hostId'), binding.get('model'))
             for name, binding in bound(fields.get('roles')).items()},
            None if not isinstance(allowed, list) else frozenset(
                (entry.get('hostId'), entry.get('model')) for entry in allowed if isinstance(entry, dict)),
            dict(fields.get('settings') or {}))


def differing(fields: dict, base: dict, default: list) -> tuple:
    """(the fields, whole, in which a tab's settings `fields` differ from the document `base` of its agent, {} for the built-in
    Agent; the names of those the agent has and the tab has not, of `ABSENT`, and of its settings). A field the tab has not whose
    absence a value says is that value. Of the settings those alone that differ, and none of what is asked first."""
    none = {'thinking': 'default', 'tools': list(default), 'agentRecipes': [], 'skills': {'on': True}, 'memory': {'on': True},
            'roles': {}}
    made: dict = {}
    without: List[str] = []
    for name, ours, theirs in zip(FIELDS, meanings(fields, default), meanings(base, default)):
        if name == 'settings':
            settings = {key: value for key, value in ours.items()
                        if not project_words.guarded(key) and (key not in theirs or theirs[key] != value)}
            if settings:
                made[name] = settings
            without += [SETTING + key for key in theirs if key not in ours and not project_words.guarded(key)]
            continue
        if ours == theirs:
            continue
        if fields.get(name) is not None:
            made[name] = fields[name]
        elif name in none:
            made[name] = none[name]
        elif name in ABSENT:
            without.append(name)
    return made, without


def changes(agent: dict) -> int:
    """In how many of its settings a default differs from its agent."""
    return len({name for name in agent['document'] if name in FIELDS} | {
        name.partition('.')[0] for name in agent.get('without') or ()})


def agent_name(agent: dict) -> str:
    """The name of a default's agent as it was, a built-in one's in the running language."""
    if agent.get('agentId') is not None:
        return line(agent['document'].get('name'))
    return _('Small Model') if agent.get('preset') == saved.SMALL_MODEL else _('Agent')


class Model(NamedTuple):
    """A model of a default's that can be used here, with what was kept beside it."""
    host_id: str
    model: str
    kept: dict


@dataclass
class Given:
    """What a tab takes. `agent`, a saved one as `agents/get` gives it, or Small Model, and None for the built-in Agent, where
    `has_agent`; `document`, its settings with the default's in their place; `names`, the saved prompt recipes' by id; `model`,
    the one the tab is to choose; `instructions`, {project, text}; `agent_gone`, the name of its agent where that was deleted;
    `model_gone`, (its model, its host as it is named) where that is not there; `left`, a sentence for each thing left out; `elsewhere`, one
    for each host that is not what it was; `roles_gone`, (role, its model, its host as it is named) for each role whose model is not there, which
    `left` says as well; `led`, the part `projectModels`."""
    project: dict
    kind: str
    has_agent: bool = False
    agent: Optional[dict] = None
    document: dict = field(default_factory=dict)
    names: dict = field(default_factory=dict)
    model: Optional[Model] = None
    roles: dict = field(default_factory=dict)  # role -> its Model, of those `document` binds
    role_model: Optional[Model] = None  # what the role orchestrator is bound to by the document, where it names no model
    instructions: Optional[dict] = None
    agent_gone: Optional[str] = None
    model_gone: Optional[Tuple[str, str]] = None
    left: List[str] = field(default_factory=list)
    elsewhere: List[str] = field(default_factory=list)
    roles_gone: List[Tuple[str, str, str]] = field(default_factory=list)
    led: Optional[dict] = None

    @property
    def folders(self) -> tuple:
        """The project's (main folder, further ones), where the tab is an agent's; (None, []) for none."""
        return (self.project['folder'], list(self.project['folders'])) if self.kind == 'agent' else (None, [])

    @property
    def anything(self) -> bool:
        """Whether the project has something to give a tab of this kind."""
        folder, further = self.folders
        return bool(folder or further or self.has_agent or self.model or self.instructions)


def listed(engine: Any, host: Optional[dict], model: str, kind: Optional[str]) -> Optional[bool]:
    """Whether the host has the model among those of this kind; False for a host that is gone, None where it does not say: the
    ChatGPT plan's, whose list the window keeps, one that does not answer, and a model of a kind not known (None)."""
    if host is None:
        return False
    if host.get('provider') == 'chatgpt' or kind is None:
        return None
    try:
        return any(each.get('name') == model for each in engine.list_models({'hostId': host['id'], 'kind': kind})['models'])
    except Exception:
        return None


def held(hosts: dict, uses: list) -> frozenset:
    """The ids of the hosts the person is to be asked about before they are used, by `project_models.asks`: of `uses`, (the binding of a default's,
    the entry it is judged by, None for none)."""
    found = set()
    for binding, kept in uses:
        host = hosts.get(binding['hostId'])
        if host is not None and kept is not None and project_models.asks(kept, {
                'hostId': host['id'], 'model': binding['model'], **(project_models.seen({**host, 'hostname': host['url']}) or {})}):
            found.add(host['id'])
    return frozenset(found)


def look(engine: Any, hosts: dict, wanted: list, seconds: Optional[float] = None, unasked: frozenset = frozenset()) -> dict:
    """`listed` for each (binding, kind) of `wanted`, by (its host's id, its model, the kind): every one is asked at once, and one
    with no answer within `LOOK_SECONDS` in all is None, as of a host that does not answer, and as of one of `unasked` (`held`), which is asked nothing."""
    found: dict = {}
    asked = {(bound['hostId'], bound['model'], kind) for bound, kind in wanted}

    def ask(key: tuple) -> None:
        host_id, model, kind = key
        found[key] = listed(engine, hosts.get(host_id), model, kind)
    threads = [threading.Thread(target=ask, args=(key,), name='TureenDefaults', daemon=True) for key in asked
               if key[0] not in unasked]
    ends = time.monotonic() + (LOOK_SECONDS if seconds is None else seconds)
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(max(0, ends - time.monotonic()))
    return {key: found.get(key) for key in asked}


def model_of(looks: dict, bound: dict, kind: Optional[str], kept: Optional[dict] = None) -> Optional[Model]:
    """The model of `bound` (`{hostId, model}`), where it is there by `looks` (`look`), with the facts of `kept`, where that is of the
    same model; None where it is not there."""
    if looks[bound['hostId'], bound['model'], kind] is False:
        return None
    same = kept is not None and (kept.get('hostId'), kept.get('model')) == (bound['hostId'], bound['model'])
    return Model(bound['hostId'], bound['model'], {name: kept[name] for name in KEPT if name in kept} if same and kept else {})


def asking_no_less(engine: Any, settings: dict, profile: str = PROFILE) -> tuple:
    """(the settings without each that would ask the person less than their own settings for `profile` do now, the labels of those)."""
    keys = [key for key in settings if project_words.guarded(key)]
    if not keys:
        return settings, []
    registry, left = default_registry(), []
    own = engine.get_settings({'keys': keys, 'profile': profile})['values']
    for key in keys:
        descriptor, value, mine = registry.get(key), settings[key], own[key]['value']
        if value != mine and (not descriptor.tighter or descriptor.looser(value, mine)):
            left.append(key)
    return ({key: value for key, value in settings.items() if key not in left}, [line(registry.get(key).label()) for key in left])


def _instead(agent: dict) -> Optional[dict]:
    """The built-in agent a default names in place of one that was deleted, as `agent_of` gives it."""
    return saved.small_model() if agent.get('preset') == saved.SMALL_MODEL else None


def agent_of(engine: Any, agent: dict) -> tuple:
    """(whether the default's agent is there, it: as `agents/get` gives a saved one, Small Model, or None for the built-in
    Agent)."""
    if agent.get('agentId') is None:
        return True, _instead(agent)
    found = engine.get_agent({'id': agent['agentId']})
    return found is not None, found


def _document_of(agent: dict, found: Optional[dict]) -> dict:
    """The document a default gives: that of its agent (`found`, None for the built-in Agent) with what the default says in its place, without what it names in
    `without`; its `settings` always there."""
    own = found['document'] if found is not None else {}
    theirs = {name: value for name, value in agent['document'].items() if name in FIELDS}
    document, settings = {**own, **theirs}, {**(own.get('settings') or {}), **(theirs.get('settings') or {})}
    for name in agent.get('without') or ():
        document.pop(name, None)
        settings.pop(name.removeprefix(SETTING), None)
    return {**document, 'settings': settings}


def begins_with(engine: Any, agent: Optional[dict]) -> tuple:
    """(the model a project's default for an agent names, as `{hostId, model}`, None for none; the settings it gives), of the default `agent`, None for a project with
    none. No host is asked, nor whether it is there."""
    if not agent:
        return None, {}
    there, found = agent_of(engine, agent)
    document = _document_of(agent, found if there else _instead(agent))
    target = document.get('target')
    return target if isinstance(target, dict) else None, document['settings']


def host_words(host: Optional[dict], kept: Any) -> str:
    """A default's host in a sentence: its name; of one that was removed the address it had, where that was kept."""
    address = kept.get('address') if isinstance(kept, dict) else None
    return line(host['name']) if host else line(address) if address else _('a host that was removed')


def _elsewhere(hosts: dict, types: dict, entries: list) -> List[str]:
    """A sentence for each host of `entries` that has another type or address now than was kept beside them."""
    said: List[str] = []
    for kept in entries:
        host = hosts.get(kept['hostId'])
        if host is None or 'address' not in kept or (kept['hostType'], kept['address']) == (host['provider'], host['url']):
            continue
        words = _('{host} was {type} at {address} when this project’s default was saved. It is now {type2} at {address2}.').format(
            host=line(host['name']), type=line(types.get(kept['hostType'], kept['hostType'])), address=line(kept['address']),
            type2=line(types.get(host['provider'], host['provider'])), address2=line(host['url']))
        if words not in said:
            said.append(words)
    return said


def _agent(engine: Any, hosts: dict, types: dict, agent: dict, made: Given, profile: str, named: bool, before: Optional[Callable]) -> None:
    there, found = agent_of(engine, agent)
    if not there:
        made.agent_gone = agent_name(agent)
        found = _instead(agent)
    theirs, document = agent['document'], _document_of(agent, found)
    settings, left = asking_no_less(engine, document['settings'], profile)
    if left:
        made.left.append(_('Not taken from the project’s default, because you would be asked less than your own settings say: '
                           '{names}.').format(names=joined(left)))
    document['settings'] = settings
    target, roles = document.pop('target', None), bound(document.pop('roles', None))
    # The facts are beside the default's own models, and of those it has from its agent, in `models`.
    kept = agent.get('models') or {}
    target_kept = target if 'target' in theirs else kept.get('target')
    roles_kept = roles if 'roles' in theirs else kept.get('roles') or {}
    if named:  # nothing is kept or said of the model the agent has of its own
        target = target_kept = None
        kept = {name: value for name, value in kept.items() if name != 'target'}
    # What the model of the session is judged by: the default's own, or, where the agent that named one names none now, that one.
    first = project_models.entry(target, target_kept) or project_models.entry(kept.get('target'), kept.get('target'))
    others = {**({} if 'roles' in theirs else bound(kept.get('roles'))), **roles}
    made.led = project_models.part(made.project['id'], first, {
        role: project_models.entry(binding, bound(roles_kept).get(role) or binding) for role, binding in others.items()})
    made.elsewhere = _elsewhere(hosts, types, [entry for entry in (first, *((made.led or {}).get('roles') or {}).values()) if entry])
    if before is not None:
        before(made.led, hosts, types, target if isinstance(target, dict) else None, roles)
    kinds = {role['name']: role['kind'] for role in engine.list_roles({'profile': profile})['roles']} if roles else {}
    looks = look(engine, hosts, [*([(target, 'chat')] if isinstance(target, dict) else ()),
                                 *((binding, kinds.get(role)) for role, binding in roles.items())],
                 unasked=held(hosts, [*([(target, first)] if isinstance(target, dict) else ()), *(
                     (binding, ((made.led or {}).get('roles') or {}).get(role)) for role, binding in roles.items())]))
    if isinstance(target, dict):
        made.model = model_of(looks, target, 'chat', target_kept)
        if made.model is None:
            made.model_gone = line(target['model']), host_words(hosts.get(target['hostId']), first)
        else:
            document['target'] = {'hostId': made.model.host_id, 'model': made.model.model}
    for role, binding in roles.items():
        model = model_of(looks, binding, kinds.get(role), roles_kept.get(role))
        if model is None:
            made.roles_gone.append((line(role), line(binding['model']), host_words(hosts.get(binding['hostId']), bound(roles_kept).get(role))))
            made.left.append(_('The project’s model for the role {role}, {model}, is not here, so the role has the one set in '
                               'Preferences.').format(role=line(role), model=line(binding['model'])))
        else:
            made.roles[role] = model
    if made.roles:
        document['roles'] = {role: {'hostId': model.host_id, 'model': model.model} for role, model in made.roles.items()}
        if not isinstance(target, dict):
            made.role_model = made.roles.get('orchestrator')
    if document.get('agentRecipes'):
        made.names = {row['id']: row['name'] for row in engine.list_recipes()['recipes'] if row.get('kind') == 'prompt'}
    made.has_agent, made.agent, made.document = True, found, document


def renewed(engine: Any, project: Optional[dict], kind: str, models: List[dict]) -> Optional[dict]:
    """What a put of the project says (`defaults`, `defaultsWere`, `defaultsAgreed`) that makes `models`, as `engine.errors.ProjectModelsError`
    holds them, the project's default for a tab of this kind, with their hosts as they were asked about; None where that is not to be offered: the project is gone or archived, its default is
    by now another than the session was begun with, or its agent was deleted. Its calls block."""
    if project is None or project['archivedAt'] is not None:
        return None
    defaults, agreed = project.get('defaults') or {}, project_models.answer(models)

    def was(binding: Any, item: dict) -> bool:
        return isinstance(binding, dict) and all(binding.get(name) == item['was'][name] for name in ('hostId', 'model'))

    def plainly(binding: dict) -> dict:
        return {'hostId': binding['hostId'], 'model': binding['model']}
    if kind != 'agent':
        kept = (defaults.get('models') or {}).get(kind)
        if len(models) != 1 or not was(kept, models[0]):
            return None
        return {'defaults': {'models': {kind: plainly(models[0])}}, 'defaultsWere': {'models': {kind: kept}}, 'defaultsAgreed': agreed}
    agent = defaults.get('agent')
    if not agent:
        return None
    there, found = agent_of(engine, agent)
    if not there:
        return None
    leads, document = agent.get('models') or {}, dict(agent['document'])
    own = document['roles'] if 'roles' in document else ((found or {}).get('document') or {}).get('roles')
    roles = {role: plainly(binding) if isinstance(binding, dict) else None for role, binding in (own or {}).items()}
    if isinstance(document.get('target'), dict):
        document['target'] = plainly(document['target'])
    if 'roles' in document:
        document['roles'] = roles
    for item in models:
        role = item['role']
        if role is None:
            if not was(agent['document'].get('target') or leads.get('target'), item):
                return None
            document['target'] = plainly(item)
        else:
            if not was(roles.get(role) or (leads.get('roles') or {}).get(role), item):
                return None
            roles[role] = plainly(item)
            document['roles'] = roles
    made = {name: agent[name] for name in ('agentId', 'preset', 'without') if name in agent}
    return {'defaults': {'agent': {**made, 'document': document}}, 'defaultsWere': {'agent': agent}, 'defaultsAgreed': agreed}


def builtin_name(given: Given) -> str:
    """The built-in agent that stands in a deleted one's place."""
    return _('Small Model') if given.agent is not None and given.agent.get('id') == saved.SMALL_ID else _('Agent')


def taken_words(given: Given, used: Optional[Tuple[str, str]]) -> List[str]:
    """What is said in a tab that takes what is given; `used`, (the model, its host's name) the tab has now, None for none yet."""
    said = []
    if given.agent_gone is not None:
        said.append(_('The project’s agent “{agent}” is gone. The built-in agent “{builtin}” is used.').format(
            agent=given.agent_gone, builtin=builtin_name(given)))
    if given.model_gone is not None:
        model, host = given.model_gone
        said.append(_('The project’s model {model} on {host} is gone.').format(model=model, host=host) if used is None else _(
            'The project’s model {model} on {host} is gone. {model2} on {host2} is used.').format(
                model=model, host=host, model2=line(used[0]), host2=line(used[1])))
    return [*said, *given.left, *given.elsewhere]


def kept_words(given: Given) -> List[str]:
    """What is said in a tab moved in that keeps its own settings."""
    if given.agent_gone is not None:
        return [_('The project’s agent “{agent}” is gone. This tab keeps its own agent.').format(agent=given.agent_gone)]
    if given.model_gone is not None:
        return [_('The project’s model {model} on {host} is gone. This tab keeps its own model.').format(
            model=given.model_gone[0], host=given.model_gone[1])]
    return []


def given(engine: Any, project: dict, kind: str, profile: str = PROFILE, named: bool = False, before: Optional[Callable] = None) -> Given:
    """What the project gives a tab of this kind now (see the module), or a command's session of it (`cli.in_project`), whose `profile` is
    `cli`: the person's settings no default asks less than are that profile's. A command says two things more: `named`, that it names
    the session's model itself, so the default's own is left out of all of it; and `before`, called before any host is asked whether it
    has a model, with the part `projectModels`, the hosts by id, the names of their types, the default's own model (None for none) and
    those of its roles."""
    made, defaults = Given(project, kind), project['defaults']
    if kind not in KINDS or not defaults:
        return made
    listing = engine.list_hosts()
    hosts = {host['id']: host for host in listing['hosts']}
    types = {kind['provider']: kind['label'] for kind in listing.get('types') or ()}
    if kind == 'agent':
        if defaults.get('agent'):
            _agent(engine, hosts, types, defaults['agent'], made, profile, named, before)
    else:
        kept = (defaults.get('models') or {}).get(kind)
        if kept is not None and not named:
            entry = project_models.entry(kept, kept)
            made.led = project_models.part(project['id'], entry)
            if before is not None:
                before(made.led, hosts, types, kept, {})
            made.model = model_of(look(engine, hosts, [(kept, kind)], unasked=held(hosts, [(kept, entry)])), kept, kind, kept)
            made.elsewhere = _elsewhere(hosts, types, [entry] if entry else [])
            if made.model is None:
                made.model_gone = line(kept['model']), host_words(hosts.get(kept['hostId']), kept)
    if kind in ('agent', 'chat') and defaults.get('instructions'):
        made.instructions = {'project': project['name'], 'text': defaults['instructions']}
    return made


def gives(project: dict, kind: str) -> bool:
    """Whether the project has anything for a tab of this kind, usable or not."""
    defaults = project.get('defaults') or {}
    return kind in KINDS and bool(
        kind == 'agent' and (project['folder'] or project['folders'] or defaults.get('agent'))
        or kind != 'agent' and (defaults.get('models') or {}).get(kind)
        or kind in ('agent', 'chat') and defaults.get('instructions'))


__all__ = ['ABSENT', 'FIELDS', 'Given', 'KINDS', 'Model', 'agent_name', 'agent_of', 'bound', 'changes', 'differing', 'given',
           'gives', 'host_words', 'joined', 'kept_words', 'line', 'listed', 'look', 'meanings', 'model_of', 'renewed', 'system_of', 'taken_words']
