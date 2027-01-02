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

**The editor** (`plan_editor`, WP-471a) is opened by **Edit**, with the version drawn, or by **Write a Document** where there is none, and with the text that was kept where one is. That text is one entry more among the
versions, `UNSAVED`, as long as the editor is there. Chosen alone it is the text itself, in place of the document; its preview, and it compared with a version or a version with it, are drawn as any version is, of the text as it
was when that was chosen. Another version chosen leaves it as it is, and the bar says since when a text that is not saved is there, with Edit and Discard…. Nothing else that is done here touches it. It is asked about as the window closes only where it
could not be kept. Saved, its version is shown; and the tasks whose section it no longer has are named (`plan_editor.TasksLeft`), after a version was restored too.

**The comments** (`project_plan_comments`, WP-471b) are kept with the plan until an agent has read them, and are sent, all of them as one message, to one agent at work on it. They are on a version: none is offered while the editor is there, nor in a
plan with no document. The list stays beside the editor, as of the version drawn before it, and so does what is said of those that were sent. The window closes once a comment that is being added is answered, and asks where one was written and not added.

**Start Agent…** (WP-472), among the tools and beside Write a Document, opens a new agent's tab on the plan in the main window (`window.new_agent_on_plan`), and so does an opened task with the task (`plan_task_open`). Nothing is started by it. A plan that is
finished offers the review of a task alone, and one of an archived project nothing (`offers`).

Every name, title and refusal is another's text, shown as plain text with nothing in it hidden."""
from functools import partial
from gettext import gettext as _, ngettext
import logging
from typing import Any, Callable, Collection, Dict, List, Optional, Tuple
from urllib.parse import unquote

from gi.repository import Adw, Gio, GLib, Graphene, Gtk, Pango

from .. import diagram_block, named_diagrams, plan_comments, plan_messages, plan_sections, plan_text, task_states
from ..engine.errors import ProjectPlanBusyError, ProjectPlanNotFoundError
from ..markdown_view import Heading, Links, MarkdownView
from ..named_diagrams import Names
from ..run_words import when
from . import project_windows
from .agent_folders import ask
from .feedback import toast
from .other_sessions import SessionLine, SessionNames, shown_title
from .plan_comment_list import Beside, emptied, handed_on
from .plan_editor import FAULT_MOST, PlanEditor, TasksLeft
from .plan_every_agent import EveryAgent, HeadingRow
from .plan_sessions import WorkerList
from .plan_task_dialogs import SectionDialog, SinceDialog, section_then_and_now
from .plan_task_open import start_words
from .plan_tasks import TaskList
from .plan_window import INDENT, MOST_HEADINGS, UNSAVED, PlanWindow, Read, _said, _words
from .project_dialogs import RunsDialog, refusal
from .project_parts import describe, holds_focus
from .project_plan_comments import Recipients
from .timeline import plain, visible_line
from .versions import version_words
from .what_is_sent import GATHER_MS
from .works_on import ALL_OF_IT, PlanNameDialog, told_less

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
        super().__init__(context.engine, windows.window.get_application(), windows.call, windows.submit, version, comments=windows.comments_of(plan_id))
        self.windows, self.directory, self.plan_id = windows, context.directory, plan_id
        self.plan: Optional[dict] = None  # as `projectPlans/get` gives it
        self.sections: Dict[int, List[dict]] = {}  # those of each version read, as `projectPlans/version` lists them
        self.session_names = SessionNames(context.engine, windows.call)
        self._numbers: Optional[Dict[int, str]] = None  # the project's plans by their numbers; None where they were not listed, as no link to one was seen
        self._linking = False  # a text that was drawn has one
        self.links = Links(self._read_address, self._open_address, None)
        self._section: Optional[tuple] = None  # a heading to go to, by its name, once its version is drawn: (the version, None for the newest; the name)
        self._task: Optional[int] = None  # a task to open, by its number, once the plan is read
        self._refused = ''  # why the last thing asked for was not done
        self._busy = False  # a change of the plan is being made
        self._later = self._under_way = 0  # the source of a read that is gathered, and whether one is made
        self._again = False
        self._renaming = 0  # the source of a read of the diagrams that is gathered
        self._comments_start = False  # the button of the comments starts an agent with them, and sends them to none
        self._authored: Any = None  # the version whose author is drawn
        self._linked: Any = None  # the linked plans drawn
        self.question: Any = None  # the dialog that is open, if one is
        self._leaving: Any = None  # the one that asked whether the window is to close with a text that is not saved
        self._titled: Optional[tuple] = None  # a version, and its sections as the choice of a task's lists them
        self._paired: Optional[tuple] = None  # what is drawn, and the place of the section of each of its headings
        self._leaves = False  # it closes unasked: by the person's word, or since there is nothing left to show
        self._keeping = False  # it closes once what was typed for the document is kept
        self._gives_up = False  # with it goes the text for the document, by the person's word, or since the plan is gone
        self._writer: Optional[Gtk.Widget] = None  # what had the keyboard's focus in the tasks as they were moved into the column
        self._unconnect: List[Callable] = []
        self.editor: Optional[PlanEditor] = None  # what the person writes the document in, while it is open
        self._opening = False  # the text that was kept is being read for it
        self._before_editing: Optional[int] = None  # the version that was shown as it was opened
        self._left_at: Optional[int] = None  # the heading the text was under as its preview was chosen
        self._previewing = False  # the text is shown drawn, where it is chosen
        self._text_listed = False  # the contents are those of the text
        self._checking = 0  # the looks for diagrams of it that cannot be drawn; what the last was of, a text and what its names are, and what it found, None until it is answered
        self._checked_of: Optional[tuple] = None
        self._checked: Optional[List[tuple]] = None
        self._read_as: Optional[tuple] = None  # the version drawn last, and its text as it was drawn: what the comments are of while the editor is there
        self._left: Optional[tuple] = None  # of a version restored just now, its number and the tasks it left without their section
        self.begin()
        keys = Gtk.ShortcutController(scope=Gtk.ShortcutScope.MANAGED)
        for trigger, does in (('<Control>s', self._press_save), ('<Control>k', self._press_link)):
            keys.add_shortcut(Gtk.Shortcut(trigger=Gtk.ShortcutTrigger.parse_string(trigger), action=Gtk.CallbackAction.new(lambda *_args, does=does: does())))
        self.add_controller(keys)

    # What it reads.

    def _plan_now(self) -> dict:
        """The plan as it is, whole: refused where this window is told less of it than a person's (`told_less`)."""
        plan = self.engine.get_project_plan({'id': self.plan_id})
        if 'comments' not in plan:
            raise told_less()
        return plan

    def read_plan(self) -> Optional[Read]:
        try:
            plan = self._plan_now()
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
        answer = self.engine.restore_plan_version({'id': self.plan_id, 'version': version})
        made = answer['version']['version']
        self.sections[made] = self.sections.get(version, [])  # of the same text
        self._left = made, answer['tasksLeft']
        return made

    def follow(self) -> None:
        self._unconnect = [self.directory.connect('project-plans', self._plans_noticed), self.directory.connect('project-diagrams', self._diagrams_noticed),
                           self.directory.connect('projects', lambda *_args: self._offers_moved())]
        self.comments.moved, self.comments.over = self._draw_sending, self.changes_over

    def unfollow(self) -> None:
        for disconnect in self._unconnect:
            disconnect()
        for source in (self._later, self._renaming):
            if source:
                GLib.source_remove(source)
        self._later = self._renaming = 0
        if self.editor is not None:
            self.editor.close(self._gives_up)
        self.comments.moved = self.comments.over = None
        self.windows.gone(self)

    def close(self) -> None:
        """Close it, unasked, with the dialog open in it, which would take the closing for its own."""
        self._leaves = True
        if self.question is not None:
            self.question.force_close()
        super().close()

    def leave(self) -> None:
        """The person closes it: what was typed for the document is kept first, and they are asked where a text that was written would go with it."""
        if not self._stays():
            self.close()

    def _closing(self, *given) -> bool:
        if not self._leaves and self._stays():  # the window's own button
            return True
        return super()._closing(*given)

    def _stays(self) -> bool:
        """Whether it does not close yet: what was typed is being kept, with whose answer the closing goes on, or the person is asked."""
        if self.form.waiting:
            def answered() -> None:
                if not self.closed and not self._stays():
                    self.close()
            self.form.answered = answered
            return True
        if self.editor is None or self.editor.keeping.rests:
            return self._asked_to_leave()

        def kept() -> None:
            self._keeping = False
            if not self.closed and not self._asked_to_leave():
                self.close()
        if not self._keeping:
            self._keeping = True
            self.editor.keep_first(kept)
        return True

    def _would_lose(self) -> bool:
        """Whether the text for the document goes with its editor, as it cannot be kept."""
        return self.editor is not None and self.editor.lost

    def _asked_to_leave(self) -> bool:
        """Have the person asked where a text goes with the window: a task's, and one for the document that cannot be kept. Whether one does."""
        text = self._would_lose()
        lost = [words for words, goes in ((_('A text you wrote for a task is not saved. It is lost if you close the window.'), self.tasks.unsaved),
                                          (_('A comment you wrote is not added. It is lost if you close the window.'), self.form.unsaved),
                                          (_('The text you wrote for the document cannot be kept as it is. It is lost if you close the window.'), text)) if goes]

        def leave() -> None:
            self._gives_up = text
            self.close()
        if lost and (self._leaving is None or self.question is not self._leaving):
            if self.question is not None:
                self.question.force_close()
            self.question = self._leaving = ask(self, _('Close Without Saving?'), '\n\n'.join(lost), 'leave', _('Close Without Saving'), leave, destructive=True, closed=self._answered)
        return bool(lost)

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
        return self.whole and not (self._later or self._under_way or self._renaming or self._busy or self._reading or self.tasks.busy or self.comments.busy or self._opening)

    def sessions_moved(self, session_ids: Collection[str]) -> None:
        """These sessions were renamed, looked at or deleted, or a run of theirs moved."""
        self.tasks.renamed(session_ids)
        self.recipients.sent.renamed(session_ids)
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
        if self.plan is None or self.tasks.unsaved or self.form.unsaved or self.editor is not None and self.editor.unsaved:  # it was gone as it was opened, from a line of a run that wrote it; or a text goes with it
            self.windows.window.say(_('This plan was deleted.'))
        self._gives_up = True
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
        self.left = TasksLeft(self._open_task, self.rest)
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=2, margin_start=12, margin_end=12, margin_bottom=6)
        for child in (self.finished, self.stands, self.at_work, self.author, self.unseen, self.left):
            box.append(child)
        return [box]

    def tool_parts(self) -> List[Gtk.Widget]:
        # Translators: a button over the document of a project's plan: the person writes on it themselves.
        self.edit_button = Gtk.Button(label=_('Edit'), visible=False)
        self.edit_button.connect('clicked', lambda _button: self.edit())
        self.start_button = self._start_button()
        return [self.edit_button, self.start_button]

    def _start_button(self) -> Gtk.Button:
        button = Gtk.Button(label=start_words(), visible=False)
        button.connect('clicked', lambda _button: self.start_agent())
        return button

    def page_parts(self) -> List[Gtk.Widget]:
        # Translators: a button in a plan that has no document yet, over its tasks.
        self.write_button = Gtk.Button(label=_('Write a Document'), visible=False)
        self.write_button.connect('clicked', lambda _button: self.edit())
        self.start_here = self._start_button()  # while the tools, which are for a document, are not there
        self.no_document = Adw.WrapBox(child_spacing=12, line_spacing=6, margin_bottom=12, visible=False)
        for button in (self.write_button, self.start_here):
            button.connect('notify::visible', lambda *_args: self.no_document.set_visible(self.write_button.get_visible() or self.start_here.get_visible()))
            self.no_document.append(button)
        self.tasks_page = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, visible=False)
        return [self.no_document, self.tasks_page]

    def framed(self, document: Gtk.Widget) -> Gtk.Widget:
        """The document or the text that is written, and over both what the editor has to say (`PlanEditor.head`)."""
        self.document = document
        self.pages = Gtk.Stack(vexpand=True)
        self.pages.add_child(document)
        self.head_place = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, visible=False)
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
        box.append(self.head_place)
        box.append(self.pages)
        return box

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
        # What was written and is not saved, while something else is shown.
        self.unsaved_words = _words()
        self.unsaved_words.set_hexpand(True)
        self.unsaved_edit = Gtk.Button(label=_('Edit'), valign=Gtk.Align.CENTER)
        self.unsaved_edit.connect('clicked', lambda _button: self.edit())
        # Translators: a button beside "You wrote a text that is not saved": asks first.
        self.discard_button = Gtk.Button(label=_('Discard…'), valign=Gtk.Align.CENTER)
        self.discard_button.connect('clicked', lambda _button: self.ask_discard())
        self.unsaved_line = Gtk.Box(spacing=12, visible=False)
        for each in (self.unsaved_words, self.unsaved_edit, self.discard_button):
            self.unsaved_line.append(each)
        self.bar.append(self.unsaved_line)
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
        if self.editor is not None:
            self.editor.newest_is(self._row(self.newest()))
        self.comments.take(self.plan['comments'])

    def draw_own(self) -> None:
        self._tell_all()  # a plan may be there no more, or again
        assert self.plan is not None
        self._place_tasks()
        self.tasks.draw(self.plan)
        self.workers.draw(self.plan)
        self._draw_every_agent()
        self._draw_marks()
        self._draw_linked()
        self.left.draw(self.plan)
        self._draw_side()
        self._draw_starts()
        self._go_to_task()

    # Starting an agent.

    def offers(self) -> Tuple[bool, bool]:
        """Whether an agent may be started to work on the plan or to do a task of it, and whether one to review a task."""
        project = self.directory.project(self.plan['projectId']) if self.plan is not None else None
        there = project is not None and project['archivedAt'] is None
        return there and self.plan is not None and self.plan['finishedAt'] is None, there

    def _offers_moved(self) -> None:
        """The projects are read anew: this one's may be archived now."""
        if self.plan is not None and not self.closed:
            self._draw_starts()
            self._draw_sending()
            self.tasks.redraw()

    def _draw_starts(self) -> None:
        offered, tools = self.offers()[0], bool(self.versions)
        for button, there, rest in ((self.start_button, tools, self.rest()), (self.start_here, not tools, self.tasks.rest())):
            describe(button, visible_line(self.plan['name']) if self.plan is not None else '')
            if not (offered and there):
                handed_on(button, rest)  # by what the window has, which is behind the main one once the button was pressed
            button.set_visible(offered and there)

    def start_agent(self, purpose: str = task_states.DO_TASK, task: Optional[dict] = None) -> None:
        """A new agent's tab on the plan, or for a `task` of it as it is shown, to do it or to review it (`task_states.DO_TASK`, `REVIEW`)."""
        plan = self.plan
        if plan is None:
            return
        if task is None:
            work, text = ALL_OF_IT, plan_messages.on_plan(plan)
        else:
            work, text = {'for': purpose, 'task': task['number']}, (plan_messages.to_review if purpose == task_states.REVIEW else plan_messages.to_do)(plan, task)
        self.windows.window.new_agent_on_plan(plan, work, text, task)

    def settle(self) -> None:
        """A text was read, which the tasks and the marks may have waited for."""
        if self.plan is not None:
            self.tasks.redraw()
            self._draw_every_agent()
            self._draw_marks()

    def rest(self) -> Gtk.Widget:
        """What the keyboard's focus goes to where the widget that has it goes."""
        return self.editor.view if self.editor is not None and self.editor.view.get_mapped() else self.scrolled

    def _place_tasks(self) -> None:
        """The tasks in the column, or in place of the document where there is none and none is written."""
        place, was = self.tasks_side if self.versions or self.editor is not None else self.tasks_page, self.tasks.get_parent()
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
        return super().nothing_words(version, text) if version not in (None, UNSAVED) else ''  # its tasks stand there; and of a text nothing is written yet

    def failures(self) -> List[str]:
        return [self._refused]

    def _row(self, version: Optional[int]) -> Optional[dict]:
        return next((row for row in self.versions if row['version'] == version), None)

    def _draw_bar(self) -> None:
        super()._draw_bar()
        if self.closed or self.plan is None:
            return
        if self._left is not None:  # a version was restored
            left, self._left = self._left, None
            self.left.tell(*left)
        self._draw_editing()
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
        if newest_one is None:
            words = ''
        elif approved is None:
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
        self.bar.set_visible(bool(self.versions) or self.unsaved_line.get_visible())

    def _offer_button(self, button: Gtk.Button, wanted: bool) -> None:
        if not wanted and button.has_focus():
            self.rest().grab_focus()
        button.set_visible(wanted)

    def _draw_top(self) -> None:
        """The line always in view, and who wrote the version shown."""
        newest_one, here = self.newest(), self._row(self.shown)
        if newest_one is None:
            words = ''
        elif self.shown == UNSAVED:
            # Translators: as "Version 3 shown · newest: 5 · approved: 4", while the text is shown that the person writes and has not saved.
            words = _('Your text shown · newest: {newest} · none approved').format(newest=newest_one) if self.approved is None else \
                _('Your text shown · newest: {newest} · approved: {approved}').format(newest=newest_one, approved=self.approved)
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
        """Escape does in the editor what Cancel does, and leaves no text behind that is being written in a task: the field is gone to, where a second one gives it up. In the form of a comment it is that which is given up."""
        if self.form.get_visible() and holds_focus(self.form):
            self.form.give_up()
            return
        if self.editor is not None and self.shown == UNSAVED:
            self.cancel_editing()
            return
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
        offered = self.whole and self.drawn is not None and self.drawn[0] == newest_one and bool(self.sections.get(newest_one or 0)) and self.pages.get_visible_child() is self.document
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
        self._check_diagrams()

    def _tell_all(self) -> None:
        super()._tell_all()
        self._check_diagrams()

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

    # The comments.

    def beside_sending(self) -> Beside:
        self.recipients = Recipients(self.session_names, self._draw_sending, self.rest)
        return self.recipients.beside

    def _takes_comments(self) -> bool:
        return self.editor is None and super()._takes_comments()

    def _commented(self) -> Optional[tuple]:
        return super()._commented() if self.editor is None else self._read_as

    def _offer_comments(self) -> None:
        if not self._takes_comments():
            for widget in (self.comment, self.listed.whole):
                handed_on(widget, self.rest())
        super()._offer_comments()
        if self._takes_comments() and self.drawn is not None:
            self._read_as = self.drawn[0], self._drawn_text

    def _comments_moved(self) -> None:
        """The editor is there now, or is gone."""
        self._offer_comments()
        self._draw_comments()

    def _draw_sending(self) -> None:
        if self.closed or self.plan is None:
            return
        there, ready, note = self.recipients.draw(self.plan, self.comments)
        label = _('Send Comments')
        starts = self._starts_with_comments()
        if starts != self._comments_start:
            self._comments_start = starts
            handed_on(self.listed.send, self.listed.whole if self.listed.whole.get_mapped() else self.rest())  # it does something else now
        if starts:
            # Translators: a button under the person's comments on a plan that no agent is at work on: opens a new agent's tab with them as its message.
            label, there, ready = _('Start an Agent With These'), bool(self.comments.unsent()), self.comments.settled
            note = _('Opens an agent’s tab with them as its message. They stay here until it is run.') if there else ''
        self.listed.offer(label, ready, note, there)
        describe(self.listed.send, visible_line(self.plan['name']) if starts else note)
        self._show_comments()

    def _starts_with_comments(self) -> bool:
        """Whether the comments are a new agent's to answer: none is at work on the plan, and one may be started."""
        return self.offers()[0] and self.plan is not None and not any(worker['taskId'] is not None for worker in self.plan['workers'])

    def _send_comments(self) -> None:
        """All of them as one message, on the version they are listed for: to the agent that is named under the button, or, where none is at work, in a new agent's tab, which carries them as it is run
        (`project_comment_store.carry`)."""
        of, to, these = self._commented(), self.recipients.to, self.comments.unsent()
        if of is None or not these or self.plan is None:
            return
        version, drawn = of
        text = plan_comments.project_message(these, version, drawn, self.plan['number'], self.plan['name'])
        if to is not None:
            self.comments.send(to, text)
        elif self._starts_with_comments() and self.comments.settled:
            self.windows.window.new_agent_on_plan(self.plan, ALL_OF_IT, text, comments=sorted(each['id'] for each in these))

    def _go_to_comment(self, each: dict) -> None:
        """In the text while that is written: where it has the words quoted as they stand there, else the heading they are under."""
        if not self._writes() or self.editor is None:
            super()._go_to_comment(each)
            return
        at = plan_comments.find(plan_comments.sought(each), self.editor.text()) if each['quote'] else None
        if at is None:
            at = next((heading.start for heading in self.editor.headings if heading.words == each['heading']), None) if each['heading'] else None
        if at is not None:
            self._uncover()
            self.editor.go_to(at)

    # The text that is written.

    def _writes(self) -> bool:
        """Whether the text itself stands in place of the document."""
        return self.editor is not None and self.shown == UNSAVED and self.against is None and not self._previewing

    def text(self) -> str:
        return self.editor.text() if self.editor is not None and self.shown == UNSAVED else super().text()

    def more_entries(self) -> List[tuple]:
        # Translators: among the versions of a plan's document in a list: the text the person is writing.
        return [(UNSAVED, _('Your text, not saved'))] if self.editor is not None else []

    def edit(self) -> None:
        """Edit, and Write a Document: the text that is being written; or the one that was kept, or else the version drawn, to begin with."""
        if self.editor is not None:
            at = self._place_in_preview()
            self._previewing, self.against = False, None
            self.show_version(UNSAVED)
            if at is not None:
                self.editor.go_to(at)
            self.editor.view.grab_focus()
            return
        if self._opening or self.plan is None:
            return
        self._opening = True
        version = self.shown if self.newest() is not None else None
        text = self.texts.get(version) if version is not None else ''
        keeping = self.windows.text_of(self.plan_id)

        def begin(found: Any, error: Any) -> None:
            self._opening = False
            if self.closed:
                return
            if error is not None or found is None and text is None:
                self._not_opened(error)
                return
            self.editor = PlanEditor(self, keeping, found['text'] if found is not None else text or '', found['from'] if found is not None else version, text if found is None else None,
                                     self._row(self.newest()), found.get('at') if found is not None else None)
            self._before_editing = version
            self.head_place.append(self.editor.head)
            self.pages.add_child(self.editor.page)
            self._previewing, self.against = False, None
            self._place_tasks()
            self._writer = None  # the keyboard's focus is the editor's
            self._comments_moved()
            self.show_version(UNSAVED)
            self.editor.view.grab_focus()
        keeping.begin(begin)

    def _not_opened(self, error: Any) -> None:
        if isinstance(error, ProjectPlanNotFoundError):
            self.removed()
        elif error is not None:
            self._refuse(error)
            self._draw_bar()
        else:
            self._read()

    def preview(self) -> None:
        """The text drawn as the document would be, under the heading the person was at."""
        if self.editor is None:
            return
        places = self.editor.measured().headings
        at = plan_text.above(places, self.editor.place()) if self._writes() else None
        self._left_at = at
        self._previewing = True
        self._chosen()
        if at is not None:
            self._section = UNSAVED, places[at].name
            self._go_to_wanted()

    def _place_in_preview(self) -> Optional[int]:
        """Where in the text the heading begins that the preview is under, None where the text is to stay where it was left."""
        if self.editor is None or self.drawn != (UNSAVED, None) or not self.whole or self.pages.get_visible_child() is not self.document:
            return None
        adjustment = self.scrolled.get_vadjustment()
        top, page = adjustment.get_value(), adjustment.get_page_size()
        under: Optional[int] = -1  # the place of the heading it is under, -1 before the first, None for one that is of no section
        for heading, place in zip(self.headings, self._places()):
            _x, over = heading.label.get_layout_offsets()
            found, at = heading.label.compute_point(self.page, Graphene.Point().init(0, over + heading.label.get_layout().index_to_pos(heading.at).y / Pango.SCALE))
            if not found:
                return None
            if at.y <= top + 1:
                under = place
            elif place == self._left_at and at.y < top + page and top >= adjustment.get_upper() - page - 1:
                return None  # the end is in sight, so the heading that was gone to is not at the top
        if under is None or under == (-1 if self._left_at is None else self._left_at):
            return None
        return self.editor.measured().headings[under].start if under >= 0 else 0

    def compare_with_newest(self) -> None:
        """Compare, where another version was written since: the text with that."""
        if self.editor is not None and self.editor.newest is not None:
            self.compare_with(self.editor.newest['version'])

    def _take_text(self) -> None:
        """The text as it is now, to be drawn and compared as a version is."""
        assert self.editor is not None
        text = self.editor.text()
        if self.texts.get(UNSAVED) != text:
            self._forget_text()
            self.texts[UNSAVED] = text
            self.sections[UNSAVED] = [{'level': each.level, 'words': each.words, 'name': each.name} for each in self.editor.measured().headings]
            self.renew_names()  # none that is being read of the text before is taken

    def _forget_text(self) -> None:
        for known in (self.texts, self.names, self.sections, self._draws):
            known.pop(UNSAVED, None)
        if self.drawn is not None and UNSAVED in self.drawn:
            self.drawn = None

    def show_version(self, version: int) -> None:
        if version != UNSAVED and self.editor is not None and not self.editor.unsaved and not self.editor.busy:
            self._end_editing()  # nothing was written
        super().show_version(version)

    def _show(self) -> None:
        if self._writes() and self.editor is not None:
            self._drawing += 1  # a comparison under way is of what was chosen before
            self._front(self.editor.page)
            self._list_anew(True)
            self._draw_bar()
            return
        if self.editor is not None and UNSAVED in (self.shown, self.against):
            self._take_text()
        super()._show()
        if self.drawn == (self.shown, self.against):
            self._front(self.document)
            self._list_anew(False)
            self._check_diagrams()

    def _draw(self, *given: Any) -> None:
        self._front(self.document)
        self._text_listed = False  # it lists its own headings
        super()._draw(*given)

    def _front(self, page: Gtk.Widget) -> None:
        """Have the text or the document in its place, with the tools that are of it."""
        if self.pages.get_visible_child() is page:
            return
        self.pages.set_visible_child(page)
        for tool in (self.copy, self.save, self.save_menu):
            if page is not self.document:
                handed_on(tool, self.rest())
                tool.set_visible(False)
        if page is self.document:
            self.copy.set_visible(True)
            self._offer_pictures()

    def _list_anew(self, of_text: bool) -> None:
        """Contents of the text, or of the document that is drawn, where they are of the other."""
        if of_text != self._text_listed:
            self._text_listed = of_text
            emptied(self.contents, self.rest())
            self.headings = []
            self._list_headings()
            self._draw_side()

    def _list_headings(self) -> None:
        """Contents: of the text while that is written, each row that stays kept."""
        if not self._writes() or self.editor is None:
            super()._list_headings()
            return
        found = [Heading(max(min(each.level, 4) - 2, 0), ' '.join(each.words.split()), None, index) for index, each in enumerate(self.editor.headings) if each.words.strip()][:MOST_HEADINGS]
        for index in reversed(range(len(found), len(self.headings))):
            row = self.contents.get_row_at_index(index)
            handed_on(row, self.rest())
            self.contents.remove(row)
        for index, heading in enumerate(found):
            if index >= len(self.headings):
                self.contents.append(self.heading_row(Gtk.Label(label=heading.words, xalign=0, wrap=True, wrap_mode=Pango.WrapMode.WORD_CHAR, margin_start=INDENT * heading.level)))
            elif (heading.level, heading.words) != (self.headings[index].level, self.headings[index].words):
                self.contents.get_row_at_index(index).word(heading.words, INDENT * heading.level)
        self.headings = found
        for widget in (self.contents_title, self.contents):
            widget.set_visible(bool(found))
        self.headings_listed()

    def go_to(self, heading: Heading) -> None:
        if heading.label is not None:
            super().go_to(heading)
        elif self.editor is not None and (places := self.editor.headings):  # one of the text
            self._uncover()
            self.editor.go_to(places[min(heading.at, len(places) - 1)].start)

    def _draw_banner(self) -> None:
        super()._draw_banner()
        if self.editor is not None and self.shown == UNSAVED:
            self.banner.set_revealed(False)  # the editor says it, and what can be done

    def _unsaved(self) -> Optional[dict]:
        """The text that is written and not saved: `from` which version, and when it was written on last (`at`); None for none."""
        if self.editor is not None:
            return {'from': self.editor.made_from, 'at': self.editor.at} if self.editor.unsaved else None
        return self.plan['unsaved'] if self.plan is not None else None

    def _draw_editing(self) -> None:
        """What the editor has to say where its text is shown; else how it is opened, and that a text is there."""
        up, versions = self.editor is not None and self.shown == UNSAVED, bool(self.versions)
        if self.editor is not None:
            self.editor.switched(not self._writes())
        if not up:
            handed_on(self.head_place, self.rest())
        self.head_place.set_visible(up)
        unsaved = None if up else self._unsaved()
        self._offer_button(self.edit_button, versions and not up and self.texts.get(self.shown) is not None)
        self._offer_button(self.write_button, not versions and not up and unsaved is None)
        if unsaved is None:
            handed_on(self.unsaved_line, self.rest())
            words = ''
        elif unsaved['from'] is None:
            words = _('A text you wrote is not saved. Last change: {time}.').format(time=when(unsaved['at']))
        else:
            # Translators: under a plan's document: a text that the person wrote, beginning with version {n}, is kept and is no version yet.
            words = _('A text you wrote from version {n} is not saved. Last change: {time}.').format(n=unsaved['from'], time=when(unsaved['at']))
        _said(self.unsaved_words, words)
        self.unsaved_line.set_visible(unsaved is not None)
        for each in (self.unsaved_edit, self.discard_button):
            describe(each, words)

    def _check_diagrams(self) -> None:
        """Which diagrams of the preview cannot be drawn: asked of the engine, and said over it."""
        if self.editor is None or self._writes() or self.drawn is None or self.drawn[0] != UNSAVED or UNSAVED not in self.names:
            return
        text, names, known, engine = self.texts.get(UNSAVED) or '', self.names[UNSAVED], diagram_block.drawings(), self.engine
        if (text, names) == self._checked_of:
            if self._checked is not None:
                self.editor.say_faults(self._checked)
            return
        self._checking += 1
        self._checked_of, self._checked = (text, names), None
        checking, found = self._checking, plan_text.diagrams(text)

        def work() -> None:
            faults, left, passing = [], named_diagrams.MOST, False
            for each in found:
                shown = names.get(each.source) if each.named else None
                if each.named and shown is None:
                    faults.append((each, _('This project has no diagram named {name}.').format(name=visible_line(each.source))))
                elif left and known is not None:
                    left -= 1
                    try:
                        error = engine.draw_diagram({'source': shown.source if shown is not None else each.source, 'scheme': 'light', 'check': True}).get('error')
                    except Exception:
                        log.debug('A diagram of a text could not be looked at', exc_info=True)
                        continue
                    if error is not None and error['reason'] != 'unavailable':
                        passing = passing or error['reason'] in diagram_block.PASSING
                        faults.append((each, visible_line(diagram_block.fault_words(error).split('\n')[0])[:FAULT_MOST]))
            GLib.idle_add(done, faults, passing)

        def done(faults: List[tuple], passing: bool) -> bool:
            if checking == self._checking and self.editor is not None:
                self._checked = faults
                if passing:  # asked again as the preview is chosen again
                    self._checked_of = None
                if not self._writes() and self.drawn is not None and self.drawn[0] == UNSAVED:
                    self.editor.say_faults(faults)
            return GLib.SOURCE_REMOVE
        if not found:
            done([], False)
        elif known is not None:
            known.submit('check', work)
        else:
            self.submit(work)

    # What the editor asks of the window.

    def asks(self, dialog: Adw.Dialog) -> None:
        self._asks(dialog)

    def text_looked(self) -> None:
        """Its text was measured, and its headings are known."""
        if self._writes():
            self._list_headings()
            self._draw_side()

    def text_changed(self) -> None:
        """It has another text, which the person did not type."""
        self._show()

    def text_saved(self, answer: dict) -> None:
        """It is a version, or is as the newest is: that is shown, and the tasks it left without their section are named."""
        version = answer['version']['version'] if answer['version'] is not None else None
        if version is not None:
            self._told = max(self._told or 0, version)
        self._end_editing()
        self.left.tell(version or 0, answer['tasksLeft'])
        self._closed_with(None, version)

    def _closed_with(self, unsaved: Optional[dict], version: Optional[int]) -> None:
        """The editor is closed: this version is shown, and a text is kept as `unsaved` says, until the plan is read again."""
        if self.plan is not None:
            self.plan = {**self.plan, 'unsaved': unsaved}
        self._place_tasks()
        self.shown = version
        self._chosen()
        self.scrolled.grab_focus()
        self.changes_over()

    def _end_editing(self) -> None:
        """The editor is taken out of the window; what was typed is kept."""
        editor, self.editor = self.editor, None
        if editor is None:
            return
        self._previewing = False
        self._checking += 1
        self._checked_of = None
        self._front(self.document)
        handed_on(editor.head, self.scrolled)
        self.head_place.set_visible(False)
        self.head_place.remove(editor.head)
        editor.close()
        self.pages.remove(editor.page)
        self._forget_text()
        if self.against == UNSAVED:
            self.against = None
        if self.shown == UNSAVED:
            self.shown = self.newest()
        self._comments_moved()

    def cancel_editing(self) -> None:
        """Cancel, and Escape in the editor: asked first where something was written, which is kept unless the person says otherwise."""
        editor = self.editor
        if editor is None or editor.busy or self.question is not None:
            return
        if self._would_lose():
            self.question = ask(self, _('Discard This Text?'), _('The text you wrote for the document cannot be kept as it is. It is lost if you close the editor.'), 'discard', _('Discard'),
                                self._discard, destructive=True, closed=self._answered)
            return
        if not editor.touched or not editor.unsaved:
            self._keep_for_later()
            return
        # Translators: a question as the person closes the editor of a plan with a text that is not saved, and its two answers.
        dialog = Adw.AlertDialog(heading=_('Keep This Text for Later?'), body=_('It is not saved as a version. Kept, it is there when you choose Edit again, also after you quit Tureen.'))
        dialog.add_response('discard', _('Discard'))
        dialog.add_response('keep', _('Keep for Later'))
        dialog.set_response_appearance('discard', Adw.ResponseAppearance.DESTRUCTIVE)
        dialog.set_default_response('keep')
        dialog.set_close_response('keep')

        def answered(_dialog: Adw.AlertDialog, response: str) -> None:
            self._answered()
            if not self.closed:
                (self._discard if response == 'discard' else self._keep_for_later)()
        dialog.connect('response', answered)
        self.question = dialog
        dialog.present(self)

    def _keep_for_later(self) -> None:
        """Close the editor once its text is kept. Where it cannot be, the editor stays, which says so then."""
        editor = self.editor

        def kept() -> None:
            if not self.closed and self.editor is editor and not self._would_lose():
                self._stop_editing()
        if editor is None or editor.keeping.rests:
            kept()
        else:
            editor.keep_first(kept)

    def _stop_editing(self, keeps: bool = True) -> None:
        unsaved = self._unsaved() if keeps else None
        self._end_editing()
        self._closed_with(unsaved, self._before_editing if self._before_editing is not None and self.keeps_version(self._before_editing) else self.newest())

    def _discard(self) -> None:
        """What is written is given up, in the store too."""
        if self.editor is None:
            return
        self.editor.give_up(lambda: self._stop_editing(False))

    def ask_discard(self) -> None:
        """Discard…, beside a text that is not saved: asked of that one, and of none another window keeps meanwhile."""
        heading, body = _('Discard This Text?'), _('What you wrote is deleted. This cannot be undone.')
        if self.question is not None or self._opening:
            return
        if self.editor is not None:
            self.question = ask(self, heading, body, 'discard', _('Discard'), self._discard, destructive=True, closed=self._answered)
            return
        self._opening = True
        keeping = self.windows.text_of(self.plan_id)

        def given_up(error: Any) -> None:
            if self.closed:
                return
            if error is not None:
                self._refuse(error)
            elif self.plan is not None:
                self.plan = {**self.plan, 'unsaved': None}
                self.changes_over()
            self._draw_bar()

        def asked(found: Any, error: Any) -> None:
            self._opening = False
            if self.closed or self.question is not None:
                return
            if error is not None or found is None:
                self._not_opened(error)
                return
            self.question = ask(self, heading, body, 'discard', _('Discard'), lambda: keeping.give_up(given_up), destructive=True, closed=self._answered)
        keeping.begin(asked)

    def _open_task(self, number: int) -> None:
        """Open, at a task that has no section any more."""
        if self.tasks_side.get_visible():
            self.split.set_show_sidebar(True)
        self.tasks.open(number)

    def show_task(self, number: int) -> None:
        """Open a task in the list, as soon as the plan is read."""
        self._task = number
        self._go_to_task()

    def _go_to_task(self) -> None:
        if self._task is not None and self.plan is not None:
            number, self._task = self._task, None
            self._open_task(number)

    def _press_save(self) -> bool:
        if self.editor is None or self.shown != UNSAVED or self.question is not None or holds_focus(self.tasks):  # where a task's text may be written
            return False
        self.editor.press_save()
        return True

    def _press_link(self) -> bool:
        if self.editor is None or not self._writes() or holds_focus(self.tasks):
            return False
        self.editor.ask_link()
        return True

    # Its menu.

    def _fresh(self, then: Callable[[dict], None]) -> None:
        """`then(plan)` with the plan as it is now, for a question."""
        self._ask(self._plan_now, then)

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
            if plan['unsaved'] is not None or self.editor is not None and self.editor.unsaved:
                lines.append(_('The text you wrote for it and did not save is deleted too.'))
            if plan['comments']:
                count = len(plan['comments'])
                # Translators: in the question before a plan is deleted.
                lines.append(ngettext('{n} comment that no agent has read is deleted too.', '{n} comments that no agent has read are deleted too.', count).format(n=count))
            self.question = ask(self, _('Delete “{plan}”?').format(plan=visible_line(plan['name'])), '\n\n'.join(lines), 'delete', _('Delete'), self._delete,
                                destructive=True, closed=self._answered)
        self._fresh(asked)

    def _delete(self) -> None:
        def made(_answer: Any, error: Any) -> None:
            self._busy = False
            if self.closed:
                return
            if error is None or isinstance(error, ProjectPlanNotFoundError):
                self._gives_up = True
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
