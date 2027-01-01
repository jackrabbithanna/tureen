"""The Projects section (step 23, WP-433): the projects at the side and the one chosen beside them (`project_page`). A view of
its own, as Knowledge is, for it has no tabs: an `Adw.NavigationSplitView`, whose sides are shown one at a time in a narrow
window (the window's `narrow` breakpoint sets `split`'s `collapsed`), with the header's Back between them.

The sidebar has the active projects, the one used last first (when a session of it was last active, else when it was last
changed), and under **Archived** the archived by name, each with how many of its sessions wait, or
else how many work; its search looks for a name as the sessions' search looks for words.
With none chosen the first is shown, and with none at all what a project is (`about`), with New Project and **From Folders You
Used…** (`used_folders`), which is in the sidebar's menu too.

It holds nothing of its own: the projects are the directory's, read again at each notice of them, and once a burst of
notices of sessions and runs is over (`moved`, told by the window's link), for they order the list and are on the page. A
view that is not shown reads nothing then, and once as it is shown."""
from gettext import gettext as _, ngettext
from typing import Any, Dict, Optional

from gi.repository import Adw, Gio, GLib, GObject, Gtk

from ..engine import own
from ..history import folded_words, words_begin
from .project_dialogs import ProjectDialog
from .project_page import ProjectPage
from .session_state import RowWords, place
from .timeline import visible_line
from .used_folders import UsedFoldersDialog
from .workspace_section import SIDEBAR_WIDTHS

ICON = 'tureen-projects-symbolic'


def last_used(project: dict) -> float:
    return own.seconds(project['lastActiveAt'] or project['updatedAt'])


def count_words(project: dict) -> str:
    """How many of a project's sessions wait for the person, or where none does, how many work; empty for neither."""
    if project['waiting']:
        return ngettext('{n} waits', '{n} wait', project['waiting']).format(n=project['waiting'])
    if project['working']:
        return ngettext('{n} works', '{n} work', project['working']).format(n=project['working'])
    return ''


class ProjectsView(Adw.Bin):
    """See the module. `open_project` shows one by its id; `selected` is the id of the one shown."""

    def __init__(self, context: Any) -> None:
        super().__init__()
        self.context, self.directory = context, context.directory
        self.closed = False
        self.selected: Optional[str] = None
        self._made: Optional[dict] = None  # one just made, listed and shown until the directory has read it
        self._stale = False  # whether sessions moved while the view was not shown
        self.dialogs: list = []
        self.items: Dict[str, Adw.SidebarItem] = {}

        self.placeholder = Adw.StatusPage(title=_('No Projects'), icon_name=ICON)
        self.sidebar = Adw.Sidebar(placeholder=self.placeholder)
        self.active, self.archived = Adw.SidebarSection(), Adw.SidebarSection(title=_('Archived'))
        for section in (self.active, self.archived):
            self.sidebar.append(section)
        self.sidebar.connect('activated', lambda _sidebar, index: self._activated(self.sidebar.get_item(index)))
        self.new_button = Gtk.Button(icon_name='list-add-symbolic', tooltip_text=_('New Project'))
        self.new_button.connect('clicked', lambda *_args: self.new_project())
        header = Adw.HeaderBar(show_start_title_buttons=False, show_end_title_buttons=False,
                               title_widget=Adw.WindowTitle(title=_('Projects')))
        header.pack_start(self.new_button)
        menu = Gio.Menu()
        menu.append(_('From Folders You Used…'), 'projects.from-folders')
        self.menu_button = Gtk.MenuButton(icon_name='view-more-symbolic', tooltip_text=_('More Actions'), menu_model=menu)
        header.pack_end(self.menu_button)
        self.from_folders = Gio.SimpleAction.new('from-folders', None)
        self.from_folders.connect('activate', lambda *_args: self.use_folders())
        actions = Gio.SimpleActionGroup()
        actions.add_action(self.from_folders)
        self.insert_action_group('projects', actions)
        self.search = Gtk.SearchEntry(placeholder_text=_('Search projects'), margin_start=6, margin_end=6)
        self.search.connect('search-changed', lambda *_args: self._draw_list())
        self.search.connect('stop-search', lambda *_args: self.search.set_text(''))
        side = Adw.ToolbarView(content=self.sidebar)
        side.add_top_bar(header)
        side.add_top_bar(self.search)

        self.page = ProjectPage(context, self.present_dialog)
        self.scrolled = Gtk.ScrolledWindow(child=Adw.Clamp(child=self.page, maximum_size=720),
                                           hscrollbar_policy=Gtk.PolicyType.NEVER)
        self.start_button = Gtk.Button(label=_('New Project'), halign=Gtk.Align.CENTER, css_classes=['pill', 'suggested-action'])
        self.start_button.connect('clicked', lambda *_args: self.new_project())
        self.starts = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=12, halign=Gtk.Align.CENTER)
        self.starts.append(self.start_button)
        self.folders_button = Gtk.Button(label=_('From Folders You Used…'), halign=Gtk.Align.CENTER, can_shrink=True,
                                         css_classes=['pill'])
        self.folders_button.connect('clicked', lambda *_args: self.use_folders())
        self.starts.append(self.folders_button)
        self.about = Adw.StatusPage(title=_('Projects'), icon_name=ICON, child=self.starts, description=GLib.markup_escape_text(
            _('A project keeps together the sessions, the folders and the collections of one piece of work. Give it a name, and '
              'folders if the work has any. It grants no folder to an agent by itself.')))
        self.stack = Gtk.Stack()
        self.stack.add_named(self.about, 'about')
        self.stack.add_named(self.scrolled, 'project')
        # Its Back is there only while the sides are shown one at a time; beside the list the bar would be empty.
        self.bar = Adw.HeaderBar(show_start_title_buttons=False, show_end_title_buttons=False)
        content = Adw.ToolbarView(content=self.stack)
        content.add_top_bar(self.bar)
        self.split = Adw.NavigationSplitView(
            sidebar=Adw.NavigationPage.new(side, _('Projects')), content=Adw.NavigationPage.new(content, _('Project')),
            min_sidebar_width=SIDEBAR_WIDTHS[0], max_sidebar_width=SIDEBAR_WIDTHS[1])
        self.split.bind_property('collapsed', self.bar, 'visible', GObject.BindingFlags.SYNC_CREATE)
        self.set_child(self.split)

        self._disconnect = [self.directory.connect('projects', self._projects_read),
                            self.directory.connect('knowledge', self.page.refresh),
                            self.directory.connect('folders', self.page.refresh),
                            self.directory.connect('rules', lambda _ids: self.page.refresh()),
                            self.directory.connect('project-plans', self._of_project), self.directory.connect('project-diagrams', self._of_project),
                            self.directory.connect('hosts', self.page.refresh)]  # a host removed takes its rules, with no notice of them
        self.connect('map', lambda *_args: self._read_stale())
        self.connect('destroy', lambda *_args: self.close())
        self._draw()

    def close(self) -> None:
        self.closed = True
        for disconnect in self._disconnect:
            disconnect()
        self.page.close()
        self.close_dialogs()

    # Dialogs, closed with the window.

    def present_dialog(self, dialog: Adw.Dialog, shown: bool = False) -> None:
        self.dialogs.append(dialog)
        dialog.connect('closed', lambda *_args: self.dialogs.remove(dialog) if dialog in self.dialogs else None)
        if not shown:
            dialog.present(self)

    def close_dialogs(self) -> None:
        if self.page.granting.question is not None:
            self.page.granting.question.force_close()
        for dialog in list(self.dialogs):
            dialog.force_close()

    def new_project(self) -> None:
        if self.is_sensitive():  # else the window is closing, and closed its dialogs
            self.present_dialog(ProjectDialog(self.context, None, self._made_one))

    def use_folders(self) -> None:
        if self.is_sensitive():
            self.present_dialog(UsedFoldersDialog(self.context, self, self._made_one))

    def _made_one(self, project: dict) -> None:
        if self.closed:
            return
        self._made = project
        self.search.set_text('')  # which could keep it out of the list
        self.open_project(project['id'])
        self.directory.reload_projects()  # after a read under way, which may have begun before it was made

    # Which is shown.

    def _activated(self, item: Optional[Adw.SidebarItem]) -> None:
        project_id = next((key for key, each in self.items.items() if each is item), None)
        if project_id is not None:
            self.open_project(project_id)

    def open_project(self, project_id: str) -> None:
        """Show a project, over the list in a narrow window."""
        self.selected = project_id
        self._draw()
        self.split.set_show_content(True)

    # Following.

    def moved(self) -> None:
        """Sessions or runs moved: the order and the page are read again, now or as the view is shown."""
        self._stale = True
        if self.get_mapped():
            self._read_stale()

    def _of_project(self, given: Any) -> None:
        """Plans or diagrams of a project changed, or of any (`projectId` null), as after the connection was lost."""
        if (given or {}).get('projectId') in (None, self.page.project_id):
            self.page.refresh()

    def _read_stale(self) -> None:
        if self._stale and not self.closed:
            self._stale = False
            self.directory.reload_projects()

    def _projects_read(self) -> None:
        if self.closed:
            return
        if self._made is not None and (self.directory.project(self._made['id']) is not None or not self.directory.projects_due):
            self._made = None  # read with the others, or deleted meanwhile
        self._draw()

    def _projects(self) -> tuple:
        """The active projects, the one used last first, and the archived."""
        projects = list(self.directory.projects)
        if self._made is not None and self.directory.project(self._made['id']) is None:
            projects.append(self._made)
        active = sorted((each for each in projects if each['archivedAt'] is None), key=last_used, reverse=True)
        return active, [each for each in projects if each['archivedAt'] is not None]  # by name, as the engine lists them

    def _draw(self) -> None:
        """The list and the page beside it."""
        active, archived = self._projects()
        found = next((each for each in (*active, *archived) if each['id'] == self.selected), None)
        if found is None:
            if self.selected is not None:
                self.split.set_show_content(False)  # the one shown was deleted: back to the list
            found = active[0] if active else None
            self.selected = found['id'] if found else None
        self._draw_list()
        self.stack.set_visible_child_name('project' if found is not None else 'about')
        if not active and not archived:
            self.split.set_show_content(True)  # an empty list has nothing to say in a narrow window
        other = self.selected != self.page.project_id
        self.page.show(found)
        if other:
            self.scrolled.get_vadjustment().set_value(0)

    def _draw_list(self) -> None:
        """The list alone, all that a search changes."""
        active, archived = self._projects()
        words = folded_words(self.search.get_text())
        shown = [[each for each in group if not words or words_begin(words, each['name'])] for group in (active, archived)]
        self._list(*shown)
        self.placeholder.set_title(_('No Matching Projects') if active or archived else _('No Projects'))
        item = self.items.get(self.selected or '')
        self.sidebar.set_selected(item.get_index() if item is not None else Gtk.INVALID_LIST_POSITION)

    def _list(self, active: list, archived: list) -> None:
        """Have the two sections list these, in order, each project's row kept, and with it the keyboard's focus."""
        wanted = {each['id'] for each in (*active, *archived)}
        for project_id in [each for each in self.items if each not in wanted]:
            item = self.items.pop(project_id)
            item.get_section().remove(item)
        for section, group in ((self.active, active), (self.archived, archived)):
            for position, project in enumerate(group):
                item = self.items.get(project['id'])
                if item is None:
                    item = self.items[project['id']] = Adw.SidebarItem()
                    item.count = Gtk.Label(css_classes=['caption', 'dim-label'], visible=False)
                    item.words = RowWords(item.count)
                name = visible_line(project['name'])
                if item.get_title() != name:
                    item.set_title(name)
                    item.set_tooltip(GLib.markup_escape_text(name))  # a tooltip is markup, a title is not
                words = count_words(project)
                if item.count.get_text() != words:
                    item.count.set_text(words)
                    item.count.set_visible(bool(words))
                    item.words.say(words)
                if item.get_section() is section and section.get_item(position) is item:
                    continue
                place(item, section, position, item.count)


__all__ = ['ICON', 'ProjectsView', 'last_used']
