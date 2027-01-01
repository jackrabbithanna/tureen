"""Moving a session, or a draft that has none yet, to a project or out of its own (step 23, WP-434): the dialog of Move to
Project… (`MoveDialog`), the question where a move changes something for the session's next runs, and the toast with Undo where it
does not. The window has one (`window.moves`), which a row's menu and a tab's button (`project_button`) use.

**What a move changes is said by `sentences`**, from what the engine reads just before (`sessions/moveEffects`): each sentence
only where it is true as things stand, and none at all, so no question, where the session's runs take nothing from a project or neither project
has anything to give. A chat takes the approval rules alone, and its question says them alone; a decision's and an image's runs call no
tool, so no rule reaches them and they move with no question. What else a project comes to give is one more member of that read and one more sentence there; a member that
is not given says nothing. For a tab with something written and not sent, the question goes by the tab's switches as they are, before
the project's settings are taken, so its sentence on collections can be untrue where the project's agent then switches the search off,
that on notes where it switches memory off, and that on plans where it switches Project Plans off.

**Three things are moved** (`Moved`): a session, by `sessions/update`; a draft no tab has open, by keeping it again
(`drafts.move_draft`); and a tab with no session, whose project is its own until its first message (`ProjectButton.put`). Which
one it is, is looked up at each step (`Moves._where`): a tab may get its session, or be closed, while the question is open.

**What a tab with no session takes from the project** (WP-436, `project_defaults.Giving.moved`) is settled once it is moved: put in, or
asked for by a question of its own, which follows the one above where that is asked. The toast then says that the settings are in the
tab, with no Undo, since leaving a project puts none of them back. The instructions of the project it leaves go with that, which the
toast says, and its Undo puts them back. A closed draft moved from its row takes nothing and asks nothing, also when it is opened
later, but it gives back the instructions of the project it leaves as a tab does (`drafts.move_draft`), with the same Undo.

Where another window has the same draft open, that window's next save puts its own project back: a draft has no notice, so it is
not told of the move."""
from functools import partial
from gettext import gettext as _
from typing import Any, Callable, List, NamedTuple, Optional

from gi.repository import Adw, Gtk

from ..drafts import move_draft
from ..engine.errors import DraftConflictError, SessionNotFoundError
from ..history import folded_words, words_begin
from ..project_giving import gives
from ..records import has_saved_work
from ..settings_registry import MEMORY
from .agent_folders import ask
from .project_dialogs import ProjectDialog
from .projects_view import last_used
from .timeline import visible_line
from .tool_switches import boxed

# The kinds of session whose runs are given what a project has. A chat takes a project's collections only as the person chooses them, and
# an agent is told of them only where it may search collections (`searches` of `sessions/moveEffects`). It is sent a project's notes only
# where it has memory (`remembers`), and told of its plans only with **Project Plans** on (`toldOfPlans`): a recipe's run has neither.
TAKES = ('agent',)
# The kinds whose runs call tools, and so go by the approval rules of the project they begin in (`Executor.rules_project`): a chat's
# with Tureen's tools too. A recipe's session is an agent's. Of the others' runs (`decision_run`, `image_run`) none has the executor.
RULED = (*TAKES, 'chat')
# A search is offered where there are more projects than this.
SEARCHED = 10


def sentences(effects: dict, keeps: bool = True) -> List[str]:
    """What a move changes for the session's next runs (`sessions/moveEffects`), empty where nothing does. `keeps`: false for a tab
    with nothing sent that may take the project's settings, whose question comes after."""
    old, new = effects['from'] or {}, effects['to'] or {}
    said = []
    if effects['kind'] in TAKES and effects.get('searches'):
        if new.get('collections'):
            said.append(_('Its next runs use the collections of {project}.').format(project=visible_line(new['name'])))
        if old.get('collections'):
            said.append(_('Its next runs no longer use the collections of {project}.').format(project=visible_line(old['name'])))
    if effects['kind'] in TAKES and effects.get('remembers'):
        if new.get('notes'):
            said.append(_('Its next runs are sent the notes of {project}.').format(project=visible_line(new['name'])))
        if old.get('notes'):
            said.append(_('Its next runs are no longer sent the notes of {project}.').format(project=visible_line(old['name'])))
    if effects['kind'] in RULED:
        if new.get('rules'):
            said.append(_('Its next runs go by the approval rules of {project}.').format(project=visible_line(new['name'])))
        if old.get('rules'):
            said.append(_('Its next runs no longer go by the approval rules of {project}.').format(project=visible_line(old['name'])))
    told, unfinished = effects['kind'] in TAKES and effects.get('toldOfPlans'), effects.get('unfinished')
    if told:
        if new.get('plans'):
            said.append(_('Its next runs are told of the plans of {project}.').format(project=visible_line(new['name'])))
        if old.get('plans'):
            said.append(_('Its next runs are no longer told of the plans of {project}.').format(project=visible_line(old['name'])))
    if effects.get('plan'):
        plan = visible_line(effects['plan']['name'])
        if told and effects.get('planWasGiven'):  # what the next request leaves out (`agent.summary.project_notes`), and what nothing takes out
            gone = _('From its next run on, the plan “{plan}” is no longer sent.') if unfinished else _('The plan “{plan}” is no longer sent.')
            said.append(' '.join((gone.format(plan=plan), _(
                'What was said and read of it stays in the conversation. Start a new session to leave that behind.'))))
        else:
            said.append(_('It works on the project plan {plan} now, and will work on none.').format(plan=plan))
    if not said:
        return []
    if unfinished:
        said.append(_('The run under way goes on with what it began with.'))
    return [*([_('This session keeps its folders, model, tools and instructions.')] if keeps and effects['kind'] in TAKES else []), *said]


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
            if tab.mode in RULED and getattr(tab, 'recipe', None) is None and not tab.draft.failing and self._written(tab):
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
        engine, tab = self.engine, self._where(moved)[2]
        kind = tab.mode if tab is not None else None

        def work() -> tuple:
            project = engine.get_project({'id': project_id}) if kind is not None and project_id is not None else None
            takes = kind is not None and project is not None and gives(project, kind)
            effects = engine.move_effects({**named, 'projectId': project_id})
            # An open agent's own switch may differ from what is stored: with it goes the setting for every agent.
            every = moved.tab is not None and effects['kind'] in TAKES \
                and engine.get_settings({'keys': [MEMORY]})['values'][MEMORY]['value']
            return effects, takes, every

        def read(found: Optional[tuple], error: Any) -> None:
            effects, takes, every = found or (None, False, False)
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
            if moved.tab is not None and effects['kind'] in TAKES:  # an open tab's switches may differ from what is stored
                searches = moved.tab.searches_collections()
                effects = effects if searches is None else {**effects, 'searches': searches}
                told = moved.tab.told_of_plans()
                effects = effects if told is None else {**effects, 'toldOfPlans': told}
                effects = {**effects, 'remembers': every and moved.tab.has_memory()}
            said = sentences(effects, keeps=not takes)
            if not said:
                self._make(moved, project_id, effects)
                return
            name = visible_line((effects['to'] or effects['from'])['name'])
            title = _('Move to {project}?') if project_id is not None else _('Remove from {project}?')
            self._present(ask(self.window, title.format(project=name), '\n'.join(said), 'move', _('Move'),
                              lambda: self._make(moved, project_id, effects, asked=True)), shown=True)
        self.directory.call(work, read)

    def _make(self, moved: Moved, project_id: Optional[str], effects: Optional[dict] = None, asked: bool = False,
              back: bool = False, left: Optional[tuple] = None) -> None:
        """The move itself; unless it was `asked`, a toast says it, with Undo, which is a move `back`: a tab takes nothing then but the
        instructions it gave back (`left`, `Giving.left`), and a closed draft too."""
        if self.window._shutting_down:
            return
        engine, (session, draft, tab) = self.engine, self._where(moved)
        if effects is not None:
            old = effects['from']
        else:
            old = self.directory.project(moved.project_id) if moved.project_id is not None else None

        def work() -> tuple:
            """(the project it is moved to, as its toast names it; the instructions a closed draft gave back)"""
            found = engine.get_project({'id': project_id}) if project_id is not None else None
            if session is not None:
                engine.update_session({'contextId': session, 'projectId': project_id})
                return found, None
            # A draft may be in an archived project, so the engine does not refuse to put one there: it is refused here.
            if project_id is not None and found is None:
                raise ValueError(_('There is no such project.'))
            if found is not None and found['archivedAt'] is not None:
                raise ValueError(_('The project {name} is archived. Make it active again first.').format(name=found['name']))
            if draft is None:
                return found, None
            made = move_draft(engine, draft, project_id, left if back else None)
            if made is None:
                raise SessionNotFoundError(_('Conversation no longer exists.'), {'draftId': draft})
            return found, made.left

        def done(result: Optional[tuple], error: Any) -> None:
            if self.window._shutting_down:
                return
            if error is not None:
                now = self._where(moved)[0]
                if draft is not None and now is not None and isinstance(error, SessionNotFoundError):
                    self._make(moved, project_id, effects, asked, back, left)  # sent by a tab of this window meanwhile
                    return
                self._say(error)
                return
            if tab is not None:
                if self._where(moved)[2] is not tab:
                    self._make(moved, project_id, effects, asked, back, left)  # it has a session by now, or was closed
                    return
                tab.project.put(project_id)
                if back:
                    tab.project.giving.back(left)
            new, given_back = result or (None, None)
            gone = None if back else tab.project.giving.left if tab is not None else given_back
            self._moved(moved, project_id)
            if self._toasted is not None:
                self._toasted.dismiss()  # its Undo is of a move before this one
                self._toasted = None
            if tab is not None and new is not None and not back and tab.project.giving.moved(
                    new, lambda used: self._toast(moved, old, new, used, gone) if used or gone or not asked else None):
                return
            if gone or not asked:
                self._toast(moved, old, new, left=gone, closed=draft is not None)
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

    def _toast(self, moved: Moved, old: Optional[dict], new: Optional[dict], used: bool = False,
               left: Optional[tuple] = None, closed: bool = False) -> None:
        """`used`: the project's settings are in the tab. `left`: the instructions of the one it was in are not any more; `closed`, it is a
        draft no tab has open."""
        if self.window._shutting_down:
            return
        if new is not None and used:
            self.window.say(_('Moved to {project}. Its settings are in this tab now.').format(project=visible_line(new['name'])))
            return
        if new is not None:
            words = _('Moved to {project}').format(project=visible_line(new['name']))
            if left is not None:
                words = (_('Moved to {project}. The instructions of {old} are no longer in this draft.') if closed else _(
                    'Moved to {project}. The instructions of {old} are no longer in this tab.')).format(
                        project=visible_line(new['name']), old=visible_line(left[1]['project']))
        elif old is not None:
            words = _('Removed from {project}').format(project=visible_line(old['name']))
            if left is not None:
                # An older draft may have had those of a project before that one.
                name = old['name'] if left[0] == old['id'] else left[1]['project']
                words = (_('Removed from {project}. Its instructions are no longer in this draft.') if closed else _(
                    'Removed from {project}. Its instructions are no longer in this tab.')).format(project=visible_line(name))
        else:
            return
        toast = Adw.Toast(title=words, use_markup=False)
        back = self.directory.project(old['id']) if old is not None else None
        if old is None or back is not None and back['archivedAt'] is None:  # an archived project takes nothing back
            toast.set_button_label(_('Undo'))
            old_id = old['id'] if old is not None else None
            toast.connect('button-clicked', lambda *_args: self._make(moved, old_id, asked=True, back=True, left=left))
        toast.connect('dismissed', self._gone)
        self._toasted = toast
        self.window.toast_overlay.add_toast(toast)

    def _gone(self, toast: Adw.Toast) -> None:
        if self._toasted is toast:
            self._toasted = None
