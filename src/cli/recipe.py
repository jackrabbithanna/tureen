"""`tureen recipe`: Tureen's recipes from a terminal. A recipe is fixed steps replayed with no model, or a prompt
an agent's run works on, with typed variables (`agent.recipe`); the daemon keeps them (`recipes/...`).

**Reading** (`list`, `show`, `run --explain`) makes Read calls alone (`recipes/list`, `recipes/get`,
`recipes/check`, `tools/list`, `roles/list`, `settings/get`, `hosts/list`), so that a command Tureen's agent
started may make them; `export` reads too (`recipes/get`) and writes its file itself. `import` (`recipes/import`)
and `run` (a run of kind `recipe`) write, and such a command is refused them.

**Which recipe.** `show` and `export` name a kept recipe; names are one whatever their case. `run` takes a name or a
file: an argument that is an existing file, ends in `.json` or holds a path separator is a file, else a name;
`--file` and `--name` say which. A file is read by the command (`export.read_recipe`, as the window reads one), and
its document is carried with the run; the daemon checks it again as the run starts.

**`run --project NAME`** makes the session in a project, whose rules and spending are then the run's, and takes none of its defaults,
folders, instructions or notes (`in_project`), as a recipe's tab takes none.

**Variables** (`--var NAME=VALUE`, once each): text as given; a number as the window reads one
(`saving.read_number`); yes or no as `yes`, `no`, `true` or `false`; a choice as one of its choices; a file as
`NAME=@PATH`, read by the command and sent with the run as the window sends it (`files.send`), the k-th such file
being `attachment#k`. A name the recipe has not, a value of the wrong type, one given twice and a variable with no
default left out are bad arguments, naming the variable, with nothing sent.

**Before sending**, `run` checks the recipe for a command's profile (`recipes/check`): what the checks find is said,
bad arguments. A tool the recipe needs that a new agent session does not have on, and, for a prompt, the role
`orchestrator` bound to no model (the run takes no other target), are bad arguments too. `--explain` says all of this
and what would run, the variables filled (handles shown as written), and sends nothing.

**The run** is followed as `tureen run`'s (`run.follow`): its steps on standard error (`Step 1: Look`), its answer on
standard output (a prompt's last reply, the last step's text), its status by `run.recipe_ending`. `--no-log` is
refused: a run is always kept.

**A recipe that works in a folder** (`recipe.works_in_folder`: it names a tool for files and commands, or its `preset`
is `agent`) works in the folder `--folder` gives, with `--allow-folder` for further ones, under `tureen run --folder`'s
rules, through its own code (`cli.folders`): a folder no grant holds is asked about on the terminal for this run alone,
and with no terminal, or answered no, the run is not started and the status is 3; the home folder is asked about a
second time (`run.follow_granted`). Without `--folder` such a recipe is bad arguments, said before anything is sent; a
recipe that works in no folder given `--folder` or `--allow-folder` is bad arguments too. Its tools are checked against
the default with the tools for files and commands, and what it changes says so (`recipe.folder_words`) in `show`,
`import` and `--explain`, which also names the folder. Its check, where it has one (WP-231), is said there too, the
command whole (`check_lines`); a failing check fails the run with the code `check`, which `run.recipe_ending` reads as
any failure (status 1), its words on standard error."""
import json
import os
from gettext import gettext as _
from typing import Optional

from . import files, folders, in_project, options, statuses
from .output import INDENT, cell_text

# The request's kind (`agent.request.RECIPE`), the preset whose default `tools/list` gives, the one default
# (`agent.presets.AGENT`), and the profile a command's recipe run has (`names.run_profile`).
KIND, DEFAULT, PROFILE = 'recipe', 'agent', 'cli'
# The text of a recipe run's message: the daemon writes its own (`agent.request.recipe_message`).
MESSAGE = 'recipe'
# How `--var` gives a yes or a no.
YES, NO = ('yes', 'true'), ('no', 'false')


def add(commands):
    recipe = commands.add_parser('recipe', help=_('List, show, run, import and export recipes'),
                                 description=_('Tureen’s recipes: fixed steps replayed with no model, or a prompt a '
                                               'model works on with Tureen’s tools, each with variables. They are '
                                               'made and changed in Tureen’s window, and moved as JSON files.'))
    actions = recipe.add_subparsers(title=_('Commands'), metavar=_('COMMAND'))
    recipe.set_defaults(run=None, parser=recipe)
    listing = actions.add_parser('list', help=_('List the recipes'),
                                 description=_('List the recipes kept: each one’s name, form, how many variables it '
                                               'has, and its description.'))
    listing.add_argument('--json', action='store_true', help=_('Print the call’s result as JSON'))
    listing.set_defaults(run=list_recipes)
    show = actions.add_parser('show', help=_('Show a recipe'),
                              description=_('Show a recipe in words: its variables, roles, tools and settings, what '
                                            'it would tighten for a command, and its steps or its prompt.'))
    show.add_argument('name', metavar=_('NAME'), help=_('The recipe’s name, as tureen recipe list gives it'))
    show.add_argument('--json', action='store_true', help=_('Print the call’s result as JSON'))
    show.set_defaults(run=show_recipe)
    running = actions.add_parser('run', help=_('Run a recipe'),
                                 description=_('Run a kept recipe, or one from a file, with its variables’ values, '
                                               'and print its answer once it is done. Its steps are shown on '
                                               'standard error as they come, and each call is asked about as tureen '
                                               'run asks. An argument that is a file, ends in .json or holds a '
                                               'slash is a file; else it is a recipe’s name. --file and --name say '
                                               'which.'))
    running.add_argument('recipe', metavar=_('NAME|FILE'), help=_('A kept recipe’s name, or a recipe’s file'))
    which = running.add_mutually_exclusive_group()
    which.add_argument('--file', dest='as_file', action='store_true', help=_('The argument is a file'))
    which.add_argument('--name', dest='as_name', action='store_true', help=_('The argument is a recipe’s name'))
    running.add_argument('--var', action='append', default=[], metavar=_('NAME=VALUE'),
                         help=_('A variable’s value: text, a number, yes or no, one of its choices, or @PATH for '
                                'a file. Once for each variable'))
    running.add_argument('--explain', action='store_true',
                         help=_('Print what would run, with the variables filled, and run nothing'))
    folders.add(running, _('For a recipe that works in a folder: the folder it works in, with the tools for files and '
                           'commands. A folder no grant holds is asked about on the terminal, for this run only'),
                _('A further folder a recipe that works in a folder may use; may be given more than once. Needs '
                  '--folder'))
    in_project.add(running, _('The project the new session is made in, by its name, as tureen projects list gives it. A recipe takes '
                              'none of the project’s defaults: no model, folder or instructions'))
    options.add(running)
    running.set_defaults(run=run_recipe)
    importing = actions.add_parser('import', help=_('Import a recipe from a file'),
                                   description=_('Check a recipe’s JSON file and keep it as a new recipe. What the '
                                                 'checks find is said, and nothing is kept.'))
    importing.add_argument('file', metavar=_('FILE'), help=_('The recipe’s file'))
    importing.add_argument('--dry-run', dest='dry_run', action='store_true',
                           help=_('Only check it, and say what it would tighten: keep nothing'))
    importing.add_argument('--json', action='store_true', help=_('Print the call’s result as JSON'))
    importing.set_defaults(run=import_recipe)
    exporting = actions.add_parser('export', help=_('Write a recipe out as a JSON file'),
                                   description=_('Write a recipe’s document out as JSON, as the window exports it: to '
                                                 'standard output, or to a file with -o.'))
    exporting.add_argument('name', metavar=_('NAME'), help=_('The recipe’s name, as tureen recipe list gives it'))
    files.add_output(exporting, _('A new file, or a folder to write it to under the recipe’s name'))
    exporting.set_defaults(run=export_recipe)


def no_log_words() -> str:
    """Why `--no-log` is refused for a recipe's run (decision 11 of step 4)."""
    return _('--no-log cannot be given with recipe run: a run is always kept, so that what it did can be looked at. '
             'It is kept in the activity, or in the history with --save.')


def no_folder_words() -> str:
    """Why a recipe that works in a folder is not run without `--folder`."""
    return _('This recipe works in a folder, and none was given. Give one with --folder.')


def not_granted_words() -> str:
    """What `--explain` says of a folder no grant holds: what a run would do with it."""
    return _('Not a granted folder: a run asks on a terminal whether to grant it for this run only, and with no '
             'terminal it is not started.')


def folderless_words() -> str:
    """Why `--folder` is refused for a recipe that works in no folder."""
    return _('This recipe works in no folder: --folder and --allow-folder are for a recipe with tools for files and '
             'commands.')


def unbound_words() -> str:
    return _('This recipe is a prompt, and no model is bound to the role orchestrator, which runs it. Bind the role '
             'in Tureen’s window.')


def said(label: str, value) -> str:
    """`label: value`, the value from outside cleaned onto one line."""
    return _('{0}: {1}').format(label, cell_text(value))


def block(text: str) -> list:
    """Text from a recipe, a line each, indented."""
    return [INDENT + line for line in str(text).splitlines()] or [INDENT]


# Which recipe.

def named(service, name: str) -> Optional[dict]:
    """The kept recipe named `name` (`recipes/get`), or None once it has been said that there is none."""
    found = service.call(lambda engine: engine.get_recipe({'name': name}))
    if found is None:
        service.output.say(_('There is no recipe named {0}. tureen recipe list gives the recipes.').format(name))
    return found


def is_file(argument: str) -> bool:
    """Whether `run`'s argument names a file: an existing file, a name ending in `.json`, or one holding a path
    separator."""
    return os.path.isfile(argument) or argument.lower().endswith('.json') or os.sep in argument or (
        os.altsep is not None and os.altsep in argument)


def read_file(path: str, output) -> Optional[dict]:
    """The document a recipe's file holds (`export.read_recipe`), or None once why it cannot be one has been said."""
    from ..agent.recipe import MOST_BYTES
    from ..export import READ_TIMES, read_recipe
    made = files.read(path, output, READ_TIMES * MOST_BYTES, whole=False)
    if made is None:
        return None
    document, refusal = read_recipe(made.data)
    if refusal is not None:
        output.say(_('{0}: {1}').format(path, refusal))
        return None
    return document


def checked(service, document: dict) -> dict:
    """`recipes/check` for a command: `{findings, tightens}`."""
    return service.call(lambda engine: engine.check_recipe({'document': document}))


def say_findings(output, findings: list):
    for found in findings:
        output.say(found.get('message') or found.get('field') or '')


# Words a recipe is shown in.

class Words:
    """What a recipe is shown with: the tools' titles, the hosts' names, the roles' bindings and the settings for a
    command, each read once when first wanted (Read calls)."""

    def __init__(self, service, folder: bool = False):
        self.service = service
        self.folder = folder  # whether the recipe works in a folder (`recipe.works_in_folder`)
        self._titles: Optional[dict] = None
        self._hosts: Optional[dict] = None
        self._roles: Optional[dict] = None
        self._default: Optional[list] = None

    def titles(self) -> dict:
        """The tools' titles by name: Tureen's, and for a recipe that works in a folder the tools' for files and
        commands, which only the default lists."""
        if self._titles is None:
            listed = self.service.call(lambda engine: engine.list_tools()).get('tools') or []
            if self.folder:
                listed = [*listed, *(self.service.call(lambda engine: engine.list_tools(
                    {'preset': DEFAULT})).get('tools') or [])]
            self._titles = {tool.get('name'): tool.get('title') or tool.get('name') for tool in listed}
            from ..agent.presets import CREATE_SKILL, DRAW_DIAGRAM, PROJECT_PLANS, WRITE_PLAN
            from ..run_words import create_skill_title, draw_diagram_title, plan_change_titles, read_plans_title, write_plan_title
            self._titles[CREATE_SKILL] = create_skill_title()  # in the default's list alone: a saved agent may name it
            self._titles[PROJECT_PLANS] = read_plans_title()  # the same
            self._titles[WRITE_PLAN] = write_plan_title()  # in no list: it is under `update_plan`'s switch
            self._titles[DRAW_DIAGRAM] = draw_diagram_title()  # the same
            self._titles.update(plan_change_titles())  # and under `project_plans`'
        return self._titles

    def default(self) -> list:
        """The tools a command's run of the recipe may use: the default's (`tools/list` with the one default), but an
        agent's loop's own and the search a model's host runs, which no recipe's default has, and the tools for files and
        commands for a recipe that works in no folder."""
        if self._default is None:
            from ..agent.presets import FILE_TOOLS, LOOP_TOOLS, SEARCH
            listed = self.service.call(lambda engine: engine.list_tools({'preset': DEFAULT})).get('tools') or []
            self._default = [tool.get('name') for tool in listed if tool.get('name') not in (*LOOP_TOOLS, SEARCH)
                             and (self.folder or tool.get('name') not in FILE_TOOLS)]
        return self._default

    def tools(self, names) -> str:
        return ', '.join(cell_text(self.titles().get(name) or name) for name in names) or _('None')

    def host(self, host_id) -> str:
        if self._hosts is None:
            listed = self.service.call(lambda engine: engine.list_hosts()).get('hosts') or []
            self._hosts = {host.get('id'): host.get('name') for host in listed}
        return self._hosts.get(host_id) or str(host_id or '')

    def model(self, entry: dict) -> str:
        """A binding or an allowed model, `{hostId, model}`, in words."""
        if entry.get('model') is None:
            return _('Every model of {0}').format(cell_text(self.host(entry.get('hostId'))))
        return _('{0} on {1}').format(cell_text(entry['model']), cell_text(self.host(entry.get('hostId'))))

    def roles(self) -> dict:
        """The roles by name, as `roles/list` gives them for a command."""
        if self._roles is None:
            listed = self.service.call(lambda engine: engine.list_roles({'profile': PROFILE})).get('roles') or []
            self._roles = {role.get('name'): role for role in listed}
        return self._roles

    def binding(self, document: dict, name: str) -> tuple:
        """(the binding a run of the recipe gives the role `name`, whether it is the recipe's own): the recipe's,
        else the one that applies for a command; (None, False) for none."""
        own = (document.get('roles') or {}).get(name)
        if isinstance(own, dict):
            return own, True
        applies = (self.roles().get(name) or {}).get('applies')
        if isinstance(applies, dict) and applies.get('model'):
            return {'hostId': applies.get('hostId'), 'model': applies['model']}, False
        return None, False

    def role_lines(self, document: dict) -> list:
        from ..agent import recipe as recipes
        lines = []
        for name in recipes.roles_used(document):
            binding, own = self.binding(document, name)
            words = (_('Not bound') if binding is None else
                     _('{0}, set by the recipe').format(self.model(binding)) if own else self.model(binding))
            lines.append(INDENT + _('{0}: {1}').format(cell_text(name), words))
        return lines

    def tightens_lines(self, tightens: Optional[dict]) -> list:
        """What a recipe tightens for a command and what it only changes (`recipes/check`'s `tightens`); a setting
        the recipe sets to the value it replaces is neither. A recipe that works in a folder says so first among what
        it changes, then what its check runs (`check_lines`)."""
        from ..agent.recipe import folder_words
        from ..import_words import value_words, was_words
        from ..settings_registry import default_registry
        registry = default_registry()
        tightens = tightens or {}
        tightened: list = []
        changed: list = [INDENT + folder_words()] if tightens.get('worksInFolder') else []
        changed += check_lines(tightens.get('check'))
        for entry in tightens.get('settings') or ():
            if entry.get('value') == entry.get('was'):
                continue
            key = entry.get('key')
            descriptor = registry.get(key) if key in registry else None
            line = INDENT + _('{0}: {1}').format(cell_text(key), was_words(
                cell_text(value_words(descriptor, entry.get('value'))),
                cell_text(value_words(descriptor, entry.get('was')))))
            (tightened if entry.get('tightens') else changed).append(line)
        if tightens.get('allowedModels') is not None:
            tightened.append(INDENT + said(_('Models'), ', '.join(self.model(entry) for entry in
                                                                   tightens['allowedModels']) or _('None')))
        if tightens.get('tools') is not None:
            tightened.append(INDENT + said(_('Tools'), self.tools(tightens['tools'])))
        return ([_('Tightens'), *tightened] if tightened else []) + ([_('Changes'), *changed] if changed else [])


def check_lines(check: Optional[dict]) -> list:
    """What a recipe's check does (`recipe.check_words`), each line indented, the command shown whole on one line, every
    mark and control as its code point (`output.visible_line`)."""
    from ..agent.recipe import check_words
    from .output import visible_line
    if not isinstance(check, dict) or not isinstance(check.get('command'), str):
        return []
    return [INDENT + words for words in check_words({**check, 'command': visible_line(check['command'])})]


def variable_lines(document: dict) -> list:
    from ..agent import recipe as recipes
    lines = []
    for variable in document.get('variables') or ():
        name = cell_text(variable.get('name'))
        if variable.get('label'):
            name = _('{0} ({1})').format(name, cell_text(variable['label']))
        kind = recipes.type_words(variable.get('type'))
        if variable.get('type') == 'choice':
            kind = _('{0}: {1}').format(kind, ', '.join(cell_text(choice) for choice in variable.get('choices') or ()))
        if 'default' in variable:
            kind = _('{0}, by default {1}').format(kind, cell_text(recipes.value_words(variable['default'])))
        lines.append(INDENT + _('{0}: {1}').format(name, kind))
    return lines


def step_lines(document: dict, words: Words, values: Optional[dict] = None) -> list:
    """Each step by its number and its tool's title, its tool's name, and its arguments as JSON: filled with
    `values` when given (`recipe.fill` with no handles, which are shown as written)."""
    from ..agent import recipe as recipes
    lines = []
    for number, step in enumerate(recipes.steps_of(document), 1):
        tool = step.get('tool')
        args = step.get('args') or {}
        if values is not None:
            args = recipes.fill(args, values)
        lines.append(INDENT + _('{0} ({1})').format(_('Step {0}: {1}').format(
            number, cell_text(words.titles().get(tool) or tool)), cell_text(tool)))
        lines.append(INDENT * 2 + cell_text(json.dumps(args, ensure_ascii=False)))
    return lines


# The commands.

def list_recipes(arguments, service) -> int:
    from ..agent.recipe import form_words
    output = service.output
    found = service.call(lambda engine: engine.list_recipes())
    if arguments.json:
        output.json(found)
        return statuses.OK
    recipes = found.get('recipes') or []
    if not recipes:
        output.say(_('No recipe is kept. tureen recipe import FILE adds one.'))
        return statuses.OK
    output.table([_('Name'), _('Form'), _('Variables'), _('Description')],
                 [[recipe.get('name'), form_words(recipe.get('kind')), str(recipe.get('variables', 0)),
                   recipe.get('description') or ''] for recipe in recipes])
    return statuses.OK


def show_recipe(arguments, service) -> int:
    from ..agent import recipe as recipes
    output = service.output
    found = named(service, arguments.name)
    if found is None:
        return statuses.USAGE
    if arguments.json:
        output.json(found)
        return statuses.OK
    document = found['document']
    words = Words(service, recipes.works_in_folder(document))
    made = shown(document, words, checked(service, document))
    if recipes.form(document) == recipes.STEPS:
        made += ['', _('Steps'), *step_lines(document, words)]
    else:
        made += ['', _('Prompt'), *block(document.get('prompt') or '')]
        if document.get('system'):
            made += ['', _('System prompt'), *block(document['system'])]
    for line in made:
        output.answer(line)
    return statuses.OK


def shown(document: dict, words: Words, check: dict) -> list:
    """A recipe's head in words: its name, form, description, variables, roles, tools, skills, what it does with nobody
    to ask, its result, and for a command what its checks find or what it tightens."""
    from ..agent import recipe as recipes
    made = [said(_('Name'), document.get('name')), said(_('Form'), recipes.form_words(recipes.form(document)))]
    if document.get('description'):
        made.append(said(_('Description'), document['description']))
    variables = variable_lines(document)
    if variables:
        made += ['', _('Variables'), *variables]
    roles = words.role_lines(document)
    if roles:
        made += ['', _('Roles'), *roles]
    tools = recipes.run_tools(document)
    every = _('All of Tureen’s tools, and those for files and commands') if recipes.works_in_folder(document) else \
        _('All of Tureen’s tools')
    made += ['', said(_('Tools'), words.tools(tools) if tools is not None else every)]
    if document.get('skills'):
        made.append(said(_('Skills'), ', '.join(document['skills'])))
    made.append(_('With nobody to ask, a call that needs an answer fails the run.')
                if recipes.when_unattended(document) == 'fail' else
                _('With nobody to ask, a call that needs an answer is refused.'))
    if 'result' in document:
        made.append(_('Its answer must fit a JSON Schema.'))
    findings = check.get('findings') or []
    if findings:
        made += ['', _('What the checks found'), *(INDENT + cell_text(item.get('message')) for item in findings)]
    else:
        lines = words.tightens_lines(check.get('tightens'))
        if lines:
            made += ['', _('For a command'), *lines]
    return made


def import_recipe(arguments, service) -> int:
    from ..agent import recipe as recipes
    output = service.output
    document = read_file(arguments.file, output)
    if document is None:
        return statuses.USAGE
    found = service.call(lambda engine: engine.import_recipe({'document': document, 'dryRun': arguments.dry_run}))
    findings = found.get('findings') or []
    if arguments.json:
        output.json(found)
        return statuses.USAGE if findings else statuses.OK
    if findings:
        say_findings(output, findings)
        output.say(_('Nothing was imported.'))
        return statuses.USAGE
    name = (found.get('recipe') or {}).get('name') or document.get('name')
    words = Words(service, recipes.works_in_folder(document))
    if arguments.dry_run:
        made = [_('{0} can be imported. Nothing was kept.').format(cell_text(name)),
                said(_('Form'), recipes.form_words(recipes.form(document))),
                said(_('Variables'), len(document.get('variables') or ()))]
    else:
        made = [_('Imported {0}.').format(cell_text(name))]
    made += words.tightens_lines(found.get('tightens'))
    if found.get('skillsNotOn'):
        from ..import_words import not_on_words
        made.append(cell_text(not_on_words(found['skillsNotOn'])))
    for line in made:
        output.answer(line)
    return statuses.OK


def export_recipe(arguments, service) -> int:
    from ..export import recipe_file_name, recipe_json
    output = service.output
    target = None
    if arguments.to is not None:
        target = files.target(arguments.to, output)
        if target is None:
            return statuses.USAGE
    found = named(service, arguments.name)
    if found is None:
        return statuses.USAGE
    data = recipe_json(found['document']).encode('utf-8')
    if target is None:
        output.put(data.decode('utf-8'), terminal=False)
        return statuses.OK
    if target.name is None:
        target = files.Target(target.folder, recipe_file_name(found['name']))
    try:
        with files.interruptible():
            try:
                path, _number = files.write(target, data, 'application/json', 'recipe', '')
            except (OSError, ValueError) as error:
                output.say(_('The recipe could not be written out: {0}').format(
                    getattr(error, 'strerror', None) or error))
                return statuses.FAILED
    except files.Interrupted as stopped:
        output.say(_('Stopped before the recipe was written out.'))
        return 128 + stopped.number
    output.answer(path)
    return statuses.OK


# Running.

def loaded(service, arguments) -> Optional[tuple]:
    """(the kept recipe or None, the document) `run`'s argument names; None once why there is none has been said."""
    given = arguments.recipe
    if arguments.as_file or (not arguments.as_name and is_file(given)):
        document = read_file(given, service.output)
        return None if document is None else (None, document)
    found = named(service, given)
    return None if found is None else (found, found['document'])


def values_of(document: dict, pairs: list, output) -> Optional[tuple]:
    """(each variable's value for the request, the files read for file variables in order): see the module; None
    once what is wrong has been said, naming the variable."""
    from ..agent import recipe as recipes
    from ..agent.saving import read_number
    declared = {variable['name']: variable for variable in document.get('variables') or ()}
    given: dict = {}
    sent: list = []
    for pair in pairs:
        name, equals, text = pair.partition('=')
        if not equals or not name:
            output.say(_('--var takes NAME=VALUE, not “{0}”.').format(pair))
            return None
        if name in given:
            output.say(_('--var {0} is given more than once.').format(name))
            return None
        variable = declared.get(name)
        field = f'variables.{name}'
        kind = variable.get('type') if variable is not None else None
        if kind == 'number':
            try:
                number = read_number(text)
            except ValueError:
                number = None
            if number is None:
                output.say(_('{field}: “{value}” is not a number.').format(field=field, value=text))
                return None
            given[name] = number
        elif kind == 'yes_no':
            word = text.strip().lower()
            if word not in YES + NO:
                output.say(_('{field}: give yes or no, not “{value}”.').format(field=field, value=text))
                return None
            given[name] = word in YES
        elif kind == 'choice' and variable is not None and text not in (variable.get('choices') or ()):
            output.say(_('{field}: “{value}” is not one of its choices: {choices}.').format(
                field=field, value=text, choices=', '.join(variable.get('choices') or ())))
            return None
        elif kind == 'file':
            if not text.startswith('@') or len(text) < 2:
                output.say(_('{field}: a file is given as --var {name}=@PATH.').format(field=field, name=name))
                return None
            made = files.read(text[1:], output)
            if made is None:
                return None
            sent.append(made)
            given[name] = f'attachment#{len(sent)}'
        else:
            given[name] = text  # text, or a name the recipe has not, which `values` names
    try:
        return recipes.values(document, given), sent
    except recipes.RecipeError as error:
        output.say(str(error))
        return None


def shown_values(document: dict, values: dict, sent: list) -> dict:
    """The values as a run puts them in, to show what it would run: a file variable as its handle in steps
    (`{"ref": "attachment#k"}`), as its file's name in a prompt."""
    from ..agent import recipe as recipes
    made = dict(values)
    for variable in document.get('variables') or ():
        value = made.get(variable['name'])
        if variable.get('type') == 'file' and isinstance(value, str) and value.startswith('attachment#'):
            if recipes.form(document) == recipes.STEPS:
                made[variable['name']] = {'ref': value}
            else:
                number = int(value.partition('#')[2])
                made[variable['name']] = os.path.basename(sent[number - 1].path) or value
    return made


def run_recipe(arguments, service) -> int:
    from ..agent import recipe as recipes
    from . import run
    output = service.output
    chosen = options.read(arguments, output)
    if chosen is None:
        return statuses.USAGE
    if chosen.keep == options.NOT_KEPT:
        output.say(no_log_words())
        return statuses.USAGE
    place = in_project.read(arguments, service, starts=not arguments.explain)
    where = folders.read(arguments, output, service, run=True)
    if where is None:
        return statuses.USAGE
    found = loaded(service, arguments)
    if found is None:
        return statuses.USAGE
    kept, document = found
    check = checked(service, document)
    findings = check.get('findings') or []
    if findings:
        if arguments.explain and arguments.json:
            output.json({'recipe': {'id': kept['id'], 'name': kept['name']} if kept else {'name': document.get('name')},
                         'findings': findings, 'canRun': False})
        elif arguments.explain:
            for line in [said(_('Recipe'), (kept or document).get('name')), '', _('It cannot run:'),
                         *(INDENT + cell_text(item.get('message')) for item in findings)]:
                output.answer(line)
        else:
            output.say(_('This recipe cannot run: {0}').format(findings[0].get('message')))
            say_findings(output, findings[1:])
        return statuses.USAGE
    agent = recipes.works_in_folder(document)
    if not agent and where.working is not None:
        output.say(folderless_words())
        return statuses.USAGE
    given = values_of(document, arguments.var, output)
    if given is None:
        return statuses.USAGE
    values, sent = given
    words = Words(service, agent)
    off = [name for name in recipes.run_tools(document) or () if name not in words.default()]
    unbound = (recipes.form(document) == recipes.PROMPT
               and words.binding(document, recipes.ORCHESTRATOR)[0] is None)
    unfoldered = agent and where.working is None
    if arguments.explain:
        return explain(service, document, kept, values, sent, check, words, chosen, off, unbound, where)
    if unfoldered:
        output.say(no_folder_words())
        return statuses.USAGE
    if off:
        output.say(_('This recipe needs tools that are switched off: {0}').format(words.tools(off)))
        return statuses.USAGE
    if unbound:
        output.say(unbound_words())
        return statuses.USAGE
    from ..engine import records as rec
    record = rec.request_record(KIND, recipe_id=kept['id'] if kept is not None else None,
                                document=None if kept is not None else document, values=values,
                                yes=list(chosen.yes) or None, folder=where.working,
                                allowed_folders=list(where.allowed) or None)
    from .chat import fits
    if not fits(record, MESSAGE, sent):
        output.say(_('The recipe and its values are larger than {0}, the most one request can carry.').format(
            files.size_words(_send_limit())))
        return statuses.USAGE
    grants: list = []
    if agent:
        # `tureen run --folder`'s own question, for this run alone; with no terminal, refused with 3.
        status, grants = folders.grant_for_run(service, where)
        if status is not None:
            return status
        if grants:
            record = {**record, 'runGrants': grants}
    try:
        with files.interruptible():
            parts = [rec.text_part(MESSAGE), *files.send(service, sent)]
    except files.Interrupted as stopped:
        return 128 + stopped.number
    return run.follow_granted(service, record, parts, chosen, words.titles(), grants, after=run.recipe_ending,
                              project=in_project.Taken(place['id']) if place is not None else None)


def _send_limit() -> int:
    from .chat import send_limit
    return send_limit()


def setting_rows(service, document: dict, check: dict, chosen) -> list:
    """The limits and approval settings a command's run of the recipe has: `{key, label, value, was?, recipe,
    yes}`, `was` what a command has without the recipe where the recipe sets it, `yes` where `--yes` lets that class
    run unasked."""
    from ..settings_policy import CHAT_TOOL_ROUNDS, DESCRIPTORS
    found = service.call(lambda engine: engine.get_settings({'profile': PROFILE})).get('values') or {}
    by_recipe = {entry.get('key'): entry for entry in (check.get('tightens') or {}).get('settings') or ()}
    rows = []
    for descriptor in DESCRIPTORS:
        key = descriptor.key
        if key == CHAT_TOOL_ROUNDS or key not in found:
            continue
        row = {'key': key, 'label': descriptor.label(), 'value': found[key].get('value'), 'recipe': False,
               'yes': key.startswith('approval.') and key.partition('.')[2] in chosen.yes}
        if key in by_recipe:
            row.update(value=by_recipe[key].get('value'), was=by_recipe[key].get('was'), recipe=True)
        rows.append(row)
    return rows


def explain(service, document: dict, kept: Optional[dict], values: dict, sent: list, check: dict, words: Words,
            chosen, off: list, unbound: bool, where: Optional[folders.Chosen] = None) -> int:
    """`run --explain`: what a run would do, said and not run. The status: 0 when it could run, else bad arguments,
    as `run` would end before sending. A recipe that works in a folder says so under Changes, with the folders
    `--folder` and `--allow-folder` gave and, read with one Read call, each that no grant holds, which a run would ask
    about on a terminal (nothing is asked or granted here); without a working folder it could not run."""
    from ..agent import recipe as recipes
    from ..import_words import value_words
    from ..settings_registry import default_registry
    output = service.output
    filling = shown_values(document, values, sent)
    form = recipes.form(document)
    tools = recipes.run_tools(document)
    tools = tools if tools is not None else words.default()
    settings = setting_rows(service, document, check, chosen)
    roles = []
    for name in recipes.roles_used(document):
        binding, own = words.binding(document, name)
        roles.append({'name': name, 'binding': binding, 'recipe': own})
    where = where or folders.Chosen()
    agent = recipes.works_in_folder(document)
    unfoldered = agent and where.working is None
    could = not off and not unbound and not unfoldered
    # The folders no grant holds, read with one Read call: a run would ask about each on a terminal; nothing is asked
    # or granted here.
    held = folders.granted(service) if agent and where.working is not None else []
    asked = [path for path in where.all if folders.holder(held, path) is None] if agent else []
    if chosen.json:
        made: dict = {'recipe': {'id': kept['id'], 'name': kept['name']} if kept else {'name': document.get('name')},
                      'form': form, 'values': values}
        if agent:
            made.update(worksInFolder=True, folder=where.working, allowedFolders=list(where.allowed),
                        folderGranted=where.working is not None and where.working not in asked, notGranted=asked)
        if form == recipes.STEPS:
            made['steps'] = [{'tool': step.get('tool'), 'args': recipes.fill(step.get('args') or {}, filling)}
                             for step in recipes.steps_of(document)]
        else:
            made['prompt'] = recipes.fill(document.get('prompt') or '', filling)
            if document.get('system'):
                made['system'] = recipes.fill(document['system'], filling)
        made.update(tools=tools, settings=settings, yes=list(chosen.yes), roles=roles,
                    tightens=check.get('tightens'), switchedOff=off,
                    unbound=[recipes.ORCHESTRATOR] if unbound else [], canRun=could)
        output.json(made)
        return statuses.OK if could else statuses.USAGE
    lines = [said(_('Recipe'), (kept or document).get('name')), said(_('Form'), recipes.form_words(form))]
    if agent:
        lines += ['', _('Changes'), INDENT + recipes.folder_words(), *check_lines(recipes.check_of(document))]
        for label, path in [(_('Working folder'), where.working), *((_('Further folder'), path)
                                                                     for path in where.allowed)]:
            if path is None:
                continue
            lines.append(INDENT + said(label, path))
            if path in asked:
                lines.append(INDENT * 2 + not_granted_words())
    if form == recipes.STEPS:
        lines += ['', _('Steps, with the variables filled'), *step_lines(document, words, filling)]
    else:
        lines += ['', _('Prompt, with the variables filled'), *block(recipes.fill(document.get('prompt') or '',
                                                                                   filling))]
        if document.get('system'):
            lines += ['', _('System prompt, with the variables filled'), *block(recipes.fill(document['system'],
                                                                                             filling))]
    lines += ['', said(_('Tools'), words.tools(tools))]
    registry = default_registry()
    lines += ['', _('Limits and approval, for a command')]
    for row in settings:
        descriptor = registry.get(row['key']) if row['key'] in registry else None
        value = cell_text(value_words(descriptor, row['value']))
        if row['recipe'] and row['value'] == row['was']:
            value = _('{0}, set by the recipe').format(value)
        elif row['recipe']:
            value = _('{0}, set by the recipe; was {1}').format(value, cell_text(value_words(descriptor, row['was'])))
        if row['yes']:
            value = _('{0}, but not asked for this run: --yes {1}').format(value, row['key'].partition('.')[2])
        lines.append(INDENT + _('{0}: {1}').format(_('{0} ({1})').format(row['label'], row['key']), value))
    role_lines = words.role_lines(document)
    if role_lines:
        lines += ['', _('Roles'), *role_lines]
    lines.append('')
    if could and asked:
        lines.append(_('It can run on a terminal, once each folder no grant holds is granted there for this run.'))
    elif could:
        lines.append(_('It can run.'))
    else:
        lines.append(_('It cannot run:'))
        if unfoldered:
            lines.append(INDENT + no_folder_words())
        if off:
            lines.append(INDENT + _('This recipe needs tools that are switched off: {0}').format(words.tools(off)))
        if unbound:
            lines.append(INDENT + unbound_words())
    for line in lines:
        output.answer(line)
    return statuses.OK if could else statuses.USAGE
