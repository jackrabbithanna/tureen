"""One section of the window: a sidebar of saved sessions beside the tabs that show them.

Chats, decisions, images and agents each have one. A section lists and opens only its own
kinds of session and draft. The Agents section offers its saved agents beside New Agent (WP-272): the tab bar's
button is a split button whose menu lists them while there are any, and the empty page lists them under New Agent,
each opening a new tab with it chosen (`win.new_agent_from`, `set_agents`).
"""
from dataclasses import dataclass
from gettext import gettext as _
from gi.repository import Adw, GLib, GObject, Gio, Gtk

from ..notifications import plain

# The window's action that opens a new Agents tab with a saved agent chosen, by its id.
NEW_AGENT_FROM = 'win.new_agent_from'
# The least and the most of a sidebar's width, a share of the window's between them, in sp.
SIDEBAR_WIDTHS = (220, 300)


@dataclass(frozen=True)
class Kind:
    """What one section holds, and the words it shows."""
    name: str
    kinds: tuple       # session kinds (sessions.kind) listed in its sidebar
    modes: tuple       # draft modes listed in its sidebar
    tab_modes: tuple   # tab modes it opens
    icon: str
    action: str


KINDS = (
    Kind('chats', ('chat', 'comparison', 'conversation'), ('chat', 'generate', 'comparison', 'conversation'),
         ('chat', 'generate', 'comparison', 'conversation'), 'tureen-chats-symbolic', 'win.new_chat_tab'),
    Kind('decisions', ('decision',), ('decision',), ('decision',), 'tureen-decision-symbolic', 'win.new_decision'),
    Kind('images', ('image',), ('image',), ('image',), 'tureen-image-symbolic', 'win.new_image'),
    Kind('agents', ('agent',), ('agent',), ('agent',), 'tureen-conductor-symbolic', 'win.new_agent'),
)


def section_name(mode):
    """The section that opens a tab, session, or draft of this mode or kind."""
    return next((kind.name for kind in KINDS if mode in kind.tab_modes), 'chats')


def labels(name):
    """(title, sidebar title, new, empty sidebar, search placeholder) of a section."""
    return {
        'chats': (_('Chats'), _('Saved Chats'), _('New Chat'), _('No Saved Chats'), _('Search conversations')),
        'decisions': (_('Decisions'), _('Saved Decisions'), _('New Decision'), _('No Saved Decisions'),
                      _('Search decisions')),
        'images': (_('Images'), _('Saved Images'), _('New Image'), _('No Saved Images'), _('Search images')),
        'agents': (_('Agents'), _('Saved Agent Runs'), _('New Agent'), _('No Saved Agent Runs'),
                   _('Search agent runs')),
    }[name]


class WorkspaceSection:
    """The widgets of one section, built in code since the four differ only in words."""

    def __init__(self, kind):
        self.kind = kind
        self.name = kind.name
        title, sidebar_title, new, empty, self.search_placeholder = labels(kind.name)
        self.title, self.empty_title = title, empty

        self.sidebar = Adw.Sidebar(placeholder=Adw.StatusPage(title=empty, icon_name=kind.icon))
        # The sidebar's header: New, and what a section adds of its own (the Agents section's Import…, a menu of Import
        # Recipe… and Import Agent…).
        self.header = Adw.HeaderBar(show_start_title_buttons=False, show_end_title_buttons=False,
                                    title_widget=Adw.WindowTitle(title=sidebar_title))
        self.header.pack_start(Gtk.Button(icon_name='list-add-symbolic', tooltip_text=new, action_name=kind.action))
        sidebar_view = Adw.ToolbarView(content=self.sidebar)
        sidebar_view.add_top_bar(self.header)

        self.tab_view = Adw.TabView()
        self.toggle = Gtk.ToggleButton(icon_name='tureen-sidebar-symbolic', tooltip_text=_('Toggle Sidebar'))
        self.new_button = Gtk.Button(icon_name='list-add-symbolic', tooltip_text=new, action_name=kind.action,
                                     css_classes=['flat'])
        self.bar = Adw.TabBar(view=self.tab_view, autohide=False, start_action_widget=self.toggle,
                              end_action_widget=self.new_button)
        # The Agents section's saved agents: the split button that takes the button's place while there are any,
        # its menu, and the empty page's list.
        self.agents_menu = self.split_button = self.agents_list = None
        if kind.name == 'agents':
            self.agents_menu = Gio.Menu()
            self.split_button = Adw.SplitButton(icon_name='list-add-symbolic', tooltip_text=new,
                                                action_name=kind.action, menu_model=self.agents_menu,
                                                dropdown_tooltip=_('Saved Agents'), css_classes=['flat'])
            self.agents_list = Gtk.ListBox(selection_mode=Gtk.SelectionMode.NONE, css_classes=['boxed-list'],
                                           visible=False)
            self.agents_list.update_property([Gtk.AccessibleProperty.LABEL], [_('Saved Agents')])
        # With no tab open, the content says so and offers a new one; the bar stays for its buttons.
        self.empty = Adw.StatusPage(title=_('Nothing Open'), icon_name=kind.icon, child=self._start(kind, new))
        self.content = Gtk.Stack()
        self.content.add_named(self.tab_view, 'tabs')
        self.content.add_named(self.empty, 'empty')
        self.tab_view.connect('notify::n-pages', lambda *args: self._show_content())
        self._show_content()
        content_view = Adw.ToolbarView(content=self.content)
        content_view.add_top_bar(self.bar)

        self.split_view = Adw.OverlaySplitView(min_sidebar_width=SIDEBAR_WIDTHS[0], max_sidebar_width=SIDEBAR_WIDTHS[1],
                                               sidebar=sidebar_view, content=content_view)
        self.split_view.bind_property('show-sidebar', self.toggle, 'active',
                                      GObject.BindingFlags.BIDIRECTIONAL | GObject.BindingFlags.SYNC_CREATE)
        self.history = None  # the HistorySidebar, once the window has made it

    def _start(self, kind, new):
        """The empty content's way to a new tab: one button, in the Agents section with what an agent is and the
        saved agents under it."""
        button = Gtk.Button(label=new, action_name=kind.action, halign=Gtk.Align.CENTER,
                            css_classes=['pill', 'suggested-action'])
        if kind.name != 'agents':
            return button
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=12, halign=Gtk.Align.CENTER)
        box.append(button)
        box.append(Gtk.Label(label='\n'.join([
            _('Works with Tureen’s own tools: chats, images and more.'),
            _('Also works on your files, in folders you grant it, and can start other agents.')]),
            wrap=True, justify=Gtk.Justification.CENTER, css_classes=['dim-label']))
        box.append(self.agents_list)
        return box

    def set_agents(self, agents):
        """The saved agents (`agents/list`'s), each opening a new tab with it chosen: in the split button's menu,
        which takes the tab bar's button's place while there are any, and in the empty page's list."""
        if self.agents_menu is None:
            return
        self.agents_menu.remove_all()
        while (row := self.agents_list.get_row_at_index(0)) is not None:
            self.agents_list.remove(row)
        for agent in agents:
            name, chosen = plain(agent['name']), GLib.Variant('s', agent['id'])
            entry = Gio.MenuItem.new(name.replace('_', '__'), None)  # a menu's label is read with mnemonics
            entry.set_action_and_target_value(NEW_AGENT_FROM, chosen)
            self.agents_menu.append_item(entry)
            row = Adw.ActionRow(title=name, subtitle=' '.join(plain(agent.get('description') or '').split()),
                                use_markup=False, activatable=True, action_name=NEW_AGENT_FROM)
            row.set_action_target_value(chosen)
            self.agents_list.append(row)
        self.agents_list.set_visible(bool(agents))
        wanted = self.split_button if agents else self.new_button
        if self.bar.get_end_action_widget() is not wanted:
            self.bar.set_end_action_widget(wanted)

    def _show_content(self):
        self.content.set_visible_child_name('tabs' if self.tab_view.get_n_pages() else 'empty')

    def tabs(self):
        return [self.tab_view.get_nth_page(i).get_child() for i in range(self.tab_view.get_n_pages())]

    def holds(self, tab):
        return any(page.get_child() is tab for page in
                   (self.tab_view.get_nth_page(i) for i in range(self.tab_view.get_n_pages())))

    def set_sensitive(self, sensitive):
        self.tab_view.set_sensitive(sensitive)
        self.sidebar.set_sensitive(sensitive)
