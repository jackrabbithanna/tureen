"""The recipes in the Agents section's sidebar: a section of its own, "Recipes", under the history's, listing each
recipe stored by its name, with its form and description, and following the directory's `recipes` notice, so that a
recipe stored, renamed or deleted by another client shows at once. The section is there while there are recipes.

A recipe's row runs it (an Agents tab in recipe mode, `agent_view.AgentTab(recipe=)`); its menu has Run, Rename,
Export (a `.json` file, `export.choose_recipe_export`) and Delete, which asks first. The sidebar header's import button
is a menu (WP-273), "Import…": Import Recipe… reads a file and shows what it holds before it is stored
(`recipe_dialogs.ImportDialog`); Import Agent… is the saved agents' (`agent_list.AgentList`, `win.agent_import`)."""
from gettext import gettext as _
from typing import Optional

from gi.repository import Adw, Gio, GLib, Gtk

from ..engine.errors import EngineError
from .recipe_form import form_words
from .timeline import plain

ICON = 'tureen-conductor-symbolic'


class RecipeList:
    """See the module. Made by the window for its Agents section; `window.recipes`."""

    def __init__(self, window, section) -> None:
        self.window, self.sidebar = window, section.sidebar
        self.context = window.context
        self.section = Adw.SidebarSection(title=_('Recipes'))
        self.items: dict = {}  # a recipe's id -> its row
        self.listed: list = []  # the recipes as `recipes/list` gave them
        self.closed = False
        self._asked = 0
        self.dialog: Optional[Adw.Dialog] = None  # the import's dialog, while it is open
        self.import_menu = Gio.Menu()
        self.import_menu.append(_('Import Recipe…'), 'win.recipe_import')
        self.import_menu.append(_('Import Agent…'), 'win.agent_import')
        self.import_button = Gtk.MenuButton(icon_name='document-open-symbolic', tooltip_text=_('Import…'),
                                            menu_model=self.import_menu)
        self.import_button.update_property([Gtk.AccessibleProperty.LABEL], [_('Import…')])
        section.header.pack_end(self.import_button)
        self._heard = self.context.directory.connect('recipes', lambda *_args: self.reload())
        for name, act in (('recipe_run', self.run), ('recipe_rename', self.rename), ('recipe_export', self.export),
                          ('recipe_delete', self.delete)):
            action = Gio.SimpleAction.new(name, GLib.VariantType.new('s'))
            action.connect('activate', lambda _a, param, act=act: act(param.get_string())
                           if not window._shutting_down else None)
            window.add_action(action)
        action = Gio.SimpleAction.new('recipe_import', None)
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
        """Read the recipes on a worker and show them; the last asked wins."""
        if self.closed:
            return
        self._asked += 1
        asked, engine = self._asked, self.context.engine

        def read():
            try:
                found, error = engine.list_recipes()['recipes'], None
            except Exception as exc:
                found, error = None, exc
            GLib.idle_add(lambda: self._show(asked, found, error) and False)
        try:
            self.context.services.control.submit(read)
        except RuntimeError:
            pass  # the workers were shut down as the application quit

    def _show(self, asked: int, found, error) -> None:
        if asked != self._asked or self.closed or error is not None or found is None:
            return
        self.listed = found
        for recipe_id in [key for key in self.items if key not in {recipe['id'] for recipe in found}]:
            item = self.items.pop(recipe_id)
            if item.get_section():
                item.get_section().remove(item)
        for position, recipe in enumerate(found):
            item = self.items.get(recipe['id'])
            if item is None:
                item = self.items[recipe['id']] = Adw.SidebarItem(icon_name=ICON)
                item.recipe_id = recipe['id']
                item.actions_menu = self.menu(recipe['id'])
                item.set_suffix(Gtk.MenuButton(icon_name='view-more-symbolic', menu_model=item.actions_menu,
                                               tooltip_text=_('Recipe actions'), css_classes=['flat']))
            said = form_words(recipe['kind'])
            if recipe.get('description'):
                said = f"{said} · {' '.join(plain(recipe['description']).split())}"
            item.set_title(plain(recipe['name']))
            item.set_subtitle(said)
            item.set_tooltip(GLib.markup_escape_text(said))  # a sidebar item's tooltip is markup
            if item.get_section() is not self.section or item.get_section_index() != position:
                if item.get_section():
                    item.get_section().remove(item)
                self.section.insert(item, position)
        shown = self.section.get_sidebar() is not None
        if found and not shown:
            self.sidebar.append(self.section)
        elif not found and shown:
            self.sidebar.remove(self.section)

    def menu(self, recipe_id: str, menu: Optional[Gio.Menu] = None) -> Gio.Menu:
        """A recipe's actions, in a menu of their own or added to `menu` (the sidebar's, on a right click)."""
        menu = Gio.Menu() if menu is None else menu
        for label, action in ((_('Run'), 'recipe_run'), (_('Rename…'), 'recipe_rename'), (_('Export…'), 'recipe_export'),
                              (_('Delete…'), 'recipe_delete')):
            entry = Gio.MenuItem.new(label, None)
            entry.set_action_and_target_value('win.' + action, GLib.Variant('s', recipe_id))
            menu.append_item(entry)
        return menu

    def name_of(self, recipe_id: str) -> str:
        return next((recipe['name'] for recipe in self.listed if recipe['id'] == recipe_id), '')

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

    def run(self, recipe_id: str, project_id: Optional[str] = None) -> None:
        """Open an Agents tab in recipe mode on the recipe, in the project where one is given: read, and checked for what it would tighten."""
        engine = self.context.engine

        def work():
            found = engine.get_recipe({'id': recipe_id})
            return found, (engine.check_recipe({'document': found['document']}) if found is not None else None)

        def opened(result, error):
            if self.window._shutting_down:
                return
            if error is not None or result is None or result[0] is None:
                self.window.say(str(error) if error is not None else _('This recipe no longer exists.'))
                return
            from .agent_view import AgentTab
            found, checked = result
            self.window._add_tab(AgentTab(self.context, engine, recipe=found, checked=checked), project_id)
        self._call(work, opened)

    def rename(self, recipe_id: str) -> Adw.AlertDialog:
        dialog = Adw.AlertDialog(heading=_('Rename Recipe'), body=_('Enter a new name for this recipe.'))
        entry = Gtk.Entry(text=self.name_of(recipe_id), activates_default=True)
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
                found = engine.get_recipe({'id': recipe_id})
                if found is None:
                    return None
                return engine.put_recipe({'document': {**found['document'], 'name': name}, 'id': recipe_id})
            self._call(work, lambda result, error: self._said(result, error))
        dialog.connect('response', response)
        dialog.present(self.window)
        return dialog

    def _said(self, result, error) -> None:
        """A rename refused, or the recipe gone: said in a toast, a refusal's first finding's words."""
        if error is not None:
            findings = (error.data or {}).get('findings') if isinstance(error, EngineError) else None
            self.window.say(findings[0]['message'] if findings else (str(error) or _('Error occurred.')))
        elif result is None:
            self.window.say(_('This recipe no longer exists.'))

    def delete(self, recipe_id: str) -> Adw.AlertDialog:
        dialog = Adw.AlertDialog(heading=_('Delete Recipe?'),
                                 body=_('Permanently delete the recipe “{0}”?').format(self.name_of(recipe_id)
                                                                                    or _('Recipe')))
        dialog.add_response('cancel', _('Cancel'))
        dialog.add_response('delete', _('Delete'))
        dialog.set_response_appearance('delete', Adw.ResponseAppearance.DESTRUCTIVE)
        dialog.set_default_response('cancel')
        dialog.set_close_response('cancel')
        engine = self.context.engine

        def response(_dialog, choice):
            if choice == 'delete' and not self.window._shutting_down:
                self._call(lambda: engine.delete_recipe({'id': recipe_id}),
                           lambda result, error: self._said(result, error))
        dialog.connect('response', response)
        dialog.present(self.window)
        return dialog

    def export(self, recipe_id: str) -> None:
        from ..export import choose_recipe_export
        choose_recipe_export(self.window, self.context.engine, self.context.services.control.submit, recipe_id)

    def import_file(self) -> None:
        from ..export import choose_recipe_import
        choose_recipe_import(self.window, self.context.services.control.submit, self.imported_file)

    def imported_file(self, document, refusal: Optional[str]) -> None:
        """A file read: what it holds shown, checked, before anything is stored."""
        if self.window._shutting_down:
            return
        from .recipe_dialogs import ImportDialog

        def call(work, then):
            self._call(work, then)
        dialog = self.dialog = ImportDialog(self.context.engine, self.context.directory, call,
                                            lambda recipe: self.window.say(_('Recipe imported')), document, refusal)
        dialog.connect('closed', lambda closed: setattr(self, 'dialog', None) if self.dialog is closed else None)
        dialog.present(self.window)


__all__ = ['RecipeList']
