"""A recipe's document, format 1: what it holds, the checks it passes when it is loaded, the settings layer it is,
and how its `{{variable}}` placeholders are filled. Pure: no SQL, no toolkit, nothing of the engine. The stores and
the tools a check needs are handed in.

A document is a JSON object:

- `format` (1), `name` and `description`, words the user gave;
- `variables`, each `{name, type, label?, default?, choices?}`: the type `text`, `number`, `yes_no`, `choice` (with
  its `choices`) or `file` (never a default, so that a shared recipe cannot read a file of its author's choosing); a
  variable with no default must be given a value;
- `roles`, the roles it uses, each bound `{hostId, model}` or null (saved null);
- `settings`, limits and approval values, which may only tighten (`settings_store.check_recipe`);
- `allowedModels` and `tools`, which may only narrow;
- `skills` (step 13, WP-303), with a `prompt` alone: the names of the skills its run is offered, at most `MOST_SKILLS`,
  those of them that are on where it runs; with none named its run has no skills. A name is checked for its form alone,
  so that a skill switched off since keeps no recipe from running;
- `steps`, each `{tool, args}`, replayed with no model; or `prompt` and an optional `system`, an agent's run. Not both;
- `result`, a JSON Schema the final answer must fit; `whenUnattended`, `refuse` (the default) or `fail`;
- `check` (step 9, WP-231), for a recipe that works in a folder alone: `{command, tries?}`, a command run in the run's
  working folder when its model has answered, which must end with exit status 0 for the run to complete (the
  player's). `command` is one line of at most `MOST_COMMAND` characters, never filled: a placeholder or a handle in it
  is refused (`PLACEHOLDER`, `handles.IN_TEXT`), so that no value given when the recipe runs becomes part of a command
  line; nor may it be a command the blocked list refuses (`commands.blocked_text`) or a git that changes a repository
  (`commands.git_refused`), the policy's own readings of a command's words, nothing being run. Whatever else the
  policy decides of it (asked, allowed by a rule, contained) is decided at the run. `tries`, 1 by default and at most
  `MOST_TRIES`, is how many times a failing check is given back to the model to fix the work. A recipe whose `tools`
  leave out `shell` cannot run its check, and is refused;
- `preset`, which no recipe is written with now: `conductor` or `agent` (`agent.presets`), read where a document of
  before holds it.

**A recipe works in a folder** (`works_in_folder`) where it names a tool for files and commands (its `tools`, or a
step's tool: `presets.FILE_TOOLS`), or its `preset` is `agent`: its run has a working folder, given when it is run,
and may have those tools. Such a recipe is a prompt: fixed steps write no file and run no command. No field names a
folder: a path means nothing on another computer, and a file must not grant itself one, so a field that would is
unknown and refused like any other. A recipe that names neither a preset nor tools has Tureen's tools alone.

A check names the field it refuses, numbering a list's items from 1 (`steps[2].args`) and a variable by its name
(`variables.topic.default`). A name the document gave that a finding repeats (an unknown field, a setting's key, a
role's or a tool's name) is shown cleaned and cut (`shown`). At most `MOST_FINDINGS` are given. A step's arguments are
checked against its tool's schema only when they hold no placeholder and no handle: the rest are checked when the run
has filled them (the player's). A handle (`{{text#1}}`, `{"ref": "image#2"}`) must name the result of a step before
it: a kind an earlier step's tool makes, and no more of it than those steps make (an image step may make several, so
images are not counted). A handle's kept form (`{{=text#1}}`, `tools.handles`) is none: it needs no step before it, and
a step that holds no more than that is checked with the text it will send.
"""
import copy
import json
import math
import re
import unicodedata
from gettext import gettext as _, ngettext
from typing import Any, Callable, Iterable, Optional

from ..allowed_entries import merged
from ..settings_descriptors import SettingRefused, finite_number
from ..skill_choice import usable_name
from ..structured import schema_validator
from ..tools import commands, handles
from ..tools.registry import check_arguments
from .presets import AGENT, CONDUCTOR, FILE_TOOLS, sources

FORMAT = 1
# What a recipe may hold: its whole JSON, and how many steps, variables and choices of one variable.
MOST_BYTES = 256 * 1024
MOST_STEPS = 100
MOST_VARIABLES = 50
MOST_CHOICES = 100
# And how many tools, allowed models and roles it may name.
MOST_ITEMS = 100
# And how many skills.
MOST_SKILLS = 64
# The longest a recipe's name, a variable's label and a choice may be, in characters; each is one line.
MOST_NAME = 100
# The longest a check's command may be, in characters; one line.
MOST_COMMAND = 500
# How deep its JSON may nest.
MOST_DEPTH = 32
# How many findings one check gives, and how much of a name the document gave a finding repeats; a field's path.
MOST_FINDINGS = 50
MOST_SHOWN = 60
MOST_FIELD = 200
# The longest a reason in another module's words (a schema's fault) is repeated.
MOST_REASON = 300
# The most bits a whole number may have: JSON's text of a larger one is beyond what Python writes.
MOST_BITS = 13000
STEPS, PROMPT = 'steps', 'prompt'
FORMS = (STEPS, PROMPT)
# The role a prompt's run asks for its model (`settings_store.ORCHESTRATOR`, named here so that a view and a command
# load nothing of the settings store).
ORCHESTRATOR = 'orchestrator'
TYPES = ('text', 'number', 'yes_no', 'choice', 'file')
UNATTENDED = ('refuse', 'fail')
REFUSE = 'refuse'
FIELDS = ('format', 'name', 'description', 'preset', 'variables', 'roles', 'settings', 'allowedModels', 'tools',
          'skills', 'steps', 'prompt', 'system', 'result', 'check', 'whenUnattended')
# The presets a document of before may name (`agent.presets`).
RECIPE_PRESETS = (CONDUCTOR, AGENT)
VARIABLE_FIELDS = ('name', 'type', 'label', 'default', 'choices')
STEP_FIELDS = ('tool', 'args')
# A check's fields; how many times a failing check may be given back to the model at most; the tool that runs it.
CHECK_FIELDS = ('command', 'tries')
MOST_TRIES = 3
SHELL = 'shell'
VARIABLE = re.compile(r'[A-Za-z_][A-Za-z0-9_]{0,63}')
# A placeholder: `{{name}}`, spaces inside the braces allowed. A handle (`{{text#1}}`) is not one: it holds `#`.
PLACEHOLDER = re.compile(r'\{\{\s*([A-Za-z_][A-Za-z0-9_]{0,63})\s*\}\}')
# What `fill` reads, in one pass: braces holding no braces. A placeholder or a handle in text is one of these.
TOKEN = re.compile(r'\{\{[^{}]*\}\}')
# Braces opened inside braces not yet closed: `{{text#{{n}}}}`.
NESTED = re.compile(r'\{\{[^{}]*\{\{')
# A handle's number of more digits than this names no result.
MOST_DIGITS = 9
# The kinds of artifact one call may make more than one of (`generate_image`): their handles are not counted.
MANY = ('image',)
# The joiner of an emoji's parts: the one invisible character a text may hold, and only between emoji.
JOINER = '\u200d'
NON_JOINER = '\u200c'
# Letters and marks that draw nothing: the Hangul fillers, the braille blank, the combining grapheme joiner.
FILLERS = frozenset('\u115f\u1160\u3164\uffa0\u2800\u034f')
# The categories of what is not seen: format characters, separators of lines and paragraphs, controls, characters
# not assigned, for private use, and surrogates.
UNSEEN = ('Cf', 'Zl', 'Zp', 'Cc', 'Cn', 'Co', 'Cs')
# Fields shown as one line of a list, where not even an emoji's joiner is taken: `name`, a label, a choice.
STRICT = re.compile(r'name|variables(\.[A-Za-z_][A-Za-z0-9_]*|\[[0-9]+\])\.(label|choices\[[0-9]+\])')


class RecipeError(ValueError):
    """A recipe, or a value for one of its variables, refused: `field` is what is refused, the message says why."""

    def __init__(self, field: str, message: str):
        super().__init__(message)
        self.field = field


def finding(field: str, message: str) -> dict:
    return {'field': field, 'message': message}


def _unseen(character: str) -> bool:
    code = ord(character)
    return (unicodedata.category(character) in UNSEEN or character in FILLERS
            or 0xFE00 <= code <= 0xFE0D or 0xE0100 <= code <= 0xE01EF)


def _emoji(character: str) -> bool:
    code = ord(character)
    return (0x1F000 <= code <= 0x1FAFF or 0x2600 <= code <= 0x27BF or 0x2B00 <= code <= 0x2BFF
            or code in (0xFE0F, 0x20E3) or unicodedata.category(character) == 'So')


def _written(character: str) -> bool:
    """A letter or a mark of a letter: what a joiner or a non-joiner stands between in writing."""
    return unicodedata.category(character)[0] in 'LM'


def hidden(text: str, joiner: bool = True, letters: bool = False) -> Optional[str]:
    """The first character of `text` a person would not see, or that changes how the rest reads; None when there is
    none. Taken: the tab, the line break, a carriage return just before a line break, and (with `joiner`) the joiner
    of an emoji's parts between two emoji. Refused: every other control, format character (direction marks,
    embeddings, overrides and isolates, zero-width spaces, tags, the byte order mark), line and paragraph separator,
    character not assigned or for private use, the variation selectors but the text and emoji ones (U+FE0E, U+FE0F),
    and the letters that draw nothing (`FILLERS`).

    With `letters`, for words a person types themselves (`agent.own_instructions`, WP-373): the joiner and the
    non-joiner (U+200D, U+200C) are taken between two letters or marks, where Persian and the scripts of India write
    them; anywhere else they are refused as before."""
    for index, character in enumerate(text):
        if character in '\t\n':
            continue
        if letters and character in (JOINER, NON_JOINER) and index and _written(text[index - 1]) \
                and _written(text[index + 1:index + 2] or ' '):
            continue
        if character == '\r':
            if text[index + 1:index + 2] == '\n':
                continue
            return character
        if character == JOINER:
            after = text[index + 1:index + 2]
            if joiner and index and after and _emoji(text[index - 1]) and _emoji(after):
                continue
            return character
        if _unseen(character):
            return character
    return None


def shown(name: Any, most: int = MOST_SHOWN) -> str:
    """A name the document gave, as a finding repeats it: each control, line break and hidden character shown as
    U+FFFD, at most `most` characters (cut with …), `?` when it is empty."""
    text = name if isinstance(name, str) else str(name)
    cut = len(text) > most
    text = ''.join('�' if character in '\t\n\r' or character == JOINER or _unseen(character) else character
                   for character in text[:most - 1 if cut else most])
    if cut:
        text += '…'
    return text or '?'


def fits(variable: dict, value: Any) -> bool:
    """Whether `value` is of the variable's type (a choice's value one of its choices)."""
    kind = variable.get('type')
    if kind == 'text':
        return isinstance(value, str)
    if kind == 'number':
        return finite_number(value)
    if kind == 'yes_no':
        return isinstance(value, bool)
    if kind == 'choice':
        return isinstance(value, str) and value in (variable.get('choices') or ())
    if kind == 'file':
        return value is not None
    return False


def form(document: dict) -> str:
    """Which form a checked recipe is: `steps` or `prompt`."""
    return STEPS if STEPS in document else PROMPT


def when_unattended(document: dict) -> str:
    """What a checked recipe's run does when a call would be asked about and nobody can answer: refuse or fail."""
    return document.get('whenUnattended', REFUSE)


def preset_of(document: Any) -> str:
    """The preset a document of before names: `agent`, else Conductor's (a document that names none, or is not one
    that may be read). Nothing decides from it but `works_in_folder`."""
    return AGENT if isinstance(document, dict) and document.get('preset') == AGENT else CONDUCTOR


def works_in_folder(document: Any) -> bool:
    """Whether a recipe's run works in a folder given when it is run, with the tools for files and commands: it names
    one of them (its `tools`, or a step's `tool`), or its `preset` is `agent` (a document of before)."""
    if not isinstance(document, dict):
        return False
    if preset_of(document) == AGENT:
        return True
    tools = document.get('tools')
    steps = document.get('steps')
    named = [*(tools if isinstance(tools, list) else ()),
             *(step.get('tool') for step in steps if isinstance(step, dict))] if isinstance(steps, list) else \
        list(tools if isinstance(tools, list) else ())
    return any(isinstance(name, str) and name in FILE_TOOLS for name in named)


def folder_words() -> str:
    """What a recipe that works in a folder changes, as every place that shows what a file would do says it."""
    return _('Works in a folder you choose, with the agent’s file and command tools')


def check_of(document: Any) -> Optional[dict]:
    """A checked recipe's check as its run has it, `{command, tries}` (`tries` 1 where the recipe gives none); None
    for a recipe with none, or one that works in no folder."""
    given = document.get('check') if works_in_folder(document) else None
    if not isinstance(given, dict) or not isinstance(given.get('command'), str):
        return None
    tries = given.get('tries', 1)
    return {'command': given['command'], 'tries': tries if type(tries) is int else 1}


# Why a saved recipe cannot run as a sub-agent of a run (`unfit_as_subagent`, WP-261, shared with the window's list
# of the recipes a session's sub-agents may run, WP-262): a list of steps; one that no longer passes its checks; one
# that works in a folder under a run with none; one that needs a tool the run lacks.
UNFIT_STEPS, UNFIT_CHECKS, UNFIT_FOLDER, UNFIT_TOOL = 'steps', 'checks', 'folder', 'tool'
# Why the window says a recipe cannot run where it can see it before a run: no binding of its role orchestrator
# applies, the session's nor the recipe's own (`unfit_words`; the executor decides as the run starts).
UNFIT_ROLE = 'role'


def unfit_as_subagent(document: Any, findings: Callable[[], list], folder: bool,
                      tools: Iterable[str]) -> Optional[tuple]:
    """Why the recipe `document` cannot run as a sub-agent of a run that has `tools` on, and a working folder where
    `folder`, by what the recipe and the run's record decide, in this order: (one of the `UNFIT_` reasons, the tool it
    lacks or None); None where these allow it. `findings()` is what the recipe's checks find, asked only of a prompt
    recipe. Its model, the role orchestrator's as the run's roles and allowed models narrow it, is the executor's to
    decide as it starts."""
    if not isinstance(document, dict) or form(document) != PROMPT:
        return UNFIT_STEPS, None
    if findings():
        return UNFIT_CHECKS, None
    if works_in_folder(document) and not folder:
        return UNFIT_FOLDER, None
    own = document.get('tools')
    needed = list(own) if isinstance(own, list) else []
    if check_of(document) is not None and SHELL not in needed:
        needed.append(SHELL)
    having = set(tools)
    for tool in needed:
        if tool not in having:
            return UNFIT_TOOL, tool
    return None


def unfit_words(reason: str, tool: Optional[str] = None) -> str:
    """Why a recipe cannot run as a sub-agent (`unfit_as_subagent`), as the session's list of them says it."""
    return {UNFIT_STEPS: _('A list of steps cannot run as a sub-agent.'),
            UNFIT_CHECKS: _('It no longer passes its checks.'),
            UNFIT_FOLDER: _('It works in a folder, and runs only where a working folder is chosen.'),
            UNFIT_TOOL: _('It needs the tool {0}, which is not on.').format(tool or ''),
            UNFIT_ROLE: _('No model is bound to its role orchestrator.')}[reason]


def check_words(check: Optional[dict]) -> list:
    """What a recipe's check does (`tightens.check`, `check_of`), as every place that shows what a file would do says
    it: a line that names the command, whole, and, where the model may be told to fix the work more than once, a
    line that says how many times. Each place shows the command as it shows a command elsewhere, on one line."""
    if not isinstance(check, dict) or not isinstance(check.get('command'), str):
        return []
    made = [_('When the run ends, runs this command in the folder: {command}').format(command=check['command'])]
    tries = check.get('tries', 1)
    if type(tries) is int and tries > 1:
        made.append(ngettext('If it fails, the model is told and may fix the work, {tries} time, before the run fails.',
                             'If it fails, the model is told and may fix the work, up to {tries} times, before the run '
                             'fails.', tries).format(tries=tries))
    return made


def fix_note(command: Any, content: Any) -> str:
    """What a model reads of its recipe's check that failed, as the user's words after its answer
    (`chat_run.context_of`): the command, and its result as the `shell` tool gave it (its exit status and the end of
    its output, cut to the tool's own bound), then to fix the work. Words a model reads: English."""
    shown = ' '.join(str(command or '').split())
    return (f'The recipe\'s check failed: Tureen ran its command, {shown}, in your working folder after your answer, '
            'and it did not end with exit status 0. Its result:\n'
            f'{content if isinstance(content, str) else ""}\n\n'
            'Fix the work so that the check passes, then answer again. The check runs again when you answer.')


def steps_of(document: dict) -> list:
    """A recipe's steps that are objects, in order."""
    return [step for step in document.get('steps') or () if isinstance(step, dict)]


def roles_used(document: dict) -> list:
    """The roles a recipe uses: those it names, then those its steps name as text with no placeholder; a prompt's
    run asks the orchestrator, so a prompt uses it."""
    found = [name for name in document.get('roles') or {}]
    if form(document) == PROMPT and ORCHESTRATOR not in found:
        found.append(ORCHESTRATOR)
    for step in steps_of(document):
        role = (step.get('args') or {}).get('role') if isinstance(step.get('args'), dict) else None
        if isinstance(role, str) and role and not PLACEHOLDER.search(role) and role not in found:
            found.append(role)
    return found


def run_tools(document: dict) -> Optional[list]:
    """The tools a run of the recipe needs its session to have on: the recipe's own, else its steps' tools; None for
    a prompt that names none (it takes the session's as they are)."""
    if isinstance(document.get('tools'), list):
        return list(document['tools'])
    if form(document) == STEPS:
        return list(dict.fromkeys(step.get('tool') for step in steps_of(document) if isinstance(step.get('tool'), str)))
    return None


def type_words(kind: str) -> str:
    """A variable's type, in words."""
    return {'text': _('Text'), 'number': _('Number'), 'yes_no': _('Yes/No'), 'choice': _('Choice'),
            'file': _('File')}.get(kind, str(kind))


def form_words(kind: str) -> str:
    """A recipe's form, in words: fixed steps, or a prompt."""
    return _('Steps') if kind == STEPS else _('Prompt')


def value_words(value: Any) -> str:
    """A setting's or a default's value in words: yes or no, none, or as a placeholder puts it in text."""
    if isinstance(value, bool):
        return _('Yes') if value else _('No')
    if value is None:
        return _('None')
    return text_of(value)


def _fillable(document: dict) -> list:
    """(field, value) of what a recipe fills: its steps' arguments, or its prompt and system prompt."""
    steps = document.get('steps')
    if isinstance(steps, list):
        return [(f'steps[{number}].args', step.get('args')) for number, step in enumerate(steps, 1)
                if isinstance(step, dict)]
    return [(name, document[name]) for name in ('prompt', 'system') if isinstance(document.get(name), str)]


def _strings(value: Any) -> Iterable[str]:
    """Every string a value holds, its objects' keys left out (they are not filled)."""
    if isinstance(value, str):
        yield value
    elif isinstance(value, dict):
        for inner in value.values():
            yield from _strings(inner)
    elif isinstance(value, list):
        for inner in value:
            yield from _strings(inner)


def uses(document: dict) -> list:
    """The variables a recipe's placeholders name, each once, in the order they are first used."""
    found: list = []
    for _field, value in _fillable(document):
        for text in _strings(value):
            for match in PLACEHOLDER.finditer(text):
                if match.group(1) not in found:
                    found.append(match.group(1))
    return found


def text_of(value: Any) -> str:
    """A variable's value as a placeholder in text puts it: text as it is, a number and yes or no as JSON writes them
    (`6`, `2.5`, `true`), anything else as compact JSON."""
    return value if isinstance(value, str) else json.dumps(value, ensure_ascii=False, separators=(',', ':'))


def _missing(name: str) -> RecipeError:
    return RecipeError(f'variables.{name}', _('{field}: this variable needs a value.').format(field=f'variables.{name}'))


def fill(value: Any, values: dict, handle: Optional[Callable[[str], Any]] = None) -> Any:
    """`value` (a prompt's text, or a step's arguments: any JSON) with each `{{name}}` replaced by `values[name]` and,
    when `handle` is given, each handle in text (`{{text#1}}`, `{{decision#3.answers.fit}}`) by what `handle` gives for
    the text inside its braces, its spaces taken off (`text#1`, `decision#3.answers.fit`); a copy. Both are replaced in
    one pass over each string, so what is put in is never read again: neither a variable's value that holds
    `{{text#1}}` nor a handle's text that holds `{{name}}` is filled. In text a value is put in as text (`text_of`).
    A string inside arguments (an object or a list) that is one placeholder and nothing else is replaced by the value
    itself, a copy keeping its type: `{"count": "{{n}}"}` with n 3 gives `{"count": 3}`; one that is a handle and
    nothing else, by what `handle` gave. Objects' keys are not filled, nor `{"ref": handle}` (the executor's). With no
    `handle`, handles are left as they are (to show what a run would do). A handle's kept form (`{{=text#1}}`) loses one
    `=` in the same pass where handles are replaced, and is left as it is where they are left. RecipeError for a
    placeholder `values` has no value for; whatever `handle` raises, as it is.

    The player (`agent.player`) fills a step with its resolver as `handle`, and writes its call marked filled
    (`Executor.write_calls(filled=True)`), so that the executor does not put in `{{handle}}` text again: a filled text
    that holds `{{text#1}}` reaches the tool as that text. `{"ref": handle}` is still the executor's to replace."""
    def token(match) -> str:
        found = match.group(0)
        placeholder = PLACEHOLDER.fullmatch(found)
        if placeholder is not None:
            name = placeholder.group(1)
            if name not in values:
                raise _missing(name)
            return text_of(values[name])
        if handle is None:
            return found
        given = handle
        return handles.replaced(found, lambda named, path: text_of(given(named + path)))

    def inner(found: Any) -> Any:
        if isinstance(found, str):
            whole = PLACEHOLDER.fullmatch(found)
            if whole is not None:
                if whole.group(1) not in values:
                    raise _missing(whole.group(1))
                return copy.deepcopy(values[whole.group(1)])
            named = handles.IN_TEXT.fullmatch(found)
            if named is not None and handle is not None:
                return copy.deepcopy(handle(named.group(1) + named.group(2)))
            return TOKEN.sub(token, found)
        if handles.is_ref(found):
            return dict(found)
        if isinstance(found, dict):
            return {key: inner(item) for key, item in found.items()}
        if isinstance(found, list):
            return [inner(item) for item in found]
        return found
    return TOKEN.sub(token, value) if isinstance(value, str) else inner(value)


def values(document: dict, given: dict) -> dict:
    """The value of each of a checked recipe's variables: the one `given`, else its default. RecipeError naming the
    variable for a name the recipe has not, a value of another type or not among the choices, and a variable with no
    default given none."""
    declared = {variable['name']: variable for variable in document.get('variables', [])}
    for name in given:
        if name not in declared:
            field = f'variables.{shown(name)}'
            raise RecipeError(field, _('{field}: the recipe has no variable of this name.').format(field=field))
    made: dict = {}
    for name, variable in declared.items():
        field = f'variables.{name}'
        if name in given:
            value = given[name]
            if variable['type'] == 'choice' and isinstance(value, str) and not fits(variable, value):
                raise RecipeError(field, _('{field}: this is not one of the choices.').format(field=field))
            if not fits(variable, value):
                raise RecipeError(field, _('{field}: this does not fit the type {type}.').format(
                    field=field, type=variable['type']))
            made[name] = value
        elif 'default' in variable:
            made[name] = variable['default']
        else:
            raise _missing(name)
    return made


def layer(document: dict) -> dict:
    """A checked recipe's values as the settings store's recipe layer takes them (`resolve_all`, `resolve_role`,
    `allowed`): its settings as `overrides`, its `allowedModels`, and its roles that are bound. A part it does not
    give is left out, so that it narrows nothing."""
    made: dict = {}
    if document.get('settings'):
        made['overrides'] = dict(document['settings'])
    if 'allowedModels' in document:
        made['allowedModels'] = [dict(entry) for entry in document['allowedModels']]
    bound = {name: dict(binding) for name, binding in (document.get('roles') or {}).items() if binding}
    if bound:
        made['roles'] = bound
    return made


def tightening(document: dict, settings, profile: str) -> dict:
    """What a checked recipe would change for a run of `profile`, for a person to see before it is stored: each of
    its settings with the value it gives, the value the layers below it give (`was`) and whether it tightens (a
    setting with a direction, made stricter; a setting with none is only replaced), the models it lets that run use
    (`allowedModels`, null when it narrows none) and the tools it switches on (`tools`, null); and, for a recipe that
    works in a folder alone, `worksInFolder` true: its run works in a folder chosen when it runs, with the tools for
    files and commands (`folder_words`), and its `check` where it has one (`check_of`, `check_words`)."""
    recipe = layer(document)
    changed = []
    for key, value in (document.get('settings') or {}).items():
        descriptor = settings.registry.get(key)
        was = settings.resolve(key, profile).value
        changed.append({'key': key, 'value': value, 'was': was,
                        'tightens': descriptor.is_policy and value != was and not descriptor.looser(value, was)})
    made: dict = {'settings': changed, 'allowedModels': None, 'tools': None}
    if 'allowedModels' in document:
        made['allowedModels'] = [{'hostId': host_id, 'model': model}
                                 for host_id, model in settings.allowed(profile, recipe=recipe)]
    if 'tools' in document:
        made['tools'] = list(document['tools'])
    if works_in_folder(document):
        made['worksInFolder'] = True
    check = check_of(document)
    if check is not None:
        made['check'] = check
    return made


class _Full(Exception):
    """As many findings as one check gives."""


def _child(field: str, key: str) -> str:
    return f'{field}.{shown(key)}' if field else shown(key)


def _fault(document: Any, whole: str = 'recipe') -> Optional[tuple]:
    """(field, words) of the first part of `document` JSON cannot hold, in the order it is written, or that nests
    deeper than `MOST_DEPTH`; None when it is plain JSON. Walked without recursion, so no depth makes it fail. A key
    of the document itself that is no text is found at `whole`, the document's field."""
    deep = _('{field}: is nested more than {most} levels deep.')
    value_words = _('{field}: holds a value JSON cannot hold, such as NaN or Infinity.')
    text_words = _('{field}: holds text that is not valid Unicode.')
    stack: list = [(document, '', 0)]
    while stack:
        value, field, depth = stack.pop()
        if depth > MOST_DEPTH:
            return field, deep
        if isinstance(value, dict):
            children = []
            for key, inner in value.items():
                if not isinstance(key, str):
                    return field or whole, value_words
                if not _unicode(key):
                    return _child(field, key), text_words
                children.append((inner, _child(field, key), depth + 1))
            stack.extend(reversed(children))
        elif isinstance(value, list):
            stack.extend(reversed([(inner, f'{field}[{number}]', depth + 1) for number, inner in enumerate(value, 1)]))
        elif isinstance(value, str):
            if not _unicode(value):
                return field, text_words
        elif isinstance(value, bool) or value is None:
            pass
        elif isinstance(value, int):
            if value.bit_length() > MOST_BITS:
                return field, value_words
        elif not isinstance(value, float) or not math.isfinite(value):
            return field, value_words
    return None


def _unicode(text: str) -> bool:
    try:
        text.encode('utf-8')
    except UnicodeEncodeError:
        return False
    return True


class _Check:
    """The checks of one document, gathering what they find, for each of `profiles` (a recipe's, the one its run will
    have). A saved agent's are a subclass (`agent.saved`): `WHOLE` is the field a finding of the whole document names,
    `newest` the newest format this version reads, and `narrows` whether its settings may only tighten, its allowed
    models only narrow and its roles bind only models each profile allows, as a recipe's always do."""

    WHOLE = 'recipe'
    newest = FORMAT
    narrows = True

    def __init__(self, document: Any, tools, settings, profiles: tuple):
        self.document = document
        self.tools = tools
        self.settings = settings
        self.profiles = profiles
        self.found: list = []

    def add(self, field: str, message: str, **names) -> None:
        """A finding at `field` (cut to `MOST_FIELD`), `message` given it and `names`; `_Full` once there are as many
        as one check gives, with a last one that says so."""
        if len(self.found) >= MOST_FINDINGS:
            self.found.append(finding(self.WHOLE, _('{field}: there is more to fix than these {most} findings.').format(
                field=self.WHOLE, most=MOST_FINDINGS)))
            raise _Full
        field = shown(field, MOST_FIELD)
        self.found.append(finding(field, message.format(field=field, **names)))

    def run(self) -> list:
        try:
            self._run()
        except _Full:
            pass
        return self.found

    def _run(self) -> None:
        document = self.document
        if not isinstance(document, dict):
            self.add('recipe', _('{field}: must be a JSON object.'))
            return
        fault = _fault(document)
        if fault is not None:
            self.add(fault[0] or 'recipe', fault[1], most=MOST_DEPTH)
            return
        size = len(json.dumps(document, ensure_ascii=False).encode('utf-8'))
        if size > MOST_BYTES:
            self.add('recipe', _('{field}: it is {size} KiB, and a recipe may hold at most {most} KiB.'),
                     size=-(-size // 1024), most=MOST_BYTES // 1024)
            return
        if not self._format():
            return
        for name in document:
            if name == 'speed':
                self.add(name, _('{field}: a recipe may not ask for Fast, which costs about twice as much. Leave it out: '
                                 'a recipe runs at Standard speed.'))
            elif name not in FIELDS:
                self.add(shown(name), _('{field}: a recipe has no such field.'))
        self._name()
        self._text('description', document.get('description'), lines=True, needed=False)
        if 'preset' in document and document['preset'] not in RECIPE_PRESETS:
            self.add('preset', _('{field}: must be conductor or agent.'))
        declared = self._variables()
        entries = self._allowed_models()
        self._roles(entries)
        self._settings()
        tools = self._tools()
        self._skills()
        self._body(tools)
        self._result()
        self._check(tools)
        if 'whenUnattended' in document and document['whenUnattended'] not in UNATTENDED:
            self.add('whenUnattended', _('{field}: must be refuse or fail.'))
        self._hidden(document, '')
        self._used(declared)

    # Shape.

    def _format(self) -> bool:
        """False when nothing more can be judged: the format is another version's."""
        if 'format' not in self.document:
            self.add('format', _('{field}: this field is needed.'))
            return True
        given = self.document['format']
        if not isinstance(given, int) or isinstance(given, bool) or given < 1:
            self.add('format', _('{field}: must be a whole number: 1 for this version of Tureen.'))
            return True
        if given > self.newest:
            self.add('format', self._newer_words(), format=given if given < 10 ** 9 else '…')
            return False
        return True

    def _newer_words(self) -> str:
        return _('{field}: this recipe was made by a newer version of Tureen (format {format}). Update Tureen to use '
                 'it.')

    def _text(self, field: str, value: Any, lines: bool, needed: bool, most: Optional[int] = None) -> bool:
        """Whether `value` is text as a field of words wants it; what it is not is found."""
        if value is None and not needed:
            return False
        if value is None:
            self.add(field, _('{field}: this field is needed.'))
            return False
        if not isinstance(value, str):
            self.add(field, _('{field}: must be text.'))
            return False
        if needed and not value.strip():
            self.add(field, _('{field}: must not be empty.'))
            return False
        if not lines and ('\n' in value or '\r' in value):
            self.add(field, _('{field}: must be one line.'))
            return False
        if most is not None and len(value) > most:
            self.add(field, _('{field}: must hold at most {most} characters.'), most=most)
            return False
        return True

    def _name(self) -> None:
        name = self.document.get('name')
        if not self._text('name', name, lines=False, needed=True, most=MOST_NAME):
            return
        if name != name.strip():
            self.add('name', _('{field}: must not begin or end with a space.'))
        if unicodedata.normalize('NFC', name) != name:
            self.add('name', _('{field}: is not in Unicode’s composed form (NFC). Save it again as NFC.'))

    def _list(self, field: str, most: int) -> Optional[list]:
        value = self.document.get(field)
        if value is None:
            if field in self.document:
                self.add(field, _('{field}: must be a list.'))
            return None
        if not isinstance(value, list):
            self.add(field, _('{field}: must be a list.'))
            return None
        if len(value) > most:
            self.add(field, _('{field}: may hold at most {most} items.'), most=most)
            return None
        return value

    def _object(self, field: str, value: Any) -> bool:
        if not isinstance(value, dict):
            self.add(field, _('{field}: must be an object.'))
            return False
        return True

    def _unknown(self, field: str, value: dict, known: tuple) -> None:
        for name in value:
            if name not in known:
                self.add(_child(field, name), _('{field}: there is no such field here.'))

    # Variables.

    def _variables(self) -> dict:
        """The variables declared well enough to be used, by name."""
        declared: dict = {}
        for number, variable in enumerate(self._list('variables', MOST_VARIABLES) or (), 1):
            field = f'variables[{number}]'
            if not self._object(field, variable):
                continue
            name = variable.get('name')
            if not isinstance(name, str) or not VARIABLE.fullmatch(name):
                self.add(f'{field}.name', _('{field}: a variable’s name begins with a letter or _ and holds only '
                                            'letters, digits and _, at most 64 of them.'))
                continue
            field = f'variables.{name}'
            if name in declared:
                self.add(field, _('{field}: this is named twice.'))
                continue
            declared[name] = variable
            self._unknown(field, variable, VARIABLE_FIELDS)
            self._text(f'{field}.label', variable.get('label'), lines=False, needed=False, most=MOST_NAME)
            kind = variable.get('type')
            if kind not in TYPES:
                self.add(f'{field}.type', _('{field}: the type is one of text, number, yes_no, choice and file.'))
                continue
            if kind == 'choice':
                self._choices(field, variable.get('choices'))
            elif 'choices' in variable:
                self.add(f'{field}.choices', _('{field}: only a choice variable has choices.'))
            if 'default' in variable:
                default = variable['default']
                if kind == 'file':
                    self.add(f'{field}.default', _('{field}: a file variable has no default, so that a recipe never '
                                                   'reads a file its author chose.'))
                elif kind == 'choice' and isinstance(default, str) and not fits(variable, default):
                    self.add(f'{field}.default', _('{field}: this is not one of the choices.'))
                elif not fits(variable, default):
                    self.add(f'{field}.default', _('{field}: this does not fit the type {type}.'), type=kind)
        return declared

    def _choices(self, field: str, choices: Any) -> None:
        field = f'{field}.choices'
        if (not isinstance(choices, list) or not choices or len(choices) > MOST_CHOICES
                or not all(isinstance(choice, str) and choice.strip() for choice in choices)
                or len(set(choices)) != len(choices)):
            self.add(field, _('{field}: a choice variable needs a list of choices: 1 to {most}, each one different '
                              'text.'), most=MOST_CHOICES)
            return
        for number, choice in enumerate(choices, 1):
            self._text(f'{field}[{number}]', choice, lines=False, needed=True, most=MOST_NAME)

    def _used(self, declared: dict) -> None:
        """Every variable used is declared (one finding for each, where it is first used) and every one declared is
        used; a key holds no placeholder, a handle's reference none, and braces are not opened inside a handle's."""
        first: dict = {}
        for field, value in _fillable(self.document):
            for place, name in self._placements(field, value):
                first.setdefault(name, place)
        for name, place in first.items():
            if name not in declared:
                self.add(place, _('{field}: the variable {name} is used here and not declared.'), name=name)
        for name in declared:
            if name not in first:
                self.add(f'variables.{name}', _('{field}: this variable is declared and never used.'))

    def _placements(self, field: str, value: Any) -> Iterable[tuple]:
        """(field, name) of each placeholder in what the recipe fills; what may not hold one is found on the way."""
        if isinstance(value, str):
            if NESTED.search(value):
                self.add(field, _('{field}: braces are opened inside braces: a placeholder may not stand inside a '
                                  'handle, nor a handle inside a placeholder.'))
            for match in PLACEHOLDER.finditer(value):
                yield field, match.group(1)
        elif isinstance(value, dict):
            reference = value.get('ref')
            if isinstance(reference, str) and '{{' in reference:
                self.add(f'{field}.ref', _('{field}: a handle’s reference is written as it is, and may not hold a '
                                           'placeholder.'))
            for key, inner in value.items():
                place = _child(field, key)
                if '{{' in key and (PLACEHOLDER.search(key) or handles.IN_TEXT.search(key)):
                    self.add(place, _('{field}: a key is never filled, so it may not hold a placeholder.'))
                yield from self._placements(place, inner)
        elif isinstance(value, list):
            for number, inner in enumerate(value, 1):
                yield from self._placements(f'{field}[{number}]', inner)

    # Settings, roles, allowed models and tools.

    def _settings(self) -> None:
        given = self.document.get('settings')
        if given is None:
            if 'settings' in self.document:
                self.add('settings', _('{field}: must be an object.'))
            return
        if not self._object('settings', given) or self.settings is None:
            return
        for key, value in given.items():
            try:
                self._setting(key, value)
            except SettingRefused as exc:
                # The store's words name the key: as a finding repeats it.
                self.add(f'settings.{shown(key)}', _('{field}: {reason}'), reason=str(exc).replace(key, shown(key))
                         if key else str(exc))

    def _setting(self, key: str, value: Any) -> None:
        """SettingRefused for a setting the document may not hold: one a run may not set, or that does not tighten
        what the layers below give each profile (Rule 2)."""
        for profile in self.profiles:
            self.settings.check_recipe({'overrides': {key: value}}, profile)

    def _host(self, field: str, host_id: Optional[str]) -> bool:
        """Whether a host named exists; that it does not is found."""
        if host_id is None or self.settings is None or self.settings.has_host(host_id):
            return True
        self.add(field, _('{field}: names a host that does not exist.'))
        return False

    def _entry(self, field: str, entry: Any) -> bool:
        """Whether an allowed-models entry is `{hostId, model}`, each a name or null, a model only on a host."""
        if not isinstance(entry, dict) or set(entry) != {'hostId', 'model'}:
            self.add(field, _('{field}: must be an object of hostId and model.'))
            return False
        host_id, model = entry['hostId'], entry['model']
        good = True
        if host_id is not None and not (isinstance(host_id, str) and host_id):
            self.add(f'{field}.hostId', _('{field}: must be a host’s id, or null for any host.'))
            good = False
        if model is not None and not (isinstance(model, str) and model):
            self.add(f'{field}.model', _('{field}: must be a model’s name, or null for any model on the host.'))
            good = False
        if good and host_id is None and model is not None:
            self.add(field, _('{field}: names a model on no host.'))
            good = False
        return good

    def _allowed_models(self) -> Optional[list]:
        """The recipe's allowed models when each entry is one (as the settings store may be handed them); None when
        it names none, or one is not."""
        entries = self._list('allowedModels', MOST_ITEMS)
        if entries is None:
            return None
        formed = [self._entry(f'allowedModels[{number}]', entry) for number, entry in enumerate(entries, 1)]
        if self.settings is not None:
            allowed = [self.settings.allowed(profile) for profile in self.profiles] if self.narrows else []
            for number, (entry, good) in enumerate(zip(entries, formed), 1):
                field = f'allowedModels[{number}]'
                if not good or not self._host(field, entry['hostId']) or not allowed:
                    continue
                wanted = (entry['hostId'], entry['model'])
                if any(merged(each, [wanted]) != [wanted] for each in allowed):
                    self.add(field, self._wider_words())
        return entries if all(formed) else None

    def _wider_words(self) -> str:
        return _('{field}: allows what the allowed models do not, and a recipe may only narrow them.')

    def _allows(self, binding: dict, entries: Optional[list]) -> bool:
        """Whether each profile allows the model `binding` names, `entries` (the document's allowed models, None where
        it names none) narrowing it."""
        recipe = {'allowedModels': entries} if entries is not None else None
        try:
            return all(self.settings.is_allowed(profile, binding['hostId'], binding['model'], recipe=recipe)
                       for profile in self.profiles)
        except SettingRefused:
            return False

    def _roles(self, entries: Optional[list]) -> None:
        roles = self.document.get('roles')
        if roles is None:
            if 'roles' in self.document:
                self.add('roles', _('{field}: must be an object.'))
            return
        if not self._object('roles', roles):
            return
        if len(roles) > MOST_ITEMS:
            self.add('roles', _('{field}: may hold at most {most} items.'), most=MOST_ITEMS)
            return
        for name, binding in roles.items():
            field = _child('roles', name)
            if self.settings is not None and self.settings.role(name) is None:
                self.add(field, _('{field}: there is no role named {name}.'), name=shown(name))
                continue
            if binding is None:
                continue
            if not isinstance(binding, dict) or set(binding) != {'hostId', 'model'}:
                self.add(field, _('{field}: must be null or an object of hostId and model.'))
                continue
            if not all(isinstance(part, str) and part for part in binding.values()):
                self.add(field, _('{field}: hostId and model must each be text.'))
                continue
            if self.settings is None or not self._host(field, binding['hostId']):
                continue
            if self.narrows and not self._allows(binding, entries):
                self.add(field, self._unfit_role_words())

    def _unfit_role_words(self) -> str:
        return _('{field}: binds the role to a model this recipe may not use.')

    def _tools(self) -> Optional[list]:
        """The tools the recipe names, when it names them; None when it does not (every tool of its run). Each is
        one a recipe's run may name (`ToolRegistry.listed` with `presets.sources`): a tool for files and commands
        makes it a recipe that works in a folder."""
        tools = self._list('tools', MOST_ITEMS)
        if tools is None:
            return None
        listed = self._listed() if self.tools is not None else ()
        seen: list = []
        for number, name in enumerate(tools, 1):
            field = f'tools[{number}]'
            if not isinstance(name, str) or not name:
                self.add(field, _('{field}: must be text.'))
            elif name in seen:
                self.add(field, _('{field}: this is named twice.'))
            else:
                seen.append(name)
                if self.tools is not None and name not in listed:
                    self._no_tool(field, name)
        return seen

    def _skills(self) -> None:
        """The skills the recipe names, each a skill's name by its form (`skill_choice.usable_name`) and named once."""
        names = self._list('skills', MOST_SKILLS)
        for number, name in enumerate(names or (), 1):
            field = f'skills[{number}]'
            if not usable_name(name):
                self._no_name(field)
            elif name in (names or ())[:number - 1]:
                self.add(field, _('{field}: this is named twice.'))

    def _no_name(self, field: str) -> None:
        self.add(field, _('{field}: must be a skill’s name: 1 to 64 letters, digits, hyphens, underscores and dots, '
                          'not beginning with a dot.'))

    def _listed(self) -> list:
        """The tools the document may name: those a recipe's run may."""
        return self.tools.listed(sources())

    def _no_tool(self, field: str, name: str) -> None:
        """A tool the recipe names that is not registered: why, where its source can say (an outside server's tool
        switched off, not accepted or gone: `ToolRegistry.explain`); else that there is none."""
        explain = getattr(self.tools, 'explain', None)
        why = explain(name) if explain is not None else None
        if why is not None:
            self.add(field, '{field}: {why}', why=why)
        else:
            self.add(field, _('{field}: there is no tool named {tool}.'), tool=shown(name))

    # Steps or a prompt.

    def _body(self, tools: Optional[list]) -> None:
        document = self.document
        has_steps, has_prompt = 'steps' in document, 'prompt' in document
        if has_steps and has_prompt:
            self.add('steps', _('{field}: a recipe has steps or a prompt, not both.'))
            return
        if not has_steps and not has_prompt:
            self.add('steps', _('{field}: a recipe needs steps or a prompt.'))
            return
        if has_steps and works_in_folder(document):
            self.add('steps', _('{field}: a recipe that works in a folder, with tools for files and commands, has a '
                                'prompt, not steps: a recipe’s fixed steps write no file and run no command.'))
            return
        if has_prompt:
            self._text('prompt', document['prompt'], lines=True, needed=True)
            self._text('system', document.get('system'), lines=True, needed=False)
            return
        if 'system' in document:
            self.add('system', _('{field}: a system prompt goes with a prompt, not with steps.'))
        if 'skills' in document:
            self.add('skills', _('{field}: skills go with a prompt, not with steps.'))
        steps = self._list('steps', MOST_STEPS)
        if steps is None:
            return
        if not steps:
            self.add('steps', _('{field}: must not be empty.'))
            return
        made: dict = {}  # how many of each kind of artifact the steps before make
        for number, step in enumerate(steps, 1):
            field = f'steps[{number}]'
            if not self._object(field, step):
                continue
            self._unknown(field, step, STEP_FIELDS)
            args = step.get('args', {})
            if not isinstance(args, dict):
                self.add(f'{field}.args', _('{field}: must be an object.'))
                args = None
            tool = self._step_tool(field, step.get('tool'), tools)
            if args is not None and self.tools is not None:
                self._handles(f'{field}.args', args, made)
                if tool is not None and not _placed(args):
                    self._arguments(f'{field}.args', tool, handles.replaced(args, lambda *_named: None))
            kind = tool.kind if tool is not None else None
            if kind is not None:
                made[kind] = made.get(kind, 0) + 1

    def _step_tool(self, field: str, name: Any, tools: Optional[list]):
        """The step's tool, when it is one that exists (None when there is none, or none to look in)."""
        field = f'{field}.tool'
        if name is None:
            self.add(field, _('{field}: this field is needed.'))
            return None
        if not isinstance(name, str) or not name:
            self.add(field, _('{field}: must be text.'))
            return None
        if tools is not None and name not in tools:
            self.add(field, _('{field}: {tool} is not among the recipe’s tools.'), tool=shown(name))
        if self.tools is None:
            return None
        if name not in self.tools.listed():
            self._no_tool(field, name)
            return None
        return self.tools.tool_set([name]).get(name)

    def _arguments(self, field: str, tool, args: dict) -> None:
        _repaired, error = check_arguments(tool, args)
        if error is not None:
            self.add(field, _('{field}: these do not fit {tool}: {reason}'), tool=tool.name,
                     reason=shown(error, MOST_REASON))

    def _handles(self, field: str, args: Any, made: dict) -> None:
        """Each handle in a step's arguments names what a step before it may make: one result for each earlier step
        whose tool makes that kind (any number of images). An upper bound only: a tool may store nothing, and the run
        (`agent.player`) numbers what its steps stored and fails a step whose handle names nothing."""
        named: list = []
        for value in _walk(args):
            if handles.is_ref(value):
                named.append(value['ref'])
            elif isinstance(value, str):
                named += [match.group(1) for match in handles.IN_TEXT.finditer(value)]
        for handle in dict.fromkeys(named):
            kind, number = handle.split('#')
            if (len(number) > MOST_DIGITS or made.get(kind, 0) == 0 or int(number) < 1
                    or kind not in MANY and int(number) > made[kind]):
                self.add(field, _('{field}: {handle} names no result of a step before this one.'), handle=shown(handle))

    # The result and what is shown.

    def _result(self) -> None:
        if 'result' not in self.document:
            return
        try:
            schema_validator(self.document['result'])
        except Exception as exc:  # whatever building a validator from it raises: it is not one
            self.add('result', _('{field}: is not a JSON Schema an answer can be checked against: {reason}'),
                     reason=shown(str(exc) or type(exc).__name__, MOST_REASON))

    def _check(self, tools: Optional[list]) -> None:
        """A check (see the module): only a recipe's that works in a folder; an object of `command` and `tries`; its
        command one line, never filled, and none the policy refuses for its words alone; `tries` 1 to `MOST_TRIES`;
        and `shell` among the recipe's tools where it names them."""
        document = self.document
        if 'check' not in document:
            return
        if not works_in_folder(document):
            self.add('check', _('{field}: only a recipe that works in a folder has a check: it runs a command in the '
                                'folder its run works in.'))
            return
        given = document['check']
        if not self._object('check', given):
            return
        self._unknown('check', given, CHECK_FIELDS)
        command = given.get('command')
        if self._text('check.command', command, lines=False, needed=True, most=MOST_COMMAND):
            self._command(command)
        if 'tries' in given:
            tries = given['tries']
            if type(tries) is not int or not 1 <= tries <= MOST_TRIES:
                self.add('check.tries', _('{field}: must be a whole number from 1 to {most}.'), most=MOST_TRIES)
        if tools is not None and SHELL not in tools:
            self.add('check', _('{field}: the recipe’s tools leave out {tool}, which runs the check.'), tool=SHELL)

    def _command(self, command: str) -> None:
        """A check's command, by its words alone, as the policy reads a command's (`tools.commands`): no placeholder
        or handle, nothing on the blocked list, no git that changes a repository. Nothing is run."""
        field = 'check.command'
        if PLACEHOLDER.search(command) or handles.IN_TEXT.search(command):
            self.add(field, _('{field}: a check’s command is never filled, so it may not hold a placeholder: a value '
                              'given when the recipe runs must not become part of a command line.'))
            return
        found = commands.blocked_text(command)
        if found is not None:
            self.add(field, _('{field}: the command is on Tureen’s blocked list ({found}), so it may not run, whatever '
                              'is allowed.'), found=shown(found))
        refused = commands.git_refused(commands.parse(command))
        if refused is not None:
            self.add(field, _('{field}: it runs {git}, and a command may run git only to read: a change to a '
                              'repository is the git tool’s.'), git=shown(refused))

    def _hidden(self, value: Any, field: str) -> None:
        """Every string the recipe holds, its objects' keys too, is free of hidden characters; a name, a label and a
        choice hold not even an emoji's joiner."""
        if isinstance(value, str):
            character = hidden(value, joiner=not STRICT.fullmatch(field))
            if character is not None:
                self.add(field or self.WHOLE, _('{field}: holds a hidden character, U+{code}. Remove it.'),
                         code=f'{ord(character):04X}')
        elif isinstance(value, dict):
            for key, inner in value.items():
                self._hidden(key, _child(field, key))
                self._hidden(inner, _child(field, key))
        elif isinstance(value, list):
            for number, inner in enumerate(value, 1):
                name = inner.get('name') if field == 'variables' and isinstance(inner, dict) else None
                self._hidden(inner, f'variables.{name}' if isinstance(name, str) and VARIABLE.fullmatch(name)
                             else f'{field}[{number}]')


def _walk(value: Any) -> Iterable[Any]:
    yield value
    if isinstance(value, dict) and not handles.is_ref(value):
        for inner in value.values():
            yield from _walk(inner)
    elif isinstance(value, list):
        for inner in value:
            yield from _walk(inner)


def _placed(args: Any) -> bool:
    """Whether a step's arguments hold a placeholder or a handle (a kept form is neither): then they are checked once
    filled, at run time."""
    for value in _walk(args):
        if handles.is_ref(value):
            return True
        if isinstance(value, str) and (PLACEHOLDER.search(value) or handles.IN_TEXT.search(value)):
            return True
    return False


def check(document: Any, tools=None, settings=None, profile: str = 'agent') -> list:
    """What is wrong with a recipe, as findings `{field, message}`, in the order the fields are checked, at most
    `MOST_FINDINGS` and one more that says there are more; none when it may be stored and run. `tools` is the tool
    registry (`ToolRegistry`), of whose tools it may name those a recipe's run may (`listed` with
    `presets.sources`): without it no tool, no step's arguments and no handle's kind is checked.
    `settings` is
    the settings store (`SettingsDatabase`): without it no setting, role, host or allowed model is checked against
    what is stored. `profile` is the profile the recipe's run will have."""
    return _Check(document, tools, settings, (profile,)).run()


def checked(document: Any, tools=None, settings=None, profile: str = 'agent') -> dict:
    """The document, when `check` finds nothing; else RecipeError for the first finding."""
    found = check(document, tools, settings, profile)
    if found:
        raise RecipeError(found[0]['field'], found[0]['message'])
    return document
