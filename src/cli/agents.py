"""`tureen agents`: Tureen's saved agents from a terminal (step 11, WP-273). A saved agent is a name and the settings
a new agent's run starts from: its model, Thinking, instructions, tools, the recipes its sub-agents may run, and its
session's own roles, allowed models and settings (`agent.saved`); the daemon keeps them (`agents/...`). They are made
and changed in Tureen's window, moved as JSON files, and given to `tureen run` with `--agent` (`laid`).

**Reading** (`list`, `show`) makes Read calls alone (`agents/list`, `agents/get`, `tools/list`, `hosts/list`), so that a
command Tureen's agent started may make them; `export` reads too (`agents/get`) and writes its file itself, as
`recipe export` does. `import` (`agents/import`) and `delete` (`agents/delete`) write, and such a command is refused
them.

**Which agent.** A name, found whatever its case (`agents/get` with `name`), a saved agent's first, then the built-in
Small Model's (`agent.saved.built_in`), which `show`, `export` and `run --agent` take, `list` does not list and `delete`
refuses; a name no agent has is bad arguments.

**`import FILE`** reads the file as the window reads one (`export.read_agent`) and checks it as one from elsewhere: it
may only narrow and tighten what every profile a run of it may have allows, and names no folder. What the checks find
is said, a line each, naming its field, and nothing is kept (bad arguments); `--dry-run` only checks.

**`delete NAME`**, as `collections delete`: on a terminal (`approver.terminal`) the agent's name, in capitals or not,
must be typed again; anything else, Enter alone and the end of input delete nothing, with status 1, as does an agent
another client deleted meanwhile. Without a terminal it needs `--yes-delete`, and with it nothing is asked. A command
Tureen's agent started is refused the delete itself, asked first on a terminal. Sessions made from it keep their
settings.

**`tureen run --agent NAME`** (`laid`, `agent_tools`) lays the agent on a new run as the window lays one on a tab
(`AgentTab.choose_agent`): its model as the run's target, unless `--host`, `--model` or `--role` name one (a role the
agent binds is its binding); without either, the role orchestrator's, the agent's own binding first. Its Thinking, its
instructions unless `--system`, its tools (none named: the one default). `--tools` only narrows them. Without
`--folder`, the tools for files and commands it names are left out of what is sent, and said; so is a tool it names
that Tureen does not list here. The recipes its sub-agents may run, by name, become the ids of the saved prompt recipes
of those names, whatever their case, sent while the tools of sub-agents are on; a name no saved prompt recipe has is
then left out and said (`missing_words`). Its roles (a role left unbound not among them), allowed models and settings
are the new session's own (`sessionSettings`: `roles`, `allowedModels`, `overrides`), with the part `agent` naming it,
and the part `request` holding the tools, instructions, Thinking and recipes the run is sent (`request_part`), as a
tab's new session holds them; no folder, as a plain run's session keeps none. A command's limits (`--max-turns`,
`--max-minutes`) stay the request's own layer, laid over the agent's settings, which they may only tighten."""
from gettext import gettext as _
from typing import NamedTuple, Optional

from . import files, statuses
from .output import INDENT, PROGRAM, cell_text

# The one default whose tools `tools/list` gives (`agent.presets.AGENT`); the role a run with no target uses; the
# request's kind (`agent.request.KIND`), as a tab's session keeps it in its part `request`.
DEFAULT, ORCHESTRATOR, KIND = 'agent', 'orchestrator', 'agent'


def add(commands):
    agents = commands.add_parser('agents', help=_('List, show, import, export and delete saved agents'),
                                 description=_('Tureen’s saved agents: each a name and the settings a new agent’s run '
                                               'starts from, its model, instructions, tools and limits. They are made '
                                               'and changed in Tureen’s window, moved as JSON files, and given to '
                                               'tureen run with --agent.'))
    actions = agents.add_subparsers(title=_('Commands'), metavar=_('COMMAND'))
    agents.set_defaults(run=None, parser=agents)
    listing = actions.add_parser('list', help=_('List the saved agents'),
                                 description=_('List the saved agents: each one’s name and description.'))
    listing.add_argument('--json', action='store_true', help=_('Print the call’s result as JSON'))
    listing.set_defaults(run=list_agents)
    show = actions.add_parser('show', help=_('Show a saved agent'),
                              description=_('Show a saved agent in words: its model, Thinking, instructions, tools, '
                                            'the recipes its sub-agents may run, its roles, allowed models and '
                                            'settings.'))
    show.add_argument('name', metavar=_('NAME'), help=_('The agent’s name, as tureen agents list gives it'))
    show.add_argument('--json', action='store_true', help=_('Print the call’s result as JSON'))
    show.set_defaults(run=show_agent)
    importing = actions.add_parser('import', help=_('Import an agent from a file'),
                                   description=_('Check a saved agent’s JSON file and keep it as a new agent. It may '
                                                 'only narrow and tighten what a run may do: what the checks find is '
                                                 'said, and nothing is kept.'))
    importing.add_argument('file', metavar=_('FILE'), help=_('The agent’s file'))
    importing.add_argument('--dry-run', dest='dry_run', action='store_true', help=_('Only check it: keep nothing'))
    importing.add_argument('--json', action='store_true', help=_('Print the call’s result as JSON'))
    importing.set_defaults(run=import_agent)
    exporting = actions.add_parser('export', help=_('Write a saved agent out as a JSON file'),
                                   description=_('Write a saved agent’s document out as JSON, as the window '
                                                 'exports it: to standard output, or to a file with -o.'))
    exporting.add_argument('name', metavar=_('NAME'), help=_('The agent’s name, as tureen agents list gives it'))
    files.add_output(exporting, _('A new file, or a folder to write it to under the agent’s name'))
    exporting.set_defaults(run=export_agent)
    delete = actions.add_parser('delete', help=_('Delete a saved agent'),
                                description=_('Delete a saved agent; sessions made from it keep their settings. On a '
                                              'terminal its name is asked for again.'))
    delete.add_argument('name', metavar=_('NAME'), help=_('The agent’s name, as tureen agents list gives it'))
    delete.add_argument('--yes-delete', action='store_true',
                        help=_('Delete without asking: needed where there is no terminal to ask on'))
    delete.set_defaults(run=delete_agent)


def said(label: str, value) -> str:
    """`label: value`, the value from outside cleaned onto one line."""
    return _('{0}: {1}').format(label, cell_text(value))


def named(service, name: str) -> Optional[dict]:
    """The saved agent named `name`, whatever its case (`agents/get`), else the built-in one, or None once it has been
    said that there is none."""
    found = service.call(lambda engine: engine.get_agent({'name': name}))
    if found is None:
        from ..agent.saved import built_in
        found = built_in(name)
    if found is None:
        service.output.say(_('There is no agent named {0}. tureen agents list gives the agents.').format(name))
    return found


def tool_names(value) -> Optional[list]:
    """An agent's `tools` as names, each once (`agent.presets.names`); None where it names none."""
    if not isinstance(value, list) or not all(isinstance(name, str) and name for name in value):
        return None
    return list(dict.fromkeys(value))


def bound(roles) -> dict:
    """The roles an agent binds, a role left unbound (null) not among them."""
    return {name: dict(binding) for name, binding in roles.items() if isinstance(binding, dict)} \
        if isinstance(roles, dict) else {}


def instructions(text) -> Optional[str]:
    """An agent's instructions as a run is sent them: None for none, or for only spaces."""
    return text if isinstance(text, str) and text.strip() else None


def listed_tools(service) -> tuple:
    """(Tureen's tools as `tools/list` gives them, the one default's): every tool an agent's run may name is in one."""
    listed = service.call(lambda engine: engine.list_tools()).get('tools') or []
    default = service.call(lambda engine: engine.list_tools({'preset': DEFAULT})).get('tools') or []
    return listed, default


# Words an agent is shown in.

def shown(document: dict, service) -> list:
    """A saved agent in words: its name, description, model, Thinking, Speed, Reply Detail, tools by title (the
    default's where it names none), the recipes its sub-agents may run, what it chooses of skills, its roles, allowed models and settings,
    and its instructions."""
    from ..import_words import value_words, verbosity_words
    from ..settings_registry import default_registry
    from .recipe import Words, block
    words = Words(service, folder=True)
    made = [said(_('Name'), document.get('name'))]
    if document.get('description'):
        made.append(said(_('Description'), document['description']))
    target = document.get('target')
    made.append(_('{0}: {1}').format(_('Model'), words.model(target) if isinstance(target, dict)
                                     else _('The model bound to the role {0}').format(ORCHESTRATOR)))
    made.append(_('{0}: {1}').format(_('Thinking'), _('On') if document.get('thinking') is True else _('Off')))
    made.append(_('{0}: {1}').format(_('Speed'), _('Fast') if document.get('speed') == 'fast' else _('Standard')))
    made.append(_('{0}: {1}').format(_('Reply Detail'), verbosity_words(document.get('verbosity'))))
    names = tool_names(document.get('tools'))
    if names is None:
        _listed, default = listed_tools(service)
        made.append(_('{0}: {1}').format(_('Tools'), _('{0} ({1})').format(
            words.tools([tool.get('name') for tool in default if tool.get('name')]), _('Default'))))
    else:
        made.append(_('{0}: {1}').format(_('Tools'), words.tools(names)))
    if document.get('agentRecipes'):
        made.append(said(_('Recipes sub-agents may run'), ', '.join(document['agentRecipes'])))
    if 'skills' in document:
        from ..import_words import skills_words
        whole, chosen = skills_words(document['skills'])
        made += [_('{0}: {1}').format(_('Skills'), whole), *(INDENT + cell_text(line) for line in chosen)]
    roles = document.get('roles') or {}
    if roles:
        made += ['', _('Roles'), *(INDENT + _('{0}: {1}').format(
            cell_text(name), words.model(binding) if isinstance(binding, dict) else _('Not bound'))
            for name, binding in roles.items())]
    if document.get('allowedModels') is not None:
        allowed = [INDENT + words.model(entry) for entry in document['allowedModels']]
        made += ['', _('Allowed Models'), *(allowed or [INDENT + _('None')])]
    settings = document.get('settings') or {}
    if settings:
        registry = default_registry()
        made += ['', _('Settings')]
        for key, value in settings.items():
            descriptor = registry.get(key) if key in registry else None
            made.append(INDENT + _('{0}: {1}').format(cell_text(key), cell_text(value_words(descriptor, value))))
    system = instructions(document.get('system'))
    made += ['', _('Instructions'), *(block(system) if system is not None else
                                      [INDENT + _('Left empty, Tureen’s default instructions for an agent are used.')])]
    return made


# The commands.

def list_agents(arguments, service) -> int:
    output = service.output
    found = service.call(lambda engine: engine.list_agents())
    if arguments.json:
        output.json(found)
        return statuses.OK
    agents = found.get('agents') or []
    if not agents:
        output.say(_('No agent is saved. tureen agents import FILE adds one.'))
        return statuses.OK
    output.table([_('Name'), _('Description')], [[agent.get('name'), agent.get('description') or '']
                                                 for agent in agents])
    return statuses.OK


def show_agent(arguments, service) -> int:
    output = service.output
    found = named(service, arguments.name)
    if found is None:
        return statuses.USAGE
    if arguments.json:
        output.json(found)
        return statuses.OK
    for line in shown(found['document'], service):
        output.answer(line)
    return statuses.OK


def read_file(path: str, output) -> Optional[dict]:
    """The document an agent's file holds (`export.read_agent`), or None once why it cannot be one has been said."""
    from ..agent.recipe import MOST_BYTES
    from ..export import READ_TIMES, read_agent
    made = files.read(path, output, READ_TIMES * MOST_BYTES, whole=False)
    if made is None:
        return None
    document, refusal = read_agent(made.data)
    if refusal is not None:
        output.say(_('{0}: {1}').format(path, refusal))
        return None
    return document


def import_agent(arguments, service) -> int:
    output = service.output
    document = read_file(arguments.file, output)
    if document is None:
        return statuses.USAGE
    found = service.call(lambda engine: engine.import_agent({'document': document, 'dryRun': arguments.dry_run}))
    findings = found.get('findings') or []
    if arguments.json:
        output.json(found)
        return statuses.USAGE if findings else statuses.OK
    if findings:
        for item in findings:
            output.say(item.get('message') or item.get('field') or '')
        output.say(_('Nothing was imported.'))
        return statuses.USAGE
    name = (found.get('agent') or {}).get('name') or document.get('name')
    output.answer(_('{0} can be imported. Nothing was kept.').format(cell_text(name)) if arguments.dry_run
                  else _('Imported {0}.').format(cell_text(name)))
    if found.get('skillsNotOn'):
        from ..import_words import not_on_words
        output.answer(cell_text(not_on_words(found['skillsNotOn'])))
    return statuses.OK


def export_agent(arguments, service) -> int:
    from ..export import agent_file_name, agent_json
    output = service.output
    target = None
    if arguments.to is not None:
        target = files.target(arguments.to, output)
        if target is None:
            return statuses.USAGE
    found = named(service, arguments.name)
    if found is None:
        return statuses.USAGE
    data = agent_json(found['document']).encode('utf-8')
    if target is None:
        output.put(data.decode('utf-8'), terminal=False)
        return statuses.OK
    if target.name is None:
        target = files.Target(target.folder, agent_file_name(found['name']))
    try:
        with files.interruptible():
            try:
                path, _number = files.write(target, data, 'application/json', 'agent', '')
            except (OSError, ValueError) as error:
                output.say(_('The agent could not be written out: {0}').format(
                    getattr(error, 'strerror', None) or error))
                return statuses.FAILED
    except files.Interrupted as stopped:
        output.say(_('Stopped before the agent was written out.'))
        return 128 + stopped.number
    output.answer(path)
    return statuses.OK


def delete_agent(arguments, service) -> int:
    output = service.output
    found = named(service, arguments.name)
    if found is None:
        return statuses.USAGE
    name = str(found.get('name') or '')
    from ..agent.saved import SMALL_ID
    if found['id'] == SMALL_ID:
        output.say(_('{0} is built in, and cannot be deleted.').format(name))
        return statuses.USAGE
    if not arguments.yes_delete:
        from . import approver
        asking = approver.terminal(output)
        if asking is None:
            output.say(_('Deleting an agent is asked about on a terminal, and there is none here: give --yes-delete to '
                         'delete it without asking.'))
            return statuses.USAGE
        items = [(f'{PROGRAM}: ', _('Delete the agent “{0}”? This cannot be undone.').format(approver.one_line(name))),
                 (INDENT, _('Sessions made from it keep their settings.'))]
        try:
            with files.interruptible():
                typed = asking.ask_line(items, _('Type its name, in capitals or not, to delete it, Enter to keep it: '))
        except files.Interrupted as stopped:
            output.say(_('Nothing was deleted.'))
            return 128 + stopped.number
        finally:
            asking.close()
        if not (typed or '').strip() or (typed or '').strip().casefold() != name.strip().casefold():
            output.say(_('Nothing was deleted.'))
            return statuses.FAILED
    deleted = service.call(lambda engine: engine.delete_agent({'id': found['id']}))
    if not deleted.get('deleted'):
        output.say(_('The agent was already gone.'))
        return statuses.FAILED
    output.say(_('Deleted the agent “{0}”.').format(name))
    return statuses.OK


# `tureen run --agent`.

class Laid(NamedTuple):
    """What a saved agent gives a new run (`laid`): its model (`target`, `{hostId, model}`, None for none), its own
    binding of the role orchestrator (`orchestrator`), its Thinking (`thinking`, None: the run's default), its
    speed (`speed`, `fast` or None for Standard), its Reply Detail (`verbosity`, None for Automatic), its instructions (`system`, None for none), the ids of the saved
    prompt recipes its sub-agents may run (`recipes`, sent only while the tools of sub-agents are on) and the names it
    gives that no saved prompt recipe has (`missing`, said only then: `missing_words`), what it chooses of skills
    (`skills`, None for nothing), its settings (`settings`, the session's layer, below the request's), and the new
    session's own settings (`session`: `roles`, `allowedModels` and `overrides` where it has them, and `agent`; the run
    adds `request`, `request_part`)."""
    target: Optional[dict]
    orchestrator: Optional[dict]
    thinking: Optional[bool]
    speed: Optional[str]
    verbosity: Optional[str]
    system: Optional[str]
    recipes: Optional[list]
    missing: list
    skills: Optional[dict]
    settings: dict
    session: dict


def laid(service, found: dict) -> Laid:
    """A saved agent (`agents/get`'s) as a new run of it starts: see the module. A recipe it names that no saved prompt
    recipe has, whatever its case, is left out (`missing`), and said by the run where its recipes are sent."""
    document = found['document']
    roles = bound(document.get('roles'))
    wanted = [name for name in document.get('agentRecipes') or () if isinstance(name, str)]
    recipes, missing = None, []
    if wanted:
        rows = service.call(lambda engine: engine.list_recipes()).get('recipes') or []
        ids = {str(row.get('name')).casefold(): row['id'] for row in rows if row.get('kind') == 'prompt'}
        missing = [name for name in wanted if name.casefold() not in ids]
        recipes = [ids[name.casefold()] for name in wanted if name.casefold() in ids] or None
    session: dict = {}
    if roles:
        session['roles'] = roles
    if document.get('allowedModels') is not None:
        session['allowedModels'] = document['allowedModels']
    if document.get('settings'):
        session['overrides'] = document['settings']
    session['agent'] = {'id': found['id'], 'name': found['name'], 'updatedAt': found['updatedAt']}
    target = document.get('target')
    return Laid(dict(target) if isinstance(target, dict) else None, roles.get(ORCHESTRATOR),
                document['thinking'] if isinstance(document.get('thinking'), bool) else None,
                'fast' if document.get('speed') == 'fast' else None, document.get('verbosity'),
                instructions(document.get('system')), recipes, missing,
                document['skills'] if isinstance(document.get('skills'), dict) else None,
                dict(document.get('settings') or {}), session)


def missing_words(missing: list) -> str:
    """The recipes a run of an agent was to be sent that no saved prompt recipe has, in the window's words."""
    from .output import visible_line
    return _('Left out, as no saved prompt recipe has its name: {names}.').format(
        names=', '.join(visible_line(name) for name in missing))


def request_part(tools: Optional[list], system: Optional[str], thinking: Optional[bool],
                 recipes: Optional[list], skills: Optional[dict] = None, speed: Optional[str] = None,
                 verbosity: Optional[str] = None) -> Optional[dict]:
    """The new session's part `request` for a run of a saved agent: what the run is sent, as a tab's new session keeps
    it (`AgentTab._request_part`) and `presets.requested` reads it: its tools (absent for the one default), its
    instructions, Thinking, its speed where that is Fast, its Reply Detail where it has one, the ids of the recipes its sub-agents may run and what is
    chosen of skills, each where sent. No folder: a run's folder is its own, as a plain `tureen run --folder` keeps
    none. None where nothing is sent."""
    part: dict = {'kind': KIND}
    if tools is not None:
        part['tools'] = list(tools)
    if recipes:
        part['agentRecipes'] = list(recipes)
    if skills is not None:
        part['skills'] = skills
    if thinking is not None:
        part['thinking'] = thinking
    if speed is not None:
        part['speed'] = speed
    if verbosity is not None:
        part['verbosity'] = verbosity
    if system is not None:
        part['system'] = system
    return part if len(part) > 1 else None


def agent_tools(service, document: dict, given: Optional[str], folder: bool, output) -> tuple:
    """(`ok`, the tools a run of the agent is sent, their titles by name): its own, each one an agent's run may name
    (None where it names none: the one default, which the run is given), or those `--tools` narrows them to (`all`,
    its own; `none`, none); a name it does not have on (for one that names none, the default's) is bad arguments, as
    is a tool for files and commands without `--folder` (`folder`). Without one, those it names are left out of what
    is sent, and said; so are those it names that Tureen does not list here (gone with their server, say). (False,
    None, None) once what is wrong has been said."""
    from ..agent.presets import CREATE_SKILL, WRITE_PLAN
    from ..run_words import create_skill_title, write_plan_title
    from .run import ALL, FILE_TOOLS, NONE, file_tool_words
    listed, default = listed_tools(service)
    titles = {tool.get('name'): tool.get('title') or tool.get('name') for tool in [*listed, *default]
              if tool.get('name')}
    titles[CREATE_SKILL] = create_skill_title()  # in no list: an agent has it where it names it
    titles[WRITE_PLAN] = write_plan_title()  # nor this: it is under `update_plan`'s switch
    named_tools = tool_names(document.get('tools'))
    own = [name for name in named_tools if name in titles] if named_tools is not None else None
    has = own if own is not None else [tool.get('name') for tool in default if tool.get('name')]
    kept = None if own is None else [name for name in own if folder or name not in FILE_TOOLS]
    if given is None or given.strip() == ALL:
        unlisted = [name for name in named_tools or () if name not in titles]
        if unlisted:
            output.say(_('Left out, as there is no tool by its name here: {0}').format(
                ', '.join(cell_text(name) for name in unlisted)))
        left = [name for name in own or () if not folder and name in FILE_TOOLS]
        if left:
            output.say(_('Without --folder, the agent’s tools for files and commands are left out: {0}').format(
                ', '.join(cell_text(titles.get(name) or name) for name in left)))
        return True, kept, titles
    if not given.strip():
        output.say(_('{0} cannot be empty.').format('--tools'))
        return False, None, None
    if given.strip() == NONE:
        return True, [], titles
    names = [name.strip() for name in given.split(',')]
    if '' in names:
        output.say(_('--tools takes tool names parted by commas, or all, or none.'))
        return False, None, None
    for name in names:
        if name not in has:
            output.say(_('{0} is not one of the agent’s tools: with --agent, --tools can only narrow them.').format(
                name))
            return False, None, None
        if not folder and name in FILE_TOOLS:
            output.say(file_tool_words())
            return False, None, None
    return True, list(dict.fromkeys(names)), titles


def sub_agents_on(service, tools: Optional[list]) -> bool:
    """Whether a run sent `tools` (None: the one default) has the tools of sub-agents on: all five named, or none named
    and the default has them, as a tab's `agents_on` says."""
    from ..agent.presets import AGENT_TOOLS
    if tools is None:
        tools = [tool.get('name') for tool in service.call(lambda engine: engine.list_tools(
            {'preset': DEFAULT})).get('tools') or []]
    return set(AGENT_TOOLS) <= set(tools)
