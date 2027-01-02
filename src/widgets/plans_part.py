"""**Plans**, on a project's page (step 25, WP-470): the plans of the project, and those of its sessions (`PlansPart`), drawn of what `projectPlans/list` gives with `overview` and `projects/overview`.

    Plans                                                                              [New Plan…]
    a line that says what a plan is for                                                (with no plan)
    v Release 1.0                                                                      [Open]
      v5 Draft · v4 Approved · 4 of 12 done · 2 agents working · 1 waiting for you
      a bar for how far it is
      an agent at work with none of the tasks below                                    [Show]
      5. Measure the header…                                                           [Show]
         Working · Header work · Using v4
      7. Sign the packages                                                             [Start Agent…]
      and 3 more                                                                       (opens the window)
    > Small fixes
    > Finished (2)                                                                     (each with [Open])
    > In Sessions (4)                                                                  (each opened at its plan, and [Make Project Plan])

**The one changed last comes first** among those that are not finished. Every row is kept by its plan, its task or its session and drawn again in place (`kept_rows`), so that one that moves up keeps the
keyboard's focus, and what is open stays so. **What is open** is kept for each project as long as the page is there; the first plan with an agent at work is open to begin with. What a plan opens to is made
as it is opened.

**Start Agent…** beside a task that no agent has or had opens a new agent's tab for it (`start_agent`), which the page has made of the plan as it is then. The plan's own row has none: its window has. Nothing is started by it.

**A task is not changed here,** but in the plan's window. What it is shown as, and the words on who works on a plan, are `task_states`', as there. The session an interrupted task was in is not at work, so
the plan does not say its title: it is asked for (`SessionNames`).

Names, titles and tasks are others' text: shown on one line, with nothing in them hidden and no markup."""
from gettext import gettext as _, ngettext
from typing import Any, Callable, Dict, List, NamedTuple, Optional, Set

from gi.repository import Adw, Gtk

from ..task_states import DONE, TaskState, at_work_words, document_words, done_words, task_state, using_words, worker_words
from . import other_sessions, project_windows
from .history_sidebar import ICONS
from .kept_rows import KeptRows
from .other_sessions import SessionNames, shown_title
from .plan_comment_list import handed_on
from .plan_sessions import WorkerRow
from .plan_task_open import start_words
from .plan_tasks import FOLDED_LINES, STATE_ICONS, line_of
from .project_parts import describe, part_head, plain_label
from .timeline import visible_line
from .writing_in_place import said, words_label

# What is open of a project beside its plans: the two lines that fold.
FINISHED, IN_SESSIONS = 'finished', 'sessions'


class Shown(NamedTuple):
    """What a task's row is drawn of."""
    task: dict
    state: TaskState


def _button(label: str, pressed: Callable[[], Any]) -> Gtk.Button:
    button = Gtk.Button(label=label, valign=Gtk.Align.CENTER)
    button.connect('clicked', lambda _button: pressed())
    return button


def _put(row: Any, title: str, subtitle: str, *buttons: Gtk.Widget) -> None:
    """The words of a row, and its buttons told which one it is."""
    if (title, subtitle) != (row.get_title(), row.get_subtitle()):
        row.set_title(title)
        row.set_subtitle(subtitle)
    for button in buttons:
        describe(button, title)


class TaskRow(Adw.ActionRow):
    """A task of a plan that is not done: its words, what it is shown as, and Show for the session it is by, or Start Agent… where it is free: `start()` is told of that, and `offers()` says whether it may be."""

    def __init__(self, names: SessionNames, start: Callable[[], None], offers: Callable[[], bool]) -> None:
        super().__init__(use_markup=False, title_lines=FOLDED_LINES, subtitle_lines=0)
        self.names = names
        self.shown: Optional[Shown] = None
        self._title: Optional[str] = None  # of the session, where the plan does not say it
        self.icon = Gtk.Image(visible=False)
        self.show_button = _button(_('Show'), self._show)
        self.start_button, self._offers = _button(start_words(), start), offers
        self.add_suffix(self.icon)
        self.add_suffix(self.show_button)
        self.add_suffix(self.start_button)
        self.connect('map', lambda _row: self._ask())

    def _session(self) -> Optional[str]:
        return self.shown.state.session_id if self.shown is not None else None

    def _show(self) -> None:
        session = self._session()
        if session is not None:
            other_sessions.open_session(session)

    def _ask(self) -> None:
        """The title of its session, where the plan does not say it."""
        session = self._session()
        if session is None or self.shown is None or self.shown.state.title is not None:
            return

        def named(title: Optional[str]) -> None:
            if session == self._session():
                self._title = title
                self._draw()
        self.names.ask(session, named)

    def draw(self, shown: Shown) -> None:
        before = self._session()
        self.shown = shown
        if before != self._session():
            self._title = None
        self._draw()
        if self.get_mapped():
            self._ask()

    def _draw(self) -> None:
        assert self.shown is not None
        task, state = self.shown
        session = shown_title(state.title) if state.title is not None else self._title or ''
        words = [state.words, state.ended, session, using_words(state.version)]
        _put(self, f'{task["number"]}. {line_of(task["text"])}', ' · '.join(each for each in words if each), self.show_button, self.start_button)
        icon = STATE_ICONS.get(state.state or '') if state.state != DONE else None
        if icon is not None:
            self.icon.set_from_icon_name(icon)
        self.icon.set_visible(icon is not None)
        if state.session_id is None:
            handed_on(self.show_button, self)
        self.show_button.set_visible(state.session_id is not None)
        free = state.state is None and self._offers()
        if not free:
            handed_on(self.start_button, self)
        self.start_button.set_visible(free)


class MoreRow(Adw.ActionRow):
    """The tasks there is no row for: how many, and the plan's window, which has them."""

    def __init__(self, open_plan: Callable[[], None]) -> None:
        super().__init__(use_markup=False, activatable=True)
        self.add_suffix(Gtk.Image(icon_name='go-next-symbolic'))
        self.connect('activated', lambda _row: open_plan())

    def draw(self, drawn: tuple) -> None:
        count, name = drawn
        self.set_title(_('and {n} more').format(n=count))
        describe(self, name)


class OpenPlan(Gtk.Box):
    """What a plan's row opens to."""

    def __init__(self, row: 'PlanRow') -> None:
        super().__init__(orientation=Gtk.Orientation.VERTICAL)
        self.row = row
        self.bar = Gtk.ProgressBar(margin_top=12, margin_bottom=12, margin_start=12, margin_end=12)
        self.bar.update_property([Gtk.AccessibleProperty.LABEL], [_('Tasks')])
        self.none = words_label('dim-label', margin_top=12, margin_bottom=12, margin_start=12, margin_end=12)
        self.list = KeptRows(_('Tasks'), self._make, lambda: row)
        self.list.set_css_classes(['nested'])
        for child in (self.bar, self.none, self.list):
            self.append(child)

    def _make(self, key: tuple) -> Gtk.ListBoxRow:
        what, of = key
        part, plan_id = self.row.part, self.row.plan_id
        return WorkerRow(of) if what == 'worker' else TaskRow(part.names, lambda: part.start_agent(plan_id, of), lambda: not part.archived) if what == 'task' else MoreRow(self.row.open)

    def draw(self, plan: dict) -> None:
        counts = plan['taskCounts']
        self.bar.set_visible(bool(counts['count']))
        self.bar.set_fraction(counts['done'] / counts['count'] if counts['count'] else 0)
        self.bar.update_property([Gtk.AccessibleProperty.VALUE_TEXT], [done_words(plan)])
        said(self.none, '' if counts['count'] else _('It has no tasks yet.'))
        holding = {task['holder']['taskId'] for task in plan['next'] if task['holder'] is not None}
        self.list.show([
            *((('worker', each['contextId']), (shown_title(each['title']), worker_words(plan, each), each['state'])) for each in plan['workers'] if each['taskId'] not in holding),
            *((('task', task['number']), Shown(task, task_state(plan, task))) for task in plan['next']),
            *([(('more', None), (plan['tasksMore'], visible_line(plan['name'])))] if plan['tasksMore'] else [])])


class PlanRow(Adw.ExpanderRow):
    """A plan that is not finished."""

    def __init__(self, part: 'PlansPart', plan_id: str) -> None:
        super().__init__(use_markup=False, title_lines=1, subtitle_lines=0)
        self.part, self.plan_id = part, plan_id
        self.plan: Optional[dict] = None
        self.opened: Optional[OpenPlan] = None  # made as it is opened first
        self.button = _button(_('Open'), self.open)
        self.add_suffix(self.button)
        self.set_expanded(part.is_open(plan_id))
        self.connect('notify::expanded', lambda *_args: self._folded())

    def open(self) -> None:
        project_windows.open_plan(self.plan_id)

    def _folded(self) -> None:
        self.part.opened(self.plan_id, self.get_expanded())
        self._draw_opened()

    def draw(self, plan: dict) -> None:
        self.plan = plan
        _put(self, visible_line(plan['name']), ' · '.join(each for each in (document_words(plan), done_words(plan), at_work_words(plan)) if each), self.button)
        self._draw_opened()

    def _draw_opened(self) -> None:
        if not self.get_expanded() or self.plan is None:
            return
        if self.opened is None:
            self.opened = OpenPlan(self)
            self.add_row(Gtk.ListBoxRow(child=self.opened, activatable=False, selectable=False, focusable=False))
        self.opened.draw(self.plan)


class FinishedRow(Adw.ActionRow):
    def __init__(self, plan_id: str) -> None:
        super().__init__(use_markup=False, title_lines=1, subtitle_lines=0)
        self.button = _button(_('Open'), lambda: project_windows.open_plan(plan_id))
        self.add_suffix(self.button)

    def draw(self, plan: dict) -> None:
        _put(self, visible_line(plan['name']), ' · '.join(each for each in (document_words(plan), done_words(plan)) if each), self.button)


class SessionRow(Adw.ActionRow):
    """An agent's session whose own plan has a step left, which is opened at it, with Make Project Plan where that can be."""

    def __init__(self, part: 'PlansPart', session_id: str) -> None:
        super().__init__(use_markup=False, activatable=True, title_lines=1, subtitle_lines=0)
        self.add_prefix(Gtk.Image(icon_name=ICONS['agent']))
        self.button = _button(make_words(), lambda: part.make_plan(session_id))
        self.add_suffix(self.button)
        self.connect('activated', lambda _row: part.show_plan(session_id))

    def draw(self, drawn: tuple) -> None:
        each, archived = drawn
        _put(self, shown_title(each['title']), ngettext('{done} of {n} step done', '{done} of {n} steps done', each['steps']).format(done=each['done'], n=each['steps']), self.button)
        if archived:
            handed_on(self.button, self)
        self.button.set_visible(not archived)


def make_words() -> str:
    # Translators: a button: a session's own plan is copied to the project the session is in, as a plan of that project.
    return _('Make Project Plan')


class PlansPart(Gtk.Box):
    """See the module. `new_plan()` asks for a new plan, `make_plan(session)` for one made of a session's own, `show_plan(session)` opens a session at its plan, and `start_agent(plan, number)` a new agent's tab for a task. `rest` is what the keyboard's focus goes to
    where no row that stays takes it, a widget of the page that stays."""

    def __init__(self, names: SessionNames, new_plan: Callable[[], Any], make_plan: Callable[[str], Any], show_plan: Callable[[str], Any],
                 start_agent: Callable[[str, int], Any], rest: Gtk.Widget) -> None:
        super().__init__(orientation=Gtk.Orientation.VERTICAL, spacing=6, visible=False)
        self.names, self.make_plan, self.show_plan, self.start_agent, self.rest = names, make_plan, show_plan, start_agent, rest
        self._project: Optional[str] = None
        self._opened: Dict[str, Set[str]] = {}  # of each project that was shown, what is open: the ids of plans, `FINISHED` and `IN_SESSIONS`
        self._given: tuple = ([], [], False)  # what it was drawn of last
        self._filling = False
        self.new_button = Gtk.Button(label=_('New Plan…'), valign=Gtk.Align.CENTER, css_classes=['flat'])
        self.new_button.connect('clicked', lambda _button: new_plan())
        self.about = plain_label('dim-label')
        # Translators: on the page of a project that has no plan: what one is for.
        self.about.set_text(_('A plan says what is to be done in this project: in a document, as tasks, or both. Agents read it, do its tasks and mark them.'))
        self.plans = KeptRows(_('Plans'), lambda plan_id: PlanRow(self, plan_id), lambda: rest)
        self.finished, self.finished_rows = self._folding(FINISHED, _('Finished'), FinishedRow)
        self.in_sessions, self.session_rows = self._folding(IN_SESSIONS, _('In Sessions'), lambda session_id: SessionRow(self, session_id))
        for child in (part_head(_('Plans'), self.new_button), self.about, self.plans, self.finished, self.in_sessions):
            self.append(child)

    def _folding(self, name: str, label: str, make: Callable[[str], Any]) -> tuple:
        """A line that folds, and the rows under it, which are there while it is open."""
        line = Gtk.Expander(visible=False)
        rows = KeptRows(label, make, lambda: line)
        rows.set_margin_top(6)
        line.set_child(rows)

        def folded(*_args: Any) -> None:
            if not self._filling:
                self.opened(name, line.get_expanded())
                self._draw()
        line.connect('notify::expanded', folded)
        return line, rows

    @property
    def archived(self) -> bool:
        return self._given[2]

    def is_open(self, what: str) -> bool:
        return what in self._opened.get(self._project or '', ())

    def opened(self, what: str, is_open: bool) -> None:
        """The person opened or folded a plan's row, or one of the two lines."""
        (set.add if is_open else set.discard)(self._opened.setdefault(self._project or '', set()), what)

    def clear(self) -> None:
        """Another project's page: nothing is known of it yet."""
        self._project, self._given = None, ([], [], False)
        self._draw()
        self.set_visible(False)

    def show(self, project_id: str, plans: List[dict], sessions: List[dict], archived: bool) -> None:
        """Have the plans of this project, as `projectPlans/list` gives them with `overview`, and the sessions whose own plan has a step left, as `projects/overview` does. An `archived` project takes no new plan."""
        going_on = sorted((each for each in plans if each['finishedAt'] is None), key=lambda each: (each['updatedAt'], each['number']), reverse=True)
        if project_id not in self._opened:
            at_work = next((each['id'] for each in going_on if each['workers']), None)
            self._opened[project_id] = {at_work} if at_work is not None else set()
        self._project = project_id
        finished = sorted((each for each in plans if each['finishedAt'] is not None), key=lambda each: (each['finishedAt'], each['number']), reverse=True)
        self._given = [*going_on, *finished], sessions, archived
        self._draw()
        self.set_visible(bool(plans or sessions or not archived))

    def _draw(self) -> None:
        plans, sessions, archived = self._given
        finished = [each for each in plans if each['finishedAt'] is not None]
        if archived:
            handed_on(self.new_button, self.rest)
        self.new_button.set_visible(not archived)
        self.about.set_visible(not plans)
        self.plans.show([(each['id'], each) for each in plans if each['finishedAt'] is None])
        # Translators: these two are lines on a project's page that open to plans; {n} is how many there are: those marked as finished, and those that sessions have of their own.
        self._fold(FINISHED, self.finished, self.finished_rows, _('Finished ({n})'), [(each['id'], each) for each in finished])
        self._fold(IN_SESSIONS, self.in_sessions, self.session_rows, _('In Sessions ({n})'), [(each['contextId'], (each, archived)) for each in sessions])

    def _fold(self, name: str, line: Gtk.Expander, rows: KeptRows, label: str, wanted: List[tuple]) -> None:
        line.set_label(label.format(n=len(wanted)))
        self._filling = True
        try:
            line.set_expanded(self.is_open(name))
        finally:
            self._filling = False
        if not wanted:
            handed_on(line, self.rest)
        line.set_visible(bool(wanted))
        rows.show(wanted if line.get_expanded() else [])


__all__ = ['PlanRow', 'PlansPart', 'SessionRow', 'TaskRow', 'make_words']
