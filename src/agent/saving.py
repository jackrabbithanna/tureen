"""A recipe made in the window (WP-115): a finished run's calls as fixed steps, or a tab's task as a prompt. Pure: no
widgets, nothing of the engine. The save dialog fills these and sends the document to `recipes/put`, which checks it.

**Steps.** Each call of the run that ended `ok`, in order, is a step (`Call`, gathered by the view; the engine's own
are not steps): its tool and its arguments as they were written. The steps are the run's own agent's, the owner None
that `agent.owner.mine` tests: a sub-agent's calls are not steps. A handle the arguments
name (`{{text#3}}` in text, `{"ref": "image#2"}`) is numbered again as a recipe counts it, as the player does
(`agent.player`): `text#k` is the k-th text the kept steps stored. What a call stored is what its result's
`artifactUrls` lists, in order (`made_by`); a call that only names an artifact (its `artifact`, with nothing in
`artifactUrls`) stored nothing. A stored result's handle is known by the URL its result named it with (`artifact` with
`artifactUrl`), or, for a call that stored as many as its structured `images` names, by those in order. A handle no
kept step made (a call that failed or is not kept, an earlier run's, a file sent with the run) cannot be named by a
step, nor one stored after a step whose stored results are not all known (they could not be numbered); either way the
run cannot be saved as steps (`Unsaved`, in words), unless the argument that names it is made a variable.

**A handle's kept form** (`{{=text#1}}`, `tools.handles`) is text the step sends, no link to an earlier step: it stays as
written, not numbered again, and loses its `=` as the player fills the step, as it did when the run's call was sent. An
argument that holds one and no handle may be made a variable, whose default is the text as it was sent, since a
variable's value is not read for either form. A tool that takes its arguments as written (`types.AS_WRITTEN`) was sent
its braces as they stand: each handle and kept form in its text is written with one `=` more (`handles.kept`), so that
the player sends the same.

**A placeholder in what a model wrote.** A recipe reads `{{name}}` in a step's text as a variable, and the format has
no escape for it: an argument that holds one as written (`placeholders_in`) must be made a variable whole, or the
steps cannot be saved; it is never filled from a variable of that name.

**Variables.** An argument's whole value (text, a number, yes or no, or a handle's value) may be made a variable
(`marks`): the value becomes `{{name}}`, the variable's type is the value's (`kind_of`) and its default the value
itself; a file (a handle's value) has none. Text that names a handle cannot be one, since a variable's value is never
read for handles again. A `role` argument of a tool whose schema's `role` is Tureen's (`tools.types.ROLE`) names a
role, saved unbound; any other tool's `role` is an argument like the rest.

**A prompt** is the tab's task with its tools, the session's own settings and allowed models; its variables are the
`{{name}}` placeholders the person writes in it, each given a label, a type and a default (`placeholders`). It is
written with no preset and never with its folder: where its tools name a tool for files and commands, it works in a
folder chosen when it runs (`recipe.works_in_folder`). A run that worked in a folder is not saved as steps (the
window's): fixed steps write no file and run no command.

**A number** a person writes (`read_number`): digits with a sign, a decimal point and an exponent as Python writes
them, no underscores, finite; a whole number stays whole. Nothing written is no number given."""
import math
import re
from dataclasses import dataclass
from gettext import gettext as _
from typing import Any, Iterable, Optional

from ..tools import handles
from ..tools.types import AS_WRITTEN, ROLE
from . import recipe as recipes

# The types a variable of a prompt may be given in the dialog: a choice needs its choices, which it does not ask.
PROMPT_TYPES = ('text', 'number', 'yes_no', 'file')
# A number as a person writes it: a whole one, or one with a point or an exponent.
WHOLE = re.compile(r'[+-]?[0-9]+')
DECIMAL = re.compile(r'[+-]?(?:[0-9]+\.?[0-9]*|\.[0-9]+)(?:[eE][+-]?[0-9]+)?')


@dataclass(frozen=True)
class Call:
    """A call of a run as a step would replay it: its tool, its title, its arguments as written, the handles of what
    it stored that are known (`made`), in order, and how many it stored in all (`stored`; more than `made` when some
    could not be known). `role` says whether its `role` argument names a role (`takes_role`)."""
    tool: str
    title: str
    arguments: dict
    made: tuple = ()
    stored: int = 0
    role: bool = False


@dataclass
class Unsaved:
    """Why the steps cannot be saved, in words."""
    words: str


@dataclass
class Made:
    """A document, or why there is none (`unsaved`)."""
    document: Optional[dict]
    unsaved: Optional[Unsaved] = None


def made_by(ours: dict) -> tuple:
    """(the handles of what a call stored that are known, in order; how many it stored), from its result's metadata
    (Tureen's key): `artifactUrls` is what it stored; a URL is known by `artifactUrl` with `artifact`, or all of them
    by a structured `images` list as long, in order. A call that stored nothing (one that only named an artifact)
    gives ((), 0)."""
    urls = ours.get('artifactUrls')
    urls = [url for url in urls if isinstance(url, str)] if isinstance(urls, list) else []
    if not urls:
        return (), 0
    known: dict = {}
    structured = ours.get('structured')
    images = structured.get('images') if isinstance(structured, dict) else None
    if (isinstance(images, list) and len(images) == len(urls)
            and all(isinstance(one, str) and handles.HANDLE.fullmatch(one) for one in images)):
        known.update(zip(urls, images))
    artifact, url = ours.get('artifact'), ours.get('artifactUrl')
    if isinstance(artifact, str) and handles.HANDLE.fullmatch(artifact) and url in urls:
        known[url] = artifact
    made = []
    for each in urls:
        if each not in known:
            break  # what follows an unknown one could not be numbered
        made.append(known[each])
    return tuple(made), len(urls)


def takes_role(schema: Any) -> bool:
    """Whether a tool's input schema takes Tureen's `role` argument, which names a role."""
    properties = schema.get('properties') if isinstance(schema, dict) else None
    return isinstance(properties, dict) and properties.get('role') == ROLE


def _named(value: Any) -> bool:
    """Whether text names a handle (`{{text#1}}`; not a kept form, `{{=text#1}}`)."""
    return isinstance(value, str) and handles.IN_TEXT.search(value) is not None


def kind_of(value: Any) -> Optional[str]:
    """The type a variable made of this whole value has: `text`, `number`, `yes_no` or `file` (a handle's value);
    None for a value that cannot be one (an object, a list, null, text naming a handle)."""
    if isinstance(value, bool):
        return 'yes_no'
    if isinstance(value, (int, float)):
        return 'number' if math.isfinite(value) else None
    if isinstance(value, str):
        return None if _named(value) else 'text'
    if handles.is_ref(value):
        return 'file'
    return None


def read_number(text: str):
    """A number as a person writes it (see the module): None for nothing written; ValueError for anything else that
    is not one."""
    text = text.strip()
    if not text:
        return None
    if WHOLE.fullmatch(text):
        return int(text)
    if not DECIMAL.fullmatch(text):
        raise ValueError(text)
    number = float(text)
    if not math.isfinite(number):
        raise ValueError(text)
    return number


def name_for(key: str, taken) -> str:
    """A variable's name made from an argument's key: letters, digits and _, beginning with a letter or _, and not
    one of `taken`."""
    base = re.sub(r'[^A-Za-z0-9_]', '_', key)[:60] or 'value'
    if not re.match(r'[A-Za-z_]', base):
        base = '_' + base
    name, number = base, 1
    while name in taken:
        number += 1
        name = f'{base}_{number}'
    return name


def label_for(key: str) -> str:
    """A variable's label made from an argument's key: `max_words` gives `Max words`."""
    words = ' '.join(key.replace('_', ' ').split())
    return (words[:1].upper() + words[1:])[:recipes.MOST_NAME] or key


def placeholders_in(value: Any) -> list:
    """The `{{name}}` placeholders written in a value's text (not its keys, nor a handle's reference), each once."""
    found: list = []

    def inner(each):
        if isinstance(each, str):
            for match in recipes.PLACEHOLDER.finditer(each):
                if match.group(0) not in found:
                    found.append(match.group(0))
        elif isinstance(each, dict) and not handles.is_ref(each):
            for item in each.values():
                inner(item)
        elif isinstance(each, list):
            for item in each:
                inner(item)
    inner(value)
    return found


def written_placeholders(calls: list) -> list:
    """(step's index from 0, argument's key, the placeholder) for each argument whose value holds a `{{name}}` as
    it was written, which must be made a variable for the steps to be saved."""
    return [(index, key, found[0]) for index, call in enumerate(calls) for key, value in call.arguments.items()
            for found in [placeholders_in(value)] if found]


def _renumbered(value: Any, mapping: dict) -> tuple:
    """`value` with each handle named as the recipe counts it; and the handles it names, those that cannot be first."""
    named: list = []

    def note(handle: str) -> None:
        named.insert(len(named) if handle in mapping else 0, handle)

    def text(found):
        handle = found.group(1)
        note(handle)
        return found.group(0).replace(handle, mapping[handle], 1) if handle in mapping else found.group(0)

    def inner(found):
        if handles.is_ref(found):
            handle = found['ref']
            note(handle)
            return {'ref': mapping[handle]} if handle in mapping else dict(found)
        if isinstance(found, str):
            return handles.IN_TEXT.sub(text, found)
        if isinstance(found, dict):
            return {key: inner(item) for key, item in found.items()}
        if isinstance(found, list):
            return [inner(item) for item in found]
        return found
    made = inner(value)
    return made, named


def steps_document(name: str, description: str, calls: list, marks: dict) -> Made:
    """The steps recipe of `calls` (`Call`, in order), `marks` naming the arguments made variables: (step's index
    from 0, argument's key) -> `{name, label}`. The document `recipes/put` checks, or why it cannot be made."""
    for index, key, placeholder in written_placeholders(calls):
        if (index, key) not in marks:
            return Made(None, Unsaved(_('Step {0} ({1}): the argument {2} holds {3} as it was written, which a recipe '
                                        'would read as a variable. Make the argument a variable, or these steps '
                                        'cannot be saved as a recipe.').format(index + 1, calls[index].title, key,
                                                                               placeholder)))
    mapping: dict = {}  # a session's handle -> the recipe's
    counted: dict = {}  # kind -> how many the kept steps stored
    unknown: Optional[int] = None  # the first step whose stored results are not all known
    uncounted: set = set()  # the handles kept steps made from it on, which a recipe could not number
    steps, variables, roles, tools = [], [], [], []
    for index, call in enumerate(calls):
        arguments = {}
        literal = call.tool in AS_WRITTEN
        for key, value in call.arguments.items():
            mark = marks.get((index, key))
            kind = kind_of(value)
            if mark is not None and kind is not None:
                arguments[key] = '{{' + mark['name'] + '}}'
                variable = {'name': mark['name'], 'type': kind, 'label': mark.get('label') or label_for(key)}
                if kind != 'file':
                    variable['default'] = value if literal else handles.replaced(value, lambda *_named: None)
                variables.append(variable)
                continue
            made, named = _renumbered(handles.kept(value) if literal else value, mapping)
            if named and named[0] not in mapping and named[0] not in uncounted:
                return Made(None, Unsaved(_('Step {0} ({1}) uses {2}, which no saved step made: the result of a call '
                                            'that is not kept, or of an earlier run. These steps cannot be saved as '
                                            'a recipe.').format(index + 1, call.title, named[0])))
            if named and named[0] not in mapping and unknown is not None:
                return Made(None, Unsaved(_('Step {0} ({1}) uses {2}, but step {3} ({4}) stored results whose handles '
                                            'are not known, so a recipe could not number it. These steps cannot be '
                                            'saved as a recipe.').format(index + 1, call.title, named[0], unknown + 1,
                                                                         calls[unknown].title)))
            arguments[key] = made
            if key == 'role' and call.role and isinstance(value, str) and value and value not in roles:
                roles.append(value)
        steps.append({'tool': call.tool, 'args': arguments})
        if call.tool not in tools:
            tools.append(call.tool)
        if unknown is not None:
            uncounted.update(call.made)
        else:
            for handle in call.made:
                kind = handle.split('#', 1)[0]
                counted[kind] = counted.get(kind, 0) + 1
                mapping[handle] = f'{kind}#{counted[kind]}'
            if call.stored > len(call.made):
                unknown = index
    document: dict = {'format': recipes.FORMAT, 'name': name}
    if description:
        document['description'] = description
    if variables:
        document['variables'] = variables
    if roles:
        document['roles'] = {role: None for role in roles}
    document['tools'] = tools
    document['steps'] = steps
    return Made(document)


def placeholders(*texts: str) -> list:
    """The names of the `{{name}}` placeholders in `texts`, each once, in the order they first come."""
    found: list = []
    for text in texts:
        for match in recipes.PLACEHOLDER.finditer(text or ''):
            if match.group(1) not in found:
                found.append(match.group(1))
    return found


def prompt_document(name: str, description: str, prompt: str, system: Optional[str] = None,
                    tools: Optional[list] = None, settings: Optional[dict] = None,
                    allowed: Optional[list] = None, roles=(), variables: Optional[dict] = None,
                    skills: Iterable[str] = ()) -> dict:
    """The prompt recipe of a tab's task: `variables` gives each placeholder's `{label, type, default?}`, by name;
    one it does not give is text with no default. `allowed` are the allowed models as `{hostId, model}`, None for no
    narrowing; `roles` the roles saved unbound; `skills` the names of those its run is offered. No preset and no folder
    is written."""
    variables = variables or {}
    document: dict = {'format': recipes.FORMAT, 'name': name}
    if description:
        document['description'] = description
    made = []
    for each in placeholders(prompt, system or ''):
        given = variables.get(each) or {}
        variable = {'name': each, 'type': given.get('type') or 'text'}
        if given.get('label'):
            variable['label'] = given['label']
        if 'default' in given and variable['type'] != 'file':
            variable['default'] = given['default']
        made.append(variable)
    if made:
        document['variables'] = made
    if roles:
        document['roles'] = {role: None for role in roles}
    if settings:
        document['settings'] = dict(settings)
    if allowed is not None:
        document['allowedModels'] = [dict(entry) for entry in allowed]
    if tools is not None:
        document['tools'] = list(tools)
    if skills:
        document['skills'] = list(skills)
    document['prompt'] = prompt
    if system:
        document['system'] = system
    return document


__all__ = ['Call', 'Made', 'PROMPT_TYPES', 'Unsaved', 'kind_of', 'label_for', 'made_by', 'name_for', 'placeholders',
           'placeholders_in', 'prompt_document', 'read_number', 'steps_document', 'takes_role',
           'written_placeholders']
