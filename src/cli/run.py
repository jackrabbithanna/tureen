"""`tureen run [PROMPT]`: an agent's run (kind `agent`), as the window's Agents section starts one: a model, the
orchestrator, works on the task with Tureen's tools in turns until it answers, is stopped or reaches a limit.
Started through `approver.run`, so that its calls are asked about on the terminal, or refused with none.

**The prompt** is the task: the argument, standard input, or both, as `chat` takes them (`chat.piped`,
`chat.prompt_of`), read only once the options have been found right.

**The model:** `--host` and `--model`, or `--role` (`model_options`), found by the daemon as a chat's are
(`models/resolve`) and sent as the request's `target`. With neither, the request names none and the run uses the
role `orchestrator`, as the window does; whether it is bound is asked first, so that a role bound to nothing is said
before anything is sent (bad arguments). Whether its model may be used is the run's to say.

**`--project NAME`** makes the session in a project, with its default agent, its instructions and its folders, what the command
names itself in their place (`in_project`). `--tools` is then taken as with no agent: it wins over the default agent's.

**The tools** (`--tools`): names parted by commas, as `tureen tools list` gives them, `all` for every tool listed,
or `none` for no tool at all; each is checked before anything is sent, and an unknown one is bad arguments. Without
it the request names none and the run has the default (`tools/list` with the preset `agent`: all of Tureen's tools,
the plan and the tools of sub-agents, and with a folder the tools for files and commands).
The model is offered the tools named; a call to another is refused as switched off, in words the model reads. A
model that cannot call tools (`models/get`) is refused before sending when the run would offer some.

**The skills** (`--skill`, WP-304): each loaded for this run alone before it begins, as `/NAME` at the head of the prompt
has one loaded (`agent.by_name`), which the daemon reads and nothing here. Each name is looked for before anything is
sent (`skills/list`, with the run's folder), and one that no skill on here has is bad arguments.

**`--system`** is the editable part of the system prompt, in place of the setting `agent.system_prompt`; the part
Tureen writes is always sent. **`--max-turns N`** lowers the limit of turns for this run, sent as the request's own
layer of settings (`overrides`), which may only tighten: a value above what the `cli` profile has
(`limits.max_turns`) is bad arguments, said before anything is sent, as the daemon would refuse it.
**`--max-minutes N`** lowers the run's time limit (`limits.max_minutes`, WP-263) the same way; with none set for the
`cli` profile, any number lowers it.

**Output** (`follow`): the answer on standard output, whole, once the run has completed: the last reply that said
something (the run's result `text#1`). Each step and tool call on standard error as it comes, in place on a terminal
(`runner.Steps`); with `--json`, the run's events instead, one a line. A run that completed because a limit was
reached, it was stuck, or its context was full still prints its answer so far, its note on standard error, and ends
with the status for a limit; one whose question nobody answered ends with the status for a refusal.

**`--folder PATH`** (decision 7 of step 7, WP-184) is the run's working folder: it works there with the tools for files
and commands; `--allow-folder PATH` adds further folders. A folder no grant holds is asked about on the terminal, for
this run alone, and refused with none (`folders`). Without `--folder` the run has none of those tools, and a `--tools`
that names one is bad arguments, said in the engine's words (`file_tool_words`) before anything is sent. While it
runs, a file's change, a command and a git operation are said on one line each, as `tureen history` says them
(`runner.Steps`), and a command's output as it comes with `--trace`.

**`--agent NAME`** (step 11, WP-273) starts the run from a saved agent's settings, the other options laid over them
(`agents.laid`, `agents.agent_tools`): its model, Thinking, instructions, tools, the recipes its sub-agents may run and
what it chooses of skills are the request's; its roles, allowed models and settings the new session's own
(`sessionSettings`), with what the run is sent as its part `request` (`agents.request_part`), as a tab's new session
holds them. `--tools` only narrows its tools, and without `--folder` the tools for files and commands it names are left
out and said, as are those Tureen does not list and, where its recipes are sent, those no saved prompt recipe names.
`--max-turns` and `--max-minutes` may only lower the agent's own limit where it sets one. A run without `--agent` sends
no `sessionSettings`.

**`--no-skills`** (step 13, WP-303) gives the run no skills, whatever the library or the agent says: `on` false in the
request's `skills` (`skill_choice`).

**`--plan-first`** (step 12, WP-285) switches the setting `approval.plan_first` on for the run, in the request's own
layer, which may switch it on and never off; and plans again in a session whose plan was approved. The run plans,
changing nothing, until its plan is approved on the terminal (`approver`), or in the window with `--ask-window`.

**`--no-log` is refused** (decision 11 of step 4): a run can always be looked at. `--save` keeps it in the history,
where the window's Agents section lists it; without it, it is in the activity."""
from gettext import gettext as _, ngettext
from typing import Optional

from . import agents, chat, folders, in_project, model_options, options, statuses

# The request's kind (`agent.request.KIND`), the preset whose default `tools/list` gives with a working folder, the
# one default (`agent.presets.AGENT`), and the tools for files and commands (`agent.presets.FILE_TOOLS`), which a run
# with no working folder may not name, named here so that a command loads nothing of the agent; the role a run with no
# model uses (`settings_store.ORCHESTRATOR`).
KIND, DEFAULT, ORCHESTRATOR = 'agent', 'agent', 'orchestrator'
FILE_TOOLS = ('ls', 'find', 'grep', 'read', 'write', 'edit', 'export_diagram', 'shell', 'command', 'git')
# The result whose text is an agent's answer (`chat_run.HANDLE`, the first).
ANSWER = 'text#1'
# What `--tools` takes besides names.
ALL, NONE = 'all', 'none'
# The `RUN_ERROR.code` of a recipe's answer that does not fit its result (`agent.player.RESULT`).
RESULT = 'result'
# The settings `--max-turns` and `--max-minutes` lower, and the profile a command's run starts from.
MAX_TURNS = 'limits.max_turns'
MAX_MINUTES = 'limits.max_minutes'
PROFILE = 'cli'
# The setting `--plan-first` switches on for the run (`settings_policy.PLAN_FIRST`, WP-285).
PLAN_FIRST = 'approval.plan_first'


def add(commands):
    run = commands.add_parser('run', help=_('Give a model a task to work on with Tureen’s tools'),
                              description=_('Give the orchestrator a task, and print its answer once it is done. It '
                                            'works in turns, calling Tureen’s tools; each turn and each call is shown '
                                            'on standard error as it comes. Each call is asked about on the terminal, '
                                            'or refused when there is none, unless --yes allows its class. Standard '
                                            'input is read whenever it is not a terminal (give < /dev/null where it '
                                            'is a pipe left open): what it holds comes first, then a blank line, then '
                                            'PROMPT.'))
    run.add_argument('prompt', nargs='?', metavar=_('PROMPT'), help=_('The task'))
    run.add_argument('--agent', metavar=_('NAME'),
                     help=_('A saved agent whose settings the run starts from: its model, Thinking, instructions, '
                            'tools, recipes, roles, allowed models and settings, the other options laid over them. Small '
                            'Model, built in, is for a small model on this computer'))
    run.add_argument('--tools', metavar=_('NAMES'),
                     help=_('The tools the model may call, their names parted by commas, as tureen tools list gives '
                            'them; all for every tool, none for none. Without it, all of Tureen’s tools'))
    run.add_argument('--system', metavar=_('TEXT'),
                     help=_('What to tell the model besides the rules Tureen gives it, in place of the setting '
                            'agent.system_prompt'))
    run.add_argument('--max-turns', dest='max_turns', type=int, metavar=_('N'),
                     help=_('The most turns the model may take before it is asked whether to go on: no more than the '
                            'setting limits.max_turns'))
    run.add_argument('--max-minutes', dest='max_minutes', type=int, metavar=_('N'),
                     help=_('Stop the run after N minutes of work, at most the setting limits.max_minutes'))
    run.add_argument('--plan-first', dest='plan_first', action='store_true',
                     help=_('Plan before changing anything, and wait for the plan to be approved; in a session whose '
                            'plan was approved, plan again'))
    run.add_argument('--no-skills', dest='no_skills', action='store_true',
                     help=_('Give the run no skills, whatever is switched on'))
    run.add_argument('--skill', dest='skill', action='append', default=[], metavar=_('NAME'),
                     help=_('A skill to load for this run before it begins, by its name; may be given more than once'))
    folders.add(run, _('Work in this folder, with the tools for files and commands; without it the run has none of '
                       'them. A folder no grant holds is asked about on the terminal, for this run only'),
                _('A further folder the run may use; may be given more than once. Needs --folder'))
    model_options.add(run)
    in_project.add(run)
    options.add(run)
    run.set_defaults(run=run_agent)


def no_log_words() -> str:
    """Why `--no-log` is refused for a run (decision 11 of step 4)."""
    return _('--no-log cannot be given with run: a run is always kept, so that what it did can be looked at. It is '
             'kept in the activity, or in the history with --save.')


def file_tool_words() -> str:
    """Why a run that names a tool for files and commands is not sent without `--folder`: the engine's own words
    (`agent.loop.AgentKind._unfoldered`)."""
    return _('A run with tools for files and commands works in a folder, and none was chosen. Choose one of the '
             'granted folders as its working folder.')


def tools_of(given: Optional[str], listed: list, output, files: tuple = ()) -> tuple:
    """(`ok`, the tools `--tools` names): None for the default when it is not given, every tool listed for
    `ALL`, none for `NONE`, else the names parted by commas, each once; (False, None) once what is wrong has been said
    (an empty name, a tool for files and commands, `files`, in a run with no working folder, a name no tool listed
    has, nor one that only the default's list has, read with a working folder: the skill an agent writes and the search
    a model's host runs)."""
    from ..agent.presets import CREATE_SKILL, SEARCH
    if given is None:
        return True, None
    if not given.strip():
        output.say(_('{0} cannot be empty.').format('--tools'))
        return False, None
    if given.strip() == ALL:
        return True, list(listed)
    if given.strip() == NONE:
        return True, []
    names = [name.strip() for name in given.split(',')]
    if '' in names:
        output.say(_('--tools takes tool names parted by commas, or all, or none.'))
        return False, None
    for name in names:
        if name in files:
            output.say(file_tool_words())
            return False, None
        if name not in listed and name not in (CREATE_SKILL, SEARCH):
            output.say(_('There is no tool named {0}. tureen tools list gives the tools.').format(name))
            return False, None
    return True, list(dict.fromkeys(names))


def skills_of(arguments, output) -> Optional[list]:
    """The names `--skill` gives, each once; None once what is wrong has been said: an empty name, more than
    `skill_choice.MOST_LOADS`, or `--no-skills` beside them."""
    from ..skill_choice import MOST_LOADS
    names = list(dict.fromkeys(getattr(arguments, 'skill', None) or ()))
    if any(not name.strip() for name in names):
        output.say(_('{0} cannot be empty.').format('--skill'))
        return None
    if names and getattr(arguments, 'no_skills', False):
        output.say(_('--skill cannot be given with --no-skills.'))
        return None
    if len(names) > MOST_LOADS:
        output.say(_('--skill takes at most {0} skills for one run.').format(MOST_LOADS))
        return None
    return names


def skill_not_on(service, names: list, folder: Optional[str]) -> Optional[str]:
    """The first of `names` that no skill a run working in `folder` could load has: one that is on outside a project,
    or one of the folder's project where its switch reads those or a run asks; None where each is there."""
    found = service.call(lambda engine: engine.list_skills({'folder': folder} if folder is not None else None))
    there = {skill['name'] for skill in found['skills']
             if skill['on'] and not skill['reserved'] and skill['hiddenBy'] is None}
    there.update(skill['name'] for skill in (found.get('project') or {}).get('skills') or ())
    return next((name for name in names if name not in there), None)


def turns_allowed(service) -> Optional[int]:
    """The limit of turns a command's run has (`limits.max_turns` for the `cli` profile); None when it says none."""
    return _allowed(service, MAX_TURNS)


def minutes_allowed(service) -> Optional[int]:
    """The time limit a command's run has, in minutes (`limits.max_minutes` for the `cli` profile); None when it says
    none."""
    return _allowed(service, MAX_MINUTES)


def _allowed(service, key: str) -> Optional[int]:
    found = service.call(lambda engine: engine.get_settings({'keys': [key], 'profile': PROFILE}))
    return _whole(((found.get('values') or {}).get(key) or {}).get('value'))


def _whole(value) -> Optional[int]:
    return value if isinstance(value, int) and not isinstance(value, bool) else None


def orchestrator_bound(service) -> bool:
    """Whether the role `orchestrator` is bound to a model (`models/resolve`)."""
    from ..engine.connection import ConnectionClosed
    from ..engine.errors import InvalidParamsError

    def asked(engine):
        try:
            engine.resolve_model({'role': ORCHESTRATOR})
        except ConnectionClosed:
            raise
        except InvalidParamsError:
            return False
        return True
    return service.call(asked)


def run_agent(arguments, service) -> int:
    output = service.output
    chosen = options.read(arguments, output)
    if chosen is None:
        return statuses.USAGE
    if chosen.keep == options.NOT_KEPT:
        output.say(no_log_words())
        return statuses.USAGE
    if arguments.max_turns is not None and arguments.max_turns < 1:
        output.say(_('--max-turns is a whole number, 1 or more.'))
        return statuses.USAGE
    if arguments.max_minutes is not None and arguments.max_minutes < 1:
        output.say(_('--max-minutes is a whole number, 1 or more.'))
        return statuses.USAGE
    loads = skills_of(arguments, output)
    if loads is None:
        return statuses.USAGE
    place, given, project = in_project.read(arguments, service), None, None
    where = folders.read(arguments, output, service, run=True)
    if where is None:
        return statuses.USAGE
    if place is not None:
        given, project = in_project.taken(service, place, 'agent', in_project.named_model(arguments), arguments.agent is not None)
        where = in_project.folders_of(service, given, where)
    missing = skill_not_on(service, loads, where.working) if loads else None
    if missing is not None:
        from .output import visible_line
        output.say(_('There is no skill named {0} that is on. tureen skills list gives the skills.').format(
            visible_line(missing)))
        return statuses.USAGE
    model = model_options.read(arguments, service, default=False)
    if model is None:
        return statuses.USAGE
    found = None
    if arguments.agent is not None:
        if not arguments.agent.strip():
            output.say(_('{0} cannot be empty.').format('--agent'))
            return statuses.USAGE
        found = agents.named(service, arguments.agent)
        if found is None:
            return statuses.USAGE
    read = chat.piped(output)
    if read is None:
        return statuses.USAGE
    prompt = chat.prompt_of(arguments.prompt, read, [])
    if not prompt:
        output.say(_('Give a prompt: as an argument, on standard input, or both.'))
        return statuses.USAGE
    lay = in_project.laid(given) if given is not None else None  # the project's default agent
    if found is None and (lay is None or arguments.tools is not None):
        listing = {'preset': DEFAULT} if where.working is not None else None
        listed = service.call(lambda engine: engine.list_tools(listing)).get('tools', [])
        titles = {tool.get('name'): tool.get('title') or tool.get('name') for tool in listed if tool.get('name')}
        ok, tools = tools_of(arguments.tools, list(titles), output, FILE_TOOLS if where.working is None else ())
        from ..agent.presets import CREATE_SKILL, DRAW_DIAGRAM, PROJECT_PLANS, SEARCH, WRITE_PLAN
        from ..run_words import create_skill_title, draw_diagram_title, host_search_title, plan_change_titles, read_plans_title, write_plan_title
        titles.setdefault(SEARCH, host_search_title())  # in the default's list alone, read with a working folder
        titles.setdefault(CREATE_SKILL, create_skill_title())  # the same
        titles.setdefault(PROJECT_PLANS, read_plans_title())  # the same
        titles[WRITE_PLAN] = write_plan_title()  # in no list: it is under `update_plan`'s switch
        titles[DRAW_DIAGRAM] = draw_diagram_title()  # the same
        titles.update(plan_change_titles())  # and under `project_plans`'
    else:
        document = found['document'] if found is not None else (given.document if given is not None else None) or {}
        ok, tools, titles = agents.agent_tools(service, document, arguments.tools, where.working is not None, output)
        if found is not None:
            lay = agents.laid(service, found) if ok else None
    if not ok:
        return statuses.USAGE
    # The recipes its sub-agents may run are sent, and those no saved prompt recipe names said, while the tools of
    # sub-agents are on, as a tab sends them.
    sends_recipes = lay is not None and bool(lay.recipes or lay.missing) and agents.sub_agents_on(service, tools)
    if sends_recipes and lay is not None and lay.missing:
        output.say(agents.missing_words(lay.missing))
    target = lay.target if lay is not None else None
    if model.role is None and model.model is None:
        if target is None and (lay is None or lay.orchestrator is None) and not orchestrator_bound(service):
            output.say(_('No model is bound to the role orchestrator. Name one with --host and --model, or a role '
                         'with --role, or bind the role in Tureen’s window.'))
            return statuses.USAGE
    else:
        # A role the agent binds is its binding, as the session's own roles are the run's.
        own = (lay.session.get('roles') or {}).get(model.role) if lay is not None and model.role is not None else None
        target = dict(own) if own is not None else model.target(service)
    if target is not None and tools != [] and chat.can(service, target, 'tools') is False:
        output.say(_('{0} cannot call tools. Give --tools none to run it with none.').format(target['model']))
        return statuses.USAGE
    layer: dict = {}
    if arguments.max_turns is not None:
        if lay is not None and MAX_TURNS in lay.settings:
            allowed = _whole(lay.settings[MAX_TURNS])
            words = _('--max-turns can only lower the limit of turns, which is {0} for this agent.')
        else:
            allowed = turns_allowed(service)
            words = _('--max-turns can only lower the limit of turns, which is {0} for a command.')
        if allowed is not None and arguments.max_turns > allowed:
            output.say(words.format(allowed))
            return statuses.USAGE
        layer[MAX_TURNS] = arguments.max_turns
    if arguments.max_minutes is not None:
        if lay is not None and MAX_MINUTES in lay.settings:
            allowed = _whole(lay.settings[MAX_MINUTES])
            words = ngettext('--max-minutes can only lower the time limit, which is {0} minute for this agent.',
                             '--max-minutes can only lower the time limit, which is {0} minutes for this agent.',
                             allowed or 0)
        else:
            allowed = minutes_allowed(service)
            words = ngettext('--max-minutes can only lower the time limit, which is {0} minute for a command.',
                             '--max-minutes can only lower the time limit, which is {0} minutes for a command.',
                             allowed or 0)
        if allowed is not None and arguments.max_minutes > allowed:
            output.say(words.format(allowed))
            return statuses.USAGE
        layer[MAX_MINUTES] = arguments.max_minutes
    if getattr(arguments, 'plan_first', False):
        layer[PLAN_FIRST] = True  # the request's own: it plans again in a session already approved (WP-285)
    grants: list = []
    if where.working is not None:
        status, grants = folders.grant_for_run(service, where)
        if status is not None:
            return status
    system = arguments.system if arguments.system is not None or lay is None else lay.system
    recipes = lay.recipes if lay is not None and sends_recipes else None
    thinking, speed, verbosity = (lay.thinking, lay.speed, lay.verbosity) if lay is not None else (None, None, None)
    skills = lay.skills if lay is not None else None
    if getattr(arguments, 'no_skills', False):
        skills = {**(skills or {}), 'on': False}
    session, memory = None, lay.memory if lay is not None else None
    if lay is not None or given is not None:
        part = agents.request_part(tools, system, thinking, recipes, skills, speed, verbosity, memory)
        if given is not None:
            part = in_project.kept(part, given, where)
            if found is None:
                # As a tab's first run: what its session is made with, the run fills from it (`AgentKind.fill`).
                memory, skills = None, skills if getattr(arguments, 'no_skills', False) else None
        session = {**(lay.session if lay is not None else {}), **({'request': part} if part is not None else {})} or None
    return start(service, chosen, prompt, target=target, system=system, tools=tools, overrides=layer or None,
                 titles=titles, where=where, grants=grants, thinking=thinking, agent_recipes=recipes,
                 session_settings=session, skills=skills, load_skills=loads, speed=speed, verbosity=verbosity,
                 memory=memory, project=project)


def start(service, chosen, prompt: str, target: Optional[dict] = None, system: Optional[str] = None,
          tools: Optional[list] = None, overrides: Optional[dict] = None, titles: Optional[dict] = None,
          where: Optional[folders.Chosen] = None, grants: Optional[list] = None, thinking: bool | str | None = None,
          agent_recipes: Optional[list] = None, session_settings: Optional[dict] = None,
          skills: Optional[dict] = None, load_skills: Optional[list] = None, speed: Optional[str] = None,
          verbosity: Optional[str] = None, memory: Optional[dict] = None, project=None) -> int:
    """Run an agent on `prompt` and print it (`follow`); the exit status. `chosen` are the run options
    (`options.read`); `target` the orchestrator (`{hostId, model}`), or None for the role's; `system` the editable
    part of the system prompt, or None for the setting's; `tools` the names switched on, or None for the default;
    `overrides` the request's own layer of settings, which may only tighten; `titles` the tools' titles by name.
    `where`, the folders of `--folder` and `--allow-folder`: with a working folder the run works there with the tools
    for files and commands, `grants` the folders granted on the terminal for this run alone (the request's
    `runGrants`); a refusal of one as the home folder asks the second question (`folders.confirm_home`) and sends the
    run again. A saved agent's run (`--agent`) gives its Thinking (`thinking`, None for the model's default), its speed
    (`speed`, `fast` or None for Standard), its Reply Detail (`verbosity`, None for Automatic), the ids of the recipes its sub-agents may run (`agent_recipes`), and the new session's own settings (`session_settings`, the
    starting message's `sessionSettings`). `skills`, what is chosen of skills, None for nothing; `load_skills`,
    the names of those loaded for this run alone; `memory`, a saved agent's member of that name, None for the setting's; `project`, the
    project its session is made in (`in_project.Taken`)."""
    from ..engine import records as rec
    working = where.working if where is not None else None
    try:
        record = rec.request_record(KIND, target=rec.target(target['hostId'], target['model']) if target else None,
                                    system=system, tools=tools, overrides=overrides, yes=list(chosen.yes) or None,
                                    folder=working,
                                    allowed_folders=list(where.allowed) if where is not None and where.allowed
                                    else None,
                                    run_grants=grants or None, thinking=thinking, agent_recipes=agent_recipes,
                                    skills=skills, load_skills=load_skills or None, speed=speed, verbosity=verbosity,
                                    memory=memory)
    except rec.InvalidRecord as error:
        output = service.output
        output.say(_('The run cannot be asked: {0}').format(error))
        return statuses.USAGE
    if not chat.fits(record, prompt, []):
        from . import files
        service.output.say(_('The task is larger than {0}, the most one request can carry.').format(
            files.size_words(chat.send_limit())))
        return statuses.USAGE
    return follow_granted(service, record, [rec.text_part(prompt)], chosen, titles, grants or [],
                          session_settings=session_settings, project=project)


def follow_granted(service, record: dict, parts: list, chosen, titles: Optional[dict], grants: list,
                   after=None, session_settings: Optional[dict] = None, project=None) -> int:
    """`follow` a run whose request grants `grants`, its folders granted on the terminal for this run alone (the
    request's `runGrants`, `folders.grant_for_run`): a refusal of one as the home folder asks the second question
    (`folders.confirm_home`) and sends the run again, confirmed. `tureen recipe run` sends a recipe that works in a
    folder with it too."""
    from .service import Failed
    if not grants:
        return follow(service, record, parts, chosen, titles, after=after, session_settings=session_settings,
                      project=project)
    while True:
        asked = getattr(service, 'asks_about', None)
        service.asks_about = lambda error: folders.home_refused(error, grants) is not None
        try:
            return follow(service, record, parts, chosen, titles, after=after, session_settings=session_settings,
                      project=project)
        except Failed as failed:
            refusal = failed.__cause__
            if folders.home_refused(refusal, grants) is None:
                raise
        finally:
            service.asks_about = asked
        status, grants = folders.confirm_home(service, refusal, grants)
        if status is not None:
            return status
        record = {**record, 'runGrants': grants}


def follow(service, record: dict, parts: list, chosen, titles: Optional[dict] = None, after=None,
           session_settings: Optional[dict] = None, project=None) -> int:
    """Send a run of `record` with a message of `parts` and follow it as an agent's: its questions asked on the
    terminal (`approver.run`), its steps and calls on standard error with `titles`, the tools' titles by name, its
    answer (`ANSWER`) on standard output once it completed; the exit status, the closing's figures read (`after`,
    `ending` unless given). `session_settings`, the settings the message gives the new session it makes, `project`,
    the project it is made in (`in_project.Taken`). `tureen recipe run` follows its runs with it too, and `recipe_ending`."""
    from . import approver
    return approver.run(service, record, parts, chosen, after=after or ending, named=ANSWER, titles=titles or {},
                        session_settings=session_settings, project=project)


def ending(made, status: int) -> int:
    """The exit status of an agent's run that completed, by its closing's figures (Tureen's metadata of the last
    `RUN_FINISHED`): a question nobody answered, the status for a refusal; a limit nobody raised (`limit`), a stuck
    loop (`stuck`) or a context that was full (`contextFull`), the status for a limit. Any other status as it was."""
    from ..engine import events as ev
    if status != statuses.OK:
        return status
    closing = made.printer.closing or {}
    ours = (closing.get('metadata') or {}).get(ev.TUREEN) or {}
    if ours.get('unanswered') or ours.get('planNotApproved'):
        return statuses.REFUSED  # a question nobody answered; a plan nobody approved (WP-285)
    if any(ours.get(key) for key in ('limit', 'stuck', 'contextFull')):
        return statuses.LIMIT
    return status


def recipe_ending(made, status: int) -> int:
    """The exit status of a recipe's run (`tureen recipe run`), its closing read as `ending` reads an agent's, with
    what only a recipe's run has. Failed at a step that could not be filled or did not fit its tool (`invalid`), or
    on an answer that does not fit the recipe's result (`result`), it failed: a failure, not bad arguments. For
    `result`, the answer that did not fit (Tureen's metadata `answer`) is printed on standard output all the same, the
    validation's words having been said on standard error. Failed on its check (`check`: it failed past its tries, or
    did not run), it failed as any run that fails does, its words (the command, its status and the end of its output,
    or why it did not run) said on standard error, and the answer it was given not printed. A run that completed with
    its result not checked (`resultChecked` false: at a limit, stuck, its context full or its question unanswered) says
    so."""
    from ..engine import events as ev
    from ..engine import names
    closing = made.printer.closing or {}
    ours = (closing.get('metadata') or {}).get(ev.TUREEN) or {}
    if closing.get('type') == ev.RUN_ERROR:
        code = closing.get('code')
        if code == RESULT and isinstance(ours.get('answer'), str) and not made.options.json:
            try:
                made.printer.finish_answer(ours['answer'])
            except OSError:
                return statuses.FAILED
        if code in (names.INVALID, RESULT) and status == statuses.USAGE:
            return statuses.FAILED
        return status
    if ours.get('resultChecked') is False:
        made.printer.say(_('Its result was not checked: the run did not end with a final answer.'))
    return ending(made, status)
