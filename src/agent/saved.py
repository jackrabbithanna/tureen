"""A saved agent's document, format 1 (step 11, WP-271): what it holds, and the checks it passes when it is put or
imported. Pure: no SQL, no toolkit, nothing of the engine; the stores and the tools a check needs are handed in. Its
checks are a recipe's (`agent.recipe`), with an agent's fields.

A document is a JSON object; each field may be left out but `format` and `name`:

- `format` (1), `name` and `description`, as a recipe's, but that the name is not a built-in agent's (`BUILT_INS`,
  case set aside, in English or the running language), which the tab offers first, and the description is not null;
- `target`, `{hostId, model}`, the orchestrator's model; absent, the role orchestrator's, as a run that names none;
- `thinking`, true, false, `low`, `medium`, `high`, `max`, or `default` for the model's own; absent, the model's own;
- `speed`, `fast`; absent, Standard. One from elsewhere may not ask for it;
- `verbosity`, how full its replies are to be, `low`, `medium` or `high`; absent, Automatic;
- `system`, the agent's instructions, the editable part of the system prompt (a request's `system`, text, never null);
  absent, the setting's (`agent.system_prompt`);
- `tools`, the names switched on, the plan and the tools of sub-agents among them, as a session's request names them;
  absent, the one default (`presets.default_tools`);
- `agentRecipes`, the names of the saved prompt recipes its sub-agents may run: names, not ids, since a recipe's name
  is one whatever its case and means the same on another computer, as a role's does;
- `skills` (step 13, WP-303), whether its runs have skills and what is chosen for each by name, as a session's
  (`skill_choice`): `{on?, choices?: {NAME: "off" | "choose" | "always"}}`; absent, skills are on and nothing is chosen.
  Checked for its form alone, put or imported: a skill that is not on here is left out of a run, and switched on by
  nothing here;
- `memory` (step 17, WP-374), `{on?}`, false for runs with none of the notes kept between sessions (`agent.notes`), as a
  session's; absent, the setting's (`agent.memory`);
- `roles`, `{role: {hostId, model} | null}`, and `allowedModels`, `[{hostId, model}]`, as a session's and a recipe's;
- `settings`, `{key: value}`, the session's own overrides: the asking settings, the reply's most length and any other
  a session may set.

**No folder, no task, no kind, no preset:** an agent works in whatever folder is chosen where it is used, and a task
with its agent is a recipe. Any other field is unknown and refused, naming it, so that no file grants a folder.

**The person's own agent,** saved in the window, holds what the person set (`check`, `imported` False): each setting one
a session may hold, each host one that exists. **One from elsewhere** (`imported`) may only narrow and tighten, as a
recipe's may, for every profile a run of it may have (`RUN_PROFILES`), whoever imports it: its settings are copied into
a session's, which no lower layer bounds, so what tightens one profile and loosens another is refused. Each setting
only tightens what each of them gives, its allowed models only narrow each one's, and its target and each role's
binding is a model each allows, its own allowed models narrowing it."""
import copy
import json
from gettext import gettext as _
from typing import Any, Optional

from .. import skill_choice
from ..records import is_thinking
from ..settings_policy import MAX_TOOL_CALLS, MAX_TURNS, PARALLEL_CALLS, PLAN_FIRST
from ..settings_registry import ASSUMED_CONTEXT, INSTRUCTIONS_KIB
from . import presets
from .recipe import MOST_BYTES, MOST_DEPTH, MOST_ITEMS, PROMPT, _Check, _child, _fault, form, shown

FAST = presets.FAST
FORMAT = 1
FIELDS = ('format', 'name', 'description', 'target', 'thinking', 'speed', 'verbosity', 'system', 'tools',
          'agentRecipes', 'skills', 'memory', 'roles', 'allowedModels', 'settings')
# The field a finding of the whole document names.
AGENT = 'agent'
# The profiles a run of a saved agent may have: the window's tab's, whose agents' runs are an agent's, and a command's.
RUN_PROFILES = ('agent', 'cli')
# The built-in agents' names, which the tab offers before the saved ones and no new one may have: the default's, which
# holds nothing, and the one for a small model's (`small_model`).
BUILT_IN, SMALL_MODEL = 'Agent', 'Small Model'
BUILT_INS = (BUILT_IN, SMALL_MODEL)
SMALL_ID = presets.SMALL_ID
# When its document last changed, as an agent's row says it. Change it with `SMALL`.
SMALL_AT = '2026-12-26T00:00:00.000Z'
# What Small Model holds (step 14, WP-329), as measured on a model of 4.6 billion parameters: few tools, short
# instructions, no skills, no notes kept between sessions, thinking where the model has it, Standard speed, and limits for a context of 8,192 tokens.
# The instructions are a model's to read: English. `documentation/small-models.md` says why each.
SMALL = {
    'thinking': True,
    'system': '\n'.join((
        'You help the user with a task in their folder, one step at a time: call a tool, read its result, then decide '
        'the next step.',
        '- Never guess what a file holds, and never answer "likely" or "probably": read the file first.',
        '- Read a file whole: give read only its path.',
        '- To find where a word or a function is, call grep with the word and no path.',
        '- A folder\'s files are inside it: call ls on the folder, then read the files you need.',
        '- Do not stop while a part of the question is unanswered. When you have read the answer to every part, answer '
        'the user in plain text.')),
    'tools': ['ls', 'read', 'grep', 'edit', 'write'],
    'skills': {'on': False},
    'memory': {'on': False},
    'settings': {MAX_TURNS: 20, MAX_TOOL_CALLS: 40, PARALLEL_CALLS: 1, PLAN_FIRST: False, INSTRUCTIONS_KIB: 4,
                 ASSUMED_CONTEXT: 8192},
}


def _names(name: str) -> set:
    """A built-in agent's name in English and in the running language, case set aside."""
    return {name.casefold(), (_('Agent') if name == BUILT_IN else _('Small Model')).casefold()}


def small_model() -> dict:
    """The built-in Small Model as `agents/get` gives an agent: in no store, its name and description in the running
    language."""
    name = _('Small Model')
    return {'id': SMALL_ID, 'name': name, 'format': FORMAT, 'createdAt': SMALL_AT, 'updatedAt': SMALL_AT,
            'document': {'format': FORMAT, 'name': name,
                         'description': _('For a small model on this computer: five file tools, short instructions, no '
                                          'skills and lower limits.'), **copy.deepcopy(SMALL)}}


def built_in(name: str) -> Optional[dict]:
    """The built-in agent `name` finds where no saved agent has it (`tureen run --agent`): Small Model, by its name in
    English or in the running language, case set aside. Agent is a run's default, which nothing names."""
    return small_model() if name.casefold() in _names(SMALL_MODEL) else None


class _AgentCheck(_Check):
    """The checks of an agent's document, gathering what they find."""

    WHOLE = AGENT
    newest = FORMAT

    def __init__(self, document: Any, tools, settings, recipes, imported: bool, held: Optional[str] = None):
        super().__init__(document, tools, settings, RUN_PROFILES)
        self.recipes, self.held = recipes, held
        self.narrows = imported

    def _run(self) -> None:
        document = self.document
        if not isinstance(document, dict):
            self.add(AGENT, _('{field}: must be a JSON object.'))
            return
        fault = _fault(document, AGENT)
        if fault is not None:
            self.add(fault[0] or AGENT, fault[1], most=MOST_DEPTH)
            return
        size = len(json.dumps(document, ensure_ascii=False).encode('utf-8'))
        if size > MOST_BYTES:
            self.add(AGENT, _('{field}: it is {size} KiB, and an agent may hold at most {most} KiB.'),
                     size=-(-size // 1024), most=MOST_BYTES // 1024)
            return
        if not self._format():
            return
        for name in document:
            if name not in FIELDS:
                self.add(shown(name), _('{field}: an agent has no such field.'))
        self._name()
        self._built_in()
        self._words('description')
        entries = self._allowed_models()
        self._target(entries)
        if 'thinking' in document and not is_thinking(document['thinking']):
            self.add('thinking', _('{field}: must be true, false, default, low, medium, high or max.'))
        self._speed()
        if 'verbosity' in document and document['verbosity'] not in presets.VERBOSITIES:
            self.add('verbosity', _('{field}: must be low, medium or high, or left out for Automatic.'))
        self._words('system')
        self._tools()
        self._recipes()
        self._skills()
        if 'memory' in document and not skill_choice.reads_memory(document['memory']):
            self.add('memory', _('{field}: must be an object that holds on, true or false, or nothing.'))
        self._roles(entries)
        self._settings()
        self._hidden(document, '')

    def _built_in(self) -> None:
        """The name is not a built-in agent's, case set aside, in English or in the running language; but the one
        the agent put has already (`held`: saved before the built-in was there) it may keep."""
        name = self.document.get('name')
        if not isinstance(name, str):
            return
        folded = name.strip().casefold()
        if (self.held is None or folded != self.held.casefold()) and any(folded in _names(each) for each in BUILT_INS):
            self.add('name', _('{field}: {name} is a built-in agent’s name. Choose another.'), name=shown(name))

    def _words(self, field: str) -> None:
        """Text of several lines, where it is given: null is not text."""
        if field in self.document and self.document[field] is None:
            self.add(field, _('{field}: must be text.'))
        else:
            self._text(field, self.document.get(field), lines=True, needed=False)

    def _speed(self) -> None:
        """Fast or, left out, Standard; an agent from elsewhere may not bring Fast, which costs more."""
        if 'speed' not in self.document:
            return
        if self.document['speed'] != FAST:
            self.add('speed', _('{field}: must be fast, or left out for Standard.'))
        elif self.narrows:
            self.add('speed', _('{field}: an imported agent may not ask for Fast, which costs about twice as much. Leave '
                                'it out, and choose Fast in the agent after importing it.'))

    def _newer_words(self) -> str:
        return _('{field}: this agent was made by a newer version of Tureen (format {format}). Update Tureen to use '
                 'it.')

    def _wider_words(self) -> str:
        return _('{field}: allows what the allowed models do not, and an imported agent may only narrow them.')

    def _unfit_role_words(self) -> str:
        return _('{field}: binds the role to a model this agent may not use.')

    def _listed(self) -> list:
        """The tools an agent's run may name, the file tools and the loop's own among them: an agent holds no folder,
        which is chosen where it is used."""
        return self.tools.listed(presets.sources(agents=True))

    def _setting(self, key: str, value: Any) -> None:
        """A setting a session may hold; from elsewhere, one that only tightens for each run profile, as a
        recipe's."""
        if self.narrows:
            super()._setting(key, value)
        else:
            self.settings.check_session({'overrides': {key: value}})

    def _target(self, entries: Optional[list]) -> None:
        """The orchestrator's model: `{hostId, model}`, each a name, on a host that exists; from elsewhere, a model each
        run profile allows, the document's allowed models (`entries`) narrowing it."""
        if 'target' not in self.document:
            return
        target = self.document['target']
        if not isinstance(target, dict) or set(target) != {'hostId', 'model'}:
            self.add('target', _('{field}: must be an object of hostId and model.'))
            return
        if not all(isinstance(part, str) and part for part in target.values()):
            self.add('target', _('{field}: hostId and model must each be text.'))
            return
        if self.settings is None or not self._host('target', target['hostId']):
            return
        if self.narrows and not self._allows(target, entries):
            self.add('target', _('{field}: names a model this agent may not use.'))

    def _recipes(self) -> None:
        """The saved prompt recipes its sub-agents may run, by name, each once, case set aside (a recipe's name is
        one whatever its case); each a prompt recipe the store holds, where the store is given."""
        names = self._list('agentRecipes', MOST_ITEMS)
        if names is None:
            return
        seen: set = set()
        for number, name in enumerate(names, 1):
            field = f'agentRecipes[{number}]'
            if not isinstance(name, str) or not name:
                self.add(field, _('{field}: must be text.'))
            elif name.casefold() in seen:
                self.add(field, _('{field}: this is named twice.'))
            else:
                seen.add(name.casefold())
                if self.recipes is not None and not _prompt(self.recipes.named(name)):
                    self.add(field, _('{field}: there is no saved prompt recipe named {name}.'), name=shown(name))


    def _skills(self) -> None:
        """What is chosen of skills, by its form (`skill_choice.reads`)."""
        given = self.document.get('skills')
        if 'skills' not in self.document or not self._object('skills', given):
            return
        self._unknown('skills', given, skill_choice.FIELDS)
        if not isinstance(given.get('on', True), bool):
            self.add('skills.on', _('{field}: must be true or false.'))
        chosen = given.get('choices', {})
        if not self._object('skills.choices', chosen):
            return
        if len(chosen) > skill_choice.MOST:
            self.add('skills.choices', _('{field}: may hold at most {most} items.'), most=skill_choice.MOST)
            return
        for name, choice in chosen.items():
            field = _child('skills.choices', name)
            if not skill_choice.usable_name(name):
                self._no_name(field)
            elif not isinstance(choice, str) or choice not in skill_choice.CHOICES:
                self.add(field, _('{field}: must be off, choose or always.'))


def _prompt(found: Optional[dict]) -> bool:
    """Whether a recipe the store gave is a prompt's: a sub-agent runs no list of steps."""
    return found is not None and isinstance(found.get('document'), dict) and form(found['document']) == PROMPT


def check(document: Any, tools=None, settings=None, recipes=None, imported: bool = False,
          held: Optional[str] = None) -> list:
    """What is wrong with an agent's document, as findings `{field, message}` as a recipe's are (`recipe.check`), in
    the order the fields are checked, at most `recipe.MOST_FINDINGS` and one more that says there are more; none when
    it may be stored. `tools` is the tool registry, of whose tools it may name those an agent's run may; `settings` the
    settings store, without which no setting, role, host or model is checked against what is stored; `recipes` the
    recipe store, without which the recipes its sub-agents may run are not looked for. `imported`: a document from
    elsewhere, which may only narrow and tighten what each of `RUN_PROFILES` allows, a finding given once whichever
    refuses it. `held`: the name the stored agent this one is put in place of has, which it may keep."""
    return _AgentCheck(document, tools, settings, recipes, imported, held).run()
