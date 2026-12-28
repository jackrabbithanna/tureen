"""The saved agents in the Agents section's sidebar (step 11, WP-272): a section of its own, "Agents", under the
history's and above the recipes', listing each agent kept by its name, with its description, and following the
directory's `agents` notice, so that an agent saved, renamed or deleted by another client shows at once. The section
is there while there are saved agents; the section's other ways to a new tab with one (the tab bar's split button and
the empty page's list) are given the same list (`WorkspaceSection.set_agents`).

An agent's row opens a new Agents tab with it chosen (`win.new_agent_from`); its menu has Rename, Duplicate (the same
document under a free name, "{name} (Copy)", then with a number), Export (a `.json` file, `export.choose_agent_export`,
WP-273), Show as Diagram (the agent drawn by Tureen in the diagrams' window, WP-402) and Delete, which asks first and says that sessions made from it keep their settings. Save as Agent… (the
tab's menu) names a new one in `SaveAgentDialog`.

**Importing** (WP-273, Import Agent… in the menu of the sidebar header's import button, `win.agent_import`): a file read
as the window reads a recipe's (`export.choose_agent_import`), then what it holds checked with `agents/import`'s
`dryRun` in `ImportAgentDialog` before anything is stored. What the checks find is shown by field; a clean agent is
shown in short (its name, description, model, Thinking, how many tools and which, the recipes its sub-agents may run,
its roles, allowed models and settings, and its instructions) with Import to store it. A file that cannot be an agent
(not JSON, too large) is refused in words by its reader. Everything from the file is plain text (`timeline.plain`)."""
from gettext import gettext as _, ngettext
from typing import Callable, Optional

from gi.repository import Adw, Gio, GLib, Gtk, Pango

from ..agent.presets import AGENT, FAST
from ..agent.recipe import ORCHESTRATOR
from ..engine.errors import EngineError
from ..import_words import not_on_words, skills_words, thinking_words, value_words, verbosity_words
from ..settings_registry import default_registry
from .recipe_dialogs import RecipeDialog, short
from .recipe_form import Listed, PresetTitles, models_words, plain_row, tools_words
from .timeline import plain
from .tool_switches import boxed

ICON = 'tureen-conductor-symbolic'


def free_name(name: str, taken) -> str:
    """A copy's name no agent in `taken` has, case set aside: "{name} (Copy)", then "{name} (Copy) 2" and on."""
    names = {each.casefold() for each in taken}
    made = _('{name} (Copy)').format(name=name)
    number = 2
    while made.casefold() in names:
        made = _('{name} (Copy) {number}').format(name=name, number=number)
        number += 1
    return made


def refused_words(error) -> str:
    """A call refused, in words: its first finding's, where it gives findings, else what it said."""
    findings = (getattr(error, 'data', None) or {}).get('findings') if isinstance(error, EngineError) else None
    if isinstance(findings, list) and findings and isinstance(findings[0], dict):
        return str(findings[0].get('message') or '')
    return str(error) or _('Error occurred.')


class AgentList:
    """See the module. Made by the window for its Agents section, above `before` (the recipes' section);
    `window.saved_agents`."""

    def __init__(self, window, section, before: Adw.SidebarSection) -> None:
        self.window, self.workspace, self.sidebar, self.before = window, section, section.sidebar, before
        self.context = window.context
        self.section = Adw.SidebarSection(title=_('Agents'))
        self.items: dict = {}  # an agent's id -> its row
        self.listed: list = []  # the agents as `agents/list` gave them
        self.closed = False
        self._asked = 0
        self.dialog: Optional[Adw.Dialog] = None  # the import's dialog, while it is open
        self._heard = self.context.directory.connect('agents', lambda *_args: self.reload())
        for name, act in (('agent_rename', self.rename), ('agent_duplicate', self.duplicate),
                          ('agent_export', self.export), ('agent_diagram', self.diagram),
                          ('agent_delete', self.delete)):
            action = Gio.SimpleAction.new(name, GLib.VariantType.new('s'))
            action.connect('activate', lambda _a, param, act=act: act(param.get_string())
                           if not window._shutting_down else None)
            window.add_action(action)
        action = Gio.SimpleAction.new('agent_import', None)
        action.connect('activate', lambda *_args: self.import_file() if not window._shutting_down else None)
        window.add_action(action)
        self.reload()

    def close(self) -> None:
        """The window shuts down: the list no longer follows the directory."""
        if self.closed:
            return
        self.closed = True
        self._heard()

    # The list.

    def reload(self) -> None:
        """Read the agents on a worker and show them; the last asked wins."""
        if self.closed:
            return
        self._asked += 1
        asked, engine = self._asked, self.context.engine
        self._call(lambda: engine.list_agents()['agents'], lambda found, error: self._show(asked, found, error))

    def _show(self, asked: int, found, error) -> None:
        if asked != self._asked or self.closed or error is not None or found is None:
            return
        self.listed = found
        for agent_id in [key for key in self.items if key not in {agent['id'] for agent in found}]:
            item = self.items.pop(agent_id)
            if item.get_section():
                item.get_section().remove(item)
        for position, agent in enumerate(found):
            item = self.items.get(agent['id'])
            if item is None:
                item = self.items[agent['id']] = Adw.SidebarItem(icon_name=ICON)
                item.agent_id = agent['id']
                item.actions_menu = self.menu(agent['id'])
                item.set_suffix(Gtk.MenuButton(icon_name='view-more-symbolic', menu_model=item.actions_menu,
                                               tooltip_text=_('Agent actions'), css_classes=['flat']))
            said = ' '.join(plain(agent.get('description') or '').split())
            item.set_title(plain(agent['name']))
            item.set_subtitle(said)
            # A sidebar item's tooltip is markup.
            item.set_tooltip(GLib.markup_escape_text(said or plain(agent['name'])))
            if item.get_section() is not self.section or item.get_section_index() != position:
                if item.get_section():
                    item.get_section().remove(item)
                self.section.insert(item, position)
        shown = self.section.get_sidebar() is not None
        if found and not shown:
            # Above the recipes' section where it is shown; at the end otherwise, which it is then put after.
            sections = self.sidebar.get_sections()
            place = next((index for index in range(sections.get_n_items())
                          if sections.get_item(index) is self.before), None)
            if place is None:
                self.sidebar.append(self.section)
            else:
                self.sidebar.insert(self.section, place)
        elif not found and shown:
            self.sidebar.remove(self.section)
        self.workspace.set_agents(found)

    def menu(self, agent_id: str, menu: Optional[Gio.Menu] = None) -> Gio.Menu:
        """An agent's actions, in a menu of their own or added to `menu` (the sidebar's, on a right click)."""
        menu = Gio.Menu() if menu is None else menu
        for label, action in ((_('Rename…'), 'agent_rename'), (_('Duplicate'), 'agent_duplicate'),
                              (_('Export…'), 'agent_export'), (_('Show as Diagram'), 'agent_diagram'),
                              (_('Delete…'), 'agent_delete')):
            entry = Gio.MenuItem.new(label, None)
            entry.set_action_and_target_value('win.' + action, GLib.Variant('s', agent_id))
            menu.append_item(entry)
        return menu

    def name_of(self, agent_id: str) -> str:
        return next((agent['name'] for agent in self.listed if agent['id'] == agent_id), '')

    # Its actions.

    def _call(self, work, then) -> None:
        def run():
            result = error = None
            try:
                result = work()
            except Exception as exc:
                error = exc
            GLib.idle_add(lambda: then(result, error) and False)
        try:
            self.context.services.control.submit(run)
        except RuntimeError:
            pass  # the workers were shut down as the application quit

    def _said(self, result, error) -> None:
        """A change refused, or the agent gone: said in a toast, a refusal's first finding's words."""
        if error is not None:
            self.window.say(refused_words(error))
        elif result is None:
            self.window.say(_('This agent no longer exists.'))

    def rename(self, agent_id: str) -> Adw.AlertDialog:
        dialog = Adw.AlertDialog(heading=_('Rename Agent'), body=_('Enter a new name for this agent.'))
        entry = Gtk.Entry(text=self.name_of(agent_id), activates_default=True)
        dialog.set_extra_child(entry)
        dialog.add_response('cancel', _('Cancel'))
        dialog.add_response('save', _('Save'))
        dialog.set_default_response('save')
        dialog.set_close_response('cancel')
        engine = self.context.engine

        def response(_dialog, choice):
            name = entry.get_text().strip()
            if choice != 'save' or not name or self.window._shutting_down:
                return

            def work():
                found = engine.get_agent({'id': agent_id})
                if found is None:
                    return None
                return engine.put_agent({'document': {**found['document'], 'name': name}, 'id': agent_id})
            self._call(work, self._said)
        dialog.connect('response', response)
        dialog.present(self.window)
        return dialog

    def duplicate(self, agent_id: str) -> None:
        """The agent's document put as a new agent, under a free name."""
        engine = self.context.engine

        def work():
            found = engine.get_agent({'id': agent_id})
            if found is None:
                return None
            taken = [agent['name'] for agent in engine.list_agents()['agents']]
            return engine.put_agent({'document': {**found['document'], 'name': free_name(found['name'], taken)}})
        self._call(work, self._said)

    def delete(self, agent_id: str) -> Adw.AlertDialog:
        dialog = Adw.AlertDialog(heading=_('Delete Agent?'),
                                 body=_('Permanently delete the agent “{0}”? Sessions made from it keep their '
                                        'settings.').format(self.name_of(agent_id) or _('Agent')))
        dialog.add_response('cancel', _('Cancel'))
        dialog.add_response('delete', _('Delete'))
        dialog.set_response_appearance('delete', Adw.ResponseAppearance.DESTRUCTIVE)
        dialog.set_default_response('cancel')
        dialog.set_close_response('cancel')
        engine = self.context.engine

        def response(_dialog, choice):
            if choice == 'delete' and not self.window._shutting_down:
                self._call(lambda: engine.delete_agent({'id': agent_id}), self._said)
        dialog.connect('response', response)
        dialog.present(self.window)
        return dialog

    def export(self, agent_id: str) -> None:
        from ..export import choose_agent_export
        choose_agent_export(self.window, self.context.engine, self.context.services.control.submit, agent_id)

    def diagram(self, agent_id: str) -> None:
        """The agent as a diagram in its window (`diagrams.agentflow`, WP-402)."""
        from ..diagrams.agentflow import read_agent
        from .diagram_window import show_flow
        item, engine = self.items.get(agent_id), self.context.engine
        show_flow(item.get_suffix() if item is not None else self.window, self._call,
                  lambda: read_agent(engine, agent_id), agent_id, self._said)

    def import_file(self) -> None:
        from ..export import choose_agent_import
        choose_agent_import(self.window, self.context.services.control.submit, self.imported_file)

    def imported_file(self, document, refusal: Optional[str]) -> None:
        """A file read: what it holds shown, checked, before anything is stored."""
        if self.window._shutting_down:
            return
        dialog = self.dialog = ImportAgentDialog(self.context.engine, self.context.directory, self._call,
                                                 lambda agent: self.window.say(_('Agent imported')), document, refusal)
        dialog.connect('closed', lambda closed: setattr(self, 'dialog', None) if self.dialog is closed else None)
        dialog.present(self.window)


def _setting_words(key: str, value) -> str:
    """A setting an agent sets, by its label, with its value as the settings file's confirmation says it."""
    registry = default_registry()
    descriptor = registry.get(key) if key in registry else None
    label = descriptor.label() if descriptor is not None else key
    return _('{0}: {1}').format(plain(label), plain(value_words(descriptor, value)))


def agent_rows(document: dict, directory, default: Optional[list]) -> list:
    """A saved agent's document in short, a row each: its name, description, model (the role orchestrator's where it
    names none), Thinking, Speed, Reply Detail, how many tools and which (the default's, `default`, where it names none), the
    recipes its sub-agents may run, what it chooses of skills, its roles, allowed models and settings, and its
    instructions. Plain text."""
    rows = [plain_row(_('Name'), document.get('name'))]
    if document.get('description'):
        rows.append(plain_row(_('Description'), short(document['description'], 600)))
    target = document.get('target')
    rows.append(plain_row(_('Model'), models_words([target], directory) if isinstance(target, dict)
                          else _('The model bound to the role {0}').format(ORCHESTRATOR)))
    rows.append(plain_row(_('Thinking'), thinking_words(document.get('thinking'))))
    rows.append(plain_row(_('Speed'), _('Fast') if document.get('speed') == FAST else _('Standard')))
    rows.append(plain_row(_('Reply Detail'), verbosity_words(document.get('verbosity'))))
    named = document.get('tools')
    names = list(named) if isinstance(named, list) else [tool['name'] for tool in default or ()]
    tools = _('{0}: {1}').format(ngettext('{0} tool', '{0} tools', len(names)).format(len(names)),
                                 tools_words(names, directory)) if names else _('None')
    rows.append(plain_row(_('Tools'), tools if isinstance(named, list) else _('{0} ({1})').format(tools, _('Default'))))
    if document.get('agentRecipes'):
        rows.append(plain_row(_('Recipes sub-agents may run'), ', '.join(plain(name)
                                                                           for name in document['agentRecipes'])))
    if 'skills' in document:
        whole, chosen = skills_words(document['skills'])
        rows.append(plain_row(_('Skills'), short(' · '.join([whole, *([', '.join(chosen)] if chosen else [])]), 600)))
    if 'memory' in document:
        rows.append(plain_row(_('Memory'), _('Off') if document['memory'].get('on') is False else _('On')))
    roles = document.get('roles') or {}
    if roles:
        rows.append(plain_row(_('Roles'), ', '.join(
            _('{0}: {1}').format(plain(name), models_words([binding], directory) if isinstance(binding, dict)
                                 else _('Not bound')) for name, binding in roles.items())))
    if document.get('allowedModels') is not None:
        rows.append(plain_row(_('Allowed Models'), models_words(document['allowedModels'], directory)))
    settings = document.get('settings') or {}
    if settings:
        rows.append(plain_row(_('Settings'), ', '.join(_setting_words(key, value) for key, value in settings.items())))
    rows.append(plain_row(_('Instructions'), short(document['system'], 600) if document.get('system')
                          else _('Left empty, Tureen’s default instructions for an agent are used.')))
    return rows


class ImportAgentDialog(RecipeDialog):
    """See the module. `document` is what the file held, or None with `refusal`, the words of why it cannot be an
    agent; `call(work, then)` makes a call on a worker; `imported(agent)` once one is stored."""

    def __init__(self, engine, directory, call: Callable, imported: Callable, document=None,
                 refusal: Optional[str] = None) -> None:
        super().__init__(_('Import Agent'), _('Import'), call)
        self.engine, self.imported, self.document = engine, imported, document
        # The one default's tools as `tools/list` gives them, read with the dry run: what an agent that names none
        # has, and the titles of those only the default lists (the tools for files and commands).
        self.preset_tools: Optional[list] = None
        self.directory = PresetTitles(directory, lambda: self.preset_tools)
        self.summary = Listed(_('Agent'))
        for part in (self.findings, self.summary, self.notice):
            self.body.append(part)
        self.action_button.set_sensitive(False)
        self.clean = False
        if refusal is not None:
            self.action_button.set_visible(False)
            self.say(refusal)
            return
        self._check()

    def _check(self) -> None:
        engine, document = self.engine, self.document

        def work():
            return (engine.import_agent({'document': document, 'dryRun': True}),
                    engine.list_tools({'preset': AGENT})['tools'])

        def checked(result, error):
            if self.closed:
                return
            if error is not None:
                self.refused(error)
                self.action_button.set_visible(False)
                return
            self.preset_tools = result[1]
            self.show(result[0])
        self._call(work, checked)

    def show(self, result: dict) -> None:
        """What the dry run found: the findings, or the agent in short."""
        self.found(result.get('findings'))
        self.clean = not result.get('findings')
        self.action_button.set_visible(self.clean)
        self.action_button.set_sensitive(self.clean)
        rows = agent_rows(self.document, self.directory, self.preset_tools) if self.clean else []
        if result.get('skillsNotOn'):
            rows.append(plain_row(not_on_words(result['skillsNotOn'])))
        self.summary.set_rows(rows)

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
            elif result.get('agent') is None:
                self.show(result)
            else:
                self.close()
                self.imported(result['agent'])
                return
            self.action_button.set_sensitive(self.clean)
        self._call(lambda: engine.import_agent({'document': document}), stored)


class SaveAgentDialog(Adw.Dialog):
    """Save as Agent…: a name and a few words for a new saved agent made from a tab. `document(name, description)`
    gives what is put, made as Save is pressed (None: nothing to put); `call(work, then)` makes a call on a worker;
    `saved(agent, document)` once it is stored (`agents/put`'s row), the dialog closed meanwhile or not. A refusal is
    said under the fields, its first finding's words (a name another agent has, or the built-in's), and Save may be
    pressed again."""

    def __init__(self, engine, call: Callable, document: Callable, saved: Callable) -> None:
        super().__init__(title=_('Save as Agent'), content_width=480)
        self.engine, self._call, self.document, self.saved = engine, call, document, saved
        self.closed = self.busy = False
        header = Adw.HeaderBar(show_end_title_buttons=False, show_start_title_buttons=False)
        self.cancel_button = Gtk.Button(label=_('Cancel'))
        self.cancel_button.connect('clicked', lambda *_args: self.close())
        self.save_button = Gtk.Button(label=_('Save'), css_classes=['suggested-action'], sensitive=False)
        self.save_button.connect('clicked', lambda *_args: self.act())
        header.pack_start(self.cancel_button)
        header.pack_end(self.save_button)
        about = boxed(_('Agent'))
        self.name_row = Adw.EntryRow(title=_('Name'), use_markup=False, activates_default=True)
        self.description_row = Adw.EntryRow(title=_('Description'), use_markup=False, activates_default=True)
        for row in (self.name_row, self.description_row):
            row.connect('changed', lambda *_args: self.update())
            about.append(row)
        self.notice = Gtk.Label(xalign=0, wrap=True, wrap_mode=Pango.WrapMode.WORD_CHAR, visible=False,
                                selectable=True, css_classes=['error'])
        body = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=12, margin_top=12, margin_bottom=12,
                       margin_start=12, margin_end=12)
        body.append(about)
        body.append(self.notice)
        view = Adw.ToolbarView(content=body)
        view.add_top_bar(header)
        self.set_child(view)
        self.set_default_widget(self.save_button)
        self.set_focus(self.name_row)
        self.connect('closed', lambda *_args: setattr(self, 'closed', True))

    def say(self, words: str) -> None:
        self.notice.set_text(plain(words))
        self.notice.set_visible(bool(words))

    def update(self) -> None:
        self.say('')
        self.save_button.set_sensitive(bool(self.name_row.get_text().strip()) and not self.busy)

    def act(self) -> None:
        name = self.name_row.get_text().strip()
        made = self.document(name, self.description_row.get_text().strip()) if name and not self.busy else None
        if made is None:
            return
        self.busy = True
        self.save_button.set_sensitive(False)
        engine = self.engine

        def put(result, error):
            self.busy = False
            if error is not None:
                if not self.closed:
                    self.say(refused_words(error))  # said until the person changes something; Save may be pressed again
                    self.save_button.set_sensitive(True)
                return
            if not self.closed:
                self.close()
            self.saved(result['agent'], made)  # stored, even where the dialog was closed meanwhile
        self._call(lambda: engine.put_agent({'document': made}), put)


__all__ = ['AgentList', 'ImportAgentDialog', 'SaveAgentDialog', 'agent_rows', 'free_name']
