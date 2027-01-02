"""The window of a plan's document at full size (step 14, WP-332; step 25, WP-469): what it has for a session's own plan and for a plan of a project alike.
What is of the one or the other alone is a subclass's, a module each: `session_plan_window.SessionPlanWindow` and `project_plan_window.ProjectPlanWindow`.

**What fills it** are the methods under "What a side gives" of `PlanWindow`: the read on a worker (`read_plan`, a `Read`), the text of a version and what
the names of diagrams in it are, how the plan is followed, a version's words, the restoring of one and why it cannot be, the links it may make, and the widgets
it puts at the head, among the tools, under them, into the side column, at a heading listed there, under the document and over the bottom. A side calls `begin()` once it has what those go by.

**What it shows.** The document as a reply is drawn (`MarkdownView`). Beside it its headings, each a row that brings its heading
into view (**Contents**), and the side's own parts; the column folds away in a narrow
window. Every version kept, each with what it is in words, one that cleared the document among them, which
shows a line in place of a text. With **Compare with** another version, the document is drawn block by block
(`plan_compare`), each that is not as it was there marked in words, read with the block by a reader of the screen, and with a
bar at its side; one changed with its text of before folded under it; a line counts them, and Previous Change and Next Change
go from one to the next.

**A long document** is drawn from its beginning (WP-469): what is in sight at once, and the rest as the main loop has time for it (`_draw_on`), unless little of what is drawn has to be made
anew for it (`MarkdownView.near`). What needs the whole waits until then: the rest of the contents, the comments, Previous and Next Change, and a heading to go to (`whole`, `drawn_whole`).
A newer choice drops what is left.

**What moves.** Nothing the person chose, and not the place they read at: a version written meanwhile is offered in a banner.
**Copy** and **Save as Markdown…** take the version shown, as it was written. Of a version with a diagram that can be drawn,
which is asked of the engine once it is shown, the second is a menu: as written, or with the diagrams as SVG or PNG images in
files beside the document, in a folder the person chooses (WP-399, `plan_pictures`).

**A diagram the document shows by its name** (WP-401, `named_diagrams`) is drawn at its newest version, and in the version that was
approved at the one it was approved with, a line saying where a newer one exists; drawn again in its place as the agent draws it
again. Its **Open** is its own window with its versions. **Copy** gives the block as it was written, a saved file the diagram itself.

**Restore This Version** (WP-418), at a version with a text that is not the document as it stands, one that cleared it
among those: the engine writes its text as the newest version, which is then the one shown. It asks nothing, since
every version stays.

**Comments** (WP-333; `plan_comment_list`, whose module says how a passage is read), where the side has some (`comments`). Words of the version shown are selected
and commented with **Comment**, by the button, its shortcut (`COMMENT_KEYS`) or the menu of the words; **Comment on the Whole
Plan** quotes none, and a diagram has a **Comment** of its own in its bar, which quotes its source (WP-398). While two versions are compared the blocks of the version shown take comments, those removed and those of
before do not. They are listed in the column, and one button sends them all, which is the side's.

It is a window of the application, over none. The text of a version is read once, by its number. An answer to a read that a later one replaced is not drawn."""
from gettext import gettext as _, ngettext
import logging
import re
from typing import Any, Callable, Dict, Iterator, List, NamedTuple, Optional

from gi.repository import Adw, Gio, GLib, GObject, Graphene, Gtk, Pango

from .. import diagram_block, named_diagrams, plan_comments, plan_compare, run_words
from ..diagrams import files
from ..export import choose_save, plan_file_name
from ..markdown_syntax import diagrams as diagrams_of, named_blocks
from ..markdown_view import Heading, MarkdownView, segment_ends
from ..named_diagrams import Names
from .answering import open_questions
from .feedback import copy_text, toast
from .plan_comment_list import (Beside, CommentForm, CommentList, diagrams, emptied, handed_on, located, on_diagram, pieces, selectable,
                                selected, shown_at)
from .plan_question import plan_question
from .versions import Choice, newest_of

log = logging.getLogger(__name__)

# The window's least width and height, as the Activity window's; and the width under which the side column folds away.
LEAST = (360, 400)
FOLDS = 'max-width: 700sp'
# The most headings listed.
MOST_HEADINGS = 500
# How far each level of heading stands in, in pixels.
INDENT = 12
# What stands among the versions of a session's plan for the answer its question asks about (WP-477). Versions count from 1; no call is given this.
ANSWER = 0
# And among those of a project's for the text the person writes and has not saved (WP-471a, `plan_editor`).
UNSAVED = -1
# How much of a document is drawn at once, in characters: one of `AT_ONCE` whole; of a longer one `FIRST`, more than a window shows, and then `STEP` at a time. Of two compared each block counts
# `EACH` more, for the widgets it is made of.
AT_ONCE, FIRST, STEP, EACH = 16000, 6000, 6000, 200
# For how many frames a heading that is gone to has to stay where it was put, and how many it is given for that (`bring`).
STAYED, FRAMES = 10, 120
# A line that looks like a heading, or that underlines one.
HEADING_LINE = re.compile(r'^ {0,3}(?:#{1,6}[ \t]*\S|=+[ \t]*$|-+[ \t]*$)', re.M)
# The smallest width of a block of the document, in characters (`MarkdownView`), as of the timeline's (`timeline.WIDTH_CHARS`).
WIDTH_CHARS = 20
# The most diagrams of a version looked at for one that can be drawn.
MOST_CHECKED = 20
# The shortcut that opens the form for a comment on the words selected, or with none on the whole plan.
COMMENT_KEYS = '<Control><Alt>m'


class Read(NamedTuple):
    """A plan as it is read: the window's `title`; its `versions`, newest first and without their texts; the person's `approval`, its `version` and the
    `diagrams` it names, {} for none; and the `rest`, of which its side draws its own parts."""
    title: str
    versions: List[dict]
    approval: dict
    rest: Any


def _words(*classes: str) -> Gtk.Label:
    return Gtk.Label(xalign=0, wrap=True, wrap_mode=Pango.WrapMode.WORD_CHAR, visible=False, css_classes=list(classes))


def _drawn(text: str = '') -> MarkdownView:
    """A view of the document, or of a part of it."""
    return MarkdownView(text, width_chars=WIDTH_CHARS)


def _said(label: Gtk.Label, words: str) -> None:
    label.set_text(words)
    label.set_visible(bool(words))


def mark_words(mark: str) -> str:
    """The mark of a block that is not the same in the version compared with, in words."""
    return {plan_compare.ADDED: _('Added'), plan_compare.REMOVED: _('Removed'),
            plan_compare.CHANGED: _('Changed')}[mark]


def counted_words(version: int, found: plan_compare.Comparison) -> str:
    """The line over a document compared with another version, with the answer (`ANSWER`) or with the text that is not saved (`UNSAVED`)."""
    counts = [ngettext('{n} added', '{n} added', found.added).format(n=found.added) if found.added else '',
              ngettext('{n} removed', '{n} removed', found.removed).format(n=found.removed) if found.removed else '',
              ngettext('{n} changed', '{n} changed', found.changed).format(n=found.changed) if found.changed else '']
    if not any(counts):
        return _('No differences')
    if version == ANSWER:
        # Translators: over a version of a plan document compared with an agent's answer that may take its place; {counts} is like "3 added, 1 removed".
        return _('Compared with the answer: {counts}').format(counts=', '.join(each for each in counts if each))
    if version == UNSAVED:
        # Translators: over a version of a plan document compared with the text the person is writing for it and has not saved; {counts} is like "3 added, 1 removed".
        return _('Compared with your text: {counts}').format(counts=', '.join(each for each in counts if each))
    # Translators: over a plan document compared with another version of it; {counts} is like "3 added, 1 removed".
    return _('Compared with version {n}: {counts}').format(n=version, counts=', '.join(each for each in counts if each))


class Change(Gtk.Box):
    """A block that is not as it was: its mark in words over it, told with it to a reader of the screen (a group of that
    name), a bar at its side, and for one changed what it was, folded."""

    def __init__(self, entry: plan_compare.Entry, links: str, links_before: str, names: Names, names_before: Names,
                 tell: Callable[[MarkdownView, Names], None]) -> None:
        super().__init__(orientation=Gtk.Orientation.VERTICAL, spacing=6, accessible_role=Gtk.AccessibleRole.GROUP,
                         css_classes=['plan-change', f'plan-{entry.mark}'])
        self.entry = entry
        self.mark = mark_words(entry.mark)
        self.update_property([Gtk.AccessibleProperty.LABEL], [self.mark])
        self.append(Gtk.Label(label=self.mark, xalign=0, css_classes=['caption-heading']))
        self.text = plan_compare.drawable(entry.text, links_before if entry.mark == plan_compare.REMOVED else links)
        self.view = _drawn(self.text if len(self.text) <= STEP else '')  # a long one is drawn in parts by the window
        self.append(self.view)
        self.before: Optional[Gtk.Expander] = None
        self._tell = tell  # `PlanWindow.tell`
        self.name(names, names_before)
        if entry.before is not None:
            # Translators: under a block of a plan document that was changed: opens to the block as it was.
            self.before = Gtk.Expander(label=_('Before'))
            self._links = links_before
            self.before.connect('notify::expanded', self._opened)
            self.append(self.before)

    def _opened(self, expander: Gtk.Expander, _spec: Any) -> None:
        if expander.get_child() is None and self.entry.before is not None:
            before = _drawn(plan_compare.drawable(self.entry.before, self._links))
            self._tell(before, self._names_before)
            expander.set_child(before)

    def name(self, names: Names, names_before: Names) -> None:
        """What the names of diagrams are in the version shown, and in the one before."""
        self._names_before = names_before
        self._tell(self.view, names_before if self.entry.mark == plan_compare.REMOVED else names)
        before = self.before.get_child() if self.before is not None else None
        if isinstance(before, MarkdownView):
            self._tell(before, names_before)


class PlanWindow(Adw.Window):
    """See the module. Shows `version` of the plan's document, None for the newest, compared with the version `against`. `call(work, then)` makes a call of the `engine` on a worker,
    `then(result, error)` on the main loop, and `submit(work)` gives a worker any other work; `comments` are the person's on the document (`plan_comment_list`), None for none."""
    __gtype_name__ = 'TureenPlanWindow'

    def __init__(self, engine: Any, application: Optional[Gtk.Application], call: Callable, submit: Callable, version: Optional[int],
                 against: Optional[int] = None, comments: Any = None) -> None:
        super().__init__(application=application, title=_('Plan'), default_width=960, default_height=720, width_request=LEAST[0], height_request=LEAST[1])
        self.engine, self.call, self.submit, self.comments = engine, call, submit, comments
        diagram_block.tell(engine)
        self.closed = False
        self.versions: List[dict] = []  # as the engine lists them, newest first
        self.texts: Dict[Optional[int], Optional[str]] = {}  # each version's as read, None for one no longer kept
        self.shown = version  # the version chosen, None for the newest until that is known, and the one it is compared with
        self.against = against
        self.drawn: Optional[tuple] = None  # the two as drawn
        self.approved: Optional[int] = None
        self._found: Optional[plan_compare.Comparison] = None  # the comparison drawn
        self.changes: List[Change] = []  # the blocks not as they were, in order, and the one gone to
        self.at: Optional[int] = None
        self._told: Optional[int] = None  # the newest version the person knows of
        self._asked = self._known = self._drawing = 0  # the reads asked for, and the one the versions are of
        self._reading: set = set()  # the versions whose text is being read
        # What the names of diagrams are in each version read (WP-401), and the versions the approval names.
        self.names: Dict[Optional[int], Names] = {}
        self._approved_diagrams: dict = {}
        self._naming = 0
        self._trouble = ''  # why the document could not be read
        self._views: List[MarkdownView] = []  # the version shown as it is drawn, and its text
        self._drawn_text = ''
        self._draws: Dict[Optional[int], bool] = {}  # whether a version has a diagram that can be drawn, once that is known
        self._looking = 0  # the source that looks at what is selected
        self._restoring = False  # a version is being restored
        self._parts: Optional[Iterator[int]] = None  # what is still to be drawn of the document, and the source that draws it
        self._resting = 0
        self._headed = False  # whether the document has a line that looks like a heading: the column is there from the first part on

    def begin(self) -> None:
        """Built, followed and read: a side's last line as it is made."""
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
        self.follow()
        self.moved()
        if not self._asked:
            self._read()

    # What a side gives.

    def read_plan(self) -> Optional[Read]:
        """The plan as it is now, on a worker; None where it is gone, which closes the window."""
        raise NotImplementedError

    def read_text(self, version: int) -> Optional[str]:
        """The text of a version, on a worker; None for one no longer kept."""
        raise NotImplementedError

    def read_names(self, text: str, approved: Optional[dict]) -> Names:
        """What the names of diagrams in a text are, on a worker; `approved`: the versions its approval names, for the text approved."""
        raise NotImplementedError

    def write_again(self, version: int) -> int:
        """Restore This Version, on a worker: the number of the version that has its text now."""
        raise NotImplementedError

    def follow(self) -> None:
        """Be told of changes of the plan from here on, each by `_read`; `unfollow` ends it."""

    def unfollow(self) -> None:
        """The window has closed."""

    def moved(self) -> None:
        """What the side goes by beside the reads may have changed: also as the window is made."""
        self._draw_bar()

    def taken(self, rest: Any) -> None:
        """The `rest` of what was read, before the versions are offered."""

    def draw_own(self) -> None:
        """Its own parts drawn, once the versions are offered."""

    def settle(self) -> None:
        """Before the versions are offered or shown: what is chosen put right, where the side has an entry of its own."""

    def more_entries(self) -> List[tuple]:
        """What is offered before the versions, each a number that no version has and its words."""
        return []

    def drawn_whole(self) -> None:
        """All of what was chosen is drawn."""

    def words_of(self, rows: List[dict], newest_one: Optional[int]) -> List[str]:
        """What each of these versions is, in words."""
        raise NotImplementedError

    def nothing_words(self, version: Optional[int], text: Optional[str]) -> str:
        """What stands in place of a version with no text."""
        return _('This version is no longer kept.') if text is None else _('The plan was cleared here.')

    def why_not_restored(self) -> str:
        """Why no version can be restored now, '' where it can."""
        return ''

    def open_diagram(self, name: str, version: int, of_project: bool = False) -> None:
        """Open of a diagram the document shows by its name."""
        raise NotImplementedError

    def tell(self, view: MarkdownView, names: Names) -> None:
        """What a view of the document is to know beside its text."""
        view.set_names(names, self.open_diagram)

    def head_parts(self) -> List[Gtk.Widget]:
        """Widgets at the end of the header bar."""
        return []

    def tool_parts(self) -> List[Gtk.Widget]:
        """What stands among the tools, after Restore This Version."""
        return []

    def top_parts(self) -> List[Gtk.Widget]:
        """Widgets under the line of the versions."""
        return []

    def side_parts(self) -> List[Gtk.Widget]:
        """Widgets in the side column, under the contents."""
        return []

    def page_parts(self) -> List[Gtk.Widget]:
        """Widgets in the page, under the document."""
        return []

    def framed(self, document: Gtk.Widget) -> Gtk.Widget:
        """What stands beside the column: the document with the line of its changes, in what the side puts round it."""
        return document

    def heading_row(self, label: Gtk.Label) -> Gtk.ListBoxRow:
        """The row of a heading under Contents, `label` its words."""
        return Gtk.ListBoxRow(child=label)

    def headings_listed(self) -> None:
        """The headings drawn so far are listed."""

    def bar_parts(self) -> List[Gtk.Widget]:
        """Widgets at the bottom, over the line of what failed."""
        return []

    def failures(self) -> List[str]:
        """What went wrong beside the reading, in words."""
        return []

    def rest(self) -> Gtk.Widget:
        """What the keyboard's focus goes to where the widget that has it goes."""
        return self.scrolled

    def beside_sending(self) -> Beside:
        """What stands round the button that sends the comments."""
        return Beside()

    def _draw_sending(self) -> None:
        """The button that sends the comments: where they go now."""

    def _send_comments(self) -> None:
        """All of them sent, as they are of the version drawn."""

    # The widgets.

    def _build(self) -> None:
        self.toast_overlay = Adw.ToastOverlay()  # `feedback.toast` finds it
        view = Adw.ToolbarView()
        header = Adw.HeaderBar()
        self.toggle = Gtk.ToggleButton(icon_name='tureen-sidebar-symbolic', tooltip_text=_('Toggle Sidebar'))
        self.toggle.update_property([Gtk.AccessibleProperty.LABEL], [_('Toggle Sidebar')])
        header.pack_start(self.toggle)
        for part in self.head_parts():
            header.pack_end(part)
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
        self.tools = Adw.WrapBox(child_spacing=12, line_spacing=6, margin_start=12, margin_end=12, margin_bottom=6)
        # Translators: a button that opens a form to comment on the words selected in a plan document.
        self.comment = Gtk.Button(label=_('Comment'), sensitive=False, visible=False)
        self.comment.connect('clicked', lambda _button: self._comment())
        # Translators: a button that makes the older version of a plan document that is shown the newest one again.
        self.restore = Gtk.Button(label=_('Restore This Version'), visible=False)
        self.restore.connect('clicked', lambda _button: self._restore())
        for child in (self.choice, compared, self.copy, self.save, self.save_menu, self.restore, *self.tool_parts(), self.comment):
            self.tools.append(child)
        view.add_top_bar(self.tools)
        for part in self.top_parts():
            view.add_top_bar(part)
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
        self.own = self.side_parts()
        self.listed = CommentList(self._go_to_comment, self._edit_comment, self._remove_comment, self._send_comments, self.rest, self.beside_sending())
        for child in (self.contents_title, self.contents, *self.own, self.listed):
            side.append(child)
        # The document: its versions compared in one box, or one drawn whole.
        self.view = _drawn()
        self.changed = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=12, visible=False)
        self.nothing = _words('dim-label')
        page = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, margin_top=12, margin_bottom=24, margin_start=12, margin_end=12)
        for child in (self.nothing, self.view, self.changed, *self.page_parts()):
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
            min_sidebar_width=200, max_sidebar_width=300, content=self.framed(content),
            sidebar=Gtk.ScrolledWindow(child=side, hscrollbar_policy=Gtk.PolicyType.NEVER))
        self.split.bind_property('show-sidebar', self.toggle, 'active',
                                 GObject.BindingFlags.BIDIRECTIONAL | GObject.BindingFlags.SYNC_CREATE)
        self.split.connect('notify::collapsed', lambda *_args: self._draw_side())
        view.set_content(self.split)
        bottom = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6, margin_start=12, margin_end=12)
        self.failure = _words('error')
        self.failure.set_selectable(True)
        self.failure.set_margin_bottom(6)
        self.form = CommentForm(lambda: self.rest().grab_focus())
        for child in (self.form, *self.bar_parts(), self.failure):
            bottom.append(child)
        view.add_bottom_bar(bottom)
        self.toast_overlay.set_child(view)
        self.set_content(self.toast_overlay)
        narrow = Adw.Breakpoint.new(Adw.BreakpointCondition.parse(FOLDS))
        narrow.add_setter(self.split, 'collapsed', True)
        self.add_breakpoint(narrow)
        keys = Gtk.ShortcutController(scope=Gtk.ShortcutScope.MANAGED)
        for trigger, does in (('Escape', self._escape), ('<Control>w', self.leave), (COMMENT_KEYS, self._comment)):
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

    # Reading.

    def _read(self) -> None:
        self._asked += 1
        asked_now = self._asked
        self.call(self.read_plan, lambda found, error: self._was_read(asked_now, found, error))

    def _was_read(self, asked_now: int, found: Optional[Read], error: Optional[Exception]) -> None:
        if self.closed or asked_now != self._asked:
            return
        if error is not None:
            self._failed(error)
            return
        if found is None:
            self.removed()
            return
        self.versions = found.versions
        self._known = asked_now
        self._trouble = ''
        self.approved = found.approval.get('version')
        self._approved_diagrams = found.approval.get('diagrams') or {}
        self.set_title(found.title)
        self.taken(found.rest)
        newest_one = self.newest()
        if self._told is None:
            self._told = newest_one or 0
        if self.shown is None:
            self.shown = newest_one
        self.settle()
        self._offer()
        self._draw_banner()
        self.draw_own()
        self.renew_names()
        self._show()

    def removed(self) -> None:
        """The plan, or what it is of, is gone."""
        self.close()

    def _failed(self, error: Exception) -> None:
        log.warning('The plan in a window could not be read: %s', error)
        self._trouble = _('The plan could not be read: {0}').format(error)
        self._draw_failure()

    def _need(self, version: int) -> bool:
        """Whether a version's text is read; read now where it is not."""
        if version in self.texts:
            return True
        if version not in self._reading:
            self._reading.add(version)

            def done(result, error):
                self._reading.discard(version)
                if self.closed:
                    return
                if error is not None:
                    self._failed(error)
                    return
                self.texts[version] = result
                self.settle()
                self._show()
            self.call(lambda: self.read_text(version), done)
        return False

    # The diagrams it shows by their names.

    def _read_names(self, versions: List[Optional[int]], done) -> None:
        """What the names in these versions are now: in the approved one as it was approved, else the newest of each."""
        texts = [(version, self.texts.get(version) or '', self._approved_diagrams if version == self.approved else None)
                 for version in versions]
        self.call(lambda: {version: self.read_names(text, names) for version, text, names in texts}, done)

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

    def _tell_all(self) -> None:
        """What is drawn told anew what it is to know beside its text."""
        if self.drawn is None:
            return
        names, before = (self.names.get(version) or {} if version is not None else {} for version in self.drawn)
        for view in self._views:
            if not isinstance(view.get_parent(), Change):
                self.tell(view, names)
        for change in self.changes:
            change.name(names, before)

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
            self._tell_all()
            self._offer_comments()
            self._draw_comments()
            self._offer_pictures()
        self._read_names(versions, done)

    # The versions.

    def newest(self) -> Optional[int]:
        """The number of the newest version, of those no turn replaced."""
        return newest_of(self.versions)

    def _offer(self) -> None:
        """The two drop-downs, the versions chosen kept. One chosen that is no longer kept stays while its text is here."""
        rows, before = list(self.versions), self.more_entries()
        kept = {*(number for number, _words in before), *(row['version'] for row in rows)}
        for number in (self.shown, self.against):
            text = self.texts.get(number) if number is not None and number not in kept else None
            if text is not None:
                rows.append({'version': number, 'size': len(text)})
        rows.sort(key=lambda row: row['version'], reverse=True)
        listed = [*before, *zip([row['version'] for row in rows], self.words_of(rows, self.newest()))]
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

    def _chosen(self) -> None:
        self._offer()
        self._draw_banner()
        self._show()

    # Restoring one.

    def _draw_restore(self) -> None:
        newest_one, why = self.newest(), self.why_not_restored()
        self.restore.set_visible(newest_one not in (None, self.shown) and bool(self.text())
                                 and any(row['version'] == self.shown for row in self.versions))
        self.restore.set_sensitive(not why and not self._restoring)
        self.restore.set_tooltip_text(why or None)

    def _restore(self) -> None:
        """Restore This Version: the version shown written by the engine as the newest, which is then shown in its place, unless the
        person chose another meanwhile; a refusal is said in a toast."""
        if self._restoring or self.shown is None:
            return
        self._restoring, version, text = True, self.shown, self.text()

        def done(result, error):
            self._restoring = False
            if self.closed:
                return
            if error is not None:
                log.warning('Version %s of the plan in a window was not restored: %s', version, error)
                toast(self.scrolled, _('The version was not restored: {0}').format(error))
            else:
                self.texts[result] = text
                self._told = max(self._told or 0, result)
                if self.shown == version:
                    self.show_version(result)
                    self.scrolled.grab_focus()  # the button is gone
            self._draw_banner()
            self._draw_restore()
        self._draw_restore()
        self.call(lambda: self.write_again(version), done)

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
        drawing, text = self._drawing, self.texts.get(self.shown)
        if self.against is None:
            self._draw(wanted, text, None, '', '')
            return
        self._draw_bar()  # of the version chosen, while the other is still drawn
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
        self.call(compared, done)

    def _draw(self, wanted: tuple, text: Optional[str], found: Optional[plan_compare.Comparison], links: str,
              links_before: str) -> None:
        handed_on(self.page, self.scrolled)
        self._drop_rest()
        self.drawn, self._found, self._trouble = wanted, found, ''
        if found is None:
            self.tell(self.view, self.names.get(wanted[0]) or {})
        self.view.set_visible(found is None and bool(text))
        _said(self.nothing, '' if text or found is not None else self.nothing_words(wanted[0], text))
        child = self.changed.get_first_child()
        while child is not None:
            self.changed.remove(child)
            child = self.changed.get_first_child()
        self.changes, self.at = [], None
        self._views = [self.view] if found is None else []
        # A document that is long is drawn from its beginning, what is in sight at once and the rest as the main loop has time for it.
        self._parts = self._document(text or '') if found is None else self._comparison(found, links, links_before)
        self._headed = HEADING_LINE.search(text or '') is not None
        long = len(text or '') > AT_ONCE or found is not None and sum(len(entry.text) + EACH for entry in found.entries) > AT_ONCE
        self._draw_on(FIRST if long else AT_ONCE)
        self._selection_moved()
        self.changed.set_visible(found is not None)
        self.compare_line.set_visible(found is not None)
        self._draw_counted()
        for button in (self.previous, self.next):
            button.set_visible(found is not None and any(entry.mark != plan_compare.SAME for entry in found.entries))
        self._draw_place()
        self.copy.set_sensitive(bool(text))
        self.save.set_sensitive(bool(text))
        self._offer_pictures()
        self.scrolled.get_vadjustment().set_value(0)
        emptied(self.contents, self.scrolled)
        self.headings = []
        if self.whole:
            self._draw_whole()
        else:
            # The comments are those of the version before until all of this one is there.
            for widget in (self.comment, self.listed):
                handed_on(widget, self.scrolled)
                widget.set_visible(False)
            self._list_headings()
            self._draw_side()
            self._resting = GLib.idle_add(self._draw_rest)
        self._draw_failure()
        self._draw_bar()
        if self.whole:
            self.drawn_whole()

    # Drawn a part at a time: what needs the whole of it waits (`whole`).

    @property
    def whole(self) -> bool:
        """Whether all of the document chosen last is drawn."""
        return self._parts is None

    def _document(self, text: str) -> Iterator[int]:
        """The version alone, drawn a part at a time; each step gives about how much it drew, in characters."""
        if len(text) <= AT_ONCE or self.view.near(text):
            self.view.update(text)
            yield 0
        else:
            yield from self._grown(self.view, text)

    @staticmethod
    def _grown(view: MarkdownView, text: str) -> Iterator[int]:
        """A text drawn to the end of a segment at a time."""
        start = 0
        for end in [*segment_ends(text), len(text)]:
            view.update(text[:end], grown=start > 0)
            yield end - start
            start = end

    def _comparison(self, found: plan_compare.Comparison, links: str, links_before: str) -> Iterator[int]:
        """The same of two compared, an entry at a time, and a long stretch that is the same in parts of its own. The versions drawn and the names of their diagrams are those of then: an answer may
        have become a version meanwhile, and the names have been read again."""
        self.view.update('')
        for entry in found.entries:
            shown, against = self.drawn or (None, None)
            names, before = self.names.get(shown) or {}, self.names.get(against) or {}
            if entry.mark == plan_compare.SAME:
                text = plan_compare.drawable(entry.text, links)
                view = _drawn(text if len(text) <= STEP else '')
                self.tell(view, names)
                self._views.append(view)
                self.changed.append(view)
            else:
                change = Change(entry, links, links_before, names, before, self.tell)
                view, text = change.view, change.text
                self.changes.append(change)
                self.changed.append(change)
                if entry.mark != plan_compare.REMOVED:
                    self._views.append(change.view)
            if len(text) > STEP:
                yield from self._grown(view, text)
            else:
                yield len(text) + EACH

    def _draw_on(self, most: int) -> None:
        """Draw the next parts, about `most` characters of them."""
        while self._parts is not None and most > 0:
            drawn = next(self._parts, None)
            if drawn is None:
                self._parts = None
            else:
                most -= drawn

    def _draw_rest(self) -> bool:
        try:
            self._draw_on(STEP)
        except Exception:
            log.exception('The rest of a plan’s document could not be drawn')
            self._parts = None  # what waits for the whole of it goes by what is there
        if not self.whole:
            return GLib.SOURCE_CONTINUE
        self._resting = 0
        self._draw_whole()
        self._draw_bar()
        self.drawn_whole()
        return GLib.SOURCE_REMOVE

    def _drop_rest(self) -> None:
        """Nothing more is drawn of what was chosen before."""
        self._parts = None
        if self._resting:
            GLib.source_remove(self._resting)
            self._resting = 0

    def _draw_whole(self) -> None:
        """What goes by the whole of the document, now that it is there."""
        self._list_headings()
        self._offer_comments()
        self._draw_comments()
        self._selection_moved()  # words selected before can be commented on now
        self._draw_place()
        self._draw_side()

    def _list_headings(self) -> None:
        """Contents: the headings drawn so far, after those that are listed."""
        found = [heading for view in self._views for heading in view.headings()][:MOST_HEADINGS]
        listed = len(self.headings)
        if [(each.level, each.words) for each in found[:listed]] != [(each.level, each.words) for each in self.headings]:
            emptied(self.contents, self.scrolled)
            listed = 0
        self.headings = found
        for heading in found[listed:]:
            self.contents.append(self.heading_row(Gtk.Label(
                label=heading.words, xalign=0, wrap=True, wrap_mode=Pango.WrapMode.WORD_CHAR,
                margin_start=INDENT * heading.level)))
        for widget in (self.contents_title, self.contents):
            widget.set_visible(bool(self.headings))
        self.headings_listed()

    def _draw_counted(self) -> None:
        """What the document drawn is compared with, and how much differs."""
        if self._found is not None and self.drawn is not None and self.drawn[1] is not None:
            _said(self.counted, counted_words(self.drawn[1], self._found))

    # The comments.

    def _takes_comments(self) -> bool:
        """Whether what is drawn can be commented on: a version, where the side has comments."""
        return self.comments is not None and self.drawn is not None and self.whole

    def _offer_comments(self) -> None:
        """The text the comments are looked for in, as it is drawn, and Comment, on its words and on its diagrams; taken from them on the answer, which may be drawn in the same widgets."""
        if not self.whole:
            return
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
        new = plan_comments.comment(quote, heading, self.drawn[0], '', diagram, named)
        self._open_form(new, self.comments.written(new), True)

    def _open_form(self, each: dict, save: Callable[[str, Callable[[str], None]], None], new: bool) -> None:
        """The form with the words of a comment, which `save` keeps (`Comments.written`)."""
        def done(text: str, taken: Callable[[str], None]) -> None:
            def told(refused: str) -> None:
                if self.closed:
                    return
                taken(refused)
                if new and not refused and self.split.get_collapsed():
                    toast(self.scrolled, _('Comment added'))  # the list is folded away
            save(text, told)
        self.form.open(each['quote'], each['text'], done)

    def _edit_comment(self, each: Optional[dict]) -> None:
        if self.split.get_collapsed():
            self.split.set_show_sidebar(False)  # it lies over the form's document
        if each is None:
            self._write_comment('', '')
        else:
            self._open_form(each, self.comments.written(each, each), False)

    def _remove_comment(self, each: dict) -> None:
        self.comments.remove(each)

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

    def _commented(self) -> Optional[tuple]:
        """The version the comments are listed for, and its drawn text; None where they are not listed: beside the answer, which is no version."""
        return (self.drawn[0], self._drawn_text) if self.drawn is not None and self._takes_comments() else None

    def _draw_comments(self) -> None:
        """The comments listed, as the version they are listed for has their quotes or not."""
        if self.comments is None or self.closed:
            return
        of = self._commented()
        if of is None and (self.drawn is None or not self.whole):
            return
        if of is not None:
            version, drawn = of
            self.listed.draw(self.comments.all, version, drawn, self.comments.on_its_way)
        self.listed.whole.set_visible(self.comment.get_visible())
        self._draw_sending()
        self._show_comments()
        self._draw_failure()

    def _show_comments(self) -> None:
        """The box of the comments, while one can be written, there is one, or something is said of those that were sent."""
        of = self._commented()
        if self.comments is None or of is None and (self.drawn is None or not self.whole):
            return
        shown = of is not None and (self.comment.get_visible() or bool(self.comments.all) or self.listed.says())
        if not shown:
            handed_on(self.listed, self.rest())
        self.listed.set_visible(shown)
        self._draw_side()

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

    def bring(self, heading: Heading) -> None:
        """The same where the document may have been drawn only now: at each frame again until it stays there, since a label has no place before it is laid out and a table over it finds
        its height after that; not once the person scrolls."""
        self.go_to(heading)
        drawn, adjustment = self.drawn, self.scrolled.get_vadjustment()
        put, stayed, left = [adjustment.get_value()], [0], [FRAMES]

        def again(*_args) -> bool:
            left[0] -= 1
            if self.closed or self.drawn is not drawn or abs(adjustment.get_value() - put[0]) > 1:
                return GLib.SOURCE_REMOVE
            self._scroll_to_text(heading.label, heading.at)
            stayed[0] = stayed[0] + 1 if abs(adjustment.get_value() - put[0]) < 1 else 0
            put[0] = adjustment.get_value()
            return GLib.SOURCE_CONTINUE if stayed[0] < STAYED and left[0] > 0 else GLib.SOURCE_REMOVE
        self.scrolled.add_tick_callback(again)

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
        self.previous.set_sensitive(self.whole and bool(self.at))
        self.next.set_sensitive(self.whole and (self.at is None or self.at + 1 < len(self.changes)))

    # The side column.

    def _draw_side(self) -> None:
        """The column with nothing to show is folded, and its button gone."""
        coming = not self.whole and (self._headed or self.comments is not None)  # the headings further down, or the comments
        has = bool(self.headings) or coming or self.listed.get_visible() or any(part.get_visible() for part in self.own)
        if has != self.toggle.get_visible():
            self.toggle.set_visible(has)
            self.split.set_show_sidebar(has and not self.split.get_collapsed())
        elif not has:
            self.split.set_show_sidebar(False)  # a window made wide again shows the column by itself

    # The bottom.

    def _draw_bar(self) -> None:
        """What goes by what is drawn and by what the side says now."""
        if self.closed:
            return
        self._draw_restore()
        self._draw_sending()
        self._draw_failure()

    def _draw_failure(self) -> None:
        _said(self.failure, '\n'.join(words for words in (
            self._trouble, *self.failures(), self.comments.failure if self.comments is not None else '') if words))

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
        choose_save(self, self.submit, _('Save Plan'), plan_file_name(run_words.plan_title(text)),
                    text.encode('utf-8'), done)

    def _escape(self) -> None:
        """Escape gives up the comment being written, else closes the window."""
        if self.form.get_visible():
            self.form.give_up()
        else:
            self.leave()

    def leave(self) -> None:
        """The person closes the window."""
        self.close()

    def _closing(self, *_args) -> bool:
        if not self.closed:
            self.closed = True
            self._drop_rest()
            self._primary.disconnect(self._primary_heard)
            if self._looking:
                GLib.source_remove(self._looking)
                self._looking = 0
            if self.comments is not None:
                self.comments.changed = None
            self.unfollow()
        return False


# `open_questions` and `plan_question` are the session's side's, handed on for whoever asks this module what the plan's question is.
__all__ = ['ANSWER', 'Change', 'Choice', 'PlanWindow', 'Read', 'UNSAVED', 'counted_words', 'mark_words', 'open_questions', 'plan_question']
