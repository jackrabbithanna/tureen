"""The saved agents in the Agents section's sidebar (step 11, WP-272): a section of its own, "Agents", under the
history's and above the recipes', listing each agent kept by its name, with its description, and following the
directory's `agents` notice, so that an agent saved, renamed or deleted by another client shows at once. The section
is there while there are saved agents; the section's other ways to a new tab with one (the tab bar's split button and
the empty page's list) are given the same list (`WorkspaceSection.set_agents`).

An agent's row opens a new Agents tab with it chosen (`win.new_agent_from`); its menu has Rename, Duplicate (the same
document under a free name, "{name} (Copy)", then with a number) and Delete, which asks first and says that sessions
made from it keep their settings. Save as Agent… (the tab's menu) names a new one in `SaveAgentDialog`."""
from gettext import gettext as _
from typing import Callable, Optional

from gi.repository import Adw, Gio, GLib, Gtk, Pango

from ..engine.errors import EngineError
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
        self._heard = self.context.directory.connect('agents', lambda *_args: self.reload())
        for name, act in (('agent_rename', self.rename), ('agent_duplicate', self.duplicate),
                          ('agent_delete', self.delete)):
            action = Gio.SimpleAction.new(name, GLib.VariantType.new('s'))
            action.connect('activate', lambda _a, param, act=act: act(param.get_string())
                           if not window._shutting_down else None)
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


__all__ = ['AgentList', 'SaveAgentDialog', 'free_name']
