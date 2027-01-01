"""The button that says which project a tab is in (step 23, WP-434), one for every kind of tab whose session the history
keeps. With a project it shows the name, cut in its middle where it is long and left out where there is no room for a few
characters of it (`Face`), and its menu has Open Project, New Session in
Project, Move to Project… and Remove from Project; with none it is an icon alone, and its menu has Move to Project… alone.

**A tab's project is `tab.draft.project_id`** (`drafts.DraftController`), so that every save of its draft sends it, and nothing
else keeps it. It comes from the session's row as the tab is opened (`saved['project_id']`), from the draft it is opened with,
or from the way it was made (`put`, by `window.new_in_project`). The first message or run takes it (`begins`) and the engine makes
the session in it; from then on it is the session's, and the tab follows the sessions' notice (`follow`, by `window_link`), so
that a move by another window shows here too. What the project gives the tab, and Save as Project Defaults, is `giving`'s
(`project_defaults`); a decision's and an image's tab, which have no other menu, have that entry here. A move while the first message is on its way is made once the session is there,
also where the connection was lost with the answer and the session is found after."""
from gettext import gettext as _
from typing import Any, Optional, Tuple

from gi.repository import Adw, Gdk, Gio, GLib, GObject, Gtk, Pango

from ..records import has_saved_work
from .feedback import toast
from .project_defaults import Giving
from .timeline import visible_line

# The most characters of a name shown before it is cut.
NAME_CHARS = 20
SPACING = 6
ICON = 'tureen-projects-symbolic'


class Face(Gtk.Widget):
    """The icon and the name. It asks for the room of a few characters of the name (`least`) and would have the whole name's; in a
    `narrow` window it asks for the icon's alone, and given less than `least` there it is the icon alone, since what is left of a
    name would be its ellipsis."""

    narrow = GObject.Property(type=bool, default=False)

    def __init__(self) -> None:
        super().__init__()
        self.connect('notify::narrow', lambda *_args: self.queue_resize())
        self.icon = Gtk.Image(icon_name=ICON)
        self.label = Gtk.Label(ellipsize=Pango.EllipsizeMode.MIDDLE, max_width_chars=NAME_CHARS, use_markup=False)
        for part in (self.icon, self.label):
            part.set_parent(self)

    def do_dispose(self) -> None:
        for part in (self.icon, self.label):
            if part.get_parent() is self:
                part.unparent()
        Gtk.Widget.do_dispose(self)

    def least(self) -> int:
        """The width of the icon and of the name cut to its first three characters and its last two, or whole where that is no
        wider: measured, not counted, since a character of another script may be twice as wide."""
        name = self.label.get_text()
        cut = self.label.create_pango_layout(f'{name[:3]}…{name[-2:]}').get_pixel_size()[0]
        natural = self.label.measure(Gtk.Orientation.HORIZONTAL, -1).natural
        return self.icon.measure(Gtk.Orientation.HORIZONTAL, -1).natural + SPACING + min(cut, natural)

    def do_measure(self, orientation: Gtk.Orientation, _for_size: int) -> Tuple[int, int, int, int]:
        icon, name = (part.measure(orientation, -1) for part in (self.icon, self.label))
        named = self.label.get_visible()
        if orientation == Gtk.Orientation.HORIZONTAL:
            return (icon.minimum if self.narrow or not named else self.least(),
                    icon.natural + (SPACING + name.natural if named else 0), -1, -1)
        return max(icon.minimum, name.minimum if named else 0), max(icon.natural, name.natural if named else 0), -1, -1

    def do_size_allocate(self, width: int, height: int, _baseline: int) -> None:
        named = self.label.get_visible() and width >= self.least()
        self.label.set_child_visible(named)
        icon = self.icon.measure(Gtk.Orientation.HORIZONTAL, -1).natural if named else width
        after = self.get_direction() == Gtk.TextDirection.RTL
        for part, start, wide in ((self.icon, 0, icon), (self.label, icon + SPACING, width - icon - SPACING)):
            if part is self.icon or named:
                place = Gdk.Rectangle()
                place.x, place.y, place.width, place.height = (width - start - wide if after else start), 0, wide, height
                part.size_allocate(place, -1)


class ProjectButton(Adw.Bin):
    """See the module. `tab` has its `draft` already; `saved` is the session it is opened on, as `window.tab_session` gives
    it."""

    def __init__(self, tab: Any, saved: Optional[dict] = None) -> None:
        super().__init__(halign=Gtk.Align.START, valign=Gtk.Align.CENTER)
        self.tab, self.engine, self.directory = tab, tab.engine, tab.context.directory
        if saved is not None:
            tab.draft.project_id = saved.get('project_id')
        self._known: Optional[tuple] = None  # (id, name) of the project last found in the directory: gone from it, it was deleted
        # (its project, its draft, the window) of the first message, until its session is there.
        self._sent: Optional[tuple] = None
        self._source = 0
        self.giving = Giving(tab, self)
        self.face = Face()
        self.label = self.face.label
        self.menu = Gio.Menu()
        self.button = Gtk.MenuButton(child=self.face, menu_model=self.menu)
        self.inner = self.button.get_first_child()  # what has the keyboard's focus and what a reader of the screen reads
        self.set_child(self.button)
        self._narrowed: Any = None
        self.connect('map', lambda *_args: self._follow_width())
        group = Gio.SimpleActionGroup()
        self.actions = {}
        for name, act in (('open', self._open), ('new', self._new), ('move', self._move), ('remove', self._remove),
                          ('save', self.giving.save)):
            action = self.actions[name] = Gio.SimpleAction.new(name, None)
            action.connect('activate', lambda _action, _value, act=act: act())
            group.add_action(action)
        self.insert_action_group('tab-project', group)
        tab.draft.moved, tab.draft.project_gone = self.draw, self.deleted
        self._listed: Any = None  # whether the menu was made for a project
        self._disconnect = self.directory.connect('projects', self._projects_read)
        tab.connect('chat-updated', lambda *_args: self._session_made())
        tab.connect('request-changed', lambda *_args: self._request_changed())
        self.draw()

    def close(self) -> None:
        self._disconnect()
        self.giving.close()
        if self._source:
            GLib.source_remove(self._source)
            self._source = 0

    def _follow_width(self) -> None:
        """The window is narrow while its section's sidebar is folded away, which its breakpoint does."""
        section = self.get_ancestor(Adw.OverlaySplitView)
        if self._narrowed is None and section is not None:
            self._narrowed = section.bind_property('collapsed', self.face, 'narrow', GObject.BindingFlags.SYNC_CREATE)

    # Which project.

    @property
    def project_id(self) -> Optional[str]:
        return self.tab.draft.project_id

    @property
    def project(self) -> Optional[dict]:
        """The project's row, None for none and until the directory has read it."""
        return self.directory.project(self.project_id) if self.project_id is not None else None

    def put(self, project_id: Optional[str]) -> None:
        """Have a tab with no session be in a project, or in none: its draft is kept again with it. A message on its way took
        the one before, which `_session_made` sets right."""
        if project_id != self.project_id:
            self.giving.leave()
            self.tab.draft.project_id = project_id
            if not self._owed():
                self.tab.draft.changed()
                self.tab.draft.flush()
        self.draw()

    def carried(self) -> Optional[str]:
        """The project of a tab opened from this one: this tab's, but for one that is archived or gone."""
        project = self.project
        return project['id'] if project is not None and project['archivedAt'] is None else None

    def _owed(self) -> bool:
        """Whether a message is on its way, or its answer was lost with the connection and is looked for once there is one."""
        return self.tab.request is not None or getattr(self.tab, '_unanswered', None) is not None

    def follow(self, project_id: Optional[str]) -> None:
        """The tab's session is in this project now."""
        self.tab.draft.project_id = project_id
        self.draw()

    def begins(self) -> Optional[str]:
        """The project the message about to be sent makes its session in: none where it has a session, which is in its own."""
        if self.tab.strategy.chat_id is not None:
            return None
        self._sent = (self.project_id, self.tab.draft.id, self.get_root())
        return self.project_id

    def _request_changed(self) -> None:
        """A tab says so in the midst of taking an answer too, its message no longer on its way and its session not there yet: it
        is looked at once that is done."""
        def look() -> bool:
            self._source = 0
            self._session_made()
            return False
        if self._sent is not None and not self._source:
            self._source = GLib.idle_add(look)

    def _session_made(self) -> None:
        """The first message was answered. The tab was moved meanwhile: the session, or the draft that stays, is moved too."""
        session = self.tab.strategy.chat_id
        if self._sent is None or session is None and self._owed():
            return
        (sent, draft, window), self._sent = self._sent, None
        moves = getattr(window, 'moves', None)
        if session is not None and moves is not None:
            moves.sent[draft] = session
        if sent == self.project_id:
            return
        if session is None:
            self.giving.leave()  # the instructions of the project it was in as the message was sent
            self.giving.say_left()
            self.tab.draft.changed()
            return

        def moved(_session: Any, error: Any) -> None:
            if error is not None:
                self.follow(sent)
                toast(self, visible_line(str(error) or _('Error occurred.')))
        self.directory.call(self.engine.update_session, moved, {'contextId': session, 'projectId': self.project_id})

    def _projects_read(self) -> None:
        if self.project_id is not None and self._known is not None and self.project_id == self._known[0] \
                and self.project is None and not self.directory.projects_due:
            if self.tab.strategy.chat_id is None:
                self.deleted(self.project_id)
            else:
                self.follow(None)
        self.draw()

    def deleted(self, project_id: str) -> None:
        """The project of a tab with no session was deleted, which left its draft in none: said where something is written."""
        name = self._known[1] if self._known is not None and self._known[0] == project_id else ''
        try:
            written = has_saved_work(self.tab.draft.snapshot())
        except (ValueError, OSError):
            written = True
        self.put(None)
        if written:
            toast(self, _('“{project}” was deleted. This draft is in no project now.').format(project=name) if name
                  else _('The project was deleted. This draft is in no project now.'))
            self.giving.say_left()

    # What is shown.

    def draw(self) -> None:
        project, inside = self.project, self.project_id is not None
        if project is not None:
            self._known = project['id'], visible_line(project['name'])
        sources = getattr(self.tab, 'knowledge_control', None)  # a chat's or a comparison's
        if sources is not None:
            sources.show_project(project)
        notes = getattr(self.tab, 'folder_notes', None)  # an agent's Memory panel
        if notes is not None:
            notes.show_project(project)
        plans = getattr(self.tab, 'show_project_plans', None)  # an agent's switch, a chat's row
        if plans is not None:
            plans(self.project_id)
        archived = project is not None and project['archivedAt'] is not None
        name = visible_line(project['name']) if project is not None else ''
        self.label.set_text(name)
        self.label.set_visible(bool(name))
        words = _('No project') if not inside else _('{project} (archived)').format(project=name) if archived else name
        self.button.set_tooltip_text(words or None)
        self.inner.update_property([Gtk.AccessibleProperty.LABEL],
                                   [_('Project: {project}').format(project=words) if inside else words])
        self.actions['new'].set_enabled(project is not None and not archived)
        # An agent's and a chat's tab have it in the menu of their own (`giving.entry`).
        if self.giving.entry is not None:
            self.giving.entry.set_visible(self.giving.savable())
        saves = self.tab.mode in ('decision', 'image') and self.giving.savable()
        if (inside, saves) != self._listed:
            self._listed = inside, saves
            self.menu.remove_all()
            for label, action in ((_('Open Project'), 'open'), (_('New Session in Project'), 'new'),
                                  (_('Move to Project…'), 'move'), (_('Remove from Project'), 'remove'),
                                  (_('Save as Project Defaults'), 'save')):
                if (inside or action == 'move') and (saves or action != 'save'):
                    self.menu.append(label, 'tab-project.' + action)

    # What its menu does, all of it the window's.

    def _open(self) -> None:
        self.get_root().open_project(self.project_id)

    def _new(self) -> None:
        recipe = getattr(self.tab, 'recipe', None)
        if recipe is not None:
            self.get_root().recipes.run(recipe['id'], self.project_id)
        else:
            self.get_root().new_in_project(self.tab.mode, self.project_id)

    def _move(self) -> None:
        moves = self.get_root().moves
        moves.choose(moves.of_tab(self.tab))

    def _remove(self) -> None:
        moves = self.get_root().moves
        moves.move(moves.of_tab(self.tab), None)
