"""Moving a session, or a draft that has none yet, to a project or out of its own (step 23, WP-434): the dialog of Move to
Project… (`MoveDialog`), the question where a move changes something for the session's next runs, and the toast with Undo where it
does not. The window has one (`window.moves`), which a row's menu and a tab's button (`project_button`) use.

**What a move changes is said by `sentences`**, from what the engine reads just before (`sessions/moveEffects`): each sentence
only where it is true, and none at all, so no question, where the session's runs take nothing from a project or neither project
has anything to give. What else a project comes to give is one more member of that read and one more sentence there; a member that
is not given says nothing.

**Three things are moved** (`Moved`): a session, by `sessions/update`; a draft no tab has open, by keeping it again
(`drafts.move_draft`); and a tab with no session, whose project is its own until its first message (`ProjectButton.put`). Which
one it is, is looked up at each step (`Moves._where`): a tab may get its session, or be closed, while the question is open.

Where another window has the same draft open, that window's next save puts its own project back: a draft has no notice, so it is
not told of the move."""
from functools import partial
from gettext import gettext as _
from typing import Any, Callable, List, NamedTuple, Optional

from gi.repository import Adw, Gtk

from ..drafts import move_draft
from ..engine.errors import DraftConflictError, SessionNotFoundError
from ..history import folded_words, words_begin
from ..records import has_saved_work
from .agent_folders import ask
from .project_dialogs import ProjectDialog
from .projects_view import last_used
from .timeline import visible_line
from .tool_switches import boxed

# The kinds of session whose runs take what a project has. A chat takes a project's collections only as the person chooses them.
TAKES = ('agent',)
# A search is offered where there are more projects than this.
SEARCHED = 10


def sentences(effects: dict) -> List[str]:
    """What a move changes for the session's next runs (`sessions/moveEffects`), empty where nothing does."""
    old, new = effects['from'] or {}, effects['to'] or {}
    said = []
    if effects['kind'] in TAKES:
        if new.get('collections'):
            said.append(_('Its next runs use the collections of {project}.').format(project=visible_line(new['name'])))
        if old.get('collections'):
            said.append(_('Its next runs no longer use the collections of {project}.').format(project=visible_line(old['name'])))
    if not said:
        return []
    if effects.get('unfinished'):
        said.append(_('The run under way goes on with what it began with.'))
    return [_('This session keeps its folders, model, tools and instructions.'), *said]


class Moved(NamedTuple):
    """What is moved: a session, a draft or an open tab, and the project it is in as far as the window knows."""
    session_id: Optional[str] = None
    draft_id: Optional[str] = None
    tab: Any = None
    project_id: Optional[str] = None


class MoveDialog(Adw.Dialog):
    """The active projects, the one used last first, and under them No Project and New Project…: one pressed is
    `chosen(project_id)`, None for no project, or `new()`, and the dialog closes. The one it is in now (`current`) is marked and
    cannot be chosen."""

    def __init__(self, projects: List[dict], current: Optional[str], chosen: Callable[[Optional[str]], None],
                 new: Callable[[], None]) -> None:
        super().__init__(title=_('Move to Project'), content_width=400)
        active = sorted((each for each in projects if each['archivedAt'] is None), key=last_used, reverse=True)
        self.names = {each['id']: each['name'] for each in active}
        self.rows: dict = {}
        self.list, self.others = boxed(_('Projects')), boxed(_('No Project'))
        for project in active:
            self.rows[project['id']] = self._row(self.list, project['name'], partial(chosen, project['id']), project['id'] == current)
        self.rows[None] = self._row(self.others, _('No Project'), partial(chosen, None), current is None)
        self.new_row = self._row(self.others, _('New Project…'), new, False)
        self.search = Gtk.SearchEntry(placeholder_text=_('Search projects'), visible=len(active) > SEARCHED)
        self.search.update_property([Gtk.AccessibleProperty.LABEL], [_('Search projects')])
        self.search.connect('search-changed', lambda *_args: self._find())
        self.nothing = Gtk.Label(label=_('No Matching Projects'), css_classes=['dim-label'], visible=False)
        self.list.set_visible(bool(active))
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=12, margin_top=12, margin_bottom=12, margin_start=12,
                      margin_end=12)
        for part in (self.search, self.nothing, self.list):
            box.append(part)
        below = Adw.Bin(child=self.others, margin_top=6, margin_bottom=12, margin_start=12, margin_end=12)
        view = Adw.ToolbarView(content=Gtk.ScrolledWindow(child=box, propagate_natural_height=True,
                                                          hscrollbar_policy=Gtk.PolicyType.NEVER))
        view.add_top_bar(Adw.HeaderBar())
        view.add_bottom_bar(below)  # in reach however many projects there are
        self.set_child(view)
        if self.search.get_visible():
            self.set_focus(self.search)

    def _row(self, listed: Gtk.ListBox, title: str, act: Callable[[], None], here: bool) -> Adw.ActionRow:
        row = Adw.ActionRow(title=visible_line(title), use_markup=False, activatable=not here, sensitive=not here)
        if here:
            row.set_subtitle(_('It is here now'))
            row.add_suffix(Gtk.Image(icon_name='object-select-symbolic'))

        def pressed(_row: Any) -> None:
            self.close()
            act()
        row.connect('activated', pressed)
        listed.append(row)
        return row

    def _find(self) -> None:
        words = folded_words(self.search.get_text())
        for project_id, name in self.names.items():
            self.rows[project_id].set_visible(not words or words_begin(words, name))
        found = any(self.rows[project_id].get_visible() for project_id in self.names)
        self.list.set_visible(found)
        self.nothing.set_visible(not found)


class Moves:
    """See the module."""

    def __init__(self, window: Any) -> None:
        self.window, self.context = window, window.context
        self.engine, self.directory = window.context.engine, window.context.directory
        self.dialogs: list = []  # closed with the window
        self.sent: dict = {}  # the session each draft sent by a tab of this window became (`ProjectButton`)
        self._toasted: Optional[Adw.Toast] = None  # the last move's, whose Undo is of that move alone

    # What is moved.

    def of_tab(self, tab: Any) -> Moved:
        return Moved(session_id=tab.strategy.chat_id, tab=tab, project_id=tab.project.project_id)

    def of_session(self, session_id: str) -> Moved:
        for tab in self.window.tabs():
            if tab.strategy.chat_id == session_id:
                return self.of_tab(tab)
        return Moved(session_id=session_id, project_id=getattr(self.window.chat_rows.get(session_id), 'project_id', None))

    def of_draft(self, draft_id: str) -> Moved:
        """A draft's row: the tab that has it open, or the session it is a draft in, is what is moved."""
        tab = self._tab_of(draft_id)
        if tab is not None:
            return self.of_tab(tab)
        row = self.window.draft_rows.get(draft_id)
        session_id = getattr(row, 'chat_id', None)
        return self.of_session(session_id) if session_id else Moved(draft_id=draft_id, project_id=getattr(row, 'project_id', None))

    def _tab_of(self, draft_id: str) -> Any:
        return next((tab for tab in self.window.tabs() if tab.draft.id == draft_id and not tab.closing), None)

    def _where(self, moved: Moved) -> tuple:
        """(session, draft, tab), one of them given: what is to be moved, as it stands now."""
        session = moved.session_id or (moved.tab.strategy.chat_id if moved.tab is not None else None)
        if session is not None:
            return session, None, None
        draft = moved.draft_id or moved.tab.draft.id
        tab = self._tab_of(draft)
        if tab is not None and tab.strategy.chat_id is not None:
            return tab.strategy.chat_id, None, None
        if tab is None and draft in self.sent:
            return self.sent[draft], None, None
        return (None, None, tab) if tab is not None else (None, draft, None)

    # Dialogs.

    def _present(self, dialog: Adw.Dialog, shown: bool = False) -> None:
        self.dialogs.append(dialog)
        dialog.connect('closed', lambda *_args: self.dialogs.remove(dialog) if dialog in self.dialogs else None)
        if not shown:
            dialog.present(self.window)

    def close(self) -> None:
        for dialog in list(self.dialogs):
            dialog.force_close()

    def _say(self, error: Any) -> None:
        words = str(error) or _('Error occurred.')
        if isinstance(error, DraftConflictError):
            words = _('The draft changed meanwhile and was not moved.')
        elif isinstance(error, SessionNotFoundError) and 'draftId' in (error.data or {}):
            words = _('The draft was sent or discarded meanwhile and was not moved.')
        self.window.say(visible_line(words))

    # The move.

    def choose(self, moved: Moved) -> None:
        """Move to Project…"""
        def new() -> None:
            self._present(ProjectDialog(self.context, None, lambda project: self.move(moved, project['id'])))
        if not self.window._shutting_down:
            self._present(MoveDialog(self.directory.projects, moved.project_id, partial(self.move, moved), new))

    def move(self, moved: Moved, project_id: Optional[str]) -> None:
        """Move it, or with None out of its project, asked first where that changes something for its next runs."""
        if self.window._shutting_down:
            return
        session, draft, tab = self._where(moved)
        if tab is not None:
            # A tab where something was written is a draft, which the engine reads once it is kept as it is now. Where nothing
            # was, or it cannot be kept, there is nothing to ask of.
            if tab.mode in TAKES and tab.recipe is None and not tab.draft.failing and self._written(tab):
                tab.draft.flush()
                tab.draft.after(lambda: self._read(moved, project_id, {'draftId': tab.draft.id}))
            else:
                self._make(moved, project_id)
            return
        self._read(moved, project_id, {'contextId': session} if session is not None else {'draftId': draft})

    @staticmethod
    def _written(tab: Any) -> bool:
        try:
            return has_saved_work(tab.draft.snapshot())
        except (ValueError, OSError):
            return False

    def _read(self, moved: Moved, project_id: Optional[str], named: dict) -> None:
        def read(effects: Optional[dict], error: Any) -> None:
            if self.window._shutting_down:
                return
            if effects is None:
                now = self._where(moved)
                if isinstance(error, SessionNotFoundError) and now[2] is not None:
                    self._make(moved, project_id)  # a tab whose draft was taken by a send meanwhile
                elif isinstance(error, SessionNotFoundError) and now[0] is not None and 'draftId' in named:
                    self._read(moved, project_id, {'contextId': now[0]})
                else:
                    self._say(error)
                return
            if effects['from'] == effects['to'] or effects['from'] is not None and effects['from']['id'] == project_id:
                self._moved(moved, project_id)  # it is there already, moved by another window
                return
            said = sentences(effects)
            if not said:
                self._make(moved, project_id, effects)
                return
            name = visible_line((effects['to'] or effects['from'])['name'])
            title = _('Move to {project}?') if project_id is not None else _('Remove from {project}?')
            self._present(ask(self.window, title.format(project=name), '\n'.join(said), 'move', _('Move'),
                              lambda: self._make(moved, project_id, effects, asked=True)), shown=True)
        self.directory.call(self.engine.move_effects, read, {**named, 'projectId': project_id})

    def _make(self, moved: Moved, project_id: Optional[str], effects: Optional[dict] = None, asked: bool = False) -> None:
        """The move itself; unless it was `asked`, a toast says it, with Undo."""
        if self.window._shutting_down:
            return
        engine, (session, draft, tab) = self.engine, self._where(moved)
        if effects is not None:
            old = effects['from']
        else:
            old = self.directory.project(moved.project_id) if moved.project_id is not None else None

        def work() -> Optional[dict]:
            """The project it is moved to, as its toast names it."""
            found = engine.get_project({'id': project_id}) if project_id is not None else None
            if session is not None:
                engine.update_session({'contextId': session, 'projectId': project_id})
                return found
            # A draft may be in an archived project, so the engine does not refuse to put one there: it is refused here.
            if project_id is not None and found is None:
                raise ValueError(_('There is no such project.'))
            if found is not None and found['archivedAt'] is not None:
                raise ValueError(_('The project {name} is archived. Make it active again first.').format(name=found['name']))
            if draft is not None and not move_draft(engine, draft, project_id):
                raise SessionNotFoundError(_('Conversation no longer exists.'), {'draftId': draft})
            return found

        def done(new: Optional[dict], error: Any) -> None:
            if self.window._shutting_down:
                return
            if error is not None:
                now = self._where(moved)[0]
                if draft is not None and now is not None and isinstance(error, SessionNotFoundError):
                    self._make(moved, project_id, effects, asked)  # sent by a tab of this window meanwhile
                    return
                self._say(error)
                return
            if tab is not None:
                if self._where(moved)[2] is not tab:
                    self._make(moved, project_id, effects, asked)  # it has a session by now, or was closed
                    return
                tab.project.put(project_id)
            self._moved(moved, project_id)
            if self._toasted is not None:
                self._toasted.dismiss()  # its Undo is of a move before this one
                self._toasted = None
            if not asked:
                self._toast(moved, old, new)
        self.directory.call(work, done)

    def _moved(self, moved: Moved, project_id: Optional[str]) -> None:
        """The open tab and every sidebar follow."""
        session, _draft, tab = self._where(moved)
        for each in self.window.tabs() if session is not None else ():
            if each.strategy.chat_id == session:
                each.project.follow(project_id)
        if tab is not None:
            tab.draft.after(self.window.load_history_sidebar)
        else:
            self.window.load_history_sidebar()

    def _toast(self, moved: Moved, old: Optional[dict], new: Optional[dict]) -> None:
        if new is not None:
            words = _('Moved to {project}').format(project=visible_line(new['name']))
        elif old is not None:
            words = _('Removed from {project}').format(project=visible_line(old['name']))
        else:
            return
        toast = Adw.Toast(title=words, use_markup=False)
        back = self.directory.project(old['id']) if old is not None else None
        if old is None or back is not None and back['archivedAt'] is None:  # an archived project takes nothing back
            toast.set_button_label(_('Undo'))
            old_id = old['id'] if old is not None else None
            toast.connect('button-clicked', lambda *_args: self._make(moved, old_id, asked=True))
        toast.connect('dismissed', self._gone)
        self._toasted = toast
        self.window.toast_overlay.add_toast(toast)

    def _gone(self, toast: Adw.Toast) -> None:
        if self._toasted is toast:
            self._toasted = None
