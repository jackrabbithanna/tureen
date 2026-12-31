"""A recipe as a person sees it before it runs, built from its document as `decision_form` builds a form from
questions: a row for each variable by its type, the roles it uses with a model to bind for this run, the tools it
switches on, what it would tighten and what it only changes (`recipes/check`'s `tightens`), and what its checks found
when it no longer passes them. Also the pieces the save and import dialogs show a recipe with (`plain_row`,
`checked_rows`, `tightens_rows`).

A variable's row: text is an entry (several lines when its default is); a number an entry read as a number; yes or
no a switch; a choice a drop-down of its choices; a file a row whose button chooses a file, sent with the run as
`attachment#k`. A number is read as `agent.saving.read_number` reads one (no underscores; a whole number stays
whole). A text or a number field left empty, or emptied, is not given: the recipe's default is used, or the run is
refused naming the variable. Every word that came from the recipe is shown as plain text (`timeline.plain`), never as
markup.

A role the recipe binds is the recipe's; for one it leaves empty, a picker binds a model, written as the session's
own (so its later runs have it too): limited to the models the run may use, and saying the binding that applies
without one. A role with no model either way is said before Run; the run still asks for one when it needs it, except
the orchestrator, which a prompt's run asks first and fails without: while it has none, Run waits for one.

**Tools.** A recipe's tools only narrow the session's (the switches its session has on, else the default):
the window never switches one on for a recipe. A tool the recipe needs (its `tools`, else its steps' tools) that the
session does not have on is said, and Run waits (`ready`); nothing here switches it on. The recipe's tools are shown
under what it tightens only when they leave out a tool the session has."""
import re
from functools import partial
from gettext import gettext as _
from typing import Any, Callable, Optional

from gi.repository import Adw, GLib, Gtk, Pango

from .. import project_models
from ..agent import recipe as recipes
from ..agent.recipe import form_words, roles_used, run_tools, type_words
from ..agent.saving import read_number
from ..allowed_entries import merged
# What a setting becomes, beside what it was, as the settings file's confirmation says it too.
from ..import_words import value_words as setting_words, was_words
from ..settings_registry import default_registry
from .role_picker import RolePicker
from .session_guards import kind_words
from .timeline import plain

# The profile a window's recipe run has (`names.run_profile`).
PROFILE = 'agent'
# The role a prompt's run asks.
ORCHESTRATOR = recipes.ORCHESTRATOR
# A finding's or a refusal's field that names a variable.
FIELD = re.compile(r'variables\.([A-Za-z_][A-Za-z0-9_]*)')


def value_words(value) -> str:
    """A setting's or a default's value as a row says it."""
    return plain(recipes.value_words(value))


def plain_row(title, subtitle=None) -> Adw.ActionRow:
    """A row of words that may have come from a file or a recipe: plain text, never markup."""
    row = Adw.ActionRow(title=plain(title), use_markup=False, title_lines=0, subtitle_lines=0)
    if subtitle:
        row.set_subtitle(plain(subtitle))
    return row


def boxed(name: str) -> Gtk.ListBox:
    made = Gtk.ListBox(selection_mode=Gtk.SelectionMode.NONE, css_classes=['boxed-list'])
    made.update_property([Gtk.AccessibleProperty.LABEL], [name])
    return made


class Listed(Gtk.Box):
    """A heading over a boxed list of rows, hidden while it has none."""

    def __init__(self, heading: str) -> None:
        super().__init__(orientation=Gtk.Orientation.VERTICAL, spacing=6, visible=False)
        self.heading = Gtk.Label(label=heading, xalign=0, css_classes=['heading'])
        self.list = boxed(heading)
        self.append(self.heading)
        self.append(self.list)
        self.rows: list = []

    def set_rows(self, rows) -> None:
        self.list.remove_all()
        self.rows = list(rows)
        for row in self.rows:
            self.list.append(row)
        self.set_visible(bool(self.rows))


def checked_rows(findings) -> list:
    """A row for each finding of a recipe's checks: the field it names over what is wrong."""
    return [plain_row(found.get('field') or 'recipe', found.get('message') or '') for found in findings or ()]


def models_words(entries, directory) -> str:
    """Allowed-model entries (`{hostId, model}`) in words."""
    said = []
    for entry in entries or ():
        host = (directory.host(entry.get('hostId')) or {}).get('name') or entry.get('hostId') or ''
        said.append(_('Every model of {0}').format(plain(host)) if entry.get('model') is None
                    else _('{0} on {1}').format(plain(entry['model']), plain(host)))
    return ', '.join(said) or _('None')


class PresetTitles:
    """The directory, whose `tool` also finds the tools only a default lists (those for files and commands, which
    Tureen's own list leaves out), in the records `tools/list` gives for it: the ones an Agents tab reads for its
    switches (`AgentTab._default_tools`), or an import's dry run reads. `listed()` gives them, None until read; all
    else is the directory's."""

    def __init__(self, directory, listed: Callable[[], Optional[list]]) -> None:
        self._directory, self._listed = directory, listed

    def tool(self, name) -> Optional[dict]:
        from ..directory import view_tool
        found = self._directory.tool(name)
        if found is not None:
            return found
        record = next((tool for tool in self._listed() or () if tool.get('name') == name), None)
        return view_tool(record) if record is not None else None

    def __getattr__(self, name):
        return getattr(self._directory, name)


def tools_words(names, directory) -> str:
    """Tools' names as their titles, in words."""
    return ', '.join(plain((directory.tool(name) or {}).get('title') or name) for name in names or ()) or _('None')


def tightens_rows(tightens: Optional[dict], directory, session_tools: Optional[list] = None) -> tuple:
    """(the rows of what a recipe tightens, the rows of what it only changes), from `recipes/check`'s `tightens`:
    each setting it sets with the value it gives and the value it replaces, but not one it sets to the value it
    replaces; the models it narrows to; and the tools it narrows to, when they leave out one of `session_tools` (the
    session's; with none given, Tureen's tools). A recipe that works in a folder (`worksInFolder`) changes the run's
    place and tools: said first among what it changes (`recipe.folder_words`), then its check where it has one, the
    command whole on its row (`recipe.check_words`)."""
    tightened: list = []
    changed: list = []
    tightens = tightens or {}
    if tightens.get('worksInFolder'):
        changed.append(plain_row(recipes.folder_words()))
    changed += [plain_row(words) for words in recipes.check_words(tightens.get('check'))]
    registry = default_registry()
    for entry in tightens.get('settings') or ():
        if entry.get('value') == entry.get('was'):
            continue
        try:
            descriptor = registry.get(entry['key'])
            label = descriptor.label()
        except Exception:
            descriptor, label = None, entry.get('key')
        # An empty value in the descriptor's word for it ("Automatic" for the reply's length), else as a default's.
        words = [setting_words(descriptor, value) if value is None and descriptor is not None
                 and descriptor.empty is not None else value_words(value)
                 for value in (entry.get('value'), entry.get('was'))]
        row = plain_row(label, was_words(*words))
        (tightened if entry.get('tightens') else changed).append(row)
    if tightens.get('allowedModels') is not None:
        tightened.append(plain_row(_('Models'), models_words(tightens['allowedModels'], directory)))
    if tightens.get('tools') is not None:
        have = session_tools if session_tools is not None else [tool['name'] for tool in directory.tools or ()]
        if any(name not in tightens['tools'] for name in have):
            tightened.append(plain_row(_('Tools'), tools_words([name for name in tightens['tools'] if name in have],
                                                               directory)))
    return tightened, changed


class VariableRow:
    """One variable's row (`widget`), by its type; `value()` reads it."""

    def __init__(self, variable: dict, choose: Callable) -> None:
        self.variable = variable
        self.name = variable['name']
        self.kind = variable.get('type')
        self.default = variable.get('default')
        self.path: Optional[str] = None
        title = plain(variable.get('label') or self.name)
        self.text_view = None
        if self.kind == 'yes_no':
            self.widget = Adw.SwitchRow(title=title, use_markup=False, active=bool(self.default))
        elif self.kind == 'choice':
            choices = [str(choice) for choice in variable.get('choices') or ()]
            self.choices = choices
            self.widget = Adw.ComboRow(title=title, use_markup=False,
                                       model=Gtk.StringList.new([plain(choice) for choice in choices]))
            if self.default in choices:
                self.widget.set_selected(choices.index(self.default))
        elif self.kind == 'file':
            self.widget = Adw.ActionRow(title=title, use_markup=False, subtitle=_('No file chosen'))
            self.button = Gtk.Button(label=_('Choose File…'), valign=Gtk.Align.CENTER)
            self.button.connect('clicked', lambda *_args: choose(self))
            self.widget.add_suffix(self.button)
        elif self.kind == 'text' and isinstance(self.default, str) and '\n' in self.default:
            # A text of several lines: a heading over its own text view.
            self.text_view = Gtk.TextView(wrap_mode=Gtk.WrapMode.WORD_CHAR, accepts_tab=False, top_margin=6,
                                          bottom_margin=6, left_margin=6, right_margin=6)
            self.text_view.get_buffer().set_text(self.default)
            self.text_view.update_property([Gtk.AccessibleProperty.LABEL], [title])
            box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6, margin_top=8, margin_bottom=8,
                          margin_start=12, margin_end=12)
            box.append(Gtk.Label(label=title, xalign=0, wrap=True, wrap_mode=Pango.WrapMode.WORD_CHAR))
            box.append(Gtk.Frame(child=Gtk.ScrolledWindow(child=self.text_view, min_content_height=80,
                                                         hscrollbar_policy=Gtk.PolicyType.NEVER)))
            self.widget = Gtk.ListBoxRow(child=box, activatable=False)
        else:
            self.widget = Adw.EntryRow(title=title, use_markup=False)
            if self.kind == 'number':
                self.widget.set_input_purpose(Gtk.InputPurpose.NUMBER)
            if self.default is not None:
                self.widget.set_text(recipes.text_of(self.default))

    @property
    def field(self) -> str:
        return f'variables.{self.name}'

    def chosen(self, path: str) -> None:
        self.path = path
        self.widget.set_subtitle(plain(GLib.path_get_basename(path)))
        self.mark(False)

    def mark(self, wrong: bool) -> None:
        if wrong:
            self.widget.add_css_class('error')
        else:
            self.widget.remove_css_class('error')

    def value(self) -> tuple:
        """(whether a value is given, the value); RecipeError for a number that does not read as one."""
        if self.kind == 'yes_no':
            return True, self.widget.get_active()
        if self.kind == 'choice':
            index = self.widget.get_selected()
            return (True, self.choices[index]) if 0 <= index < len(self.choices) else (False, None)
        if self.kind == 'file':
            return (self.path is not None), self.path
        if self.text_view is not None:
            buffer = self.text_view.get_buffer()
            text = buffer.get_text(buffer.get_start_iter(), buffer.get_end_iter(), False)
        else:
            text = self.widget.get_text()
        if self.kind == 'number':
            try:
                number = read_number(text)
            except ValueError:
                raise recipes.RecipeError(self.field, _('{field}: write a number.').format(field=self.field)) from None
            return number is not None, number
        return bool(text), text


class RecipeForm(Gtk.Box):
    """See the module. `recipe` is a stored recipe as `recipes/get` gives it; `checked` what `recipes/check` found
    for its document (`{findings, tightens}`), or None. `call(work, then)` makes a call on a worker; `changed()` is
    told when what Run needs changes; `look` is the tab's `host_look.HostLook`."""

    def __init__(self, engine, directory, call: Callable, recipe: dict, checked: Optional[dict],
                 changed: Callable[[], None] = lambda: None, look: Any = None) -> None:
        super().__init__(orientation=Gtk.Orientation.VERTICAL, spacing=12)
        self.look = look
        self.engine, self.directory, self._call, self._told = engine, directory, call, changed
        self.recipe = recipe
        self.document = recipe['document']
        self.closed = False
        self.roles: Optional[list] = None  # as `roles/list` gives them, once read
        self.pickers: dict = {}  # a role's name -> its RolePicker
        self.picked: dict = {}  # a role's name -> the model chosen for it here since the last run, with what its host was then (`drafts.roles_of`)
        name = Gtk.Label(label=plain(recipe.get('name') or self.document.get('name')), xalign=0, wrap=True,
                         wrap_mode=Pango.WrapMode.WORD_CHAR, css_classes=['title-3'])
        self.append(name)
        said = [form_words(recipes.form(self.document))]
        if self.document.get('description'):
            said.append(self.document['description'])
        self.about = Gtk.Label(label=plain(' · '.join(said)), xalign=0, wrap=True, wrap_mode=Pango.WrapMode.WORD_CHAR,
                               css_classes=['dim-label'])
        self.append(self.about)
        self.findings = Listed(_('What the checks found'))
        self.findings.set_rows(checked_rows((checked or {}).get('findings')))
        self.append(self.findings)
        self.variables = Listed(_('Variables'))
        self.rows = [VariableRow(variable, self._choose) for variable in self.document.get('variables') or ()
                     if isinstance(variable, dict) and isinstance(variable.get('name'), str)]
        self.variables.set_rows([row.widget for row in self.rows])
        self.append(self.variables)
        self.role_rows = Listed(_('Roles'))
        self.append(self.role_rows)
        self.unbound = Gtk.Label(xalign=0, wrap=True, wrap_mode=Pango.WrapMode.WORD_CHAR, visible=False,
                                 css_classes=['warning'])
        self.append(self.unbound)
        self.tools = Listed(_('Tools'))
        self._tools_row()
        self.append(self.tools)
        # The session's tools, once the tab has read them (`set_session_tools`); the ones the recipe needs that it
        # does not have on.
        self.session_tools: Optional[list] = None
        self.missing: list = []
        self.switched_off = Gtk.Label(xalign=0, wrap=True, wrap_mode=Pango.WrapMode.WORD_CHAR, visible=False,
                                      css_classes=['error'])
        self.append(self.switched_off)
        self.checked = checked
        self.tightened, self.changes = Listed(_('Tightens')), Listed(_('Changes'))
        self._tightens()
        self.append(self.tightened)
        self.append(self.changes)
        self.notice = Gtk.Label(xalign=0, wrap=True, wrap_mode=Pango.WrapMode.WORD_CHAR, visible=False,
                                selectable=True, css_classes=['error'])
        self.append(self.notice)
        self._load_roles()

    def _tools_row(self) -> None:
        """The tools the recipe names, by their titles: drawn again once the session's are read, when the tab's
        directory knows the titles of the tools only the default lists (`PresetTitles`)."""
        named = run_tools(self.document)
        self.tools.set_rows([plain_row(tools_words(named, self.directory))] if named is not None else [])

    def _tightens(self) -> None:
        tightened, changed_rows = tightens_rows((self.checked or {}).get('tightens'), self.directory,
                                                self.session_tools)
        self.tightened.set_rows(tightened)
        self.changes.set_rows(changed_rows)

    def set_session_tools(self, names: list) -> None:
        """The tools the session has on (the tab's): what the recipe needs and does not have is said, and what it
        tightens drawn against them."""
        if names == self.session_tools:
            return
        self.session_tools = list(names)
        self.missing = [name for name in run_tools(self.document) or () if name not in self.session_tools]
        # A tool the window lists is switched off in the session; one it does not (an outside server's switched off,
        # not accepted or gone) is not available, and what the checks found says which.
        off = [name for name in self.missing if self.directory.tool(name) is not None]
        gone = [name for name in self.missing if name not in off]
        said = [_('This recipe needs tools that are switched off: {0}').format(tools_words(off, self.directory))
                if off else '',
                _('This recipe needs tools that are not available: {0}').format(tools_words(gone, self.directory))
                if gone else '']
        self.switched_off.set_text('\n'.join(line for line in said if line))
        self.switched_off.set_visible(bool(self.missing))
        self._tools_row()
        self._tightens()
        self._told()

    def ready(self) -> bool:
        """Whether Run may run it: the session's tools known and holding what it needs, and, for a prompt, a model
        for the orchestrator."""
        return (not self.closed and self.session_tools is not None and not self.missing
                and ORCHESTRATOR not in self.unbound_roles())

    def close(self) -> None:
        self.closed = True
        for picker in self.pickers.values():
            picker.dispose_picker()

    # The roles.

    def _load_roles(self) -> None:
        wanted = roles_used(self.document)
        if not wanted:
            return
        engine = self.engine

        def work():
            return (engine.list_roles({'profile': PROFILE})['roles'],
                    engine.list_allowed_models({'profile': PROFILE})['applies'])

        def read(found, error):
            if self.closed or error is not None or found is None:
                return
            roles, applies = found
            self.roles = [role for role in roles if role['name'] in wanted]
            pairs = [(entry['hostId'], entry['model']) for entry in applies]
            recipe = self.document.get('allowedModels')
            if isinstance(recipe, list):
                pairs = merged(pairs, [(entry.get('hostId'), entry.get('model')) for entry in recipe
                                       if isinstance(entry, dict)])
            self._draw_roles(pairs)
        self._call(work, read)

    def _binding_words(self, binding: Optional[dict], words: str) -> str:
        if not binding:
            return _('Default: none')
        host = (self.directory.host(binding.get('hostId')) or {}).get('name') or binding.get('hostId')
        return words.format(plain(binding.get('model')), plain(host))

    def _draw_roles(self, allowed: list) -> None:
        rows = []
        bound = self.document.get('roles') or {}
        for role in self.roles or ():
            row = plain_row(role['name'], kind_words(role['kind']))
            given = bound.get(role['name'])
            if given:
                row.set_subtitle(self._binding_words(given, _('Bound by the recipe: {0} on {1}')))
            else:
                picker = RolePicker(self.directory, role['kind'], role['name'],
                                    self._binding_words(role.get('applies'), _('Default: {0} on {1}')))
                picker.look, picker.place = self.look, {'role': role['name']}
                picker.picked = partial(self._choice, role['name'])
                picker.set_allowed(allowed)
                picker.connect('changed', lambda made, name=role['name']: self._picked(name, made.selection()))
                self.pickers[role['name']] = picker
                row.add_suffix(picker)
            rows.append(row)
        self.role_rows.set_rows(rows)
        self._roles_changed()

    def _choice(self, role: str) -> Optional[tuple]:
        return self.picked.get(role)

    def _picked(self, role: str, binding: Optional[tuple]) -> None:
        self.picked.pop(role, None)
        facts = project_models.seen(self.directory.host(binding[0])) if binding is not None else None
        if binding is not None and facts is not None:
            self.picked[role] = (*binding, facts)
        self._roles_changed()

    def _roles_changed(self) -> None:
        missing = self.unbound_roles()
        lines = [_('The role orchestrator has no model, and a prompt’s run asks it first: choose a model for it '
                   'here to run this recipe.') if name == ORCHESTRATOR else
                 _('The role {0} has no model. Choose one here, or the run asks for one when it needs it.').format(
                     plain(name)) for name in missing]
        self.unbound.set_text('\n'.join(lines))
        self.unbound.set_visible(bool(lines))
        self._told()

    def unbound_roles(self) -> list:
        """The roles the run uses that have no model: not the recipe's, none chosen here, and none that applies. The
        orchestrator of a prompt is among them until the roles are read."""
        if self.roles is None and ORCHESTRATOR in roles_used(self.document):
            return [ORCHESTRATOR]
        bound = self.document.get('roles') or {}
        return [role['name'] for role in self.roles or () if not bound.get(role['name']) and not role.get('applies')
                and self.pickers[role['name']].selection() is None]

    def bindings(self) -> dict:
        """The models chosen here for the roles, by name: `{hostId, model}`, or None where none is."""
        made = {}
        for name, picker in self.pickers.items():
            chosen = picker.selection()
            made[name] = {'hostId': chosen[0], 'model': chosen[1]} if chosen else None
        return made

    def sent(self, picked: dict) -> None:
        """A run was taken with these choices for its roles: what it kept is what they are judged by from now on."""
        self.picked = {role: each for role, each in self.picked.items() if picked.get(role) != each}

    # The values.

    def _choose(self, row: VariableRow) -> None:
        dialog = Gtk.FileDialog(title=plain(row.variable.get('label') or row.name))

        def chosen(dialog, result):
            try:
                file = dialog.open_finish(result)
            except GLib.Error:
                return
            path = file.get_path() if file is not None else None
            if path and not self.closed:
                row.chosen(path)
                self._told()
        dialog.open(self.get_root(), None, chosen)

    def values(self) -> tuple:
        """(the values given, by name; (variable's name, path) of each file chosen, in the order their variables name
        them as `attachment#k`). RecipeError, marked on its row, for a value that does not read."""
        values, files = {}, []
        self.say('')
        for row in self.rows:
            try:
                given, value = row.value()
            except recipes.RecipeError as exc:
                self.refused(str(exc))
                raise
            if not given:
                continue
            if row.kind == 'file':
                files.append((row.name, value))
                values[row.name] = f'attachment#{len(files)}'
            else:
                values[row.name] = value
        return values, files

    def say(self, words: str) -> None:
        self.notice.set_text(plain(words))
        self.notice.set_visible(bool(words))
        if not words:
            for row in self.rows:
                row.mark(False)

    def refused(self, words: str) -> None:
        """The run refused in `words`: said under the form, and the variable they name marked."""
        self.say(words)
        found = FIELD.search(words or '')
        for row in self.rows:
            row.mark(found is not None and row.name == found.group(1))


__all__ = ['Listed', 'PROFILE', 'PresetTitles', 'RecipeForm', 'VariableRow', 'boxed', 'checked_rows', 'form_words',
           'models_words', 'plain_row', 'roles_used', 'run_tools', 'tightens_rows', 'tools_words', 'type_words',
           'value_words']
