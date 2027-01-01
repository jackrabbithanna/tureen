"""The plan's window for a plan of a project (step 25, WP-469): `plan_window.PlanWindow` filled from one plan, with no session open.

**Whose it is.** One for a plan, kept by the main window and over none (`project_windows`). It closes once the plan, or its project, is deleted.

**What is always in view,** under the line of the versions: which version is shown, which is the newest and which is approved; that the plan is marked as finished; and who wrote the version shown
(`AuthorLine`): an agent, with its session and Show, the person, or a session's plan that became this one. An agent's version that no card showed says so.

**The bar** has what stands approved and what is newest, always both. **Approve Document Version** is for the version shown, once that is drawn and the words name it, where it has a text and is not the approved one; it names the version of each
diagram as it is drawn, so that where one was drawn again since, nothing is approved, the plan is drawn anew and the refusal said. **Take Approval Back** is by the version that is approved, with how
many tasks changed since. The same version with a newer diagram is approved by taking the approval back first.

**Links** (`markdown_view.Links`): one to a heading of the document goes there, by the one pairing of the headings drawn with the sections (`plan_sections.paired`); one to a plan of the project opens its
window there, a finished one too. One to a plan that is gone is its words, which then says so. Any other address than the web's stays words, a file's too. **Linked Plans,** in the column, are those the newest version leads
to and those that lead here.

**Its menu:** Rename…, Mark as Finished or Reopen, and Delete…. Each question is asked of the plan as it is then: before it is finished, who holds a task of it, where somebody does; before it
is deleted, which plans link to it. A deletion refused names the sessions at work on it, with Show, and offers Mark as Finished.

**Read** once, and again as the engine says that this plan changed, or, where a version of it links to a plan, one of its project: gathered for `GATHER_MS`, and one read at a time, since one of a long
plan can take seconds. Its diagrams are read again as the engine says that one of those names changed.

**The tasks** (`plan_tasks.TaskList`) are in the side column, and in place of the document where the plan has none: one widget, moved from the one to the other as the first version is written, with what the
person is writing in it. Their changes go one after the other, a read that comes meanwhile is passed over, and the plan is read again after the last (`changes_over`). **See,** at what changed since the
approval, names those tasks (`plan_task_dialogs`), and a task done by an older text of its section has that compared with now.

**Who works** on it is in the column too (`plan_sessions`), and how many are at work and wait in the line always in view. **For Every Agent** is in a menu at each heading under Contents
(`plan_every_agent`). A session that is renamed or looked at is told by the sessions' notice alone (`sessions_moved`).

It takes no comments yet and has no editor: those are later packages of the step. Every name, title and refusal is another's text, shown as plain text with nothing in it hidden."""
from functools import partial
from gettext import gettext as _, ngettext
import logging
from typing import Any, Callable, Collection, Dict, List, Optional
from urllib.parse import unquote

from gi.repository import Adw, Gio, GLib, Gtk, Pango

from .. import named_diagrams, plan_sections, task_states
from ..engine.errors import ProjectPlanBusyError, ProjectPlanNotFoundError
from ..markdown_view import Links, MarkdownView
from ..named_diagrams import Names
from . import project_windows
from .agent_folders import ask
from .feedback import toast
from .other_sessions import SessionLine, SessionNames, shown_title
from .plan_comment_list import emptied, handed_on
from .plan_every_agent import EveryAgent, HeadingRow
from .plan_sessions import WorkerList
from .plan_task_dialogs import SectionDialog, SinceDialog, section_then_and_now
from .plan_tasks import TaskList
from .plan_window import INDENT, PlanWindow, Read, _said, _words
from .project_dialogs import RunsDialog, refusal
from .project_parts import describe, holds_focus
from .timeline import plain, visible_line
from .versions import version_words
from .what_is_sent import GATHER_MS
from .works_on import PlanNameDialog

log = logging.getLogger(__name__)

# The states of a run that has not begun (`session_states`).
QUEUED = 'queued'


def since_words(since: dict) -> str:
    """How many tasks changed since an approval, as in "Since then: 2 tasks added, 1 reworded."; '' for none."""
    counts = [(since[key], *words) for key, words in (
        ('added', (lambda n: ngettext('{n} task added', '{n} tasks added', n),) * 2),
        ('takenOut', (lambda n: ngettext('{n} task taken out', '{n} tasks taken out', n), lambda n: ngettext('{n} taken out', '{n} taken out', n))),
        ('reworded', (lambda n: ngettext('{n} task reworded', '{n} tasks reworded', n), lambda n: ngettext('{n} reworded', '{n} reworded', n))),
        ('otherSection', (lambda n: ngettext('{n} task given another section', '{n} tasks given another section', n),
                          lambda n: ngettext('{n} given another section', '{n} given another section', n)))) if since[key]]
    said = [(after if index else first)(count).format(n=count) for index, (count, first, after) in enumerate(counts)]
    # Translators: what changed in a plan's tasks since the person approved it; {changes} is like "2 tasks added, 1 reworded".
    return _('Since then: {changes}.').format(changes=', '.join(said)) if said else ''


def author_words(author: str) -> str:
    """Who wrote a version, beside its number in a list."""
    return {'agent': _('by an agent'), 'person': _('by you'), 'copied': _('from a session’s plan')}.get(author, '')


class AuthorLine(SessionLine):
    """Who wrote the version shown: of an agent its session, with Show; one that is gone is said, without."""

    def __init__(self, row: dict, names: SessionNames) -> None:
        self.author, session_id = row['author'], row.get('contextId')
        self.gone = session_id is None
        super().__init__(self._words, names, session_id, ('dim-label',))

    def _words(self, title: Optional[str]) -> str:
        if self.author == 'person':
            return _('Written by you.')
        if self.author == 'copied':
            return _('From a session’s plan.')
        if self.author != 'agent':
            return ''
        if title is not None:
            # Translators: who wrote a version of a plan; {session} is the title of an agent's session.
            return _('Written by an agent in “{session}”.').format(session=title)
        return _('Written by an agent, in a session that was deleted.') if self.gone else ''  # '' until the title is read

    def _named(self, title: Optional[str]) -> None:
        self.gone = title is None
        super()._named(title)


class ProjectPlanWindow(PlanWindow):
    """See the module. `windows` is where it is kept (`project_windows.ProjectWindows`)."""
    __gtype_name__ = 'TureenProjectPlanWindow'

    def __init__(self, windows: Any, plan_id: str, version: Optional[int] = None) -> None:
        context = windows.context
        super().__init__(context.engine, windows.window.get_application(), windows.call, windows.submit, version)
        self.windows, self.directory, self.plan_id = windows, context.directory, plan_id
        self.plan: Optional[dict] = None  # as `projectPlans/get` gives it
        self.sections: Dict[int, List[dict]] = {}  # those of each version read, as `projectPlans/version` lists them
        self.session_names = SessionNames(context.engine, windows.call)
        self._numbers: Optional[Dict[int, str]] = None  # the project's plans by their numbers; None where they were not listed, as no link to one was seen
        self._linking = False  # a text that was drawn has one
        self.links = Links(self._read_address, self._open_address, None)
        self._section: Optional[tuple] = None  # a heading to go to, by its name, once its version is drawn: (the version, None for the newest; the name)
        self._refused = ''  # why the last thing asked for was not done
        self._busy = False  # a change of the plan is being made
        self._later = self._under_way = 0  # the source of a read that is gathered, and whether one is made
        self._again = False
        self._renaming = 0  # the source of a read of the diagrams that is gathered
        self._authored: Any = None  # the version whose author is drawn
        self._linked: Any = None  # the linked plans drawn
        self.question: Any = None  # the dialog that is open, if one is
        self._leaving: Any = None  # the one that asked whether the window is to close with a text that is not saved
        self._titled: Optional[tuple] = None  # a version, and its sections as the choice of a task's lists them
        self._paired: Optional[tuple] = None  # what is drawn, and the place of the section of each of its headings
        self._leaves = False  # it closes unasked: by the person's word, or since there is nothing left to show
        self._writer: Optional[Gtk.Widget] = None  # what had the keyboard's focus in the tasks as they were moved into the column
        self._unconnect: List[Callable] = []
        self.begin()

    # What it reads.

    def read_plan(self) -> Optional[Read]:
        try:
            plan = self.engine.get_project_plan({'id': self.plan_id})
            others = self.engine.list_project_plans({'projectId': plan['projectId']})['plans'] if self._linking or any(row['links'] for row in plan['versions']) else None
        except ProjectPlanNotFoundError:
            return None
        return Read(visible_line(plan['name']), plan['versions'], plan['approved'] or {}, (plan, None if others is None else {each['number']: each['id'] for each in others}))

    def read_text(self, version: int) -> Optional[str]:
        found = self.engine.project_plan_version({'id': self.plan_id, 'version': version})
        if found is None:
            return None
        self.sections[version] = found['sections']
        return found['text']

    def read_names(self, text: str, approved: Optional[dict]) -> Names:
        assert self.plan is not None  # no version is drawn before the plan is read
        return named_diagrams.read_project(self.engine, self.plan['projectId'], text, approved)

    def write_again(self, version: int) -> int:
        made = self.engine.restore_plan_version({'id': self.plan_id, 'version': version})['version']['version']
        self.sections[made] = self.sections.get(version, [])  # of the same text
        return made

    def follow(self) -> None:
        self._unconnect = [self.directory.connect('project-plans', self._plans_noticed), self.directory.connect('project-diagrams', self._diagrams_noticed)]

    def unfollow(self) -> None:
        for disconnect in self._unconnect:
            disconnect()
        for source in (self._later, self._renaming):
            if source:
                GLib.source_remove(source)
        self._later = self._renaming = 0
        self.windows.gone(self)

    def close(self) -> None:
        """Close it, unasked, with the dialog open in it, which would take the closing for its own."""
        self._leaves = True
        if self.question is not None:
            self.question.force_close()
        super().close()

    def leave(self) -> None:
        """The person closes it: asked first where a text that was written would go with it."""
        if self.tasks.unsaved:
            self._ask_to_leave()
        else:
            self.close()

    def _closing(self, *given) -> bool:
        if not self._leaves and self.tasks.unsaved:  # the window's own button
            self._ask_to_leave()
            return True
        return super()._closing(*given)

    def _ask_to_leave(self) -> None:
        if self._leaving is not None and self.question is self._leaving:
            return
        if self.question is not None:
            self.question.force_close()
        self.question = self._leaving = ask(self, _('Close Without Saving?'), _('A text you wrote for a task is not saved. It is lost if you close the window.'), 'leave', _('Close Without Saving'),
                                            self.close, destructive=True, closed=self._answered)

    def _plans_noticed(self, notice: dict) -> None:
        mine = notice['projectId'] is None or self.plan_id in notice['planIds']
        if mine or self.plan is not None and self._links() and notice['projectId'] == self.plan['projectId']:
            self._wanted()

    def _links(self) -> bool:
        """Whether a version links to a plan, whose being there is then said."""
        return self._linking or any(row['links'] for row in self.versions)

    def _wanted(self) -> None:
        if not self._later and not self.closed:
            self._later = GLib.timeout_add(GATHER_MS, self._due)

    def _due(self) -> bool:
        self._later = 0
        self._read()
        return GLib.SOURCE_REMOVE

    def _read(self) -> None:
        if self._under_way:
            self._again = True
            return
        self._under_way = True
        super()._read()

    def _was_read(self, asked_now: int, found: Optional[Read], error: Optional[Exception]) -> None:
        self._under_way, again, self._again = False, self._again, False
        if self.tasks.busy:  # it may be from before what is being changed: read again once that is answered
            return
        super()._was_read(asked_now, found, error)
        if again:
            self._wanted()

    def still(self) -> bool:
        """Whether nothing is read, asked for or put off."""
        return self.whole and not (self._later or self._under_way or self._renaming or self._busy or self._reading or self.tasks.busy)

    def sessions_moved(self, session_ids: Collection[str]) -> None:
        """These sessions were renamed, looked at or deleted, or a run of theirs moved."""
        self.tasks.renamed(session_ids)
        if self.plan is not None and not {worker['contextId'] for worker in self.plan['workers']}.isdisjoint(session_ids):
            self._wanted()

    def _diagrams_noticed(self, notice: dict) -> None:
        shown = {name for names in self.names.values() for name in names}
        first = any(isinstance(each, tuple) for each in self._reading)  # the names of a version are being read for the first time, and may be those of before
        if self.closed or self._renaming or self.plan is None or notice['projectId'] not in (None, self.plan['projectId']):
            return
        if first or shown and (notice['projectId'] is None or shown & set(notice['names'])):
            self._renaming = GLib.timeout_add(GATHER_MS, self._renew_due)

    def _renew_due(self) -> bool:
        self._renaming = 0
        self.renew_names()
        return GLib.SOURCE_REMOVE

    def _failed(self, error: Exception) -> None:
        if isinstance(error, ProjectPlanNotFoundError):
            self.removed()
        else:
            super()._failed(error)

    def removed(self) -> None:
        if self.plan is None or self.tasks.unsaved:  # it was gone as it was opened, from a line of a run that wrote it; or a text goes with it
            self.windows.window.say(_('This plan was deleted.'))
        super().removed()

    # What is drawn of it.

    def head_parts(self) -> List[Gtk.Widget]:
        self.menu_of_plan = Gio.Menu()
        self.menu_button = Gtk.MenuButton(icon_name='view-more-symbolic', tooltip_text=_('More Actions'), menu_model=self.menu_of_plan, sensitive=False)
        self.menu_button.update_property([Gtk.AccessibleProperty.LABEL], [_('More Actions')])
        actions = Gio.SimpleActionGroup()
        self.acts: Dict[str, Gio.SimpleAction] = {}
        for name, does in (('rename', self.rename), ('finish', self.ask_finish), ('reopen', self.reopen), ('delete', self.ask_delete)):
            action = self.acts[name] = Gio.SimpleAction.new(name, None)
            action.connect('activate', lambda _action, _given, does=does: does())
            actions.add_action(action)
        self.insert_action_group('project-plan', actions)
        return [self.menu_button]

    def top_parts(self) -> List[Gtk.Widget]:
        self.finished = _words('heading')
        self.stands = _words('dim-label')
        self.at_work = _words()
        self.author = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, visible=False)
        self.unseen = _words('dim-label')
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=2, margin_start=12, margin_end=12, margin_bottom=6)
        for child in (self.finished, self.stands, self.at_work, self.author, self.unseen):
            box.append(child)
        return [box]

    def page_parts(self) -> List[Gtk.Widget]:
        self.tasks_page = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, visible=False)
        return [self.tasks_page]

    def side_parts(self) -> List[Gtk.Widget]:
        self.tasks = TaskList(self)
        self.tasks_side = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, visible=False)
        self.every_agent = EveryAgent(self._unmark, self.rest)
        self.workers = WorkerList(self.rest)
        # Translators: in the window of a project's plan: the plans its document leads to, and those whose document leads to it.
        title = Gtk.Label(label=_('Linked Plans'), xalign=0, margin_start=6, css_classes=['caption-heading'])
        self.linked = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6, visible=False)
        self.linked.append(title)
        self.linked_lists: Dict[str, tuple] = {}
        for key, words in (('linksTo', _('This plan links to')), ('linkedFrom', _('Plans that link here'))):
            label = Gtk.Label(label=words, xalign=0, margin_start=6, wrap=True, css_classes=['caption', 'dim-label'])
            rows = Gtk.ListBox(selection_mode=Gtk.SelectionMode.NONE, css_classes=['navigation-sidebar'])
            rows.update_property([Gtk.AccessibleProperty.LABEL], [words])
            rows.connect('row-activated', lambda _box, row: project_windows.open_plan(row.plan_id))
            self.linked.append(label)
            self.linked.append(rows)
            self.linked_lists[key] = (label, rows)
        return [self.every_agent, self.tasks_side, self.workers, self.linked]

    def bar_parts(self) -> List[Gtk.Widget]:
        """What is newest and what is approved, each with what can be done about it."""
        self.bar = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6, margin_top=6, margin_bottom=6, visible=False)
        self.newest_words, self.approved_words = _words(), _words()
        # Translators: a button: the person says that this version of a plan's document is right. It lets no agent do anything.
        self.approve = Gtk.Button(label=_('Approve Document Version'), valign=Gtk.Align.CENTER, css_classes=['suggested-action'])
        self.approve.connect('clicked', lambda _button: self._approve())
        # Translators: a button: no version of this plan's document is approved any more.
        self.take_back = Gtk.Button(label=_('Take Approval Back'), valign=Gtk.Align.CENTER)
        self.take_back.connect('clicked', lambda _button: self._take_back())
        # Translators: a button beside how many tasks of a plan changed since its approval: shows which.
        self.see = Gtk.Button(label=_('See'), valign=Gtk.Align.CENTER)
        self.see.connect('clicked', lambda _button: self._see())
        for words, buttons in ((self.newest_words, (self.approve,)), (self.approved_words, (self.see, self.take_back))):
            line = Gtk.Box(spacing=12)
            words.set_hexpand(True)
            line.append(words)
            for button in buttons:
                line.append(button)
            self.bar.append(line)
        return [self.bar]

    def taken(self, rest: Any) -> None:
        self.plan, self._numbers = rest
        self.links = self.links._replace(known=None if self._numbers is None else frozenset(self._numbers))
        finished, menu = self.plan['finishedAt'] is not None, self.menu_of_plan
        if not menu.get_n_items() or finished != self.finished.get_visible():
            menu.remove_all()
            # Translators: in the menu of a project's plan: no agent takes a task of it from then on; and of one that is marked as finished: it is worked on again.
            acts = ((_('Rename…'), 'rename'), (_('Reopen'), 'reopen') if finished else (_('Mark as Finished'), 'finish'), (_('Delete…'), 'delete'))
            for words, act in acts:
                menu.append(words, f'project-plan.{act}')
        self.menu_button.set_sensitive(True)
        _said(self.finished, _('This plan is marked as finished.') if finished else '')
        self.tools.set_visible(bool(self.versions))

    def draw_own(self) -> None:
        self._tell_all()  # a plan may be there no more, or again
        assert self.plan is not None
        self._place_tasks()
        self.tasks.draw(self.plan)
        self.workers.draw(self.plan)
        self._draw_every_agent()
        self._draw_marks()
        self._draw_linked()
        self._draw_side()

    def settle(self) -> None:
        """A text was read, which the tasks and the marks may have waited for."""
        if self.plan is not None:
            self.tasks.redraw()
            self._draw_every_agent()
            self._draw_marks()

    def rest(self) -> Gtk.Widget:
        """What the keyboard's focus goes to where the widget that has it goes."""
        return self.scrolled

    def _place_tasks(self) -> None:
        """The tasks in the column, or in place of the document where there is none."""
        place, was = self.tasks_side if self.versions else self.tasks_page, self.tasks.get_parent()
        if was is not place:
            focus = self.get_focus() if holds_focus(self.tasks) else None
            if isinstance(was, Gtk.Box):
                handed_on(self.tasks, self.scrolled)
                was.remove(self.tasks)
                was.set_visible(False)
            place.append(self.tasks)
            place.set_visible(True)
            self._writer = focus
            if focus is not None:
                focus.grab_focus()

    def _bring_writer(self) -> None:
        """The keyboard's focus back where it was before the tasks went into the column, which lies over the document in a narrow window and is opened for a text that is being written."""
        writer, self._writer = self._writer, None
        if writer is not None:
            if self.split.get_collapsed() and self.tasks.writing:
                self.split.set_show_sidebar(True)
            writer.grab_focus()

    def _draw_linked(self) -> None:
        """Linked Plans, those of the newest version."""
        assert self.plan is not None
        linked = {key: [(each['id'], f'{each["number"]}. {visible_line(each["name"])}') for each in self.plan[key]] for key in self.linked_lists}
        if linked == self._linked:
            return
        self._linked = linked
        for key, (label, rows) in self.linked_lists.items():
            emptied(rows, self.scrolled)
            for plan_id, words in linked[key]:
                row = Gtk.ListBoxRow(child=Gtk.Label(label=words, xalign=0, wrap=True, wrap_mode=Pango.WrapMode.WORD_CHAR, margin_start=INDENT))
                row.plan_id = plan_id
                rows.append(row)
            for widget in (label, rows):
                widget.set_visible(bool(linked[key]))
        self.linked.set_visible(any(linked.values()))

    def words_of(self, rows: List[dict], newest_one: Optional[int]) -> List[str]:
        return [version_words(row, newest_one, self.approved, _('cleared'), author_words(row.get('author', ''))) for row in rows]

    def nothing_words(self, version: Optional[int], text: Optional[str]) -> str:
        return super().nothing_words(version, text) if version is not None else ''  # its tasks stand there

    def failures(self) -> List[str]:
        return [self._refused]

    def _row(self, version: Optional[int]) -> Optional[dict]:
        return next((row for row in self.versions if row['version'] == version), None)

    def _draw_bar(self) -> None:
        super()._draw_bar()
        if self.closed or self.plan is None:
            return
        shown, newest_one, approved = self.shown, self.newest(), self.approved
        if shown is not None and shown > (newest_one or 0):
            # One written just now, restored or opened from a run's line, is shown before the versions are read again, which draws this. Until then the words are of the one before, and nothing is
            # approved by them.
            self._offer_button(self.approve, False)
            return
        self._draw_top()
        here = self._row(shown)
        can = here is not None and bool(here['size']) and shown != approved
        last = self._row(newest_one)
        if can and shown == newest_one:
            words = _('Version {n}, the newest, is not approved.').format(n=shown)
        elif can:
            words = _('Version {n} is not approved. The newest is version {newest}.').format(n=shown, newest=newest_one)
        elif newest_one is None or newest_one == approved:
            words = ''
        elif last is not None and not last['size']:
            words = _('The plan was cleared in version {n}, the newest.').format(n=newest_one)
        else:
            words = _('The newest is version {n}, which is not approved.').format(n=newest_one)
        _said(self.newest_words, words)
        if approved is None:
            words = _('No version is approved.')
        else:
            words = (_('Version {n}, the newest, is approved.') if approved == newest_one else _('Version {n} is approved.')).format(n=approved)
            words = ' '.join(each for each in (words, since_words(self.plan['approved']['since'])) if each)
        _said(self.approved_words, words)
        # While one of them is done neither is off: a second press does nothing (`_ask`), and the keyboard's focus stays. Approved is what is drawn, so not before the version chosen is.
        self._offer_button(self.approve, can and self.drawn is not None and self.drawn[0] == shown)
        self._offer_button(self.take_back, approved is not None)
        self._offer_button(self.see, approved is not None and any(self.plan['approved']['since'].values()))
        describe(self.see, self.approved_words.get_text())
        describe(self.approve, self.newest_words.get_text())
        describe(self.take_back, self.approved_words.get_text())
        for action in self.acts.values():
            action.set_enabled(not self._busy)
        self.bar.set_visible(bool(self.versions))

    def _offer_button(self, button: Gtk.Button, wanted: bool) -> None:
        if not wanted and button.has_focus():
            self.scrolled.grab_focus()
        button.set_visible(wanted)

    def _draw_top(self) -> None:
        """The line always in view, and who wrote the version shown."""
        newest_one, here = self.newest(), self._row(self.shown)
        if newest_one is None:
            words = ''
        elif self.approved is None:
            # Translators: always in view over the document of a project's plan: the number of the version shown, and of the newest.
            words = _('Version {shown} shown · newest: {newest} · none approved').format(shown=self.shown, newest=newest_one)
        else:
            words = _('Version {shown} shown · newest: {newest} · approved: {approved}').format(shown=self.shown, newest=newest_one, approved=self.approved)
        _said(self.stands, words)
        _said(self.at_work, task_states.at_work_words(self.plan) if self.plan is not None else '')
        authored = None if here is None else (here['version'], here['author'], here.get('contextId'))
        if authored != self._authored:
            self._authored = authored
            handed_on(self.author, self.scrolled)
            if (before := self.author.get_first_child()) is not None:
                self.author.remove(before)
            if here is not None:
                self.author.append(AuthorLine(here, self.session_names))
            self.author.set_visible(here is not None and here['author'] != 'file')
        # Translators: of a version of a plan that an agent wrote with no question to the person first.
        _said(self.unseen, _('This version was not shown to you before it was kept.') if here is not None and here['author'] == 'agent' and not here['seen'] else '')

    # Approving.

    def _ask(self, work: Callable[[], Any], done: Callable[[Any], None]) -> None:
        """A change of the plan, one at a time: `done(answer)`, or why it was not made, said at the bottom."""
        if self._busy:
            return
        self._busy, self._refused = True, ''

        def answered(answer: Any, error: Any) -> None:
            self._busy = False
            if self.closed:
                return
            if isinstance(error, ProjectPlanNotFoundError):
                self.removed()
                return
            if error is not None:
                self._refuse(error)
            else:
                done(answer)
            self._draw_bar()
        self._draw_bar()
        self.call(work, answered)

    def _refuse(self, error: Any) -> None:
        log.info('A change of plan %s was not made: %s', self.plan_id, error)
        self._refused = plain(str(error) or _('Error occurred.'))
        if refusal(error).get('reason') == 'diagramsChanged':
            self.renew_names()
        self._read()

    def _approve(self) -> None:
        """Approve the version drawn, with its diagrams as they are drawn."""
        if self.drawn is None or self.drawn[0] != self.shown:
            return
        params = {'id': self.plan_id, 'version': self.shown,
                  'diagrams': {name: found.version for name, found in (self.names.get(self.shown) or {}).items() if found is not None}}
        self._ask(lambda: self.engine.approve_plan_version(params), lambda _answer: self._read())

    def _take_back(self) -> None:
        params = {'id': self.plan_id, 'version': self.approved}  # as the words beside it name it
        self._ask(lambda: self.engine.take_back_plan_version(params), lambda _answer: self._read())

    def _chosen(self) -> None:
        self._refused, self._section = '', None  # said of what was shown before, and a heading of it
        super()._chosen()

    def _see(self) -> None:
        if self.plan is not None and self.plan['approved'] is not None and self.question is None:
            self._asks(SinceDialog(self.plan))

    # What the tasks ask of the window (`plan_tasks`).

    def send_changes(self, changes: List[dict], done: Callable[[Any, Any], None]) -> None:
        def answered(answer: Any, error: Any) -> None:
            if self.closed:
                return
            if isinstance(error, ProjectPlanNotFoundError):
                self.removed()
                return
            if error is not None:
                log.info('A change of the tasks of plan %s was not made: %s', self.plan_id, error)
            done(answer, error)
        self.call(lambda: self.engine.change_plan_tasks({'id': self.plan_id, 'changes': changes}), answered)

    def changes_over(self) -> None:
        """What was asked for is answered: the plan as it is now, and not as a read on its way found it."""
        if not self.closed:
            self._asked += 1
            self._read()

    def newest_sections(self, read: bool = True) -> Optional[tuple]:
        """(the newest version, the sections of it that a task can have, each its name and its words); None while they are not read, which this has them be with `read`, and where there is no version."""
        newest_one = self.newest()
        if newest_one is None:
            return None
        if newest_one not in self.sections:
            if read:
                self._need(newest_one)
            return None
        if self._titled is None or self._titled[0] != newest_one:
            self._titled = newest_one, plan_sections.titles(self.sections[newest_one])
        return self._titled

    def keeps_version(self, version: Optional[int]) -> bool:
        return self._row(version) is not None

    def compare_section(self, task: dict) -> None:
        """The text of a task's section as it was in the version the task was done by, beside that of now."""
        then, now, kept = task['doneBy']['version'], self.newest(), task['section']['section']
        if now is None:
            return

        def compared() -> Any:
            texts = [self.texts[version] if version in self.texts else self.read_text(version) for version in (then, now)]
            return [None if text is None else '' for text in texts], section_then_and_now(texts[0] or '', texts[1] or '', kept, *(_('Version {n}').format(n=each) for each in (then, now)))

        def done(found: Any, error: Any) -> None:
            if self.closed or self.question is not None:
                return
            if error is not None or None in found[0]:
                self._refused = plain(str(error)) if error is not None else _('This version is no longer kept.')
                self._draw_failure()
                return
            self._asks(SectionDialog(kept['words'], then, now, found[1]))
        self._refused = ''
        self._draw_failure()
        self.call(compared, done)

    def stop_run(self, run_id: str) -> None:
        """Stop Agent, at a task its run holds: the plan is told as the run ends."""
        def stopped(_answer: Any, error: Any) -> None:
            if not self.closed and error is not None:
                self._refused = _('The agent was not stopped: {0}').format(plain(str(error)))
                self._draw_failure()
        self._refused = ''
        self._draw_failure()
        self.call(lambda: self.engine.cancel_task({'id': run_id}), stopped)

    def _escape(self) -> None:
        """Escape leaves no text behind that is being written in a task: the field is gone to, where a second one gives it up."""
        if not self.tasks.writing:
            super()._escape()
            return
        if self.tasks_side.get_visible():
            self.split.set_show_sidebar(True)
        self.tasks.go_to_writing()

    # The sections every agent is sent.

    def heading_row(self, label: Gtk.Label) -> Gtk.ListBoxRow:
        return HeadingRow(label, self._mark)

    def headings_listed(self) -> None:
        self._draw_marks()

    def _draw_every_agent(self) -> None:
        assert self.plan is not None
        newest_one = self.newest()
        if newest_one is not None and newest_one not in self.sections and any(mark['state'] == 'found' for mark in self.plan['everyAgent']):
            self._need(newest_one)
        self.every_agent.draw(self.plan, self.sections.get(newest_one) if newest_one is not None else None)

    def _draw_marks(self) -> None:
        """The menu and the sign at each heading, where what is shown is the newest version and all of it is drawn."""
        if self.plan is None:
            return
        newest_one = self.newest()
        offered = self.whole and self.drawn is not None and self.drawn[0] == newest_one and bool(self.sections.get(newest_one or 0))
        places = self._places() if offered else []
        sections = self.sections.get(newest_one or 0, [])
        marked = {mark['name'] for mark in self.plan['everyAgent'] if mark['state'] == 'found'}
        for index in range(len(self.headings)):
            place = places[index] if index < len(places) else None
            row: Any = self.contents.get_row_at_index(index)
            name = sections[place]['name'] if place is not None else None
            row.tell(name, name in marked)

    def _mark(self, name: str, marked: bool) -> None:
        """For Every Agent at a heading of the version drawn, the newest: marked, or the mark taken back."""
        if self.plan is None or self.drawn is None:
            return
        if marked:
            self._put_marks({'addEveryAgent': {'version': self.drawn[0], 'names': [name]}})
        else:
            self._put_marks({'removeEveryAgent': [mark['section'] for mark in self.plan['everyAgent'] if mark.get('name') == name]})

    def _unmark(self, kept: dict) -> None:
        self._put_marks({'removeEveryAgent': [kept]})

    def _put_marks(self, change: dict) -> None:
        def done(answer: Any) -> None:
            newest_one = answer['plan']['newest']
            if self.plan is not None and newest_one is not None and newest_one['version'] == self.newest():  # else they are of a version that is not read here yet
                self.plan = {**self.plan, 'everyAgent': answer['plan']['everyAgent']}
                self.settle()
            self._read()
        self._ask(lambda: self.engine.put_project_plan({'id': self.plan_id, **change}), done)

    # Diagrams and links.

    def open_diagram(self, name: str, version: int, of_project: bool = False) -> None:
        if self.plan is not None:
            project_windows.open_diagram({'projectId': self.plan['projectId']}, name, version)

    def tell(self, view: MarkdownView, names: Names) -> None:
        view.set_names(names, self.open_diagram, True)
        view.set_links(self.links)

    def _read_address(self, address: str) -> Optional[str]:
        """What becomes of the address of a link (`markdown_view.Links.reads`)."""
        place = plan_sections.place(address)
        if place is None:
            return None
        number = place[0]
        if number is None or self.plan is not None and number == self.plan['number']:
            return ''
        if self._numbers is None:  # its words alone until they are listed
            self._linking = True
            self._wanted()
            return None
        if number in self._numbers:
            return ''
        # Translators: put after the words of a link in a plan, which leads to a plan that was deleted.
        return ' ' + _('(deleted plan)')

    def _open_address(self, address: str) -> None:
        place = plan_sections.place(address)
        if place is None or self.plan is None:
            return
        number, section = place
        if number is None or number == self.plan['number']:
            if section is not None:
                self._go_to_section(section)
        elif self._numbers is not None and number in self._numbers:
            project_windows.open_plan(self._numbers[number], None, section)

    def show_section(self, name: str, version: Optional[int] = None) -> None:
        """Go to the heading of this name, in a version, or for None in the newest: as soon as that is drawn, unless the person chooses another before."""
        if version is None and self.newest() is not None and self.shown != self.newest():
            self._show_newest()
        self._section = version, name
        self._go_to_wanted()

    def drawn_whole(self) -> None:
        self._go_to_wanted()
        self._bring_writer()

    def _go_to_wanted(self) -> None:
        if self._section is None or self.plan is None or self.drawn is None or not self.whole or self.drawn[0] != (self._section[0] or self.newest()):
            return
        name, self._section = self._section[1], None
        self._go_to_section(name)

    def _go_to_section(self, name: str) -> None:
        """The heading a link names, in the version drawn, to the top of the view: once all of it is drawn."""
        if not self.whole and self.drawn is not None:
            self._section = self.drawn[0], name
            return
        sections = self.sections.get(self.drawn[0], []) if self.drawn is not None else []
        names = [each['name'] for each in sections]
        at = next((names.index(each) for each in (name, unquote(name)) if each and each in names), None)
        if at is None:
            toast(self.scrolled, _('This document has no heading “{name}”.').format(name=visible_line(name)))
            return
        # One that is drawn in another way than it is listed is gone to by the one before it.
        before = [index for index, place in enumerate(self._places()) if place is not None and place <= at]
        if before:
            self.bring([heading for view in self._views for heading in view.headings()][before[-1]])

    def _places(self) -> List[Optional[int]]:
        """Which section of the version drawn each of its headings as they are drawn is of: its place among them, None for none."""
        if self.drawn is None:
            return []
        if self._paired is None or self._paired[0] is not self.drawn:
            headings = [heading for view in self._views for heading in view.headings()]
            self._paired = self.drawn, plan_sections.paired([(each.level, each.words, each.nested) for each in headings],
                                                            [(each['level'], each['words']) for each in self.sections.get(self.drawn[0], [])])
        return self._paired[1]

    # Its menu.

    def _fresh(self, then: Callable[[dict], None]) -> None:
        """`then(plan)` with the plan as it is now, for a question."""
        self._ask(lambda: self.engine.get_project_plan({'id': self.plan_id}), then)

    def rename(self) -> None:
        if self.plan is None:
            return

        def make(name: str, done: Callable[[str], None]) -> None:
            def made(_answer: Any, error: Any) -> None:
                done('' if error is None else str(error) or _('Error occurred.'))
                if not self.closed:
                    self._read()
            self.call(lambda: self.engine.put_project_plan({'id': self.plan_id, 'name': name}), made)
        # Translators: the title of a dialog that asks for another name of a project's plan, and its button.
        self._asks(PlanNameDialog(_('Rename Plan'), _('Rename'), make, self.plan['name']))

    def _asks(self, dialog: Adw.Dialog) -> None:
        self.question = dialog
        dialog.connect('closed', lambda *_args: setattr(self, 'question', None) if self.question is dialog else None)  # one that took its place stays
        dialog.present(self)

    def reopen(self) -> None:
        self._put_finished(False)

    def _put_finished(self, finished: bool) -> None:
        self._ask(lambda: self.engine.put_project_plan({'id': self.plan_id, 'finished': finished}), lambda _answer: self._read())

    def ask_finish(self) -> None:
        """Mark as Finished: at once where no run works on it; else once the person has read which do."""
        def asked(plan: dict) -> None:
            holding = [(_('“{session}”, task {number}').format(session=shown_title(task['holder']['title']), number=task['number']), task['holder'])
                       for task in plan['tasks'] if task['holder'] is not None]
            # Translators: a session of an agent and what it does for a plan, as in "“Pages”: reviews task 5".
            others = [(_('“{session}”: {work}').format(session=shown_title(worker['title']), work=task_states.work_words(worker)), worker)
                      for worker in task_states.without_task(plan)]
            if not holding and not others:
                self._put_finished(True)
                return
            lines = [_('No agent takes another task of it, adds one or writes a version until you choose Reopen.')]
            queued = [(words, run['taskId']) for words, run in [*holding, *others] if run['state'] == QUEUED]
            ends = task_states.not_beginning(plan)
            for words, named in (
                    (_('At work, and they may still mark the tasks they hold:'), [each for each, run in holding if run['state'] != QUEUED]),
                    (_('At work, with no task of it:'), [each for each, run in others if run['state'] != QUEUED]),
                    (_('In the queue, and they will not begin:'), [each for each, run in queued if run in ends]),
                    (_('In the queue, and they still begin, but take no task, add none and write no version:'), [each for each, run in queued if run not in ends])):
                lines += ['\n'.join([words, *named])] if named else []
            self.question = ask(self, _('Mark “{plan}” as Finished?').format(plan=visible_line(plan['name'])), '\n\n'.join(lines), 'finish', _('Mark as Finished'),
                                partial(self._put_finished, True), closed=self._answered)
        self._fresh(asked)

    def _answered(self) -> None:
        self.question = None

    def ask_delete(self) -> None:
        """Delete…: once the person has read which plans link to it."""
        def asked(plan: dict) -> None:
            lines = [_('Its document with every version, its tasks and their results are deleted. This cannot be undone.')]
            if plan['linkedFrom']:
                lines.append('\n'.join([_('These plans link to it. Their links stay as words:'), *(f'{each["number"]}. {visible_line(each["name"])}' for each in plan['linkedFrom'])]))
            self.question = ask(self, _('Delete “{plan}”?').format(plan=visible_line(plan['name'])), '\n\n'.join(lines), 'delete', _('Delete'), self._delete,
                                destructive=True, closed=self._answered)
        self._fresh(asked)

    def _delete(self) -> None:
        def made(_answer: Any, error: Any) -> None:
            self._busy = False
            if self.closed:
                return
            if error is None or isinstance(error, ProjectPlanNotFoundError):
                self.close()
                return
            if isinstance(error, ProjectPlanBusyError) and self.plan is not None:
                finish = None if self.plan['finishedAt'] is not None else self.ask_finish
                self._asks(RunsDialog(_('Plan Not Deleted'), _('“{plan}” cannot be deleted while a run that works on it or holds a task of it is not finished.').format(
                    plan=visible_line(self.plan['name'])), refusal(error).get('runs') or [], _('Show'), ('finish', _('Mark as Finished'), finish) if finish is not None else None))
            else:
                self._refuse(error)
            self._draw_bar()
        if self._busy:
            return
        self._busy, self._refused = True, ''
        self._draw_bar()
        self.call(lambda: self.engine.delete_project_plan({'id': self.plan_id}), made)


__all__ = ['AuthorLine', 'ProjectPlanWindow', 'author_words', 'since_words']
