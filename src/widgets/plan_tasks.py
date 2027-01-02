"""The tasks of a project's plan, as its window lists them and the person changes them (step 25, WP-469): in the side column, and in place of the document where the plan has none (`TaskList`).

**Each task is a row** (`TaskRow`): ticked where it is done, its number and its words, and under them its state, the session it is by and the version the agent at work on it uses, in words (`task_states`). It
opens to the rest (`plan_task_open.TaskDetails`). A row is kept as long as its task is in the list and drawn again in place (`kept_rows`), so that a mark by an agent moves no focus, folds nothing and
loses no text. **Alt+Up and Alt+Down** move the task of the row that has the focus, which stays with it. Those taken out are under a line that folds, each with Bring Back.

**A change asks nothing,** also where a run holds the task: under the row it then stands that the agent is told, with Stop Agent, as long as that run holds it (`TaskNote`). So it does of a mark either way,
another wording or section, and of a task taken out or brought back. Each goes from the revision and the state the person was shown. One that the daemon refuses, since somebody else changed the task first,
is not made: under the row stands why, what is there now and who did it, until the task is another again.

**One after the other.** Changes are sent in the order they were asked for (`ask`), each made up as its turn comes, from the task as the person was shown it then (`known`), which the changes of their own
before it move on (`task_states.moved_on`). What one answers is drawn at once; the plan is read again once none is left. Of one that is refused since the task is another by now, the others of that task are
dropped, for the same reason. A text being saved is not (`keeps`): it names what it was written from itself.

`host` is the window: `session_names`; `send_changes(changes, done)` and `changes_over()` once none is left; `newest_sections()`, the newest version and its sections' (name, words), None while they are not read;
`show_section(name)`, `compare_section(task)`, `keeps_version(version)`; `stop_run(run_id)`; and `offers()`, whether an agent may be started to do a task, and whether to review one, with `start_agent(purpose, task)`."""
from functools import partial
from gettext import gettext as _
from typing import Any, Callable, Collection, Dict, List, NamedTuple, Optional

from gi.repository import Adw, Gtk

from ..engine import names
from ..task_states import DONE, INTERRUPTED, TaskState, changed_lines, moved_on, task_state, using_words
from .kept_rows import KeptRows
from .other_sessions import shown_title
from .plan_comment_list import handed_on
from .plan_task_open import MOVE_KEYS, TaskDetails
from .project_dialogs import refusal
from .project_parts import describe, holds_focus
from .session_state import ICONS
from .timeline import plain, visible, visible_line
from .writing_in_place import Place, Writing, by_line, said, words_label

# How many lines of a task's words a folded row shows.
FOLDED_LINES = 3
STATE_ICONS = {**ICONS, INTERRUPTED: 'dialog-warning-symbolic'}


class Asked(NamedTuple):
    """A change that waits for its turn: of which task, None for a new one; the task as the person was shown it; `make(known)`, the change as the call takes it, None for nothing to do; `done(task,
    error)`, the task as it is now, both None where the change was dropped; whether an agent at work on the task is told of it; and whether it stays where one before it was refused."""
    number: Optional[int]
    known: dict
    make: Callable[[dict], Optional[dict]]
    done: Callable[[Optional[dict], Any], None]
    tells: bool
    keeps: bool


class Shown(NamedTuple):
    """What a row is drawn of: the task, what it is shown as, and what an opened one goes by besides: where it stands, the newest version with whether its sections are read, and which agents it offers to start."""
    task: dict
    state: TaskState
    stands: tuple
    newest: tuple
    offers: tuple


class Noted(NamedTuple):
    """What stands under a task's row: why a change of it was not made, with what is there `now` and who did that; and what the agent at work is `told`, with the run that is stopped by Stop Agent."""
    number: int
    refused: str
    now: str
    by: Optional[dict]
    told: str
    run: Optional[str]


def line_of(text: str) -> str:
    """A task's words on one line, for a row that is folded."""
    return visible_line(' '.join(text.split()))


class TaskRow(Adw.ExpanderRow):
    """See the module."""
    __gtype_name__ = 'TureenPlanTaskRow'

    def __init__(self, tasks: 'TaskList', number: int) -> None:
        super().__init__(use_markup=False, title_lines=FOLDED_LINES, subtitle_lines=0)
        self.tasks, self.number = tasks, number
        self.task: dict = tasks.tasks[number]
        self.drawn: Optional[Shown] = None
        self.details: Optional[TaskDetails] = None  # made as it is opened first
        self._ticks: List[bool] = []  # what was ticked here and is not answered
        self._filling = False
        self.check = Gtk.CheckButton(valign=Gtk.Align.CENTER, tooltip_text=_('Done'))
        self.check.update_property([Gtk.AccessibleProperty.LABEL], [_('Done')])
        describe(self.check, _('Task {number}').format(number=number))
        self.check.connect('toggled', self._ticked)
        self.add_prefix(self.check)
        self.icon = Gtk.Image(visible=False)
        self.add_suffix(self.icon)
        self.connect('notify::expanded', lambda *_args: self._opened())
        keys = Gtk.ShortcutController()
        for by, trigger in MOVE_KEYS.items():
            keys.add_shortcut(Gtk.Shortcut(trigger=Gtk.ShortcutTrigger.parse_string(trigger), action=Gtk.CallbackAction.new(lambda *_args, by=by: self._moved_by_key(by))))
        self.add_controller(keys)

    @property
    def writing(self) -> bool:
        return self.details is not None and self.details.writing

    def _opened(self) -> None:
        opened = self.get_expanded()
        self.set_title_lines(0 if opened else FOLDED_LINES)
        if opened and self.details is None:
            self.details = TaskDetails(self.tasks, self)
            self.add_row(Gtk.ListBoxRow(child=self.details, activatable=False, selectable=False, focusable=False))
        if opened:
            self.tasks.host.newest_sections()  # read now where they are not
        self.drawn = None
        self.tasks.redraw()

    # What is asked for.

    def change(self, fields: Callable[[], dict]) -> None:
        """A change of its section, or of whether it is in the list."""
        self.tasks.ask(self.number, lambda known: {'number': self.number, 'revision': known['revision'], **fields()}, self._answered, tells=True)

    def _answered(self, _task: Optional[dict], _error: Any) -> None:
        self.drawn = None  # what was chosen is put back where it was refused

    def _ticked(self, check: Gtk.CheckButton) -> None:
        if self._filling:
            return
        wanted = check.get_active()
        self._ticks.append(wanted)

        def make(known: dict) -> Optional[dict]:
            if wanted == (self.task['status'] == 'done'):
                return None
            return {'number': self.number, 'revision': known['revision'], 'state': known['state'], 'status': 'done' if wanted else 'pending'}

        def done(_task: Optional[dict], error: Any) -> None:
            self._ticks.pop(0)
            self.drawn = None
        self.tasks.ask(self.number, make, done, tells=True)

    def _moved_by_key(self, by: int) -> bool:
        if self.details is not None and self.details.has_focus_to_write():
            return False
        self.move(by)
        return True

    def move(self, by: int) -> None:
        def make(known: dict) -> Optional[dict]:
            order = self.tasks.listed()
            at = order.index(self.number) if self.number in order else -1
            if at < 0 or not 0 <= at + by < len(order):
                return None
            after = order[at + 1] if by > 0 else order[at - 2] if at > 1 else None
            return {'number': self.number, 'revision': known['revision'], 'after': after}
        self.tasks.ask(self.number, make, self._answered)

    # What is drawn.

    def draw(self, shown: Shown) -> None:
        if shown == self.drawn:
            return
        self.drawn = shown
        task, state = shown.task, shown.state
        self.task = task
        opened, out = self.get_expanded(), task['outAt'] is not None
        words = visible(task['text']) if opened else line_of(task['text'])
        title = f'{self.number}. {words}'
        if title != self.get_title():
            self.set_title(title)
        under = [*([_('Taken Out')] if out else []), state.words, state.ended, shown_title(state.title) if state.title is not None else '', using_words(state.version)]
        self.set_subtitle(' · '.join(part for part in under if part))
        self._filling = True
        try:
            self.check.set_active(self._ticks[-1] if self._ticks else task['status'] == 'done')
        finally:
            self._filling = False
        icon = STATE_ICONS.get(state.state or '') if state.state != DONE else None
        if icon is not None:
            self.icon.set_from_icon_name(icon)
        self.icon.set_visible(icon is not None)
        if self.details is not None:
            self.details.draw(task, state)


class TaskNote(Gtk.ListBoxRow):
    """What stands under a task's row (`Noted`)."""
    TAKES_FOCUS = False  # the first button in it may be Stop Agent

    def __init__(self, tasks: 'TaskList', number: int) -> None:
        super().__init__(activatable=False, selectable=False, focusable=False)
        self.tasks, self.number = tasks, number
        self.run: Optional[str] = None
        # Read out by a reader of the screen as they come, which the focus, left at what was pressed, would not say.
        self.refused, self.told = (words_label(*classes, accessible_role=Gtk.AccessibleRole.STATUS) for classes in (('error',), ()))
        self.now = words_label(selectable=True)
        self.by = Place()
        # Translators: a button: the run of the agent at work on this task of a plan is stopped.
        self.stop = Gtk.Button(label=_('Stop Agent'), halign=Gtk.Align.START)
        self.stop.connect('clicked', lambda _button: self.tasks.host.stop_run(self.run) if self.run is not None else None)
        self.dismiss = Gtk.Button(label=_('Dismiss'), halign=Gtk.Align.START)
        self.dismiss.connect('clicked', lambda _button: tasks.dismiss(number))
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6, margin_top=6, margin_bottom=6, margin_start=12, margin_end=12)
        for child in (self.refused, self.now, self.by, self.dismiss, self.told, self.stop):
            box.append(child)
        for button in (self.stop, self.dismiss):
            describe(button, _('Task {number}').format(number=number))
        self.set_child(box)

    def draw(self, noted: Noted) -> None:
        said(self.refused, plain(noted.refused))
        said(self.now, noted.now)
        by = noted.by
        rest = self.tasks.row(self.number) or self.tasks.rest()
        self.by.show(None if by is None else tuple(sorted(by.items())), lambda: by_line(by or {}, self.tasks.host.session_names, True), rest)
        self.run = noted.run
        said(self.told, noted.told)
        for button, wanted in ((self.dismiss, bool(noted.refused)), (self.stop, noted.run is not None)):
            if not wanted:
                handed_on(button, rest)
            button.set_visible(wanted)


class OutRow(Adw.ActionRow):
    """A task that was taken out, with Bring Back."""

    def __init__(self, tasks: 'TaskList', number: int) -> None:
        super().__init__(use_markup=False, title_lines=FOLDED_LINES, subtitle_lines=0)
        self.tasks, self.number = tasks, number
        # Translators: a button beside a task that was taken out of a plan's list: puts it back where it was.
        self.back = Gtk.Button(label=_('Bring Back'), valign=Gtk.Align.CENTER)
        self.back.connect('clicked', lambda _button: self._bring_back())
        describe(self.back, _('Task {number}').format(number=number))
        self.add_suffix(self.back)

    def _bring_back(self) -> None:
        self.tasks.ask(self.number, lambda known: {'number': self.number, 'revision': known['revision'], 'out': False}, lambda _task, _error: None, tells=True)

    def draw(self, task: dict) -> None:
        title = f'{self.number}. {line_of(task["text"])}'
        if title != self.get_title():
            self.set_title(title)


class TaskList(Gtk.Box):
    """See the module."""
    __gtype_name__ = 'TureenPlanTasks'

    def __init__(self, host: Any) -> None:
        super().__init__(orientation=Gtk.Orientation.VERTICAL, spacing=6)
        self.host = host
        self.plan: dict = {}
        self.tasks: Dict[int, dict] = {}  # all of them, by their numbers, as they are now
        self._order: List[int] = []  # their places, one taken out staying where it was
        self._queue: List[Asked] = []
        self._sent: Optional[Asked] = None
        self._refused: Dict[int, tuple] = {}  # by a task, why the last change of it was not made: the words, what is there now, who did it; and the revision and the state that is said of
        self._told: Dict[int, str] = {}  # by a task, the run that is told of changes of it
        # Translators: over the list of a plan's tasks.
        title = Gtk.Label(label=_('Tasks'), xalign=0, hexpand=True, css_classes=['caption-heading'], accessible_role=Gtk.AccessibleRole.HEADING)
        self.count = words_label('caption', 'dim-label')
        head = Gtk.Box(spacing=12, margin_start=6, margin_end=6)
        head.append(title)
        head.append(self.count)
        self.list = KeptRows(_('Tasks'), self._make, self.rest)
        self.none = words_label('dim-label', margin_start=6)
        # Translators: a button under the list of a plan's tasks: the person writes a new one.
        self.add = Gtk.Button(label=_('Add Task…'), halign=Gtk.Align.START, margin_start=6)
        self.add.connect('clicked', lambda _button: self._begin())
        self.new = Writing(_('Task'), _('Add Task…'), host.session_names, self._save_new, self._end)
        self.taken = Gtk.Expander(visible=False, margin_start=6)
        self.taken_rows = KeptRows(_('Taken Out'), partial(OutRow, self), lambda: self.taken)
        self.taken.set_child(self.taken_rows)
        self.taken.connect('notify::expanded', lambda *_args: self.redraw())
        for child in (head, self.none, self.list, self.add, self.new, self.taken):
            self.append(child)

    def _make(self, key: tuple) -> Gtk.ListBoxRow:
        what, number = key
        return TaskRow(self, number) if what == 'task' else TaskNote(self, number)

    def rest(self) -> Gtk.Widget:
        """What the keyboard's focus goes to where no row is left to take it."""
        return self.add if self.add.get_visible() else self.new.view

    def row(self, number: int) -> Any:
        return self.list.rows.get(('task', number))

    def listed(self) -> List[int]:
        """The tasks in the list, in their places."""
        return [number for number in self._order if self.tasks[number]['outAt'] is None]

    def beside(self, number: int, by: int) -> bool:
        """Whether a task has one before it (`by` -1) or after it (1)."""
        order = self.listed()
        return number in order and 0 <= order.index(number) + by < len(order)

    def _details(self) -> List[TaskDetails]:
        """What the rows that were opened open to."""
        return [row.details for (what, _number), row in self.list.rows.items() if what == 'task' and row.details is not None]

    @property
    def writing(self) -> bool:
        """Whether a field is open."""
        return self.new.get_visible() or any(each.writing for each in self._details())

    @property
    def unsaved(self) -> bool:
        """Whether a field holds something else than it began with."""
        return any(form.unsaved for form in (self.new, *(form for each in self._details() for form in (each.text_form, each.result_form))))

    def go_to_writing(self) -> None:
        """The keyboard's focus to the first field that is open, its row unfolded."""
        if self.new.get_visible():
            self.new.view.grab_focus()
            return
        each = next((each for each in self._details() if each.writing), None)
        field = each.field() if each is not None else None
        if each is not None and field is not None:
            each.row.set_expanded(True)
            field.view.grab_focus()

    def open(self, number: int) -> None:
        """A task unfolded, with the keyboard's focus."""
        row = self.row(number)
        if row is not None:
            row.set_expanded(True)
            row.grab_focus()

    def renamed(self, session_ids: Collection[str]) -> None:
        """These sessions may have another title: it is asked for again where a line names one."""
        for each in self._details():
            each.renamed(session_ids)
        for (what, _number), row in self.list.rows.items():
            if what == 'note':
                row.by.renamed(session_ids)

    # A new one.

    def _begin(self) -> None:
        self.new.open()
        self.add.set_visible(False)

    def _end(self) -> None:
        self.add.set_visible(True)
        handed_on(self.new, self.add)
        self.new.close()

    def _save_new(self, text: str) -> None:
        def done(task: Optional[dict], error: Any) -> None:
            if error is not None:
                self.new.say(str(error) or _('Error occurred.'))
            else:  # it stays open for the next one
                self.new.empty()
                if holds_focus(self.new):
                    self.new.view.grab_focus()
        self.ask(None, lambda _known: {'text': text}, done, keeps=True)

    # Changes, one after the other.

    @property
    def busy(self) -> bool:
        """Whether a change is asked for and not answered."""
        return self._sent is not None or bool(self._queue)

    def ask(self, number: Optional[int], make: Callable[[dict], Optional[dict]], done: Callable[[Optional[dict], Any], None], tells: bool = False, keeps: bool = False) -> None:
        self._queue.append(Asked(number, dict(self.tasks[number]) if number is not None else {}, make, done, tells, keeps))
        if self._sent is None:
            self._go()

    def _go(self) -> None:
        while self._queue:
            asked = self._queue.pop(0)
            change = asked.make(asked.known)
            if change is None:
                asked.done(None, None)
                continue
            self._sent = asked
            self.host.send_changes([change], partial(self._answered, asked, change))
            return
        self.redraw()
        self.host.changes_over()

    def _answered(self, asked: Asked, change: dict, answer: Any, error: Any) -> None:
        self._sent = None
        number = asked.number
        if number is not None:
            self._refused.pop(number, None)
        if error is not None:
            self._not_made(asked, error)
        else:
            self._made(asked, change, answer['tasks'][0], answer['written'])
        self.redraw()
        self._go()

    def _made(self, asked: Asked, change: dict, task: dict, written: bool) -> None:
        """Answered with the task as it is now, which holds what others did meanwhile too. Where nothing was `written`, since what was asked for was there already, nothing of it was looked at, and no agent
        is told."""
        number = task['number']
        self.tasks[number] = task
        if asked.number is None or 'after' in change:
            self._place(number, change.get('after', self._order[-1] if self._order else None))
        if asked.number is not None and written:
            row = self.row(number)
            if row is not None and row.details is not None:
                row.details.moved_on(change, task)
            for each in self._queue:
                if each.number == number:
                    each.known.update(moved_on(each.known, change, task))
            if asked.tells and task['holder'] is not None:
                self._told[number] = task['holder']['taskId']
        asked.done(task, None)

    def _not_made(self, asked: Asked, error: Any) -> None:
        number, now = asked.number, refusal(error).get('task')
        if number is not None and now is not None:
            dropped = [each for each in self._queue if each.number == number and not each.keeps]
            self._queue = [each for each in self._queue if each not in dropped]
            for each in dropped:
                each.done(None, None)
        if number is not None and not asked.keeps:  # a text says it at its field
            was, is_now = asked.known, now or self.tasks[number]
            by = None if now is None else now['marked' if now['state'] != was['state'] and now['revision'] == was['revision'] else 'changed']
            self._refused[number] = (str(error) or _('Error occurred.'), '\n'.join(changed_lines(was, now)) if now is not None else '', by, is_now['revision'], is_now['state'])
        if number is not None and now is not None:
            self.tasks[number] = now
        asked.done(now, error)

    def _place(self, number: int, after: Optional[int]) -> None:
        order = [each for each in self._order if each != number]
        order.insert(order.index(after) + 1 if after in order else 0, number)
        self._order = order

    def dismiss(self, number: int) -> None:
        self._refused.pop(number, None)
        self.redraw()

    # What is drawn.

    def draw(self, plan: dict) -> None:
        """The plan as it was read; not while a change is asked for, which it may be from before."""
        self.plan = plan
        here, out = ([task['number'] for task in plan[key]] for key in ('tasks', 'tasksOut'))
        self._order = self._placed(here, out)
        self.tasks = {task['number']: task for key in ('tasks', 'tasksOut') for task in plan[key]}
        # What a refusal said of a task "now" is so no more once the task is another.
        self._refused = {number: refused for number, refused in self._refused.items() if refused[3:] == (self.tasks[number]['revision'], self.tasks[number]['state'])}
        self.redraw()

    def _placed(self, here: List[int], out: List[int]) -> List[int]:
        """All of them in their places: those in the list as they were read, and one taken out after the one it stood after, as far as that was seen here."""
        order, known = list(here), set(here)
        for at, number in enumerate(self._order):
            if number not in known:
                before = next((each for each in reversed(self._order[:at]) if each in known), None)
                order.insert(order.index(before) + 1 if before is not None else 0, number)
                known.add(number)
        return [*order, *(number for number in out if number not in known)]

    def redraw(self) -> None:
        if not self.plan:
            return
        wanted: List[tuple] = []
        newest = self.plan['newest']['version'] if self.plan['newest'] is not None else None
        sections = newest, self.host.newest_sections(read=False) is not None
        offers = self.host.offers()
        order = self.listed()
        last = len(order) - 1
        places = {number: (place == 0, place == last) for place, number in enumerate(order)}
        for number in self._order:
            task, row = self.tasks[number], self.row(number)
            if task['outAt'] is None or row is not None and row.writing:  # one whose text is being written stays until that is done
                wanted.append((('task', number), Shown(task, task_state(self.plan, task), places.get(number, ()), sections, offers)))
            noted = self._noted(number, task)
            if noted is not None:
                wanted.append((('note', number), noted))
        self.list.show(wanted)
        done = sum(self.tasks[number]['status'] == 'done' for number in order)
        said(self.count, _('{done} of {count} done').format(done=done, count=len(order)) if order else '')
        said(self.none, '' if order else _('It has no tasks yet.'))
        out = [number for number in self._order if self.tasks[number]['outAt'] is not None]
        # Translators: a line that opens to the tasks taken out of a plan's list; {n} is how many there are.
        self.taken.set_label(_('Taken Out ({n})').format(n=len(out)))
        if not out:
            handed_on(self.taken, self.rest())
        self.taken.set_visible(bool(out))
        self.taken_rows.show([(number, self.tasks[number]) for number in out] if self.taken.get_expanded() else [])

    def _noted(self, number: int, task: dict) -> Optional[Noted]:
        refused, now, by = self._refused.get(number, ('', '', None))[:3]
        run = self._told.get(number)
        holder = task['holder']
        if run is not None and (holder is None or holder['taskId'] != run):
            del self._told[number]
            run = None
        if not refused and run is None:
            return None
        told = ''
        if run is not None:
            told = _('Its run is in the queue, and looks at the task again before it begins.') if holder['state'] == names.SESSION_QUEUED else \
                _('The agent at work on it is told with its next request.')
            if task['outAt'] is not None:
                told = f"{_('Task {number} of the plan was taken out.').format(number=number)} {told}"
        return Noted(number, refused, now, by, told, run)


__all__ = ['TaskList', 'TaskNote', 'TaskRow']
