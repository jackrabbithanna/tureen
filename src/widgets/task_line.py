"""What an agent's tab says over its composer of the task its next run is for (step 25, WP-472): `TaskLine`, drawn of a `Said`, and the words for it. What is said is worked out by `works_on.WorksOn`, which draws its
row in the Plan panel of the same.

    Task 5 of “Release 1.0”                                            [Open] [Take Off]
    Measure the header…                                                (two lines at most)
    “Header work” had it last. Its run was stopped.                    [Show]

    Reviews task 5 of “Release 1.0”                                    [Open] [Take Off]
    Measure the header…
    Can read the project's folders. Changes no file.                   May Change Files [ ]
    This agent may also use these outside servers, which are not held by this: …

**Why a run would not be made** (`Trouble`), or was not, stands there too, with what can be done: another agent has the task, with Show; it is done, and by whom, with Review It Instead; it was taken out, or its plan is
finished; and where it was changed since the message was written, what it was and what it is now, its words and its section both.

**What was changed is for the person to read before a run goes by it.** So a press of Run that comes within `READ_SECONDS` of its being shown does not count, nor one within that of such a press: the second of a double
click, or a key that is held down (`TaskLine.was_read`).

**Folded** with the rest of the tab's lower part it is away, but for why no run would be made and what changed: Run is in the folded line too.

Names, titles and tasks are others' text: shown with nothing in them hidden and no markup. The keyboard's focus goes from what goes to `rest()`, the composer."""
import time
from gettext import gettext as _
from typing import Callable, List, NamedTuple, Optional, Tuple

from gi.repository import Adw, Gtk, Pango

from ..hidden_text import visible_line
from ..task_states import DO_TASK, REVIEW, ended_words
from .agent_folders import ASK_BY_RULE
from .other_sessions import SessionLine, SessionNames, shown_title
from .plan_comment_list import handed_on
from .project_parts import describe
from .writing_in_place import Place, by_line, said, words_label

READ_SECONDS = 1.0
# The most height of what changed, in pixels, and the least of what needs as much, however low the lower part is: five lines or so. It scrolls in it.
CHANGED_HEIGHT, CHANGED_LEAST = 140, 96


class Trouble(NamedTuple):
    """Why a run for the task would not be made, in `words`; of one that another run holds (`held`), its session and the title of that; of one that is done who `marked` it, as `projectPlans/get` says it."""
    words: str
    held: Optional[Tuple[str, str]] = None
    marked: Optional[dict] = None


class Said(NamedTuple):
    """What is said: the `title`, '' where the next run is for no task; the `task`'s words; of one that was begun whose session `had` it last, and how that run ended; of a review whether it `may_change` files, None for
    no review, what it can do (`can`) and the outside servers that are not held by it (`servers`); the `trouble`; what was `changed`, line by line; whether the tab can be made a review of it (`reviewable`); and `notes`. `usable`:
    whether any of it can be changed now."""
    title: str = ''
    task: str = ''
    had: Optional[Tuple[str, str]] = None
    may_change: Optional[bool] = None
    can: str = ''
    servers: str = ''
    trouble: Optional[Trouble] = None
    changed: Tuple[str, ...] = ()
    reviewable: bool = False
    notes: str = ''
    usable: bool = True


def title_words(work: dict, plan_name: Optional[str] = None) -> str:
    """What a run for one task is for, `work` as the calls say it (`planWork`), with the plan's name or without."""
    review, number = work['for'] == REVIEW, work['task']
    if plan_name is None:
        return (_('Reviews task {number}') if review else _('Task {number}')).format(number=number)
    # Translators: over an agent's message: which task of which plan of the project it is for, to do it or to review what was done.
    return (_('Reviews task {number} of “{plan}”') if review else _('Task {number} of “{plan}”')).format(number=number, plan=visible_line(plan_name))


def can_words(may_change: bool, containment: Optional[dict]) -> str:
    """What a review may do, where commands run as `folders/list` says it (`containment`), None where that is not known."""
    if may_change:
        return _('Can change files, as its tools and your rules allow. Its git tool commits nothing.')
    if containment is None or containment.get('mode') == ASK_BY_RULE:
        return _('Changes no file, unless you allow a command that does.')
    return _('Can read the project’s folders. Changes no file.')


def servers_words(names: List[str]) -> str:
    # Translators: under what an agent that reviews a task may do: {servers} are the names of MCP servers, whose tools may change something all the same.
    return _('This agent may also use these outside servers, which are not held by this: {servers}').format(servers=', '.join(visible_line(name) for name in names)) if names else ''


def reviewer_no_more(on_plan: bool) -> str:
    """Of a tab that was there to review a task, and now works on a plan as a whole, or on none."""
    return (_('This tab no longer reviews a task. It works on the plan as any other agent does, and may change files and commit from now on, as its tools and your rules allow.') if on_plan
            else _('This tab no longer reviews a task. It may change files and commit from now on, as its tools and your rules allow.'))


def plans_off() -> str:
    return _('Project Plans is switched off in this tab, so this agent is not told of the plan.')


def had_last(task: dict, session_id: Optional[str]) -> Optional[Tuple[str, str]]:
    """Of a task that was begun and that no run holds now: another session that had it last, '' for one that was deleted, and how its run ended."""
    if task['status'] != 'in_progress' or task['holder'] is not None or task['contextId'] is not None and task['contextId'] == session_id:
        return None
    return task['contextId'] or '', ended_words(task.get('last'))


def trouble_of(work: dict, task: Optional[dict], plan: Optional[dict], session_id: Optional[str], lets_done: bool) -> Optional[Trouble]:
    """Why no run would be made now for `work`, a task to do or to review: by its `task` as it is now, None where the plan has none of that number, and its `plan`, None where that is not read. In the order in which the daemon
    looks (`project_task_store.may_hold`). `lets_done`: the next run of this session is made although the task is done."""
    does = work['for'] == DO_TASK
    if does and plan is not None and plan['finishedAt'] is not None:
        return Trouble(_('The plan {name} is marked as finished, so no agent takes a task of it.').format(name=visible_line(plan['name'])))
    if task is None:
        return Trouble(_('This plan has no task {number}.').format(number=work['task']))
    holder = task['holder']
    if does and holder is not None and holder['contextId'] != session_id:
        return Trouble(held_words(work['task'], holder['title']), held=(holder['contextId'], holder['title']))
    if task['outAt'] is not None:
        return Trouble(_('Task {number} of the plan was taken out.').format(number=work['task']))
    if does and task['status'] == 'done' and not lets_done:
        return Trouble(_('Task {number} is marked done.').format(number=work['task']), marked=task['marked'])
    return None


def held_words(number: int, title: Optional[str]) -> str:
    return _('Another agent is at work on task {number}, in {title}.').format(number=number, title=shown_title(title))


class TaskLine(Gtk.Box):
    """See the module. `open_plan()`, `take_off()`, `may_change(whether)` and `review()` are told of what is pressed; `rest()` is a widget that stays."""

    def __init__(self, names: SessionNames, open_plan: Callable[[], None], take_off: Callable[[], None], may_change: Callable[[bool], None], review: Callable[[], None],
                 rest: Callable[[], Gtk.Widget]) -> None:
        super().__init__(orientation=Gtk.Orientation.VERTICAL, spacing=4, visible=False, accessible_role=Gtk.AccessibleRole.GROUP)
        self.names, self._rest = names, rest
        self.drawn = Said()
        self.folded = False
        self._shown_at = 0.0  # when what changed came into view, or Run was pressed too soon after
        self.title = words_label('heading')
        self.open = self._button(_('Open'), open_plan)
        # Translators: a button beside a plan's task: the agent works on that task no more, but on the plan.
        self.take_off = self._button(_('Take Off'), take_off)
        head = self._wrapped(self.title, self.open, self.take_off)
        self.task = words_label()
        self.task.set_lines(2)
        self.task.set_ellipsize(Pango.EllipsizeMode.END)
        self.had = Place()
        self.can = words_label()
        # Translators: a switch: whether an agent that reviews a task may change files.
        label = Gtk.Label(label=_('May Change Files'), xalign=0)
        self.switch = Gtk.Switch(valign=Gtk.Align.CENTER)
        self.switch.update_property([Gtk.AccessibleProperty.LABEL], [_('May Change Files')])
        self._filling = False
        self.switch.connect('notify::active', lambda *_args: None if self._filling else may_change(self.switch.get_active()))
        switched = Gtk.Box(spacing=6)
        switched.append(label)
        switched.append(self.switch)
        self.review = self._wrapped(self.can, switched)
        self.servers = words_label('caption')
        self.servers.set_lines(3)  # where there are many, all of them are in what it says as the pointer rests on it
        self.servers.set_ellipsize(Pango.EllipsizeMode.END)
        self.why = words_label('error', accessible_role=Gtk.AccessibleRole.STATUS)  # read out as it comes
        self.by = Place()
        # Translators: a button, at an agent's task that is done already: its message stays, and the agent reviews the task instead of doing it.
        self.instead = self._button(_('Review It Instead'), review)
        self.instead.set_halign(Gtk.Align.START)
        self.changed = words_label(selectable=True, accessible_role=Gtk.AccessibleRole.STATUS)
        self.changes = Gtk.ScrolledWindow(child=self.changed, hscrollbar_policy=Gtk.PolicyType.NEVER, propagate_natural_height=True, max_content_height=CHANGED_HEIGHT, visible=False)
        self.changes.connect('map', lambda _changes: self._came())
        self.notes = words_label('dim-label')
        for child in (head, self.task, self.had, self.review, self.servers, self.why, self.by, self.instead, self.changes, self.notes):
            self.append(child)

    @staticmethod
    def _button(label: str, pressed: Callable[[], None]) -> Gtk.Button:
        button = Gtk.Button(label=label, valign=Gtk.Align.CENTER)
        button.connect('clicked', lambda _button: pressed())
        return button

    @staticmethod
    def _wrapped(*children: Gtk.Widget) -> Adw.WrapBox:
        box = Adw.WrapBox(child_spacing=12, line_spacing=4)
        for child in children:
            box.append(child)
        return box

    def _came(self) -> None:
        self._shown_at = time.monotonic()
        high = self.changed.measure(Gtk.Orientation.VERTICAL, self.get_width() or -1)[1]
        self.changes.set_min_content_height(min(high, CHANGED_LEAST) if self.drawn.changed else -1)

    def was_read(self) -> bool:
        """Whether a press of Run counts: nothing changed was shown just now."""
        if not self.drawn.changed or time.monotonic() - self._shown_at >= READ_SECONDS:
            return True
        self._came()
        return False

    def fold(self, folded: bool) -> None:
        self.folded = folded
        self._show()

    def _show(self) -> None:
        now = self.drawn
        shown = bool(now.trouble is not None or now.changed) or not self.folded and bool(now.title or now.notes)
        if not shown:
            handed_on(self, self._rest())
        self.set_visible(shown)

    def _offer(self, widget: Gtk.Widget, there: bool, usable: bool = True) -> None:
        if not (there and usable):
            handed_on(widget, self._rest())
        widget.set_visible(there)
        widget.set_sensitive(usable)

    def draw(self, now: Said) -> None:
        if now == self.drawn:
            return
        before, self.drawn = self.drawn, now
        said(self.title, now.title)
        said(self.task, now.task)
        for button in (self.open, self.take_off, self.instead, self.switch):
            describe(button, now.title)
        self._offer(self.open, bool(now.title))
        self._offer(self.take_off, bool(now.title), now.usable)
        self.had.show(now.had, lambda: self._had(*(now.had or ('', ''))), self._rest())
        said(self.can, now.can)
        said(self.servers, now.servers)
        self.servers.set_tooltip_text(now.servers or None)
        self._filling = True
        try:
            self.switch.set_active(bool(now.may_change))
        finally:
            self._filling = False
        self._offer(self.switch, now.may_change is not None, now.usable)
        self.review.set_visible(now.may_change is not None)
        trouble, held = now.trouble, now.trouble.held if now.trouble is not None else None
        said(self.why, trouble.words if trouble is not None and held is None else '')
        marked = trouble.marked if trouble is not None else None
        self.by.show(('held', trouble) if held is not None else ('marked', *sorted(marked.items())) if marked is not None else None,
                     lambda: self._held(trouble.words, held[0]) if trouble is not None and held is not None else by_line(marked or {}, self.names), self._rest())
        self._offer(self.instead, now.reviewable, now.usable)
        said(self.changed, '\n'.join(now.changed))
        if not now.changed:
            handed_on(self.changes, self._rest())
        self.changes.set_visible(bool(now.changed))
        if now.changed != before.changed:
            self._came()
        said(self.notes, now.notes)
        self._show()

    def _had(self, session_id: str, ended: str) -> SessionLine:
        def words(title: Optional[str]) -> str:
            # Translators: over an agent's message for a task of a plan that another agent began and did not finish: {session} is the title of its session.
            had = _('“{session}” had it last.').format(session=title) if title is not None else _('Another agent had it last.')
            return ' '.join([had, *([ended] if ended else [])])
        return SessionLine(words, self.names, session_id or None, ('caption', 'dim-label'))

    def _held(self, words: str, session_id: str) -> SessionLine:
        return SessionLine(lambda _title: words, self.names, session_id, ('error',), accessible_role=Gtk.AccessibleRole.STATUS)


__all__ = ['READ_SECONDS', 'Said', 'TaskLine', 'Trouble', 'can_words', 'had_last', 'held_words', 'plans_off', 'reviewer_no_more', 'servers_words', 'title_words', 'trouble_of']
