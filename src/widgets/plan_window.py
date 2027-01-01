"""The plan's window (step 14, WP-332): a session's plan document at full size, beside the main window, so that it can be
read next to the run's timeline. It is read here and never edited.

**Whose it is.** One for a session, made by the view that draws the session's timeline, the Agents tab or the Activity
window's page of a session (`agent_view.AgentRows.open_plan`), from the Plan panel's Open Plan, the timeline's line of a version
and the plan's question's card; opened again, it is raised, at the version asked for. It is a window of the application, over
none. It closes with that view (the tab closed, the window or the application ending), and once the engine no longer has the
session, whoever removed it; its owner is told by nothing but `rows.plan_window`, None from then on.

**What it shows.** The document as a reply is drawn (`MarkdownView`). Beside it its headings, each a row that brings its heading
into view (**Contents**), and the session's checklist (**Steps**, `timeline.PlanDrawing`); the column folds away in a narrow
window. Every version kept, each with what it is in words (`version_words`), one that cleared the document among them, which
shows a line in place of a text. With **Compare with** another version, the document is drawn block by block
(`plan_compare`), each that is not as it was there marked in words, read with the block by a reader of the screen, and with a
bar at its side; one changed with its text of before folded under it; a line counts them, and Previous Change and Next Change
go from one to the next.

**What moves.** Nothing the person chose, and not the place they read at: a version written meanwhile is offered in a banner.
**Copy** and **Save as Markdown…** take the version shown, as it was written. Of a version with a diagram that can be drawn,
which is asked of the engine once it is shown, the second is a menu: as written, or with the diagrams as SVG or PNG images in
files beside the document, in a folder the person chooses (WP-399, `plan_pictures`).

**A diagram the document shows by its name** (WP-401, `named_diagrams`) is drawn at its newest version, and in the version that was
approved at the one it was approved with, a line saying where a newer one exists; drawn again in its place as the agent draws it
again. Its **Open** is its own window with its versions. **Copy** gives the block as it was written, a saved file the diagram itself.

**Restore This Version** (WP-418), at a version with a text that is not the session's document as it stands, one that cleared it
among those: the engine writes its text as the newest version (`sessions/restorePlanDocument`), which is then the one shown. It asks nothing, since
every version stays. While a run of the session is at work or waits it is off, and its tooltip says why.

**The plan's question,** while it waits, is answered here as on its card, through the same `Answering`: the bar's buttons send
the timeline's `answer`, and may be pressed when the card's may. They are offered at the version the question asks about
alone. What a refused answer says is said here too (`Answering.failure`).

**The answer a question is about** (WP-477), where that would take the place of a version the agent had not read whole, is one more entry of both drop-downs while the question waits (`ANSWER`, a
number that stands for it in this module alone): with the text the question carries, compared, copied and saved as a version is, and with no number anywhere. The card's **Compare** opens it against that
version. It takes no comments, whose message names a version by its number. Approved, it is the version it was kept as, in the place it was read at; answered in any other way it is gone, and the newest
version shown (`_follow_answer`).

**Comments** (WP-333; `plan_comment_list`, whose module says how a passage is read). Words of the version shown are selected
and commented with **Comment**, by the button, its shortcut (`COMMENT_KEYS`) or the menu of the words; **Comment on the Whole
Plan** quotes none, and a diagram has a **Comment** of its own in its bar, which quotes its source (WP-398). While two versions are compared the blocks of the version shown take comments, those removed and those of
before do not. They are listed under the steps, and one button sends them all, its words saying where: with the plan's
question's answer Send Back, to the run at work, or into the tab's next message. They are the tab's (`rows.comments`), and
the Activity window's page, which has none, offers no comment.

It reads the engine on a worker: the session, its plan and the versions (`sessions/planDocument`) once, and again as the
owner's runs write a version, answer the question or end (`moved`) and as the engine says the session changed; and the text of a
version by its number, once. An answer to a read that a later one replaced is not drawn."""
from gettext import gettext as _, ngettext
import logging
from types import SimpleNamespace
from typing import Any, Dict, List, Optional

from gi.repository import Adw, Gio, GLib, GObject, Graphene, Gtk, Pango

from .. import diagram_block, named_diagrams, plan_comments, plan_compare, run_words
from ..engine import events as ev
from ..engine import reader as rd
from ..diagrams import files
from ..export import choose_save, plan_file_name
from ..history import display_chat_title
from ..markdown_syntax import diagrams as diagrams_of, named_blocks
from ..markdown_view import Heading, MarkdownView
from ..named_diagrams import Names
from . import timeline as tl
from .answering import compacting, newest, open_questions, waits
from .feedback import copy_text, toast
from .plan_comment_list import (NEXT, RUN, CommentForm, CommentList, diagrams, emptied, handed_on, located, on_diagram, pieces,
                                selectable, selected, shown_at)
from .plan_question import APPROVE, REVISE, STOP, answer_text, asked, plan_question, replaced
from .versions import Choice, newest_of, version_words

log = logging.getLogger(__name__)

# The window's least width and height, as the Activity window's; and the width under which the side column folds away.
LEAST = (360, 400)
FOLDS = 'max-width: 700sp'
# The most headings listed.
MOST_HEADINGS = 500
# How far each level of heading stands in, in pixels.
INDENT = 12
# What stands among the versions of this window for the answer the plan's question asks about (WP-477). Versions count from 1; no call and no other module is given this.
ANSWER = 0
# The most diagrams of a version looked at for one that can be drawn.
MOST_CHECKED = 20
# The shortcut that opens the form for a comment on the words selected, or with none on the whole plan.
COMMENT_KEYS = '<Control><Alt>m'


def _words(*classes: str) -> Gtk.Label:
    return Gtk.Label(xalign=0, wrap=True, wrap_mode=Pango.WrapMode.WORD_CHAR, visible=False, css_classes=list(classes))


def _said(label: Gtk.Label, words: str) -> None:
    label.set_text(words)
    label.set_visible(bool(words))


def _version(item) -> Optional[int]:
    """The version of the plan document an item of a run says was written, or cleared it; None for any other item."""
    content = item.fields.get('content')
    if item.fields.get('activityType') != run_words.PLAN_DOCUMENT or not isinstance(content, dict):
        return None
    version = content.get('version')
    return version if type(version) is int else None


def mark_words(mark: str) -> str:
    """The mark of a block that is not the same in the version compared with, in words."""
    return {plan_compare.ADDED: _('Added'), plan_compare.REMOVED: _('Removed'),
            plan_compare.CHANGED: _('Changed')}[mark]


def counted_words(version: int, found: plan_compare.Comparison) -> str:
    """The line over a document compared with another version, or with the answer (`ANSWER`)."""
    counts = [ngettext('{n} added', '{n} added', found.added).format(n=found.added) if found.added else '',
              ngettext('{n} removed', '{n} removed', found.removed).format(n=found.removed) if found.removed else '',
              ngettext('{n} changed', '{n} changed', found.changed).format(n=found.changed) if found.changed else '']
    if not any(counts):
        return _('No differences')
    if version == ANSWER:
        # Translators: over a version of a plan document compared with an agent's answer that may take its place; {counts} is like "3 added, 1 removed".
        return _('Compared with the answer: {counts}').format(counts=', '.join(each for each in counts if each))
    # Translators: over a plan document compared with another version of it; {counts} is like "3 added, 1 removed".
    return _('Compared with version {n}: {counts}').format(n=version, counts=', '.join(each for each in counts if each))


class Change(Gtk.Box):
    """A block that is not as it was: its mark in words over it, told with it to a reader of the screen (a group of that
    name), a bar at its side, and for one changed what it was, folded."""

    def __init__(self, entry: plan_compare.Entry, links: str, links_before: str, names: Names, names_before: Names,
                 opened) -> None:
        super().__init__(orientation=Gtk.Orientation.VERTICAL, spacing=6, accessible_role=Gtk.AccessibleRole.GROUP,
                         css_classes=['plan-change', f'plan-{entry.mark}'])
        self.entry = entry
        self.mark = mark_words(entry.mark)
        self.update_property([Gtk.AccessibleProperty.LABEL], [self.mark])
        self.append(Gtk.Label(label=self.mark, xalign=0, css_classes=['caption-heading']))
        self.view = MarkdownView(plan_compare.drawable(entry.text, links_before if entry.mark == plan_compare.REMOVED
                                                       else links))
        self.append(self.view)
        self.before: Optional[Gtk.Expander] = None
        self._opens = opened
        self.name(names, names_before)
        if entry.before is not None:
            # Translators: under a block of a plan document that was changed: opens to the block as it was.
            self.before = Gtk.Expander(label=_('Before'))
            self._links = links_before
            self.before.connect('notify::expanded', self._opened)
            self.append(self.before)

    def _opened(self, expander: Gtk.Expander, _spec: Any) -> None:
        if expander.get_child() is None and self.entry.before is not None:
            before = MarkdownView(plan_compare.drawable(self.entry.before, self._links))
            before.set_names(self._names_before, self._opens)
            expander.set_child(before)

    def name(self, names: Names, names_before: Names) -> None:
        """What the names of diagrams are in the version shown, and in the one before."""
        self._names_before = names_before
        self.view.set_names(names_before if self.entry.mark == plan_compare.REMOVED else names, self._opens)
        before = self.before.get_child() if self.before is not None else None
        if isinstance(before, MarkdownView):
            before.set_names(names_before, self._opens)


def about_words(version: int) -> str:
    """What the plan's question is about, where something else is shown."""
    if version == ANSWER:
        # Translators: in the window of a plan document: the plan to approve is the agent's answer, which is no version yet.
        return _('The question is about the answer.')
    # Translators: in the window of a plan document, at another version than the one to approve.
    return _('The question is about version {n}.').format(n=version)


class PlanWindow(Adw.Window):
    """See the module. Made by `rows` (`agent_view.AgentRows`), for its session, at a `version` of its document, or at the answer its question asks about (None) `against` a version."""
    __gtype_name__ = 'TureenPlanWindow'

    def __init__(self, rows, session_id: str, version: Optional[int], against: Optional[int] = None) -> None:
        root = rows.timeline.get_root()
        super().__init__(application=root.get_application() if isinstance(root, Gtk.Window) else None, title=_('Plan'),
                         default_width=960, default_height=720, width_request=LEAST[0], height_request=LEAST[1])
        self.rows, self.engine, self.session_id = rows, rows.engine, session_id
        diagram_block.tell(rows.engine)
        self.closed = False
        self.versions: List[dict] = []  # as the engine lists them, newest first
        self.texts: Dict[int, Optional[str]] = {}  # each version's as read, None for one no longer kept
        self.shown: int = ANSWER if version is None else version  # the version chosen, and the one it is compared with
        self.against = against
        self._over: Optional[tuple] = None  # the question whose answer is an entry: (its run, its id, the version it would take the place of)
        self.drawn: Optional[tuple] = None  # the two as drawn
        self.approved: Optional[int] = None
        self._found: Optional[plan_compare.Comparison] = None  # the comparison drawn
        self.changes: List[Change] = []  # the blocks not as they were, in order, and the one gone to
        self.at: Optional[int] = None
        self._told: Optional[int] = None  # the newest version the person knows of
        self._plan: Optional[dict] = None  # the session's checklist as read, and as drawn
        self._steps: Any = None
        self._key: Any = None
        self._asked = self._known = self._drawing = 0  # the reads asked for, and the one the versions are of
        self._reading: set = set()  # the versions whose text is being read
        # What the names of diagrams are in each version read (WP-401), and the versions the approval names.
        self.names: Dict[int, Names] = {}
        self._approved_diagrams: dict = {}
        self._project: Optional[str] = None  # the one the session is in, whose diagrams a name is looked for among last (WP-468)
        self._naming = 0
        self._trouble = ''  # why the document could not be read
        self._question: Optional[str] = None  # the id of the question on the bar
        self._subscription: Optional[int] = None
        self._views: List[MarkdownView] = []  # the version shown as it is drawn, and its text
        self._drawn_text = ''
        self._draws: Dict[int, bool] = {}  # whether a version has a diagram that can be drawn, once that is known
        self._looking = 0  # the source that looks at what is selected
        self._restoring = False  # a version is being restored
        rows.answers.failure = ''  # one said before is the owner's
        self.comments = rows.comments
        self._build()
        if self.comments is not None:
            self.comments.failure = ''
            self.comments.changed = self._draw_comments
        # A label's or a code block's selection takes the desktop's primary selection, and one that loses it is cleared:
        # there is one at a time, and this is told of each.
        self._primary = self.get_primary_clipboard()
        self._primary_heard = self._primary.connect('changed', lambda _clipboard: self._selection_moved())
        self.connect('close-request', self._closing)
        self.set_focus(self.scrolled)
        self._listen()
        self.moved()
        if not self._asked:
            self._read()

    # The widgets.

    def _build(self) -> None:
        self.toast_overlay = Adw.ToastOverlay()  # `feedback.toast` finds it
        view = Adw.ToolbarView()
        header = Adw.HeaderBar()
        self.toggle = Gtk.ToggleButton(icon_name='tureen-sidebar-symbolic', tooltip_text=_('Toggle Sidebar'))
        self.toggle.update_property([Gtk.AccessibleProperty.LABEL], [_('Toggle Sidebar')])
        header.pack_start(self.toggle)
        view.add_top_bar(header)
        # The versions and what is done with the one shown: a line that wraps in a narrow window.
        self.choice = Choice(_('Version'), self.show_version)
        self.compared = Choice(_('Compare with'), self.compare_with)
        compared = Gtk.Box(spacing=6)
        # Translators: before a drop-down of the versions of a plan document.
        compared.append(Gtk.Label(label=_('Compare with')))
        compared.append(self.compared)
        self.copy = Gtk.Button(label=_('Copy'), sensitive=False)
        self.copy.connect('clicked', lambda button: copy_text(button, self.text()))
        self.save = Gtk.Button(label=_('Save as Markdown…'), sensitive=False)
        self.save.connect('clicked', lambda _button: self.save_as())
        # In its place where the version shown has a diagram that is drawn.
        kinds = Gio.Menu()
        # Translators: these three are a menu of Save as Markdown…: the plan as it was written, or with its diagrams as images.
        for words, kind in ((_('As Written'), ''), (_('With SVG Images'), files.SVG), (_('With PNG Images'), files.PNG)):
            kinds.append(words, f'saving.save::{kind}')
        self.save_menu = Gtk.MenuButton(label=_('Save as Markdown…'), menu_model=kinds, visible=False)
        action = Gio.SimpleAction.new('save', GLib.VariantType.new('s'))
        action.connect('activate', lambda _action, kind: self.save_pictures(kind.get_string()) if kind.get_string()
                       else self.save_as())
        saving = Gio.SimpleActionGroup()
        saving.add_action(action)
        self.save_menu.insert_action_group('saving', saving)
        tools = Adw.WrapBox(child_spacing=12, line_spacing=6, margin_start=12, margin_end=12, margin_bottom=6)
        # Translators: a button that opens a form to comment on the words selected in a plan document.
        self.comment = Gtk.Button(label=_('Comment'), sensitive=False, visible=False)
        self.comment.connect('clicked', lambda _button: self._comment())
        # Translators: a button that makes the older version of a plan document that is shown the newest one again.
        self.restore = Gtk.Button(label=_('Restore This Version'), visible=False)
        self.restore.connect('clicked', lambda _button: self._restore())
        for child in (self.choice, compared, self.copy, self.save, self.save_menu, self.restore, self.comment):
            tools.append(child)
        view.add_top_bar(tools)
        self.banner = Adw.Banner(button_label=_('Show It'), revealed=False)
        self.banner.connect('button-clicked', lambda _banner: self._show_newest())
        view.add_top_bar(self.banner)
        # The side column.
        side = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=12, margin_top=12, margin_bottom=12, margin_start=6,
                       margin_end=6)
        # Translators: over the headings of a plan document.
        self.contents_title = Gtk.Label(label=_('Contents'), xalign=0, margin_start=6, css_classes=['caption-heading'])
        self.contents = Gtk.ListBox(selection_mode=Gtk.SelectionMode.NONE, css_classes=['navigation-sidebar'])
        self.contents.update_property([Gtk.AccessibleProperty.LABEL], [_('Contents')])
        self.contents.connect('row-activated', lambda _box, row: self.go_to(self.headings[row.get_index()]))
        self.headings: List[Heading] = []
        self.steps = tl.PlanDrawing(_('Steps'))
        self.steps.set_margin_start(6)
        self.steps.set_visible(False)
        self.listed = CommentList(self._go_to_comment, self._edit_comment, self._remove_comment, self._send_comments)
        for child in (self.contents_title, self.contents, self.steps, self.listed):
            side.append(child)
        # The document: its versions compared in one box, or one drawn whole.
        self.view = MarkdownView()
        self.changed = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=12, visible=False)
        self.nothing = _words('dim-label')
        page = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, margin_top=12, margin_bottom=24, margin_start=12, margin_end=12)
        for child in (self.nothing, self.view, self.changed):
            page.append(child)
        self.page = Adw.Clamp(child=page, maximum_size=840)
        self.scrolled = Gtk.ScrolledWindow(child=self.page, vexpand=True, focusable=True,
                                           hscrollbar_policy=Gtk.PolicyType.NEVER)
        self.scrolled.update_property([Gtk.AccessibleProperty.LABEL], [_('Plan document')])
        self.counted = _words()
        # Read out by a reader of the screen as it changes, which the focus, left on the button, would not say.
        self.place = Gtk.Label(xalign=0, visible=False, css_classes=['dim-label'], accessible_role=Gtk.AccessibleRole.STATUS)
        self.previous = Gtk.Button(label=_('Previous Change'))
        self.next = Gtk.Button(label=_('Next Change'))
        self.previous.connect('clicked', lambda _button: self._go((self.at or 0) - 1))
        self.next.connect('clicked', lambda _button: self._go(0 if self.at is None else self.at + 1))
        self.compare_line = Adw.WrapBox(child_spacing=12, line_spacing=6, margin_start=12, margin_end=12, margin_top=6,
                                        margin_bottom=6, visible=False)
        for child in (self.counted, self.previous, self.next, self.place):
            self.compare_line.append(child)
        content = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
        content.append(self.compare_line)
        content.append(self.scrolled)
        self.split = Adw.OverlaySplitView(
            min_sidebar_width=200, max_sidebar_width=300, content=content,
            sidebar=Gtk.ScrolledWindow(child=side, hscrollbar_policy=Gtk.PolicyType.NEVER))
        self.split.bind_property('show-sidebar', self.toggle, 'active',
                                 GObject.BindingFlags.BIDIRECTIONAL | GObject.BindingFlags.SYNC_CREATE)
        self.split.connect('notify::collapsed', lambda *_args: self._draw_side())
        view.set_content(self.split)
        view.add_bottom_bar(self._make_bar())
        self.toast_overlay.set_child(view)
        self.set_content(self.toast_overlay)
        narrow = Adw.Breakpoint.new(Adw.BreakpointCondition.parse(FOLDS))
        narrow.add_setter(self.split, 'collapsed', True)
        self.add_breakpoint(narrow)
        keys = Gtk.ShortcutController(scope=Gtk.ShortcutScope.MANAGED)
        for trigger, does in (('Escape', self._escape), ('<Control>w', self.close), (COMMENT_KEYS, self._comment)):
            keys.add_shortcut(Gtk.Shortcut(trigger=Gtk.ShortcutTrigger.parse_string(trigger),
                                           action=Gtk.CallbackAction.new(lambda *_args, does=does: does() or True)))
        self.add_controller(keys)
        # The same in the menu of the words selected.
        self.can_comment = Gio.SimpleAction(name='comment', enabled=False)
        self.can_comment.connect('activate', lambda *_args: self._comment())
        actions = Gio.SimpleActionGroup()
        actions.add_action(self.can_comment)
        self.insert_action_group('plan', actions)
        self.menu = Gio.Menu()
        self.menu.append(_('Comment'), 'plan.comment')

    def _make_bar(self) -> Gtk.Widget:
        """The plan's question while it waits, and under it why an answer was refused or a version not read."""
        bottom = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6, margin_start=12, margin_end=12)
        self.bar = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6, margin_top=6, margin_bottom=6, visible=False,
                           accessible_role=Gtk.AccessibleRole.GROUP)
        self.asks = _words('heading')
        self.other = Gtk.Box(spacing=12, visible=False)
        self.other_words = _words()
        self.other_words.set_hexpand(True)
        self.other_button = Gtk.Button(label=_('Show It'), valign=Gtk.Align.CENTER)
        self.other_button.connect('clicked', lambda _button: self._show_asked())
        self.other.append(self.other_words)
        self.other.append(self.other_button)
        # The words of a plan sent back, asked for once the button is pressed.
        self.words_box = Gtk.Box(spacing=6, visible=False)
        self.words = Gtk.Entry(placeholder_text=_('What to change'), hexpand=True)
        self.words.update_property([Gtk.AccessibleProperty.LABEL], [_('What to change')])
        self.words.connect('activate', lambda _entry: self._answer(REVISE))
        self.send = Gtk.Button(label=_('Send Back'))
        self.send.connect('clicked', lambda _button: self._answer(REVISE))
        self.words_box.append(self.words)
        self.words_box.append(self.send)
        self.answers = Adw.WrapBox(child_spacing=6, line_spacing=6, align=1.0, visible=False)
        self.stop = Gtk.Button(label=_('Stop'))
        self.stop.connect('clicked', lambda _button: self._answer(STOP))
        self.revise = Gtk.Button(label=_('Send Back With Words…'))
        self.revise.connect('clicked', lambda _button: self._ask_words())
        self.approve = Gtk.Button(label=_('Approve'), css_classes=['suggested-action'])
        self.approve.connect('clicked', lambda _button: self._answer(APPROVE))
        for button in (self.stop, self.revise, self.approve):
            self.answers.append(button)
        self.chosen = _words('dim-label')
        self.note = _words('dim-label')
        for child in (self.asks, self.other, self.words_box, self.answers, self.chosen, self.note):
            self.bar.append(child)
        self.failure = _words('error')
        self.failure.set_selectable(True)
        self.failure.set_margin_bottom(6)
        self.form = CommentForm(lambda: self.scrolled.grab_focus())
        bottom.append(self.form)
        bottom.append(self.bar)
        bottom.append(self.failure)
        return bottom

    # Reading.

    def _listen(self) -> None:
        try:
            self._subscription = self.engine.listen_sessions(
                lambda item: GLib.idle_add(self._noticed, item.get('contextIds') or []))
        except Exception:
            log.warning('The plan’s window does not follow its session', exc_info=True)

    def _noticed(self, sessions) -> bool:
        if not self.closed and self.session_id in sessions:
            self._read()
        return False

    def rejoin(self) -> None:
        """Attached again after a lost connection, which ended what was listened to."""
        if not self.closed:
            self._listen()
            self._read()

    def _run(self):
        return newest(self.rows.timeline)

    def moved(self) -> None:
        """The owner's runs or answers moved: read again where the newest run, how it stands, the versions it wrote or the
        answers to its question are not as they were; and the question's bar and the steps drawn."""
        if self.closed:
            return
        reader = self._run()
        if reader is not None:
            items = list(run_words.walk(reader.root))
            key = (reader.task_id, reader.root.fields.get('state'),
                   max((_version(item) or 0 for item in items), default=0),
                   sum((item.fields.get('content') or {}).get('version') or 0 for item in items
                       if item.fields.get('activityType') in (run_words.NAMED_DIAGRAM, run_words.PROJECT_DIAGRAM)),
                   sum(1 for item in items if item.kind == rd.CUSTOM and item.fields.get('name') == ev.PLAN_ANSWERED))
            if key != self._key:
                self._key = key
                self._read()
        self._follow_answer()
        self._offer()
        self._draw_steps()
        self._draw_bar()

    def _read(self) -> None:
        self._asked += 1
        asked_now, engine, session = self._asked, self.engine, {'contextId': self.session_id}

        def read():
            found = engine.get_session(session)
            if found is None:
                return None
            return found, engine.session_plan_document(session)['versions'], engine.session_plan(session)

        def done(result, error):
            if self.closed or asked_now != self._asked:
                return
            if error is not None:
                self._failed(error)
                return
            if result is None:
                self.close()  # the session was removed
                return
            found, self.versions, plan = result
            self._project = found.get('projectId')
            self._known = asked_now
            self._trouble = ''
            self._plan = plan.get('plan')
            self.approved = (plan.get('approval') or {}).get('version')
            self._approved_diagrams = (plan.get('approval') or {}).get('diagrams') or {}
            title = tl.plain(display_chat_title(found.get('title') or ''))
            # Translators: the title of the window with a session's plan document; {title} is the session's.
            self.set_title(_('Plan · {title}').format(title=title) if title else _('Plan'))
            newest_one = self.newest()
            if self._told is None:
                self._told = newest_one or 0
            self._follow_answer()
            self._offer()
            self._draw_banner()
            self._draw_steps()
            self.renew_names()
            self._show()
        self.rows.call(read, done)

    def _failed(self, error) -> None:
        log.warning('The plan of session %s could not be read: %s', self.session_id, error)
        self._trouble = _('The plan could not be read: {0}').format(error)
        self._draw_failure()

    def _need(self, version: int) -> bool:
        """Whether a version's text is read; read now where it is not."""
        if version in self.texts:
            return True
        if version == ANSWER:
            return False  # its question carries it
        if version not in self._reading:
            self._reading.add(version)
            engine, params = self.engine, {'contextId': self.session_id, 'version': version}

            def done(result, error):
                self._reading.discard(version)
                if self.closed:
                    return
                if error is not None:
                    self._failed(error)
                    return
                self.texts[version] = (result.get('document') or {}).get('text')
                self._follow_answer()
                self._show()
            self.rows.call(lambda: engine.session_plan_document(params), done)
        return False

    # The diagrams it shows by their names.

    def _read_names(self, versions: List[int], done) -> None:
        """What the names in these versions are now: in the approved one as it was approved, else the newest of each."""
        engine, session, approved, project = self.engine, self.session_id, self.approved, self._project
        texts = [(version, self.texts.get(version) or '', self._approved_diagrams if version == approved else None)
                 for version in versions]
        self.rows.call(lambda: {version: named_diagrams.read(engine, session, text, names, project)
                                 for version, text, names in texts}, done)

    def _need_names(self, version: int) -> bool:
        """Whether a version's names are read; read now where they are not, once it is known which version is approved."""
        if version in self.names:
            return True
        if not named_blocks(self.texts.get(version) or ''):
            self.names[version] = {}
            return True
        if self._told is not None and ('names', version) not in self._reading:
            self._reading.add(('names', version))
            naming = self._naming

            def done(result, error):
                self._reading.discard(('names', version))
                if self.closed:
                    return
                if error is not None:
                    self._failed(error)
                    return
                if naming != self._naming:  # renewed since it was asked: approved, or a diagram drawn again
                    self._need_names(version)
                    return
                self.names.update(result)
                self._show()
            self._read_names([version], done)
        return False

    def renew_names(self) -> None:
        """The names read again: a diagram may have a newer version, or the plan be approved now. The document stays where it
        is."""
        self._naming += 1
        naming = self._naming
        versions = [version for version, names in self.names.items() if names]
        if not versions:
            return

        def done(result, error):
            if self.closed or naming != self._naming or error is not None:
                return
            changed = [version for version, names in result.items() if names != self.names.get(version)]
            self.names.update(result)
            for version in changed:
                self._draws.pop(version, None)
            if self.drawn is None or not set(changed) & set(self.drawn):
                return
            shown, against = self.drawn
            before = self.names.get(against) or {} if against is not None else {}
            for view in self._views:
                view.set_names(self.names.get(shown) or {}, self.rows.open_diagram)
            for change in self.changes:
                change.name(self.names.get(shown) or {}, before)
            self._offer_comments()
            self._draw_comments()
            self._offer_pictures()
        self._read_names(versions, done)

    # The versions.

    def newest(self) -> Optional[int]:
        """The number of the session's newest version, of those no turn replaced."""
        return newest_of(self.versions)

    def _from_answers(self) -> set:
        """The versions Tureen kept from a run's answer, as the session's runs say it."""
        session = self.rows.timeline.session
        return {_version(item) for run in (session.runs.values() if session else ()) for item in run_words.walk(run.root)
                if _version(item) is not None and item.fields['content'].get('from') == run_words.PLAN_FROM_ANSWER}

    def version_words(self, row: dict, newest_one: Optional[int], from_answers: set) -> str:
        """What a version is, in words."""
        # Translators: a version of a plan document with which the agent took the document away.
        return version_words(row, newest_one, self.approved, _('cleared'),
                             _('from the answer') if row['version'] in from_answers else '')

    def _offer(self) -> None:
        """The two drop-downs, the versions chosen kept. One chosen that is no longer kept stays while its text is here."""
        rows = list(self.versions)
        kept = {ANSWER, *(row['version'] for row in rows)}
        for number in (self.shown, self.against):
            text = self.texts.get(number) if number is not None and number not in kept else None
            if text is not None:
                rows.append({'version': number, 'size': len(text)})
        rows.sort(key=lambda row: row['version'], reverse=True)
        newest_one, from_answers = self.newest(), self._from_answers()
        listed = [(row['version'], self.version_words(row, newest_one, from_answers)) for row in rows]
        if ANSWER in self.texts:
            # Translators: in the lists of a plan document's versions: the agent's answer that waits for approval and is no version yet.
            listed.insert(0, (ANSWER, _('The answer')))
        self.choice.offer(listed, self.shown)
        self.compared.offer([(None, _('None'))] + [each for each in listed if each[0] != self.shown], self.against)

    def _draw_banner(self) -> None:
        newest_one = self.newest()
        if newest_one is not None and self._told is not None and newest_one == self.shown:
            self._told = max(self._told, newest_one)
        new = newest_one is not None and self._told is not None and newest_one > self._told and not self._restoring
        if new:
            # Translators: over a plan document while an older version of it is read; {n} is the newer one's number.
            self.banner.set_title(_('Version {n} has been written.').format(n=newest_one))
        self.banner.set_revealed(new)

    def _show_newest(self) -> None:
        newest_one = self.newest()
        if newest_one is not None:
            self.show_version(newest_one)

    def show_version(self, version: int) -> None:
        """Show a version of the document, as the person chose it."""
        if self.closed:
            return
        self.shown = version
        if self.against == version:
            self.against = None
        self._chosen()

    def compare_with(self, version: Optional[int]) -> None:
        """Draw what the version shown has that another has not, and the other way round; None: draw it alone."""
        if self.closed:
            return
        self.against = version
        self._chosen()

    def show_answer(self, against: Optional[int]) -> None:
        """Show the answer the plan's question asks about, against the version it would take the place of: the card's Compare."""
        if self.closed:
            return
        self.shown, self.against = ANSWER, against
        self._follow_answer()
        self._chosen()

    def _chosen(self) -> None:
        self._offer()
        self._draw_banner()
        self._show()

    # The answer the question asks about.

    def _follow_answer(self) -> None:
        """Have that answer among the entries while its question waits; and once that is answered, what it came to in its place: the version it was kept as, as soon as its text is read, or for one
        not approved the newest."""
        found = self._asked_now()
        over = None
        if found is not None and found[2] == ANSWER:
            over = (found[0].task_id, found[1].fields.get('interruptId'), replaced(found[1].fields))
        if self._over is not None and self._over != over:
            settled, kept = self._came_to(*self._over)
            if settled or over is not None:
                self._answer_gone(kept)
        if found is not None and over is not None and self._over is None:
            self._over = over
            self.texts[ANSWER] = answer_text(found[1].fields)
            for held in (self.names, self._draws):
                held.pop(ANSWER, None)  # what was read late of an answer before it
            self.renew_names()
        if self._over is None and ANSWER in (self.shown, self.against) and self.newest() is not None:
            self._answer_gone(None)  # the card's button, pressed as the question was answered

    def _came_to(self, task_id: str, interrupt_id: str, over: int) -> tuple:
        """Whether it is known what came of an answer whose question waits no more, and the version it was kept as, None for none. Not known: its run is not read so far, or has not kept it yet."""
        session = self.rows.timeline.session
        run = session.runs.get(task_id) if session is not None else None
        item = next((item for item in run_words.walk(run.root) if item.kind == rd.INTERRUPT
                     and item.fields.get('interruptId') == interrupt_id), None) if run is not None else None
        if run is None or item is None:
            return False, None
        ended = run.root.fields.get('truncated') or run.root.fields.get('state') not in (rd.NEW, rd.WORKING, rd.PENDING, rd.WAITING)
        state, payload = item.fields.get('state'), item.fields.get('payload')
        if state == rd.OPEN:
            return bool(item.fields.get('ended') or ended), None
        if state != ev.RESOLVED or not isinstance(payload, dict) or payload.get('optionId') != APPROVE:
            return True, None
        kept = min((row['version'] for row in self.versions if row['version'] > over and not row.get('superseded')), default=None)
        if kept is None:
            return bool(ended and self._known == self._asked), None  # one that ended keeps it no more, once the versions are read after that
        if ANSWER in (self.shown, self.against):
            self._told = max(self._told or 0, kept)  # the person has read it: it is not offered
            return self._need(kept), kept
        return True, kept

    def _answer_gone(self, kept: Optional[int]) -> None:
        """The answer is an entry no more. Where it was shown or compared with, `kept`, the version it was kept as, is from here on, in its place as it is drawn; for None the newest is shown."""
        text, names, draws = self.texts.pop(ANSWER, None), self.names.pop(ANSWER, None), self._draws.pop(ANSWER, None)
        over, self._over = self._over[2] if self._over is not None else self.against, None
        if ANSWER in (self.shown, self.against):
            self.shown = self.shown if self.shown != ANSWER else kept or self.newest() or over or 1
            self.against = self.against if self.against != ANSWER else kept
            if self.against == self.shown:
                self.against = None
        if self.drawn is not None and ANSWER in self.drawn:
            if kept is None or self.texts.get(kept) != text:
                self.drawn = None
            else:
                self.drawn = (kept if self.drawn[0] == ANSWER else self.drawn[0], kept if self.drawn[1] == ANSWER else self.drawn[1])
                self.names[kept] = names or {}
                if draws is not None:
                    self._draws[kept] = draws
                self._offer_comments()
                self._draw_comments()
                self._draw_counted()
                self._offer_pictures()
        self.renew_names()
        self._chosen()

    # Restoring one.

    def _at_work(self) -> bool:
        """Whether a run or a compact of the session is at work, or a run of it waits, which the engine refuses a restoring for."""
        reader = self._run()
        return compacting(self.rows.timeline) is not None or reader is not None and (waits(reader) or (
            not reader.root.fields.get('truncated') and reader.root.fields.get('state') in (rd.NEW, rd.WORKING)))

    def _draw_restore(self) -> None:
        newest_one, at_work = self.newest(), self._at_work()
        self.restore.set_visible(newest_one not in (None, self.shown) and bool(self.text())
                                 and any(row['version'] == self.shown for row in self.versions))
        self.restore.set_sensitive(not at_work and not self._restoring)
        self.restore.set_tooltip_text(_('A run of this session is at work or waits for an answer. Stop it or answer it first, then '
                                        'restore the version.') if at_work else None)

    def _restore(self) -> None:
        """Restore This Version: the version shown written by the engine as the newest, which is then shown in its place, unless the
        person chose another meanwhile; a refusal is said in a toast."""
        if self._restoring:
            return
        self._restoring, version, text, engine = True, self.shown, self.text(), self.engine
        params = {'contextId': self.session_id, 'version': version}

        def done(result, error):
            self._restoring = False
            if self.closed:
                return
            if error is not None:
                log.warning('Version %s of the plan of session %s was not restored: %s', version, self.session_id, error)
                toast(self.scrolled, _('The version was not restored: {0}').format(error))
            else:
                self.texts[result['version']] = text
                self._told = max(self._told or 0, result['version'])
                if self.shown == version:
                    self.show_version(result['version'])
                    self.scrolled.grab_focus()  # the button is gone
            self._draw_banner()
            self._draw_restore()
        self._draw_restore()
        self.rows.call(lambda: engine.restore_plan_document(params), done)

    # The document.

    def text(self) -> str:
        """The source of the version shown, as it was written."""
        return self.texts.get(self.shown) or ''

    def _show(self) -> None:
        """The versions chosen drawn, once their texts are read; not again where they are drawn."""
        self._drawing += 1  # a comparison under way is of versions chosen before
        wanted = (self.shown, self.against)
        read = [self._need(version) for version in wanted if version is not None]
        if self.drawn == wanted or not all(read) or not all(
                [self._need_names(version) for version in wanted if version is not None]):
            self._draw_bar()
            return
        drawing, text = self._drawing, self.texts[self.shown]
        if self.against is None:
            self._draw(wanted, text, None, '', '')
            return
        before = self.texts[self.against] or ''

        def compared():
            now = text or ''
            return plan_compare.compare(before, now), plan_compare.references(now), plan_compare.references(before)

        def done(result, error):
            if self.closed or drawing != self._drawing:
                return
            if error is not None:
                self._failed(error)
                return
            self._draw(wanted, text, *result)
        self.rows.call(compared, done)

    def _draw(self, wanted: tuple, text: Optional[str], found: Optional[plan_compare.Comparison], links: str,
              links_before: str) -> None:
        handed_on(self.page, self.scrolled)
        self.drawn, self._found, self._trouble = wanted, found, ''
        names = self.names.get(wanted[0]) or {}
        names_before = self.names.get(wanted[1]) or {} if wanted[1] is not None else {}
        opened = self.rows.open_diagram
        if found is None:
            self.view.set_names(names, opened)
        self.view.update(text or '' if found is None else '')
        self.view.set_visible(found is None and bool(text))
        _said(self.nothing, '' if text or found is not None else _('This version is no longer kept.') if text is None
              else _('The plan was cleared here.'))
        child = self.changed.get_first_child()
        while child is not None:
            self.changed.remove(child)
            child = self.changed.get_first_child()
        self.changes, self.at = [], None
        views = [self.view] if found is None else []
        for entry in found.entries if found is not None else ():
            if entry.mark == plan_compare.SAME:
                same = MarkdownView(plan_compare.drawable(entry.text, links))
                same.set_names(names, opened)
                views.append(same)
                self.changed.append(same)
                continue
            change = Change(entry, links, links_before, names, names_before, opened)
            self.changes.append(change)
            self.changed.append(change)
            if entry.mark != plan_compare.REMOVED:
                views.append(change.view)
        self._views = views
        self._offer_comments()
        self._selection_moved()
        self.changed.set_visible(found is not None)
        self.compare_line.set_visible(found is not None)
        self._draw_counted()
        for button in (self.previous, self.next):
            button.set_visible(bool(self.changes))
        self._draw_place()
        self.copy.set_sensitive(bool(text))
        self.save.set_sensitive(bool(text))
        self._offer_pictures()
        self.scrolled.get_vadjustment().set_value(0)
        emptied(self.contents, self.scrolled)
        self.headings = [heading for view in views for heading in view.headings()][:MOST_HEADINGS]
        for heading in self.headings:
            self.contents.append(Gtk.ListBoxRow(child=Gtk.Label(
                label=heading.words, xalign=0, wrap=True, wrap_mode=Pango.WrapMode.WORD_CHAR,
                margin_start=INDENT * heading.level)))
        for widget in (self.contents_title, self.contents):
            widget.set_visible(bool(self.headings))
        self._draw_comments()
        self._draw_side()
        self._draw_failure()
        self._draw_bar()

    def _draw_counted(self) -> None:
        """What the document drawn is compared with, and how much differs."""
        if self._found is not None and self.drawn is not None and self.drawn[1] is not None:
            _said(self.counted, counted_words(self.drawn[1], self._found))

    # The comments.

    def _takes_comments(self) -> bool:
        """Whether what is drawn can be commented on: a version in the tab's window."""
        return self.comments is not None and self.drawn is not None and self.drawn[0] != ANSWER

    def _offer_comments(self) -> None:
        """The text the comments are looked for in, as it is drawn, and Comment, on its words and on its diagrams; taken from them on the answer, which may be drawn in the same widgets."""
        self._drawn_text = '\n'.join(piece.text for piece in pieces(self._views))
        takes = self._takes_comments()
        self.comment.set_visible(takes and self.drawn is not None and bool(self.texts.get(self.drawn[0])))
        for widget in selectable(self._views):
            widget.set_extra_menu(self.menu if takes else None)
        for diagram in diagrams(self._views):
            if takes:
                diagram.offer(_('Comment'), self._comment_on)
            else:
                diagram.withdraw()

    def _selection_moved(self) -> None:
        if not self._looking and not self.closed:
            self._looking = GLib.idle_add(self._look)  # once what lost the selection is cleared too

    def _look(self) -> bool:
        self._looking = 0
        can = self._takes_comments() and selected(self._views) is not None
        self.comment.set_sensitive(can)
        self.can_comment.set_enabled(can)
        return False

    def _comment(self) -> None:
        """Comment: the form for the words selected, or with none for the whole plan."""
        if self.comments is None or self.drawn is None or not self.comment.get_visible():
            return
        quote, heading = selected(self._views) or ('', '')
        self._write_comment(quote, heading)

    def _comment_on(self, diagram: diagram_block.DiagramBlock) -> None:
        """A diagram's Comment: the form for that diagram."""
        self._write_comment(*on_diagram(self._views, diagram), diagram=True, named=bool(diagram.name))

    def _write_comment(self, quote: str, heading: str, diagram: bool = False, named: bool = False) -> None:
        if self.drawn is None or not self._takes_comments():
            return
        comments, new = self.comments, plan_comments.comment(quote, heading, self.drawn[0], '', diagram, named)

        def done(text: str) -> None:
            comments.add({**new, 'text': text.strip()})
            if self.split.get_collapsed():
                toast(self.scrolled, _('Comment added'))  # the list is folded away
        self.form.open(new['quote'], '', done)

    def _edit_comment(self, each: Optional[dict]) -> None:
        if self.split.get_collapsed():
            self.split.set_show_sidebar(False)  # it lies over the form's document
        if each is None:
            self._write_comment('', '')
        else:
            self.form.open(each['quote'], each['text'], lambda text: self.comments.edit(each, text))

    def _remove_comment(self, each: dict) -> None:
        at = next((index for index, row in enumerate(self.listed.rows) if row.comment is each), 0)
        self.comments.remove(each)
        rows = self.listed.rows
        (rows[min(at, len(rows) - 1)].remove if rows else self.listed.whole).grab_focus()

    def _go_to_comment(self, each: dict) -> None:
        """A comment's row: its passage brought into view, or where the version shown has it not, its heading."""
        piece, at, heading = located(self._views, self.headings, each)
        if piece is None:
            if heading is not None:
                self.go_to(heading)
            return
        self._uncover()
        widget = shown_at(piece)
        if isinstance(widget, Gtk.Label):
            self._scroll_to_text(widget, len(widget.get_text()[:at].encode('utf-8')))
        elif isinstance(widget, Gtk.TextView):
            place = widget.get_iter_location(widget.get_buffer().get_iter_at_offset(at))
            _x, y = widget.buffer_to_window_coords(Gtk.TextWindowType.WIDGET, place.x, place.y)
            self._scroll_to(widget, y)
        else:
            self._scroll_to(widget)

    def _draw_comments(self) -> None:
        """The comments listed, as the version drawn has their quotes or not; none beside the answer, which is no version."""
        if self.comments is None or self.closed or self.drawn is None:
            return
        if self._takes_comments():
            self.listed.draw(self.comments.all, self.drawn[0], self._drawn_text)
        self.listed.set_visible(self._takes_comments() and (self.comment.get_visible() or bool(self.comments.all)))
        self.listed.whole.set_visible(self.comment.get_visible())
        self._draw_side()
        self._draw_failure()
        self._draw_sending()

    def _draw_sending(self) -> None:
        """The button that sends the comments: where they go now."""
        if self.comments is None or self.drawn is None:
            return
        found, ready, note = self._asked_now(), not self.comments.sending, ''
        if found is not None and found[2] != ANSWER:
            reader, item, version = found
            said = self.rows.answers.labels(SimpleNamespace(task_id=reader.task_id, fields=item.fields), reader)
            here = self.drawn[0] == version
            words, ready = _('Send Back With Comments'), said.get('offer', True) and bool(said.get('ready')) and here
            note = '' if here else about_words(version)
        elif self.comments.where() == NEXT:
            words = _('Put Comments in the Next Message')
        else:
            words = _('Send Comments')
            if self.comments.where() != RUN:
                ready, note = False, _('They can be sent once the run goes on or has ended.')
        self.listed.offer(words, ready, note)

    def _send_comments(self) -> None:
        """All of them as one message of the person's (`plan_comments.message`), on the version drawn: the words the plan is
        sent back with, a message to the run at work, or put into the next task."""
        comments = self.comments
        if comments is None or not comments.all or self.drawn is None or not self._takes_comments():
            return
        text = plan_comments.message(comments.all, self.drawn[0], self._drawn_text, comments.writes())
        found = self._asked_now()
        if found is not None and found[2] != ANSWER:
            if found[2] == self.drawn[0]:
                comments.sent_back(found[1].fields.get('interruptId') or '', text)
                self._answer(REVISE, text)
        elif comments.where() == RUN:
            comments.send(text)
        elif comments.where() == NEXT:
            comments.put(text)
        self._draw_sending()

    def _uncover(self) -> None:
        """The column folded away where it lies over the document."""
        if self.split.get_collapsed():
            self.split.set_show_sidebar(False)
            self.scrolled.grab_focus()

    def _scroll_to_text(self, label: Gtk.Label, at: int) -> None:
        """The line of a label that holds its byte `at` to the top of the view."""
        _x, top = label.get_layout_offsets()
        self._scroll_to(label, top + label.get_layout().index_to_pos(at).y / Pango.SCALE)

    def _scroll_to(self, widget: Gtk.Widget, y: float = 0) -> None:
        point = Graphene.Point().init(0, y)
        found, at = widget.compute_point(self.page, point)
        if found:
            self.scrolled.get_vadjustment().set_value(at.y)

    def go_to(self, heading: Heading) -> None:
        """Bring a heading to the top of the view; the column, where it lies over the document, folded away."""
        self._uncover()
        self._scroll_to_text(heading.label, heading.at)

    def _go(self, at: int) -> None:
        """Previous Change and Next Change: the change numbered `at` brought into view, marked, and said beside the buttons."""
        if not 0 <= at < len(self.changes):
            return
        if self.at is not None:
            self.changes[self.at].remove_css_class('timeline-chosen')
        self.at = at
        change = self.changes[at]
        change.add_css_class('timeline-chosen')
        self._scroll_to(change)
        self._draw_place()

    def _draw_place(self) -> None:
        # Translators: which of the changes between two versions of a plan document is in view, and what it is, as in
        # "Change 2 of 5: Added".
        _said(self.place, '' if self.at is None else _('Change {n} of {count}: {mark}').format(
            n=self.at + 1, count=len(self.changes), mark=self.changes[self.at].mark))
        self.previous.set_sensitive(bool(self.at))
        self.next.set_sensitive(self.at is None or self.at + 1 < len(self.changes))

    # The side column.

    def _draw_steps(self) -> None:
        """The session's checklist, as the Plan panel has it: what the newest run wrote, else what the session had."""
        reader = self._run()
        own = run_words.plan_of(reader.root.children, cleared=True) if reader is not None else None
        plan = self._plan if own is None else own
        steps = run_words.plan_steps(plan)
        drawn = (steps, plan.get('explanation') if isinstance(plan, dict) else None)
        if drawn != self._steps:
            self._steps = drawn
            self.steps.draw(plan)
            self.steps.set_visible(bool(steps))
            self._draw_side()

    def _draw_side(self) -> None:
        """The column with nothing to show is folded, and its button gone."""
        has = bool(self.headings) or self.steps.get_visible() or self.listed.get_visible()
        if has != self.toggle.get_visible():
            self.toggle.set_visible(has)
            self.split.set_show_sidebar(has and not self.split.get_collapsed())
        elif not has:
            self.split.set_show_sidebar(False)  # a window made wide again shows the column by itself

    # The question.

    def _asked_now(self):
        """The plan's question that waits, with the version it asks about: (its run's reader, its item, the version, or `ANSWER`), or
        None."""
        reader = self._run()
        for item in open_questions(reader) if reader is not None and waits(reader) else ():
            if not plan_question(item.fields):
                continue
            version = asked(item.fields).get('version')
            if type(version) is int:
                return reader, item, version
            if replaced(item.fields) is not None:
                return reader, item, ANSWER
        return None

    def _draw_bar(self) -> None:
        if self.closed:
            return
        self._draw_restore()
        self._draw_sending()
        found = self._asked_now()
        self.bar.set_visible(found is not None)
        self._draw_failure()
        if found is None:
            self._question = None
            return
        reader, item, version = found
        interrupt = item.fields.get('interruptId')
        if interrupt != self._question:
            self._question = interrupt
            self.words.set_text('')
            self.words_box.set_visible(False)
        said = self.rows.answers.labels(SimpleNamespace(task_id=reader.task_id, fields=item.fields), reader)
        offer, here = said.get('offer', True), self.drawn is not None and self.drawn[0] == version
        heading = _('Approve the plan, version {n}?').format(n=version) if version != ANSWER else _('Approve the plan?')
        _said(self.asks, heading)
        self.bar.update_property([Gtk.AccessibleProperty.LABEL], [heading])
        _said(self.other_words, about_words(version))
        self.other.set_visible(offer and not here)
        self.answers.set_visible(offer and here)
        if not (offer and here):
            self.words_box.set_visible(False)
        ready = bool(said.get('ready'))
        for widget in (self.stop, self.revise, self.approve, self.words, self.send):
            widget.set_sensitive(ready)
        choice = said.get('choice')
        choice = choice.get('optionId') if isinstance(choice, dict) else choice
        for button, option in ((self.stop, STOP), (self.revise, REVISE), (self.approve, APPROVE)):
            tl.mark(button, option == choice)
        _said(self.chosen, said.get('chosen') or '')
        _said(self.note, said.get('note') or '')

    def _draw_failure(self) -> None:
        _said(self.failure, '\n'.join(words for words in (
            self._trouble, self.rows.answers.failure, self.comments.failure if self.comments is not None else '') if words))

    def _show_asked(self) -> None:
        found = self._asked_now()
        if found is not None:
            self.show_version(found[2])

    def _ask_words(self) -> None:
        self.words_box.set_visible(True)
        self.words.grab_focus()

    def _answer(self, option: str, words: Optional[str] = None) -> None:
        """An answer, sent as the card sends its own; it names the version shown, which is the one asked about, and none where that is the answer. `words`:
        those the plan is sent back with, else the field's."""
        found = self._asked_now()
        if found is None or self.drawn is None or self.drawn[0] != found[2]:
            self._draw_bar()
            return
        reader, item, version = found
        payload: dict = {'optionId': option, **({'version': version} if version != ANSWER else {})}
        words = self.words.get_text().strip() if words is None else words
        if option == REVISE and words:
            payload['message'] = words
        for widget in (self.stop, self.revise, self.approve, self.words, self.send):
            widget.set_sensitive(False)  # at once: one press answers; drawn again as the answer moves
        self.rows.answers.over = self
        try:
            self.rows.timeline.emit('answer', reader.task_id, item.fields.get('interruptId') or '', payload)
        finally:
            self.rows.answers.over = None

    # Saving, and the end.

    def _standing(self) -> str:
        """The version shown with each diagram it names in it, so that a file of it stands alone (WP-401)."""
        return named_diagrams.standing(self.text(), self.names.get(self.shown) or {})

    def _offer_pictures(self) -> None:
        """Offer the version shown with its pictures where one of its diagrams can be drawn, once that is known."""
        version, text, sources = self.shown, self.text(), list(dict.fromkeys(diagrams_of(self._standing())))
        known, engine = diagram_block.drawings(), self.engine
        if not sources:
            self._draws[version] = False
        offered = self._draws.get(version, False)
        self.save.set_visible(not offered)
        self.save_menu.set_visible(offered)
        if version in self._draws or known is None:
            return

        def work():
            try:
                found = any('error' not in engine.draw_diagram({'source': source, 'scheme': 'light', 'check': True})
                            for source in sources[:MOST_CHECKED])
            except Exception:
                log.debug('Whether a plan’s diagrams are drawn could not be asked', exc_info=True)
                return
            GLib.idle_add(done, found)

        def done(found) -> bool:
            if not self.closed and self.texts.get(version) == text:  # else an answer that is an entry no more
                self._draws[version] = found
                if self.shown == version:
                    self._offer_pictures()
            return False
        known.submit('check', work)

    def save_pictures(self, kind: str) -> None:
        """The version shown, its diagrams as images of `kind`, written into a folder the person chooses. A folder, since a
        sandboxed Tureen given one file could write nothing beside it."""
        text, known, engine = self._standing(), diagram_block.drawings(), self.engine
        name = plan_file_name(run_words.plan_title(text)).removesuffix('.md')
        dialog = Gtk.FileDialog(title=_('Choose Folder'))

        def done(words: List[str]) -> bool:
            if not self.closed:
                for each in words:
                    toast(self.scrolled, each)
            return False

        def chosen(dialog, result) -> None:
            try:
                folder = dialog.select_folder_finish(result)
            except GLib.Error:
                return

            def work() -> None:
                from .. import plan_pictures
                try:
                    found = plan_pictures.drawn(text, kind, lambda source: engine.draw_diagram(
                        {'source': source, 'scheme': 'light'}))
                    saved = plan_pictures.save(found, folder, name)
                    words = [_('Plan saved as {0} in {1}').format(saved, folder.get_basename())]
                    if found.left:
                        words.append(ngettext('{0} diagram stays as Mermaid text.', '{0} diagrams stay as Mermaid text.',
                                              found.left).format(found.left))
                except Exception as exc:
                    log.debug('A plan could not be saved with its pictures', exc_info=True)
                    said = (exc.message if isinstance(exc, GLib.Error) else str(exc)) or _('Error occurred.')
                    words = [_('The plan could not be saved: {0}').format(said)]
                GLib.idle_add(done, words)
            if known is not None:
                known.submit('save', work)
        dialog.select_folder(self, None, chosen)

    def save_as(self) -> None:
        """Save as Markdown…: the version shown written where the person chooses, byte for byte but for the diagrams it names,
        which are written in it (`_standing`)."""
        text = self._standing()

        def done(error):
            if not self.closed:
                toast(self.scrolled, _('Plan saved') if error is None
                      else _('The plan could not be saved: {0}').format(error))
        choose_save(self, self.rows.submit, _('Save Plan'), plan_file_name(run_words.plan_title(text)),
                    text.encode('utf-8'), done)

    def _escape(self) -> None:
        """Escape gives up the comment being written, else closes the window."""
        if self.form.get_visible():
            self.form.close()
        else:
            self.close()

    def _closing(self, *_args) -> bool:
        if not self.closed:
            self.closed = True
            self._primary.disconnect(self._primary_heard)
            if self._looking:
                GLib.source_remove(self._looking)
                self._looking = 0
            if self.comments is not None:
                self.comments.changed = None
            if self._subscription is not None:
                try:
                    self.engine.unsubscribe(self._subscription)
                except Exception:
                    log.debug('The plan’s window could not stop following its session', exc_info=True)
            if self.rows.plan_window is self:
                self.rows.plan_window = None
        return False


__all__ = ['Change', 'Choice', 'PlanWindow', 'counted_words', 'mark_words']
