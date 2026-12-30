"""The dialogs that make a recipe in the window: one saves a finished run's calls as fixed steps, or a tab's task as a
prompt (`SaveDialog`); the other imports a recipe from a file (`ImportDialog`).

**Saving** (`recipes/put`). The person names the recipe and gives it a description. For steps (`agent.saving`), each
step lists its arguments, and an argument's whole value may be made a variable, named and labelled, its type the
value's and its present value the default (none for a file); a run whose steps cannot be saved says why, and cannot
be saved. For a prompt, the task and the system prompt can be edited, each `{{name}}` written in them is a variable
given a label, a type and a default, and the asking and limit settings the session set are the recipe's, which may
be changed here. What the checks find is shown by field before anything is stored; a name another recipe has is one.

**Importing** (`recipes/import`): what the file holds is checked first with `dryRun`. What the checks find is shown by
field; a clean recipe is shown in short (its name, description, form, steps or prompt, variables, tools, roles, and
what it would tighten or change, a recipe that works in a folder saying under Changes that it works in a folder chosen
when it runs, with the agent's file and command tools) with Import to store it. A file that cannot be a recipe (not
JSON, too large) is refused in words by its reader. Everything from the file is plain text, cleaned
(`timeline.plain`)."""
import json
from dataclasses import replace
from gettext import gettext as _
from typing import Callable, Optional

from gi.repository import Adw, Gtk, Pango

from ..agent import recipe as recipes
from ..agent import saving
from ..agent.presets import AGENT, FILE_TOOLS, SEARCH
from ..engine.errors import EngineError
from ..import_words import not_on_words
from ..settings_registry import default_registry
from .recipe_form import (Listed, PROFILE, PresetTitles, boxed, checked_rows, form_words, plain_row, tightens_rows,
                          tools_words, type_words, value_words)
from .session_guards import ASKING
from .setting_rows import SettingRow
from .timeline import plain

# The limits a prompt recipe may set, beside when to ask.
LIMITS = ('limits.max_turns', 'limits.max_tool_calls', 'limits.cost_budget', 'limits.max_minutes')
# How much of a long value a row shows.
SHOWN = 200


def short(value, most: int = SHOWN) -> str:
    """A value as one short line: text as it is, anything else as compact JSON; cut with … past `most`."""
    text = ' '.join(plain(recipes.text_of(value)).split())
    return text if len(text) <= most else text[:most - 1] + '…'


def _text_view(text: str, name: str) -> Gtk.TextView:
    view = Gtk.TextView(wrap_mode=Gtk.WrapMode.WORD_CHAR, accepts_tab=False, top_margin=6, bottom_margin=6,
                        left_margin=6, right_margin=6)
    view.get_buffer().set_text(text)
    view.update_property([Gtk.AccessibleProperty.LABEL], [name])
    return view


def _text_of(view: Gtk.TextView) -> str:
    buffer = view.get_buffer()
    return buffer.get_text(buffer.get_start_iter(), buffer.get_end_iter(), False)


def _framed(heading: str, view: Gtk.TextView) -> Gtk.Box:
    box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6)
    box.append(Gtk.Label(label=heading, xalign=0, css_classes=['heading']))
    box.append(Gtk.Frame(child=Gtk.ScrolledWindow(child=view, min_content_height=90,
                                                 hscrollbar_policy=Gtk.PolicyType.NEVER)))
    return box


class RecipeDialog(Adw.Dialog):
    """A dialog with Cancel and one action in its header, a body that scrolls, what the checks found, and a notice.
    `call(work, then)` makes a call on a worker."""

    def __init__(self, title: str, action: str, call: Callable) -> None:
        super().__init__(title=title, content_width=600, content_height=680)
        self._call = call
        self.closed = False
        self.busy = False
        header = Adw.HeaderBar(show_end_title_buttons=False, show_start_title_buttons=False)
        self.cancel_button = Gtk.Button(label=_('Cancel'))
        self.cancel_button.connect('clicked', lambda *_args: self.close())
        self.action_button = Gtk.Button(label=action, css_classes=['suggested-action'])
        self.action_button.connect('clicked', lambda *_args: self.act())
        header.pack_start(self.cancel_button)
        header.pack_end(self.action_button)
        self.body = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=18, margin_top=12, margin_bottom=12,
                            margin_start=12, margin_end=12)
        self.notice = Gtk.Label(xalign=0, wrap=True, wrap_mode=Pango.WrapMode.WORD_CHAR, visible=False, selectable=True,
                                css_classes=['error'])
        self.findings = Listed(_('What the checks found'))
        view = Adw.ToolbarView(content=Gtk.ScrolledWindow(child=Adw.Clamp(child=self.body),
                                                          hscrollbar_policy=Gtk.PolicyType.NEVER, vexpand=True))
        view.add_top_bar(header)
        self.set_child(view)
        self.connect('closed', lambda *_args: self._closed())

    def _closed(self) -> None:
        self.closed = True

    def say(self, words: str) -> None:
        self.notice.set_text(plain(words))
        self.notice.set_visible(bool(words))

    def found(self, findings) -> None:
        self.findings.set_rows(checked_rows(findings))

    def act(self) -> None:
        raise NotImplementedError

    def refused(self, error) -> None:
        """A call refused: its findings shown by field when it gives them, else its words."""
        findings = (getattr(error, 'data', None) or {}).get('findings') if isinstance(error, EngineError) else None
        if isinstance(findings, list) and findings:
            self.found(findings)
            self.say('')
        else:
            self.say(str(error) or _('Error occurred.'))


class SaveDialog(RecipeDialog):
    """See the module. Made with `steps` (`saving.Call`s) or with `prompt` (`{prompt, system, tools, settings,
    allowed, roles, skills}`, `skills` the names its run is offered: tools that name a tool for files and commands save
    a recipe that works in a folder, which says so under Changes); `leaves`, that the run has a tool no recipe has
    (`presets.CREATE_SKILL`), said there too; `saved(recipe)` once one is stored."""

    def __init__(self, engine, directory, call: Callable, saved: Callable, name: str = '',
                 steps: Optional[list] = None, prompt: Optional[dict] = None, leaves: bool = False) -> None:
        super().__init__(_('Save as Recipe'), _('Save'), call)
        self.leaves = leaves
        self.engine, self.directory, self.saved = engine, directory, saved
        self.steps, self.prompt = steps, prompt
        self.marks: dict = {}  # (step index, key) -> (switch, name row, label row)
        self.variables: dict = {}  # a prompt's variable's name -> its rows, kept while its name is written
        self.settings: dict = dict((prompt or {}).get('settings') or {})
        self.below: dict = {}  # a setting's value and layer below the recipe's (`settings/get`)
        self.setting_rows: dict = {}
        about = boxed(_('Recipe'))
        self.name_row = Adw.EntryRow(title=_('Name'), text=name, use_markup=False)
        self.description_row = Adw.EntryRow(title=_('Description'), use_markup=False)
        for row in (self.name_row, self.description_row):
            row.connect('changed', lambda *_args: self.update())
            about.append(row)
        self.body.append(about)
        if steps is not None:
            self._steps()
        else:
            self._prompt()
        self.body.append(self.findings)
        self.body.append(self.notice)
        self.update()

    # Steps.

    def _steps(self) -> None:
        self.step_rows = Listed(_('Steps'))
        rows = []
        taken: set = set()
        for index, call in enumerate(self.steps or ()):
            expander = Adw.ExpanderRow(title=_('Step {0}: {1}').format(index + 1, plain(call.title)),
                                       subtitle=plain(call.tool), use_markup=False)
            for key, value in call.arguments.items():
                kind = saving.kind_of(value)
                row = plain_row(key, f'{type_words(kind)} · {short(value)}' if kind else short(value))
                expander.add_row(row)
                if kind is None:
                    continue
                switch = Gtk.Switch(valign=Gtk.Align.CENTER)
                switch.update_property([Gtk.AccessibleProperty.LABEL], [_('Make {0} a variable').format(plain(key))])
                row.add_suffix(switch)
                named = saving.name_for(key, taken)
                taken.add(named)
                name_row = Adw.EntryRow(title=_('Variable name'), text=named, visible=False, use_markup=False)
                label_row = Adw.EntryRow(title=_('Label'), text=saving.label_for(key), visible=False, use_markup=False)
                for each in (name_row, label_row):
                    each.connect('changed', lambda *_args: self.update())
                    expander.add_row(each)
                switch.connect('notify::active', lambda made, *_args, rows=(name_row, label_row):
                               self._marked(made.get_active(), rows))
                self.marks[(index, key)] = (switch, name_row, label_row)
            rows.append(expander)
        self.step_rows.set_rows(rows)
        self.body.append(self.step_rows)
        self.changes = Listed(_('Changes'))
        self.changes.set_rows(self._left_out())
        self.body.append(self.changes)

    def _left_out(self) -> list:
        """The row that says a tool the run had is no recipe's (`leaves`)."""
        return [plain_row(_('Create skills is left out: a recipe’s run never has it.'))] if self.leaves else []

    def _marked(self, on: bool, rows) -> None:
        for row in rows:
            row.set_visible(on)
        self.update()

    def mark(self, index: int, key: str, name: Optional[str] = None, label: Optional[str] = None) -> None:
        """Make the argument `key` of step `index` (from 0) a variable, as the person does with its switch."""
        switch, name_row, label_row = self.marks[(index, key)]
        if name is not None:
            name_row.set_text(name)
        if label is not None:
            label_row.set_text(label)
        switch.set_active(True)

    # A prompt.

    def _prompt(self) -> None:
        prompt = self.prompt or {}
        self.prompt_view = _text_view(prompt.get('prompt') or '', _('Prompt'))
        self.system_view = _text_view(prompt.get('system') or '', _('System prompt'))
        for view in (self.prompt_view, self.system_view):
            view.get_buffer().connect('changed', lambda *_args: self._placed())
        self.body.append(_framed(_('Prompt'), self.prompt_view))
        self.body.append(Gtk.Label(label=_('Write {{name}} where a value is to be given when the recipe runs: each '
                                           'one becomes a variable.'), xalign=0, wrap=True,
                                   css_classes=['dim-label', 'caption']))
        self.body.append(_framed(_('System prompt'), self.system_view))
        self.variable_rows = Listed(_('Variables'))
        self.body.append(self.variable_rows)
        self.tools = Listed(_('Tools'))
        if prompt.get('tools') is not None:
            self.tools.set_rows([plain_row(tools_words(prompt['tools'], self.directory))])
        self.body.append(self.tools)
        self.skills = Listed(_('Skills'))
        if prompt.get('skills'):
            self.skills.set_rows([plain_row(', '.join(prompt['skills']))])
        self.body.append(self.skills)
        # A task with a tool for files and commands: what the recipe would do, said before it is saved, as an import
        # says it.
        self.changes = Listed(_('Changes'))
        works = any(name in FILE_TOOLS for name in prompt.get('tools') or ())
        self.changes.set_rows([*([plain_row(recipes.folder_words())] if works else []), *self._left_out()])
        self.body.append(self.changes)
        registry = default_registry()
        group = Listed(_('Asking and limits'))
        made = []
        for key in (*LIMITS, *ASKING):
            # An empty field names none here, so it has no word of its own (Unlimited).
            row = SettingRow(self.engine, lambda work: None, replace(registry.get(key), empty=None),
                             write=lambda value, key=key: self._set(key, value),
                             clear=lambda key=key: self._set(key, None), layer='recipe')
            self.setting_rows[key] = row
            made.append(row.row)
        group.set_rows(made)
        self.body.append(group)
        self._placed()
        engine, keys = self.engine, [*LIMITS, *ASKING]

        def read(found, error):
            if self.closed:
                return
            if error is not None or found is None:
                for row in self.setting_rows.values():
                    row.failed(str(error) if error is not None else _('Error occurred.'))
                return
            self.below = found['values']
            for key in keys:
                self._show_setting(key)
        self._call(lambda: engine.get_settings({'keys': keys, 'profile': PROFILE}), read)

    def _show_setting(self, key: str) -> None:
        row = self.setting_rows[key]
        if key in self.settings:
            row.refresh(self.settings[key], 'recipe')
        elif key in self.below:
            row.refresh(self.below[key]['value'], self.below[key]['layer'])

    def _set(self, key: str, value) -> None:
        if value is None:
            self.settings.pop(key, None)
        else:
            self.settings[key] = value
        self._show_setting(key)
        self.update()

    def _placed(self) -> None:
        """The variables as the prompt and the system prompt name them: a row for each, kept by name."""
        names = saving.placeholders(_text_of(self.prompt_view), _text_of(self.system_view))
        for name in names:
            if name not in self.variables:
                self.variables[name] = self._variable(name)
        self.variable_rows.set_rows([self.variables[name]['row'] for name in names])
        self.update()

    def _variable(self, name: str) -> dict:
        row = Adw.ExpanderRow(title=plain(name), use_markup=False)
        label = Adw.EntryRow(title=_('Label'), text=saving.label_for(name), use_markup=False)
        kind = Adw.ComboRow(title=_('Type'), use_markup=False,
                            model=Gtk.StringList.new([type_words(each) for each in saving.PROMPT_TYPES]))
        default = Adw.EntryRow(title=_('Default'), use_markup=False)
        switch = Adw.SwitchRow(title=_('Default'), use_markup=False, visible=False)
        made = {'row': row, 'label': label, 'type': kind, 'default': default, 'switch': switch}
        for each in (label, kind, default, switch):
            row.add_row(each)
        label.connect('changed', lambda *_args: self.update())
        default.connect('changed', lambda *_args: self.update())
        kind.connect('notify::selected', lambda *_args: self._typed(made))
        return made

    def _typed(self, made: dict) -> None:
        kind = saving.PROMPT_TYPES[made['type'].get_selected()]
        made['default'].set_visible(kind in ('text', 'number'))
        made['switch'].set_visible(kind == 'yes_no')
        self.update()

    def _prompt_variables(self) -> dict:
        """Each variable the prompt and the system prompt name now: `{label, type, default?}`; RecipeError for a
        number's default that does not read (`saving.read_number`). Rows of names no longer written are kept, unread,
        should the name be written again."""
        made = {}
        for name in saving.placeholders(_text_of(self.prompt_view), _text_of(self.system_view)):
            rows = self.variables.get(name)
            if rows is None:
                continue
            kind = saving.PROMPT_TYPES[rows['type'].get_selected()]
            given: dict = {'label': rows['label'].get_text().strip(), 'type': kind}
            text = rows['default'].get_text()
            if kind == 'yes_no':
                given['default'] = rows['switch'].get_active()
            elif kind == 'number':
                try:
                    number = saving.read_number(text)
                except ValueError:
                    field = f'variables.{name}.default'
                    raise recipes.RecipeError(field, _('{field}: write a number.').format(field=field)) from None
                if number is not None:
                    given['default'] = number
            elif kind == 'text' and text:
                given['default'] = text
            made[name] = given
        return made

    # The document.

    def document(self) -> Optional[dict]:
        """The recipe as it stands, or None, with why said, when it cannot be made."""
        name, description = self.name_row.get_text().strip(), self.description_row.get_text().strip()
        if self.steps is not None:
            marks = {place: {'name': rows[1].get_text().strip(), 'label': rows[2].get_text().strip()}
                     for place, rows in self.marks.items() if rows[0].get_active()}
            made = saving.steps_document(name, description, self.steps, marks)
            if made.unsaved is not None:
                self.say(made.unsaved.words)
                return None
            return made.document
        prompt = self.prompt or {}
        try:
            variables = self._prompt_variables()
        except recipes.RecipeError as exc:
            self.say(str(exc))
            return None
        return saving.prompt_document(name, description, _text_of(self.prompt_view),
                                      _text_of(self.system_view).strip() or None, prompt.get('tools'),
                                      self.settings, prompt.get('allowed'), prompt.get('roles') or (), variables,
                                      prompt.get('skills') or ())

    def update(self) -> None:
        if not hasattr(self, 'name_row'):
            return
        self.say('')
        made = self.document()
        named = bool(self.name_row.get_text().strip())
        self.action_button.set_sensitive(made is not None and named and not self.busy)

    def act(self) -> None:
        for row in self.setting_rows.values():
            row.flush()
        made = self.document()
        if made is None or self.busy or not self.name_row.get_text().strip():
            return
        self.busy = True
        self.action_button.set_sensitive(False)
        engine = self.engine

        def put(result, error):
            self.busy = False
            if self.closed:
                return
            if error is not None:
                # What was refused stays said (its findings, or its words when it gives none, as a connection lost
                # does) until the person changes something; Save may be pressed again.
                self.refused(error)
                self.action_button.set_sensitive(True)
                return
            self.found(())
            self.close()
            self.saved(result['recipe'])
        self._call(lambda: engine.put_recipe({'document': made}), put)


class ImportDialog(RecipeDialog):
    """See the module. `document` is what the file held, or None with `refusal`, the words of why it cannot be a
    recipe; `imported(recipe)` once one is stored."""

    def __init__(self, engine, directory, call: Callable, imported: Callable, document=None,
                 refusal: Optional[str] = None, session_tools: Optional[list] = None) -> None:
        super().__init__(_('Import Recipe'), _('Import'), call)
        self.engine, self.imported = engine, imported
        # What a new Agents session's run of the recipe has on (the default, read with the dry run, the tools for files
        # and commands only for a recipe that works in a folder), which the recipe's tools are said to narrow; the
        # tools as `tools/list` gives them, whose titles name the tools only the default lists (those for files and
        # commands).
        self.session_tools = session_tools
        self.preset_tools: Optional[list] = None
        self.directory = PresetTitles(directory, lambda: self.preset_tools)
        self.document = document
        self.summary = Listed(_('Recipe'))
        self.steps = Listed(_('Steps'))
        self.variable_rows = Listed(_('Variables'))
        self.tightened, self.changes = Listed(_('Tightens')), Listed(_('Changes'))
        for part in (self.findings, self.summary, self.steps, self.variable_rows, self.tightened, self.changes,
                     self.notice):
            self.body.append(part)
        self.action_button.set_sensitive(False)
        self.clean = False
        if refusal is not None:
            self.action_button.set_visible(False)
            self.say(refusal)
            return
        self._check()

    def _check(self) -> None:
        engine, document, known = self.engine, self.document, self.session_tools

        def work():
            found = engine.import_recipe({'document': document, 'dryRun': True})
            listed = engine.list_tools({'preset': AGENT})['tools']
            folder = recipes.works_in_folder(document)
            have = known if known is not None else [tool['name'] for tool in listed
                                                    if (folder or tool['name'] not in FILE_TOOLS)
                                                    and tool['name'] != SEARCH]  # in no recipe's default
            return found, have, listed

        def checked(result, error):
            if self.closed:
                return
            if error is not None:
                self.refused(error)
                self.action_button.set_visible(False)
                return
            self.session_tools, self.preset_tools = result[1], result[2]
            self.show(result[0])
        self._call(work, checked)

    def show(self, result: dict) -> None:
        """What the dry run found: the findings, or the recipe in short with what it would change."""
        self.found(result.get('findings'))
        self.clean = not result.get('findings')
        self.action_button.set_visible(self.clean)
        self.action_button.set_sensitive(self.clean)
        if not self.clean:
            return
        document = self.document
        kind = recipes.form(document)
        rows = [plain_row(_('Name'), document.get('name')), plain_row(_('Form'), form_words(kind))]
        if document.get('description'):
            rows.insert(1, plain_row(_('Description'), short(document['description'], 600)))
        if kind == recipes.PROMPT:
            rows.append(plain_row(_('Prompt'), short(document.get('prompt'), 600)))
            if document.get('system'):
                rows.append(plain_row(_('System prompt'), short(document['system'], 600)))
        if document.get('tools') is not None:
            rows.append(plain_row(_('Tools'), tools_words(document['tools'], self.directory)))
        if document.get('skills'):
            rows.append(plain_row(_('Skills'), ', '.join(plain(name) for name in document['skills'])))
        if document.get('roles'):
            rows.append(plain_row(_('Roles'), ', '.join(plain(name) for name in document['roles'])))
        self.summary.set_rows(rows)
        steps = []
        for number, step in enumerate(document.get('steps') or (), 1):
            title = (self.directory.tool(step['tool']) or {}).get('title') or step['tool']
            steps.append(plain_row(_('Step {0}: {1}').format(number, plain(title)),
                                   short(json.dumps(step.get('args') or {}, ensure_ascii=False))))
        self.steps.set_rows(steps)
        variables = []
        for variable in document.get('variables') or ():
            said = type_words(variable['type'])
            if 'default' in variable:
                said = _('{0}, by default {1}').format(said, short(value_words(variable['default'])))
            variables.append(plain_row(variable.get('label') or variable['name'], said))
        self.variable_rows.set_rows(variables)
        tightened, changed = tightens_rows(result.get('tightens'), self.directory, self.session_tools)
        self.tightened.set_rows(tightened)
        if result.get('skillsNotOn'):
            changed = [*changed, plain_row(not_on_words(result['skillsNotOn']))]
        self.changes.set_rows(changed)

    def act(self) -> None:
        if not self.clean or self.busy:
            return
        self.busy = True
        self.action_button.set_sensitive(False)
        engine, document = self.engine, self.document

        def stored(result, error):
            self.busy = False
            if self.closed:
                return
            if error is not None:
                self.refused(error)
            elif result.get('recipe') is None:
                self.show(result)
            else:
                self.close()
                self.imported(result['recipe'])
                return
            self.action_button.set_sensitive(self.clean)
        self._call(lambda: engine.import_recipe({'document': document}), stored)


__all__ = ['ImportDialog', 'LIMITS', 'RecipeDialog', 'SaveDialog', 'short']
