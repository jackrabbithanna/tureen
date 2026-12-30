"""A project's page (step 23, WP-433): its name, description and folders, and under them the parts of what is in it, each a
`Part`: a title and rows, away while it has none.

    name                                   [Edit…] [menu: Add Collection…, Archive or Unarchive, Delete…]
    This project is archived. …            [Unarchive]            (an archived one's)
    description
    folder, its state                      [Grant…]
    > and N further folders                (each as the main one)
    Recent Sessions                        (the pinned, then the last active; Show more)
    Knowledge                              [Add Collection…], each with [Remove]

**It follows by reading again** (`refresh`), on a worker and only while it is in view, else as it comes into view: the
project, its sessions, the granted folders and which of the project's are there. Its view (`projects_view`) tells it of the
notices of projects, folders and collections and of sessions and runs that moved. One read at a time, and one more after it
at most. A row that is as it was is kept, with the keyboard's focus.

**Every change is a call**, whose notice then shows it. What the engine refuses is said in a toast, or for a deletion in
`project_dialogs.UnfinishedRuns`. Archiving stops no run, and nothing is taken out of the library here."""
import logging
import os
import stat
from functools import partial
from gettext import gettext as _, ngettext
from typing import Any, Callable, Dict, List, Optional

from gi.repository import Adw, Gio, Gtk, Pango

from .. import flatpak
from ..engine import own
from ..engine.errors import ProjectBusyError
from . import other_sessions
from .agent_folders import Granting, ask, holder, select_folder
from .feedback import toast
from .history_sidebar import ICONS
from .project_dialogs import CollectionChoice, ProjectDialog, UnfinishedRuns
from .timeline import visible, visible_line
from .tool_switches import boxed

log = logging.getLogger(__name__)
# How many sessions the page shows at first, and how many more Show more brings.
SESSIONS = 10
# How a folder of a project's stands: granted and there, not granted, or not there any more.
GRANTED, NOT_GRANTED, GONE = 'granted', 'not granted', 'gone'


def _there(path: str) -> bool:
    """Whether there is a folder at `path`, or something that keeps it from being looked at. On a worker."""
    try:
        return stat.S_ISDIR(os.stat(path).st_mode)
    except (FileNotFoundError, NotADirectoryError):
        return False
    except OSError:
        return True


def folder_state(path: str, granted: list) -> str:
    """How the folder `path` stands, among those `folders/list` gave. In the Flatpak one that is not granted may be out of
    sight and there all the same, so it is not said to be gone. On a worker."""
    held = holder(granted, path)
    if held is not None:
        seen = held.get('seen') or held['path']
        return GRANTED if _there(os.path.join(seen, os.path.relpath(path, held['path']))) else GONE
    return NOT_GRANTED if flatpak.in_flatpak() or _there(path) else GONE


def _label(*classes: str) -> Gtk.Label:
    return Gtk.Label(xalign=0, wrap=True, wrap_mode=Pango.WrapMode.WORD_CHAR, css_classes=list(classes))


def _describe(button: Gtk.Widget, words: str) -> None:
    """Buttons of the same word: which one it is, for a reader of the screen."""
    button.update_property([Gtk.AccessibleProperty.DESCRIPTION], [words])


class Part(Gtk.Box):
    """One part of the page: a title, at its end a `button` where it has one, and a list of rows; away with no row."""

    def __init__(self, title: str, button: Optional[Gtk.Widget] = None) -> None:
        super().__init__(orientation=Gtk.Orientation.VERTICAL, spacing=6, visible=False)
        head = Gtk.Box(spacing=12)
        head.append(Gtk.Label(label=title, xalign=0, hexpand=True, css_classes=['heading'], wrap=True,
                              accessible_role=Gtk.AccessibleRole.HEADING))
        if button is not None:
            head.append(button)
        self.list = boxed(title)
        self.append(head)
        self.append(self.list)
        self.rows: Dict[str, Gtk.Widget] = {}  # by key, in order
        self._data: dict = {}

    def show(self, rows: List[tuple], make: Callable[[Any], Gtk.Widget]) -> None:
        """Have the rows of `rows`, each (its key, what `make` makes it of), in order; one of the same data is kept."""
        wanted = dict(rows)
        for key in [key for key in self.rows if key not in wanted or self._data[key] != wanted[key]]:
            self.list.remove(self.rows.pop(key))
        for index, (key, data) in enumerate(rows):
            row = self.rows.get(key)
            if row is None:
                row = make(data)
            elif self.list.get_row_at_index(index) is row:
                continue
            else:
                self.list.remove(row)
            self.list.insert(row, index)
            self.rows[key] = row
        self.rows = {key: self.rows[key] for key in wanted}
        self._data = wanted
        self.set_visible(bool(rows))


class FolderLine(Adw.WrapBox):
    """One of the project's folders: its path and, unless it is granted and there, how it stands, with Grant… for one not
    granted."""

    def __init__(self, path: str, state: Optional[str], grant: Callable[[str], None]) -> None:
        super().__init__(child_spacing=12, line_spacing=4)
        self.path = path
        self.label = _label()
        self.label.set_text(visible_line(path))
        self.append(self.label)
        self.state = Gtk.Label(label={NOT_GRANTED: _('Not granted'), GONE: _('Not there any more')}.get(state or '', ''),
                               css_classes=['dim-label'], visible=state in (NOT_GRANTED, GONE))
        self.append(self.state)
        self.button = Gtk.Button(label=_('Grant…'), visible=state == NOT_GRANTED, valign=Gtk.Align.CENTER)
        _describe(self.button, visible_line(path))
        self.button.connect('clicked', lambda *_args: grant(path))
        self.append(self.button)


class ProjectPage(Gtk.Box):
    """See the module. `present(dialog)` shows a dialog of it, or takes one that is shown already to close it with the
    window."""

    def __init__(self, context: Any, present: Callable) -> None:
        super().__init__(orientation=Gtk.Orientation.VERTICAL, spacing=18, margin_top=18, margin_bottom=18, margin_start=12,
                         margin_end=12)
        self.context, self.present = context, present
        self.engine, self.directory = context.engine, context.directory
        self.project_id: Optional[str] = None
        self.project: Optional[dict] = None  # as `projects/get` gave it last, or as the list has it until then
        self.states: Dict[str, str] = {}  # folder -> `folder_state`
        self.closed = False
        self._wanted = SESSIONS  # how many sessions are shown
        self._granted: Optional[list] = None
        self._trust = 'ask'
        self._stale = self._reading = False
        self._attention: set = set()  # the further folders not in order, as last drawn
        self._folders: Any = None  # what the lines of the folders were drawn of
        self.lines: Dict[str, FolderLine] = {}

        self.name = _label('title-1')
        self.name.set_hexpand(True)
        self.name.set_accessible_role(Gtk.AccessibleRole.HEADING)
        self.edit_button = Gtk.Button(label=_('Edit…'), valign=Gtk.Align.CENTER)
        self.edit_button.connect('clicked', lambda *_args: self.edit())
        self.menu = Gio.Menu()
        self.menu_button = Gtk.MenuButton(icon_name='view-more-symbolic', tooltip_text=_('More Actions'),
                                          menu_model=self.menu, valign=Gtk.Align.CENTER)
        head = Gtk.Box(spacing=6)
        for part in (self.name, self.edit_button, self.menu_button):
            head.append(part)
        group = Gio.SimpleActionGroup()
        self.actions = {}
        for name, act in (('collection', self.add_collection), ('archive', lambda: self.archive(True)),
                          ('unarchive', lambda: self.archive(False)), ('delete', self.delete)):
            action = self.actions[name] = Gio.SimpleAction.new(name, None)
            action.connect('activate', lambda _action, _value, act=act: act())
            group.add_action(action)
        self.insert_action_group('project', group)

        self.archived = Adw.WrapBox(child_spacing=12, line_spacing=6, visible=False)
        words = _label()
        words.set_text(_('This project is archived. No new session is started in it.'))
        self.archived.append(words)
        self.unarchive_button = Gtk.Button(label=_('Unarchive'), valign=Gtk.Align.CENTER)
        self.unarchive_button.connect('clicked', lambda *_args: self.archive(False))
        self.archived.append(self.unarchive_button)

        self.description = _label()
        self.no_folder = _label('dim-label')
        self.no_folder.set_text(_('No Folder'))
        self.main = Adw.Bin()
        self.further = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6, margin_top=6, margin_start=18)
        self.expander = Gtk.Expander(child=self.further)
        folders = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6)
        for part in (self.no_folder, self.main, self.expander):
            folders.append(part)

        self.sessions = Part(_('Recent Sessions'))
        self.more = Gtk.Button(label=_('Show more'), halign=Gtk.Align.CENTER, css_classes=['flat'], visible=False)
        self.more.connect('clicked', lambda *_args: self._show_more())
        self.sessions.append(self.more)
        self.add_button = Gtk.Button(label=_('Add Collection…'), valign=Gtk.Align.CENTER, css_classes=['flat'])
        self.add_button.connect('clicked', lambda *_args: self.add_collection())
        self.knowledge = Part(_('Knowledge'), self.add_button)
        for part in (head, self.archived, self.description, folders, self.sessions, self.knowledge):
            self.append(part)

        self.granting = Granting(context, self, lambda: self._granted, lambda *_args: self.refresh(),
                                 lambda words: self.say(words) if words else None, True, self._draw_folders,
                                 lambda: (self._trust, None))
        self.connect('map', lambda *_args: self._read_stale())

    def close(self) -> None:
        self.closed = True
        self.granting.close()

    def say(self, words: Any) -> None:
        if not self.closed and self.get_root() is not None:
            toast(self, str(words) or _('Error occurred.'))

    # Reading.

    def show(self, project: Optional[dict]) -> None:
        """Be the page of `project`, a row of `projects/list`; None for none."""
        project_id = project['id'] if project else None
        if project_id != self.project_id:
            self.project_id, self.project = project_id, project
            self._wanted, self._attention, self._folders, self.states = SESSIONS, set(), None, {}
            self.expander.set_expanded(False)
            self.more.set_visible(False)
            for part in (self.sessions, self.knowledge):
                part.show([], Gtk.Label)
            self._draw()
        self.refresh()

    def still(self) -> bool:
        return not self._reading and not self._stale

    def refresh(self) -> None:
        self._stale = self.project_id is not None
        if self.get_mapped():
            self._read_stale()

    def _read_stale(self) -> None:
        if not self._stale or self._reading or self.closed:
            return
        self._stale, self._reading = False, True
        project_id, wanted, engine = self.project_id, self._wanted, self.engine

        def work() -> Optional[tuple]:
            project = engine.get_project({'id': project_id})
            if project is None:
                return None
            sessions: List[dict] = []
            cursor = None
            while True:
                page = engine.list_sessions({'projectId': project_id, 'limit': min(own.PAGE_MOST, wanted - len(sessions)),
                                             **({'cursor': cursor} if cursor else {})})
                sessions += page['sessions']
                cursor = page.get('nextCursor')
                if cursor is None or len(sessions) >= wanted:
                    break
            folders = engine.list_folders()
            states = {path: folder_state(path, folders['folders'])
                      for path in (project['folder'], *project['folders']) if path is not None}
            return project, sessions, cursor is not None, folders, states

        def done(found: Optional[tuple], error: Any) -> None:
            self._reading = False
            if self.closed:
                return
            if project_id != self.project_id:
                self._stale = self.project_id is not None
            elif error is not None:
                log.info('The project could not be read: %s', error)
            elif found is not None:  # None: deleted meanwhile, which its notice tells the view
                self.project, sessions, more, folders, self.states = found
                self._granted, self._trust = folders['folders'], folders['newTrust']
                self._draw()
                self._draw_sessions(sessions, more)
            if self.get_mapped():
                self._read_stale()
        try:
            self.directory.call(work, done)
        except RuntimeError:  # the workers were shut down as the application quit
            self._reading = False

    # Drawing.

    def _draw(self) -> None:
        project = self.project
        if project is None:
            return
        self.name.set_text(visible_line(project['name']))
        self.description.set_text(visible(project['description']))
        self.description.set_visible(bool(project['description']))
        self.archived.set_visible(project['archivedAt'] is not None)
        addable = bool(self._addable())
        self.actions['collection'].set_enabled(addable)
        self.add_button.set_visible(addable)
        self.menu.remove_all()
        if addable:
            self.menu.append(_('Add Collection…'), 'project.collection')
        if project['archivedAt'] is None:
            self.menu.append(_('Archive'), 'project.archive')
        else:
            self.menu.append(_('Unarchive'), 'project.unarchive')
        self.menu.append(_('Delete…'), 'project.delete')
        self._draw_folders()
        held = [self.directory.collection(each) for each in project.get('collectionIds', ())]
        self.knowledge.show([(each['id'], (each['id'], each['name'])) for each in held if each is not None],
                            self._collection_row)

    def _draw_folders(self) -> None:
        project = self.project
        if project is None:
            return
        ready = self._granted is not None and not self.granting.busy
        drawn = (project['folder'], list(project['folders']), dict(self.states))
        if drawn != self._folders:
            self._folders = drawn
            self.lines = {path: FolderLine(path, self.states.get(path), self.grant)
                          for path in (project['folder'], *project['folders']) if path is not None}
            self.no_folder.set_visible(not self.lines)
            self.main.set_child(self.lines.get(project['folder']))
            self.main.set_visible(project['folder'] is not None)
            while (child := self.further.get_first_child()) is not None:
                self.further.remove(child)
            for path in project['folders']:
                self.further.append(self.lines[path])
            count = len(project['folders'])
            self.expander.set_visible(bool(count))
            self.expander.set_label((ngettext('and {n} further folder', 'and {n} further folders', count)
                                     if project['folder'] is not None
                                     else ngettext('{n} further folder', '{n} further folders', count)).format(n=count))
            # Opened where a folder in it asks for a look that was in order before; closed again by hand, it stays closed.
            attention = {path for path in project['folders'] if self.states.get(path) in (NOT_GRANTED, GONE)}
            if attention - self._attention:
                self.expander.set_expanded(True)
            self._attention = attention
        for line in self.lines.values():
            line.button.set_sensitive(ready)

    def _draw_sessions(self, sessions: List[dict], more: bool) -> None:
        self.sessions.show([(each['contextId'], (each['contextId'], each['title'], each['kind'], each['isPinned']))
                            for each in sessions], self._session_row)
        self.more.set_visible(more)

    @staticmethod
    def _session_row(data: tuple) -> Gtk.Widget:
        session_id, title, kind, pinned = data
        row = Adw.ActionRow(title=other_sessions.shown_title(title), use_markup=False, activatable=True, title_lines=1)
        row.add_prefix(Gtk.Image(icon_name=ICONS.get(kind, ICONS['chat'])))
        if pinned:
            mark = Gtk.Image(icon_name=ICONS['pinned'], tooltip_text=_('Pinned'))
            mark.update_property([Gtk.AccessibleProperty.LABEL], [_('Pinned')])
            row.add_suffix(mark)
        row.connect('activated', lambda *_args: other_sessions.open_session(session_id))
        return row

    def _collection_row(self, data: tuple) -> Gtk.Widget:
        collection_id, name = data
        row = Adw.ActionRow(title=visible_line(name), use_markup=False)
        remove = Gtk.Button(label=_('Remove'), valign=Gtk.Align.CENTER, css_classes=['flat'])
        remove.update_property([Gtk.AccessibleProperty.LABEL], [_('Remove {name}').format(name=visible_line(name))])
        remove.connect('clicked', lambda *_args: self._change_collections(remove=collection_id))
        row.add_suffix(remove)
        return row

    def _show_more(self) -> None:
        self._wanted += SESSIONS
        self.refresh()

    # What a person does.

    def _refused(self, error: Any) -> None:
        if error is not None:
            self.say(error)

    def edit(self) -> None:
        if self.project is not None:
            self.present(ProjectDialog(self.context, self.project, lambda _project: self.refresh()))

    def archive(self, archived: bool) -> None:
        if self.project_id is not None:
            self.directory.call(self.engine.put_project, lambda _found, error: self._refused(error),
                                {'id': self.project_id, 'archived': archived})

    def grant(self, path: str) -> None:
        """Ask about granting the folder, by the question that a chosen one is asked about with. The Flatpak reaches a folder
        only once it is chosen in the desktop's dialog, which is then shown first."""
        self.granting.chooser = select_folder if flatpak.in_flatpak() else lambda _widget, chosen: chosen(path)
        self.granting.choose()

    def _addable(self) -> List[dict]:
        held = (self.project or {}).get('collectionIds')
        if held is None:
            return []  # not read yet
        return [each for each in self.directory.collections if each['id'] not in held]

    def add_collection(self) -> None:
        if self._addable():
            self.present(CollectionChoice(self._addable(), lambda found: self._change_collections(add=found)))

    def _change_collections(self, add: Optional[str] = None, remove: Optional[str] = None) -> None:
        """Put one in the project or take one out of it, of those it has now."""
        project_id, engine = self.project_id, self.engine

        def work() -> None:
            project = engine.get_project({'id': project_id})
            if project is None:
                return
            held = [each for each in project['collectionIds'] if each not in (add, remove)]
            engine.put_project({'id': project_id, 'collectionIds': held + ([add] if add is not None else [])})
        self.directory.call(work, lambda _found, error: self._refused(error))

    def delete(self) -> None:
        """Asked first, with what stays; then tried, and refused by the engine while a run that began in it is unfinished."""
        project_id = self.project_id

        def read(found: Optional[dict], error: Any) -> None:
            if not self.is_sensitive():
                return  # the window is closing, and closed its dialogs
            if self.closed or found is None or project_id != self.project_id:
                self._refused(error)
                return
            self.present(ask(self, _('Delete Project?'), delete_words(found), 'delete', _('Delete'),
                             partial(self._delete, found), destructive=True), shown=True)
        self.directory.call(self.engine.get_project, read, {'id': project_id})

    def _delete(self, project: dict) -> None:
        def done(_found: Any, error: Any) -> None:
            if not self.is_sensitive():
                return
            if isinstance(error, ProjectBusyError) and not self.closed:
                archive = None if project['archivedAt'] is not None else partial(self._archive_instead, project['id'])
                self.present(UnfinishedRuns(project['name'], error.data['runs'], archive))
            else:
                self._refused(error)
        self.directory.call(self.engine.delete_project, done, {'id': project['id']})

    def _archive_instead(self, project_id: str) -> None:
        self.directory.call(self.engine.put_project, lambda _found, error: self._refused(error),
                            {'id': project_id, 'archived': True})


def delete_words(project: dict) -> str:
    """What a deletion takes and what it leaves: a count is said only where it is given and more than nothing."""
    words = [_('“{name}” is deleted for good. Nothing in its folders is touched.').format(name=visible_line(project['name']))]
    counts = project.get('counts', {})
    for name, said in (
            ('sessions', lambda n: ngettext('{n} session stays, in no project.', '{n} sessions stay, in no project.', n)),
            ('drafts', lambda n: ngettext('{n} draft stays, in no project.', '{n} drafts stay, in no project.', n)),
            ('collections', lambda n: ngettext('{n} collection stays in the library.',
                                               '{n} collections stay in the library.', n))):
        count = counts.get(name, 0)
        if count:
            words.append(said(count).format(n=count))
    return '\n'.join(words)


__all__ = ['FolderLine', 'Part', 'ProjectPage', 'delete_words', 'folder_state']
