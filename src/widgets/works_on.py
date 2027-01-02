"""The head of an agent's tab's Plan panel (step 25, WP-467): which plan of the tab's project its runs work on, and how much of it they are sent. Shown
while the tab is in a project (`show_project`).

**Works On** is a choice among the plans that are not finished, the one chosen also where it is, None and New Plan…, which asks for a name. **Is Sent** says
how the plan is sent. Under Works On stands the task the session works on or reviews, with Take Off, and how many tasks are done. Over them **Open** shows the plan in its window (`project_windows`), also while a run is at work. What is chosen is the
session's (`sessions/update`), written in the queue of the tab's other writes, which **Run** waits for (`holds`); before there is a session it is the draft's
(`DraftController.plan`). Nothing is changed here while a run is sent, at work or waits (`set_busy`).

**What the next run is for,** where that is one task, stands over the composer too (`task_line.TaskLine`, `line`), drawn here of the same facts: the work, the task as it is now, its plan and the tab's switches. So why no run would be made
goes by what is so (`task_line.trouble_of`) and not by what a send was refused with, which only brings the facts (`refused`), and goes once it is so no more. **The message is for a task's words as they were** (`_meant`): as the tab was opened with them, or as
the session's last run went by them, both of which the daemon keeps (`planTaskWas`, `nextWork.was`), so that a change is said also where the tab was closed or had read nothing meanwhile. Where they are others now both are shown, and the next
run is for the new ones: each send names the revision that is shown (`revision`). What the store has of a draft stays as it was until a run was made, and says the change again in a tab that is opened again.

**A send is for what the tab says** (`revision`): of a task, to do or to review, it names that revision, and the daemon makes no run where the session, or the draft, is there for none now. A session that was not read since a run of it ended is read first (`holds`).

**A review** changes no file unless the person lets it, by the switch over the composer. Once the tab reviews no more, whatever ended that, it says once what it may do from then on (`_once`).

**What is really sent** comes from the call What Is Sent makes too, `runs/instructionsPreview`: about how many tokens, for an empty message and the conversation
as it stands, whether that is in short or nothing at all and what takes the room, and which of the sections for every agent are given and which only named.

**Read** while it is in view alone, or for a task the tab, at most once each `GATHER_MS`, one read at a time: the plans with the session, or with the task of a tab that has none yet, as it comes into view and at a notice on the
project's plans; the figures, while the panel is in view, at whatever What Is Sent makes its preview again for. An answer older than a choice made here puts nothing back: `mark` is
taken before the session is read, by whoever reads it, and given to `take` with what was read.

The names of plans and sections and the words of a task are others' text: shown on one line, with nothing in them hidden and no markup."""
import logging
from gettext import gettext as _
from typing import Any, Callable, List, Optional

from gi.repository import Adw, GLib, Gtk, Pango

from ..task_states import DO_TASK, REVIEW, reworded_lines, words_of
from ..engine.connection import ConnectionClosed
from ..engine.errors import ClientNotPermittedError, ProjectPlanNotFoundError
from . import project_windows
from .other_sessions import SessionNames
from .plan_tasks import line_of
from .project_parts import describe, holds_focus
from .search import searchable
from .task_line import Said, TaskLine, Trouble, can_words, had_last, plans_off, reviewer_no_more, servers_words, title_words, trouble_of
from .timeline import plain, visible_line
from .tool_switches import boxed, outside
from .what_is_sent import GATHER_MS, NOTICES, plan_lines, tokens_words

log = logging.getLogger(__name__)

# How a plan is sent, as the calls have it (`engine.own.PLAN_SENT`), in the order of the choice.
AUTOMATIC, WHOLE, SECTIONS = SENT = ('automatic', 'whole', 'sections')
# What is read: the project's plans with the session, and what the next run would be sent.
PLANS, FIGURE = 'plans', 'figure'
NEW = object()  # the entry of Works On that makes a plan
ALL_OF_IT = {'for': 'plan'}  # what a run is for that works on no one task, as the calls say it
# Why a run that was to be made for a task was not, as the refusal says it (`errors.ProjectPlanRefusedError`), which the line over the composer says by the facts.
OF_THE_TASK = ('taskHeld', 'taskDone', 'taskOut', 'taskGone', 'taskChanged', 'finished')


def sent_title(sent: str) -> str:
    # Translators: how a plan is sent to an agent: as Tureen sees fit, the whole of it, or sections of it alone.
    return {AUTOMATIC: _('Automatic'), WHOLE: _('Whole'), SECTIONS: _('Sections')}[sent]


def told_less() -> ClientNotPermittedError:
    """What a window says where it is given less of a plan than a person's: one that a command of an agent's started, which Tureen's background service tells what it tells
    that command (`Engine._plans_refusal`, `calls._unplanned`). It shows nothing of the plan then, as where it is refused the plan."""
    return ClientNotPermittedError(_('This window was started by an agent’s command, and is not told all of a plan.'))


def of_session(session: dict) -> tuple:
    """(What a session works on, as `WorksOn.stands` says it, None for no plan; what its next run is for), as `sessions/get` gives both."""
    works = {'planId': session['planId'], 'planSent': session.get('planSent') or AUTOMATIC, 'planWork': session.get('planWork')} if session.get('planId') is not None else None
    return works, session.get('nextWork')


class PlanNameDialog(Adw.Dialog):
    """Asks for a plan's `name` and has it made, or given, by `make(name, done)`, `done(words)` telling why it was not, '' where it was: said until the name is changed. `title` is the
    dialog's and `act` its button's."""

    def __init__(self, title: str, act: str, make: Callable[[str, Callable[[str], None]], None], name: str = '') -> None:
        super().__init__(title=title, content_width=420)
        self._make, self.closed, self.busy = make, False, False
        header = Adw.HeaderBar(show_end_title_buttons=False, show_start_title_buttons=False)
        self.cancel_button = Gtk.Button(label=_('Cancel'))
        self.cancel_button.connect('clicked', lambda *_args: self.close())
        self.create_button = Gtk.Button(label=act, css_classes=['suggested-action'], sensitive=False)
        self.create_button.connect('clicked', lambda *_args: self.act())
        header.pack_start(self.cancel_button)
        header.pack_end(self.create_button)
        self.name_row = Adw.EntryRow(title=_('Name'), use_markup=False, activates_default=True, text=name)
        self.name_row.connect('changed', lambda *_args: self.update())
        about = boxed(title)
        about.append(self.name_row)
        self.notice = Gtk.Label(xalign=0, wrap=True, wrap_mode=Pango.WrapMode.WORD_CHAR, visible=False, css_classes=['error'],
                                accessible_role=Gtk.AccessibleRole.STATUS)  # read out as it comes
        self.body = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=12, margin_top=12, margin_bottom=12, margin_start=12, margin_end=12)
        self.body.append(about)
        self.body.append(self.notice)
        view = Adw.ToolbarView(content=Gtk.ScrolledWindow(child=self.body, propagate_natural_height=True, hscrollbar_policy=Gtk.PolicyType.NEVER))
        view.add_top_bar(header)
        self.set_child(view)
        self.set_default_widget(self.create_button)
        self.set_focus(self.name_row)
        self.connect('closed', lambda *_args: setattr(self, 'closed', True))

    def say(self, words: str) -> None:
        self.notice.set_text(plain(words))
        self.notice.set_visible(bool(words))
        # As high as what is in it now: a dialog that is shown keeps the height it had, and what is new would be out of sight.
        self.set_content_height(self.get_child().measure(Gtk.Orientation.VERTICAL, self.get_content_width())[1])

    def ready(self) -> bool:
        """Whether it can be made as it stands."""
        return bool(self.name_row.get_text().strip())

    def update(self) -> None:
        self.say('')
        self.create_button.set_sensitive(self.ready() and not self.busy)

    def refused(self, words: str) -> None:
        """It was not made, and why; what was typed stays."""
        self.say(words)
        self.create_button.set_sensitive(self.ready())

    def act(self) -> None:
        if self.busy or not self.ready():
            return
        self.busy = True
        self.create_button.set_sensitive(False)

        def done(words: str) -> None:
            self.busy = False
            if not self.closed and words:
                self.refused(words)
            elif not self.closed:
                self.close()
        self._make(self.name_row.get_text().strip(), done)


class NewPlanDialog(PlanNameDialog):
    """The name of a plan that is made."""

    def __init__(self, make: Callable[[str, Callable[[str], None]], None]) -> None:
        super().__init__(_('New Plan'), _('Create'), make)


class WorksOn(Gtk.Box):
    """See the module. `tab` is the agent's, which has its draft and its session already; `hand_on()` gives the keyboard's focus to what stays as this goes."""
    __gtype_name__ = 'TureenWorksOn'

    def __init__(self, tab: Any, hand_on: Callable[[], Any]) -> None:
        super().__init__(orientation=Gtk.Orientation.VERTICAL, spacing=6, visible=False)
        self.tab, self.engine, self._hand_on = tab, tab.engine, hand_on
        self.project_id: Optional[str] = None
        self.plans: Optional[List[dict]] = None  # the project's, as `projectPlans/list` has them; None while they are not read
        self.works: Optional[dict] = None  # what the session works on, as `sessions/update` takes it; None for no plan
        self.next: Optional[dict] = None  # what its next run is for (`sessions/get`'s `nextWork`)
        self._past = False  # that is from before a run ended, which may have changed it, or been told of a change
        self.figure: Any = None  # what the next run would be sent of the plan, the answer of the preview; None while it is not known
        self.closed = self.busy = False
        self.reads = 0  # the previews made, for tests
        self._asked = 0  # moved by each write, as it is asked and as it is made: what was read of the session before is not taken
        self._writes = 0
        self._lists = 0  # moved as the list is no longer what a read on its way is of
        self._run_waits = False
        self._wants = {PLANS, FIGURE}
        self._reading = False
        self._later = 0
        self._told: Any = None  # whether the agent is told of the plans, as last drawn, and what of the tab is said of a review
        self._known: Optional[dict] = None  # the plan as the window had it that opened the tab on it (`begin`), until the plans are read
        self._meant: Optional[tuple] = None  # (the words the message is for (`words_of`), None where they are not known); None until the task is read
        self._refused: Optional[Trouble] = None  # why a run was not made, where the facts read before do not say it
        self._once = ''  # what is said over the composer once, as the work on one task ended otherwise than by a run
        self._reviewed = False  # whether the tab was there to review a task, as last drawn
        self._taken: Optional[str] = None  # the session that was read last, by its id: what another works on is not known
        self._has: tuple = (None, None)  # of a session, `works` and `next` as the daemon said them last, while something is being written
        self._run_for: Optional[tuple] = None  # what the tab said the run is for as Run was pressed before the session was read
        self._figured: Any = None  # what the preview drawn, or on its way, goes by
        self._filling = False
        self._entries: List[Any] = []
        self._names: List[str] = []

        self.list = boxed(_('Project Plan'))
        # Translators: which plan of the project an agent's tab works on.
        self.plan_row = searchable(Adw.ComboRow(title=_('Works On'), use_markup=False, use_subtitle=True, subtitle_lines=0))
        self.plan_row.connect('notify::selected', lambda *_args: self._picked_plan())
        self.task_row = Adw.ActionRow(use_markup=False, title_lines=0, subtitle_lines=4)
        # Translators: a button beside a plan's task: the agent works on that task no more, but on the plan.
        self.take_off = Gtk.Button(label=_('Take Off'), valign=Gtk.Align.CENTER)
        self.take_off.connect('clicked', lambda *_args: self._take_off())
        self.task_row.add_suffix(self.take_off)
        # Translators: how much of a plan an agent is sent: Automatic, Whole or Sections.
        self.sent_row = Adw.ComboRow(title=_('Is Sent'), use_markup=False, subtitle_lines=0, model=Gtk.StringList.new([sent_title(sent) for sent in SENT]))
        self.sent_row.connect('notify::selected', lambda *_args: self._picked_sent())
        for row in (self.plan_row, self.task_row, self.sent_row):
            self.list.append(row)
        # Over the list and not in it: the plan can be opened while a run is at work, as its choice cannot be changed.
        self.open = Gtk.Button(label=_('Open'), valign=Gtk.Align.CENTER, visible=False)
        self.open.connect('clicked', lambda *_args: self._open())
        head = Gtk.Box(spacing=12)
        head.append(Gtk.Label(label=_('Project Plan'), xalign=0, hexpand=True, wrap=True, css_classes=['heading']))
        head.append(self.open)
        self.notes = Gtk.Label(xalign=0, wrap=True, wrap_mode=Pango.WrapMode.WORD_CHAR, visible=False, css_classes=['dim-label'])
        self.notice = Gtk.Label(xalign=0, wrap=True, wrap_mode=Pango.WrapMode.WORD_CHAR, visible=False, css_classes=['error'])
        self._error = self._unread = ''  # why a choice was not made, or went; why the plans could not be read, until they are
        for child in (head, self.list, self.notes, self.notice):
            self.append(child)
        self.line = TaskLine(SessionNames(tab.engine, tab._call), self._open_task, self._take_off, self._may_change, self._review_it,
                             lambda: tab.chat_input.entry if tab.chat_input.get_mapped() else tab.fold_button)
        self.connect('map', lambda *_args: self._mapped())
        tab.connect('map', lambda *_args: self._tab_mapped())
        directory = tab.context.directory
        self._disconnect = [directory.connect(signal, lambda *given, signal=signal: self._noticed(signal, given)) for signal in NOTICES]

    # What the next run works on.

    def stands(self) -> Optional[dict]:
        """The plan the next run works on, how it is sent and what for (`planId`, `planSent`, `planWork`); None for none."""
        return self.tab.draft.plan if self.tab.strategy.chat_id is None else self.works

    def told(self) -> Optional[dict]:
        """What a preview is given of it, a session's being the engine's own to know."""
        return self.stands() if self.tab.strategy.chat_id is None else None

    def revision(self) -> Optional[int]:
        """The revision of the task the next run is to do or to review, as it is shown, which a message is written for (`records.TASK_REVISION`), and of a draft whose task is not read yet the draft's own;
        None for no task."""
        work, task = self._work(), None if self._past else self._task()
        return None if work.get('task') is None else task['revision'] if task is not None else work.get('revision')

    @property
    def writing(self) -> bool:
        return self._writes > 0

    def _unread_task(self) -> bool:
        """Whether the session is there for a task that was not read since a run of it ended."""
        return self.tab.strategy.chat_id is not None and self._work().get('task') is not None and (self._past or self._task() is None)

    def _said_for(self) -> tuple:
        """The plan and the work on it that the tab says the next run is for."""
        return (self.stands() or {}).get('planId'), self._work()

    def holds(self) -> bool:
        """Whether Run has to wait, for what was chosen here, pressed again once that is written, and not where it was refused, or for the task to be read, which says what it was before. Or does not count, what changed of
        the task being shown just now."""
        read, unread = self.line.was_read(), self._unread_task()
        self._run_waits = (self.writing or unread) and read
        self._run_for = self._said_for()
        if unread and read:
            self._wanted(PLANS)
        return self.writing or unread or not read

    def _goes_on(self) -> None:
        """The session was read, or could not be, for which Run waited: the run is made where it is for what the tab said then, and nothing stands against it that was not there to be read."""
        if not self._run_waits or self.writing or not self._unread and self._unread_task():
            return  # read again
        self._run_waits = False
        if self._unread:
            self.tab.error = self._unread
        elif self._said_for() != self._run_for:
            self.tab.error = _('What this tab works on was changed meanwhile, so nothing was sent.')
        elif self.line.drawn.trouble is None and not self.line.drawn.changed:
            self.tab.start()
            return
        self.tab._changed()

    def begin(self, plan: dict, work: dict, task: Optional[dict] = None) -> None:
        """The tab, which has no session, was opened on this plan for this `work`, as the calls say it, and a `task` of it, None for none: both as the person was shown them (`projectPlans/get`)."""
        self._known, self.next = plan, {'task': task} if task is not None else None
        self._meant = (words_of(task),) if task is not None else None
        self.tab.draft.plan = {'planId': plan['id'], 'planSent': AUTOMATIC, 'planWork': {**work, **({'revision': task['revision']} if task is not None else {})}}
        self.tab.draft.changed()
        self._wanted(PLANS, FIGURE)
        self._draw()
        self.tab._changed()

    def begun(self) -> None:
        """A run was made: the next message is for the task as it is read after that."""
        self._meant = None

    def refused(self, error: Any, read: bool) -> bool:
        """No run was made, for this `error`; whether the line over the composer says why, by what it brings of the task. `read`: the session was read since."""
        brought = getattr(error, 'data', None)
        data = brought if isinstance(brought, dict) else {}
        reason = data.get('reason')
        if reason == 'workChanged' or isinstance(error, ProjectPlanNotFoundError):  # it is there for no task, or on no plan, in the store
            if self.tab.strategy.chat_id is None:
                self.tab.draft.changed()  # kept again as it stands here
            self._wanted(PLANS)
            return False
        if reason not in OF_THE_TASK or self._work().get('task') is None:
            return False
        if not read:
            self.next = {'task': data['task']} if 'task' in data else None
            self._refused, self._past = Trouble(plain(str(error))) if reason != 'taskChanged' else None, False
        task = self._task()
        if reason == 'taskChanged' and task is not None and not (self._meant is not None and self._meant[0] is not None and reworded_lines(self._meant[0], task)):
            was = data.get('was')
            self._meant = ({'text': was['text'], 'section': was['section']} if was is not None else None,)
        self._wanted(PLANS)
        self._draw()
        return self.line.drawn.trouble is not None or bool(self.line.drawn.changed)

    def mark(self) -> int:
        return self._asked

    def take(self, session: Optional[dict], mark: Optional[int] = None) -> None:
        """The tab's session as `sessions/get` gives it, read since `mark`: passed over where something was chosen here since, or is being written."""
        if self.closed or session is None or self._writes or mark is not None and mark != self._asked:
            return
        before = self.works, self.next
        self._refused = None
        self._has = self.works, self.next = of_session(session)
        self._past, self._taken = False, session['contextId']
        if (self.works, self.next) != before:
            self._wanted(FIGURE)
        self._draw()

    def gone(self, _plan_id: str) -> None:
        """The plan of a tab with no session was deleted, as a save of its draft found."""
        self._let_go(_('The plan was deleted. This tab works on none now.'))
        self._wanted(PLANS)
        self._draw()
        self.tab._changed()

    def task_gone(self, number: int) -> None:
        """The plan of a tab with no session has no such task, as a save of its draft found: it works on the plan."""
        self._let_go(f"{_('This plan has no task {number}.').format(number=number)} {_('This tab works on the plan as a whole now.')}")
        self._wanted(PLANS, FIGURE)
        self._draw()
        self.tab._changed()

    def _let_go(self, words: str) -> None:
        """The draft's plan, or the task of it, went by itself."""
        self._error = words
        self._once = words if self.line.drawn.title else ''
        self.next = self._meant = self._refused = None

    def _put(self, change: dict) -> None:
        """What the person chose: into the draft, or written to the session."""
        self._error = self._once = ''
        stood, task = self.stands(), self._task()
        worked = self._work()
        other = 'planId' in change
        stands = {'planId': None, 'planSent': AUTOMATIC, 'planWork': ALL_OF_IT, **(change if other else {**(stood or {}), **change})}
        works = stands if stands['planId'] is not None else None
        session, engine = self.tab.strategy.chat_id, self.engine
        self.figure = None
        if 'planId' in change or 'planWork' in change:
            self._refused = None
            work = works['planWork'] or {} if works is not None else {}
            same = not other and work.get('task') == worked.get('task')
            self.next = {'task': task} if same and task is not None else None
            if not same or work.get('for') != worked.get('for'):
                self._meant = None
            self._wanted(PLANS)
        if session is None:
            self.tab.draft.plan = works
            self.tab.draft.changed()
            self._draw()
            self.tab._changed()
            return
        self.works = works
        self._asked += 1
        self._writes += 1

        def write() -> Any:
            engine.update_session({'contextId': session, **change})
            return engine.get_session({'contextId': session})  # which alone says what the next run is for

        def done(found: Any, error: Any) -> None:
            self._writes -= 1
            self._asked += 1
            if self.closed:
                return
            if error is not None:
                self._run_waits = False
                self._error = str(error) or _('Error occurred.')
                self._wanted(PLANS)  # what it works on still
                if not self._writes:
                    self._put_back(lost=isinstance(error, (ConnectionClosed, TimeoutError)))
            elif found is not None:
                self._has = of_session(found)
            if not self._writes:
                if error is None:
                    self.take(found)
                self._draw()
                waits, self._run_waits = self._run_waits, False
                self.tab._changed()
                if waits:
                    self.tab.start()
        self.tab.guards.queue(write, done)
        self._draw()
        self.tab._changed()

    def _put_back(self, lost: bool) -> None:
        """What was chosen for the session was not written: it is as the daemon said it last. Where the answer was `lost` it may be written all the same, and a review that may change files, or may have been let, is then not said
        to change none."""
        chosen, (self.works, self.next) = self._work(), self._has
        work = self._work()
        if lost and chosen.get('mayChangeFiles') and (chosen.get('for'), chosen.get('task')) == (REVIEW, work.get('task')) and work.get('for') == REVIEW:
            self.works = {**(self.works or {}), 'planWork': {**work, 'mayChangeFiles': True}}

    # What is chosen.

    def _picked_plan(self) -> None:
        at = self.plan_row.get_selected()
        if self._filling or not 0 <= at < len(self._entries):
            return
        entry, stands = self._entries[at], self.stands()
        if entry is NEW:
            self._select()  # none is made yet
            self.tab._present(NewPlanDialog(self._make))
        elif entry != (stands['planId'] if stands is not None else None):
            self._put({'planId': entry})

    def _picked_sent(self) -> None:
        at, stands = self.sent_row.get_selected(), self.stands()
        if not self._filling and stands is not None and 0 <= at < len(SENT) and SENT[at] != stands['planSent']:
            self._put({'planSent': SENT[at]})

    def _take_off(self) -> None:
        if self.stands() is not None:
            self._put({'planWork': ALL_OF_IT})

    def _may_change(self, may: bool) -> None:
        work = self._work()
        if work.get('for') == REVIEW and may != bool(work.get('mayChangeFiles')):
            self._put({'planWork': {**{name: value for name, value in work.items() if name != 'mayChangeFiles'}, **({'mayChangeFiles': True} if may else {})}})

    def _review_it(self) -> None:
        """Review It Instead: the message stays as it is."""
        work = self._work()
        if work.get('for') == DO_TASK:
            self._put({'planWork': {**work, 'for': REVIEW}})

    def _open_task(self) -> None:
        """The plan's window at the task."""
        stands, number = self.stands(), self._work().get('task')
        if stands is not None:
            self.tab.get_root().show_plan(stands['planId'], task=number)

    def _open(self) -> None:
        stands = self.stands()
        if stands is not None:
            project_windows.open_plan(stands['planId'])

    def _make(self, name: str, done: Callable[[str], None]) -> None:
        """New Plan…, its name given: made in the tab's project, and chosen."""
        project, session, engine = self.project_id, self.tab.strategy.chat_id, self.engine

        def made(answer: Any, error: Any) -> None:
            done('' if error is None else str(error) or _('Error occurred.'))
            if error is not None or self.closed or (project, session) != (self.project_id, self.tab.strategy.chat_id):
                return
            self._lists += 1
            self.plans = [*(self.plans or []), answer['plan']]
            self._wanted(PLANS)
            if self.busy:  # a run began meanwhile: it is there to be chosen after it
                self._draw()
            else:
                self._put({'planId': answer['plan']['id']})
        self.tab._call(lambda: engine.put_project_plan({'projectId': project, 'name': name}), made)

    # When it is read.

    def show_project(self, project_id: Optional[str]) -> bool:
        """The tab is in this project now, or in none; whether that is news. A session moved works on no plan, and a draft has dropped its own."""
        if project_id == self.project_id:
            return False
        self.project_id = project_id
        self._lists += 1
        self.plans = self.works = self.next = self.figure = self._known = self._meant = self._refused = None
        self._has = None, None
        self._error = self._unread = self._once = ''
        self._wanted(PLANS, FIGURE)
        self._draw()
        return True

    def set_busy(self, busy: bool) -> None:
        """Whether a run of the tab is sent, at work or waits: what it was sent was settled as it began, and the next is reckoned after it. As it is over, what was read of the next one
        before is past, and so is a read on its way."""
        if busy != self.busy:
            self.busy = busy
            if busy:
                self._error = self._once = ''
                if self.tab.sending is None and self.tab._unanswered is None:
                    self.begun()  # a run is at work: the tab may have stood idle for a moment as it heard of it
            else:
                self._past = self.tab.strategy.chat_id is not None
                self._asked += 1
                self._wanted(PLANS, FIGURE)
            self._draw()

    def settings_moved(self) -> None:
        """What Run would send may have changed."""
        if self.project_id is not None and self._told != self._of_the_tab():
            self._draw()
        if self.get_mapped() and not self.closed and not self.busy and self.stands() is not None:
            found = self.tab._next_run()
            if (found[0] if found is not None else None) != self._figured:
                self._wanted(FIGURE)

    def _noticed(self, signal: str, given: tuple) -> None:
        if self.closed or self.project_id is None:
            return
        if signal == 'project-plans' and (given[0] or {}).get('projectId') not in (None, self.project_id):
            return
        if signal in ('project-plans', 'projects'):
            self._wanted(PLANS)
        self._wanted(FIGURE)

    def _wanted(self, *which: str) -> None:
        """Read soon, with whatever else moves until then; kept until the panel is in view."""
        self._wants.update(which)
        if self._in_view() and not self._later and not self.closed:
            self._later = GLib.timeout_add(GATHER_MS, self._due)

    def _in_view(self) -> bool:
        """Whether what is read now is seen, in the panel, or of a task over the composer, or Run waits for it."""
        return self.get_mapped() or self._run_waits or self.tab.get_mapped() and self._work().get('task') is not None

    def _tab_mapped(self) -> None:
        if self.plans is None or self.next is None:
            self._wants.add(PLANS)
        self._go()

    def _mapped(self) -> None:
        self._wants.update((FIGURE,) if self.plans is not None else (PLANS, FIGURE))  # those that could not be read are tried again
        self._go()

    def _due(self) -> bool:
        self._later = 0
        self._go()
        return GLib.SOURCE_REMOVE

    def still(self) -> bool:
        """Whether no read is under way or put off, and nothing is being written."""
        return not self._reading and not self._later and not self._writes

    def _go(self) -> None:
        """The next read wanted: the plans first, since the figure is of the one that stands then."""
        if self.closed or self._reading or self.project_id is None or not self._in_view():
            return
        if PLANS in self._wants:
            self._wants.discard(PLANS)
            self._read_plans()
        elif FIGURE in self._wants and self.get_mapped() and not self.busy and not self._writes:
            self._wants.discard(FIGURE)
            self._read_figure()

    def _read_plans(self) -> None:
        project, session, engine = self.project_id, self.tab.strategy.chat_id, self.engine
        lists, mark = self._lists, self._asked
        number = self._work().get('task')
        asked = {'planId': self.tab.draft.plan['planId'], 'number': number} if session is None and number is not None else None
        self._reading = True

        def read() -> tuple:
            found = engine.get_session({'contextId': session}) if session is not None else None
            if found is not None and 'planId' not in found:  # else it would be said to work on none
                raise told_less()
            return found, engine.list_project_plans({'projectId': project, **({'task': asked} if asked is not None else {})})

        def done(result: Any, error: Any) -> None:
            self._reading = False
            if self.closed:
                return
            if lists != self._lists or session != self.tab.strategy.chat_id:
                self._unread = ''
                self._wants.add(PLANS)
            elif error is not None:
                log.warning('The plans of project %s could not be read: %s', project, error)
                self._unread = str(error) or _('Error occurred.')
            else:
                self._unread = ''
                found, listed = result
                self.plans = listed['plans']
                self.take(found, mark)
                plan = self.tab.draft.plan if session is None else None
                if plan is not None and not any(row['id'] == plan['planId'] for row in self.plans):
                    had = bool(self.line.drawn.title)
                    self._put({'planId': None})
                    self._error = _('The plan was deleted. This tab works on none now.')
                    self._once = ' '.join(words for words in (self._error if had else '', self._once) if words)
                elif plan is not None and mark == self._asked:
                    stands = (plan['planId'], self._work().get('task'))
                    if stands[1] is not None and stands != (asked and asked['planId'], number):
                        self._wants.add(PLANS)  # another was chosen meanwhile
                    elif asked is not None:
                        self._refused, self.next = None, {'task': listed['task']}
            self._draw()
            self.tab._changed()
            self._goes_on()
            self._go()
        self.tab._call(read, done)

    def _read_figure(self) -> None:
        if self.stands() is None or not self.tab.plans_on():
            self.figure, self._figured = None, None
            self._draw()
            return
        found = self.tab._next_run()
        self._figured = found[0] if found is not None else None
        if found is None:
            return  # asked again as the tab is read (`settings_moved`)
        self._reading = True
        self.reads += 1

        def done(answer: Any, error: Any) -> None:
            self._reading = False
            if self.closed:
                return
            now = self.tab._next_run()
            if now is None or now[0] != found[0]:
                self._wants.add(FIGURE)  # of what is no longer chosen
            else:
                self.figure = {'refused': str(error) or _('Error occurred.')} if error is not None else answer
            self._draw()
            self._go()
        self.tab._preview_apart(lambda: found[1](False), done)

    # What is drawn.

    def _select(self) -> None:
        """Works On and Is Sent at what stands."""
        stands, filling = self.stands(), self._filling
        self._filling = True
        try:
            plan_id = stands['planId'] if stands is not None else None
            if plan_id in self._entries:
                self.plan_row.set_selected(self._entries.index(plan_id))
            self.sent_row.set_selected(SENT.index(stands['planSent']) if stands is not None else 0)
        finally:
            self._filling = filling

    def _fill(self) -> None:
        """The entries of Works On: none before the plans are read."""
        stands = self.stands()
        chosen = stands['planId'] if stands is not None else None
        if self.plans is None:
            entries, names = [chosen], [_('Loading…')]
        else:
            entries, names = [None], [_('None')]
            for row in self.plans:
                if row['finishedAt'] is None or row['id'] == chosen:
                    name = f'{row["number"]}. {visible_line(row["name"])}'
                    entries.append(row['id'])
                    # Translators: a plan of a project that is marked as finished, in the choice of the plan an agent works on.
                    names.append(name if row['finishedAt'] is None else _('{plan} (finished)').format(plan=name))
            project = self.tab.context.directory.project(self.project_id) if self.project_id is not None else None
            if project is not None and project['archivedAt'] is None:
                entries.append(NEW)
                names.append(_('New Plan…'))
        self._entries = entries
        if names != self._names:
            self._names, self._filling = names, True
            try:
                self.plan_row.set_model(Gtk.StringList.new(names))
            finally:
                self._filling = False

    def _task_words(self, stands: dict) -> tuple:
        """(the row's title, the lines under it, whether there is a task to take off)."""
        work = stands['planWork'] or {}
        found = self.next or {}
        number, task = work.get('task'), found.get('task')
        plan = self._plan()
        counts = plan['taskCounts'] if plan is not None else {}
        done = _('{done} of {count} done').format(done=counts['done'], count=counts['count']) if counts.get('count') else ''
        if number is None:
            return done, [], False
        return title_words(work), [*([line_of(task['text'])] if task is not None else []), *([can_words(bool(work.get('mayChangeFiles')), self.tab.folders.containment)] if work.get('for') == REVIEW else []),
                       *([_('The task is done, so the next run works on the plan.')] if found.get('done') else []), *([done] if done else [])], True

    def _plan(self) -> Optional[dict]:
        stands = self.stands()
        return next((row for row in (*(self.plans or ()), *([self._known] if self._known is not None else [])) if stands is not None and row['id'] == stands['planId']), None)

    def _work(self) -> dict:
        """What the next run is for, as the calls say it (`planWork`); empty for no plan."""
        return (self.stands() or {}).get('planWork') or {}

    def _task(self) -> Optional[dict]:
        """The one task the next run is for, as it was read last."""
        return (self.next or {}).get('task')

    def _of_the_tab(self) -> tuple:
        """What is said by how the tab stands: whether its agent is told of the plans; and of a review, where commands run, and the outside servers it may use."""
        told = self.tab.plans_on()
        if self._work().get('for') != REVIEW:
            return told, None, ()
        on = set(self.tab._offered())
        servers = {found['serverId']: found['server'] for tool in self.tab.switches.tools or () if tool['name'] in on for found in (outside(tool),) if found is not None}
        return told, self.tab.folders.containment, tuple(sorted(servers.values(), key=str.casefold))

    def _trouble(self) -> Optional[Trouble]:
        """Why no run would be made now for the task; None while one is at work, and while what was read is from before that ended, or before what is being written."""
        work = self._work()
        if work.get('task') is None or self.busy or self._past or self.writing:
            return None
        if self.next is None:
            return self._refused
        found = trouble_of(work, self.next.get('task'), self._plan(), self.tab.strategy.chat_id, bool(self.next.get('done')))
        refused = self.next.get('refused')
        return found or self._refused or (Trouble(plain(refused)) if refused else None)

    def _changes(self) -> tuple:
        """What became of the words the message is for, line by line."""
        work, task = self._work(), self._task()
        if work.get('for') != DO_TASK or task is None or self.busy or self._past or self.writing:
            return ()
        if self._meant is None:
            draft = self.tab.draft if self.tab.strategy.chat_id is None else None
            was = draft.task_was if draft is not None else (self.next or {}).get('was')
            self._meant = (was if was is not None or draft is not None and work.get('revision') not in (None, task['revision']) else words_of(task),)
        lines = reworded_lines(self._meant[0], task)
        return (_('Task {number} was changed since this message was written. The next run goes by it as it is now.').format(number=task['number']), *lines) if lines else ()

    def _draw_line(self) -> None:
        """What stands over the composer."""
        self._look_at_review()
        work, task, plan = self._work(), self._task(), self._plan()
        session = self.tab.strategy.chat_id
        if work.get('task') is None or self.project_id is None or (self.next or {}).get('done'):
            self.line.draw(Said(notes=self._once))
            return
        told, containment, servers = self._told
        trouble, review = self._trouble(), work['for'] == REVIEW
        idle = not (self.busy or self._past or self.writing)
        self.line.draw(Said(
            title_words(work, plan['name'] if plan is not None else None), line_of(task['text']) if task is not None else '',
            had_last(task, session) if task is not None and trouble is None and idle and not review else None, bool(work.get('mayChangeFiles')) if review else None,
            can_words(bool(work.get('mayChangeFiles')), containment) if review else '', servers_words(list(servers)) if review else '', trouble, self._changes(),
            trouble is not None and trouble.marked is not None, '\n'.join(words for words in (plans_off() if not told else '', plain(self._error)) if words), not self.busy))

    def _look_at_review(self) -> None:
        """Where the tab was there to review a task and is not now, by whatever ended that, what it may do from now on is said once."""
        if self.tab.strategy.chat_id not in (None, self._taken):
            return  # what the session works on is not read yet
        reviews = self._work().get('for') == REVIEW
        if self._reviewed and not reviews:
            self._once = ' '.join(words for words in (self._once, reviewer_no_more(self.stands() is not None)) if words)
        elif reviews and not self._reviewed:
            self._once = ''
        self._reviewed = reviews

    def redraw(self) -> None:
        """The tab took something up that is drawn here: its draft, a switch."""
        draft = self.tab.draft
        self._reviewed, draft.reviewed = self._reviewed or draft.reviewed, False
        self._draw()

    def _draw(self) -> None:
        if self.closed:
            return
        inside, stands = self.project_id is not None, self.stands()
        self._told = self._of_the_tab()
        self._draw_line()
        if not inside and holds_focus(self):
            self._hand_on()
        self.set_visible(inside)
        if not inside:
            return
        self._fill()
        self._select()
        title, lines, takes = self._task_words(stands) if stands is not None else ('', [], False)
        usable = not self.busy and self.plans is not None
        for widget, shown in ((self.take_off, takes), (self.task_row, bool(title)), (self.sent_row, stands is not None), (self.open, stands is not None)):
            if not shown and holds_focus(widget):
                self.plan_row.grab_focus()
            widget.set_visible(shown)
        self.task_row.set_title(title)
        self.task_row.set_subtitle('\n'.join(lines))
        describe(self.take_off, title)
        plan = self._plan()
        describe(self.open, visible_line(plan['name']) if plan is not None else '')
        if not usable and holds_focus(self.list):
            self._hand_on()
        self.list.set_sensitive(usable)
        self._draw_figure(stands)

    def _draw_figure(self, stands: Optional[dict]) -> None:
        tokens, notes, refused = '', [], ''
        told = self._told[0]
        figure, trouble = self.figure if told else None, self._trouble()
        why = (self.next or {}).get('refused') or (figure or {}).get('refused') or (trouble.words if trouble is not None else None) if stands is not None else None
        if why:
            refused = _('A run would not begin now: {0}').format(plain(why))
        if stands is not None and not told:
            notes = [plans_off()]
        elif stands is not None and not why:
            plan = (figure or {}).get('plan')
            if plan is not None:
                tokens, notes = '' if plan['none'] else tokens_words(plan['tokens']), plan_lines(plan)
            elif figure is None and not self.busy:
                tokens = _('Loading…')
        self.sent_row.set_subtitle(tokens)
        self.notes.set_label('\n'.join(notes))
        self.notes.set_visible(bool(notes))
        error = '\n'.join(words for words in (plain(self._error), plain(self._unread), refused) if words)
        self.notice.set_label(error)
        self.notice.set_visible(bool(error))

    def close(self) -> None:
        self.closed = True
        if self._later:
            GLib.source_remove(self._later)
            self._later = 0
        for disconnect in self._disconnect:
            disconnect()
        self._disconnect = []


__all__ = ['AUTOMATIC', 'NewPlanDialog', 'PlanNameDialog', 'SECTIONS', 'SENT', 'WHOLE', 'WorksOn', 'sent_title']
