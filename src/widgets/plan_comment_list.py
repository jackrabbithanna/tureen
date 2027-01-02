"""The person's comments in the plan's window (step 14, WP-333): what the window asks of whoever keeps them (`Comments`), a
session's, kept until they are sent (`PlanComments`), the list of them in the window's side column (`CommentList`), the form one is
written in (`CommentForm`), and how a passage is read from the document as it is drawn and found in it again. What a comment is,
and the message they make, are `plan_comments`'. Those on a project's plan are `project_plan_comments`' (step 25, WP-471b).

**Whose they are.** `PlanComments` is the agent tab's, beside its composer: the tab keeps them in the session's draft
(`settings.planComments`), so that they outlive the plan's window, the tab and the application, and says where they can go
(`where()`): to a run at work (`RUN`), into the tab's next message (`NEXT`), or nowhere now (`HELD`). It is told of its runs'
moves whether the window is open or not (`moved`), so that comments sent back with the plan go from the list once the engine
has taken the answer, and stay where it refused it.

**A passage** is within one part of the document as `MarkdownView` draws it: a stretch of paragraphs, headings and lists
between two blocks of code, tables or equations, a code block, or a table's cell. A selection never spans two. **A diagram**
is one passage, its source, whether its picture or its source is shown (`on_diagram`); where its source is shown, words of
it can be selected as in a code block."""
from gettext import gettext as _, ngettext
import logging
from typing import Any, Callable, Iterator, List, NamedTuple, Optional, Sequence, Tuple

from gi.repository import Adw, Gtk, Pango

from .. import plan_comments
from ..diagram_block import DiagramBlock
from ..engine import events as ev
from ..engine import reader as rd
from ..markdown_view import Heading, MarkdownView, MathLabel, TableBlock, markup_text
from ..run_words import walk

log = logging.getLogger(__name__)

RUN, NEXT, HELD = 'run', 'next', 'held'


# A passage in the drawn document.

class Piece(NamedTuple):
    """A part of the drawn document: the block it is in, counted from the document's start; the widget; and its text."""
    block: int
    widget: Gtk.Widget
    text: str


def _parts(widget: Gtk.Widget) -> Iterator[Gtk.Widget]:
    """The labels and text views under a widget whose words can be selected, in order, those hidden left out."""
    if not widget.get_visible():
        return
    if isinstance(widget, Gtk.TextView) or isinstance(widget, Gtk.Label) and widget.get_selectable():
        yield widget
        return
    child = widget.get_first_child()
    while child is not None:
        yield from _parts(child)
        child = child.get_next_sibling()


def _blocks(views: List[MarkdownView]) -> Iterator[Tuple[int, Gtk.Widget]]:
    at = 0
    for view in views:
        child = view.get_first_child()
        while child is not None:
            yield at, child
            at += 1
            child = child.get_next_sibling()


def diagrams(views: List[MarkdownView]) -> List[DiagramBlock]:
    return [block for _at, block in _blocks(views) if isinstance(block, DiagramBlock)]


def _source_view(block: DiagramBlock) -> Optional[Gtk.TextView]:
    """The view of a diagram's source, shown or not."""
    view = block.code._code_scrolled.get_child()
    return view if isinstance(view, Gtk.TextView) else None


def selectable(views: List[MarkdownView]) -> List[Gtk.Widget]:
    """The widgets whose words can be selected, a diagram's source among them while its picture is shown."""
    found: List[Gtk.Widget] = []
    for _at, block in _blocks(views):
        source = _source_view(block) if isinstance(block, DiagramBlock) else None
        found += [source] if source is not None else _parts(block)
    return found


def _text(widget: Gtk.Widget) -> str:
    if isinstance(widget, Gtk.TextView):
        buffer = widget.get_buffer()
        return buffer.get_text(*buffer.get_bounds(), True)
    return widget.get_text().replace(MathLabel.OBJECT, ' ') if isinstance(widget, Gtk.Label) else ''


def pieces(views: List[MarkdownView]) -> List[Piece]:
    """The document's text as it is drawn, in parts; a table's rows from what it holds, which are not all drawn, and a
    diagram as its source, which its picture is of."""
    found = []
    for at, block in _blocks(views):
        if isinstance(block, TableBlock):
            rows = [block.store.get_item(index).cells for index in range(block.store.get_n_items())]
            found += [Piece(at, block, markup_text(cell)) for row in rows for cell in row]
        elif isinstance(block, DiagramBlock):
            named = f'\n{plan_comments.named_text(block.name)}' if block.name else ''
            found.append(Piece(at, block, f'{block.source or ""}{named}'))
        else:
            found += [Piece(at, part, _text(part)) for part in _parts(block)]
    return found


def _offset(heading: Heading) -> int:
    """Where a heading begins in its label's text, in characters."""
    return len(heading.label.get_text().encode('utf-8')[:heading.at].decode('utf-8', 'ignore'))


def _under(views: List[MarkdownView], at: int, part: Optional[Gtk.Widget] = None, start: int = 0) -> str:
    """The words of the last heading before the block `at`, or in its label `part` with its line ended by `start`; '' for
    none."""
    blocks, under = {id(each): number for number, each in _blocks(views)}, ''
    for heading in (each for view in views for each in view.headings()):
        ends = heading.label.get_text().find('\n', _offset(heading))
        if blocks.get(id(heading.label), -1) < at or part is heading.label and 0 <= ends <= start:
            under = heading.words
    return under


def on_diagram(views: List[MarkdownView], diagram: DiagramBlock) -> Tuple[str, str]:
    """What a comment on a diagram quotes, its source, or its name where the document shows it by that, and the heading it stands
    under."""
    at = next((number for number, each in _blocks(views) if each is diagram), 0)
    return diagram.name or diagram.source or '', _under(views, at)


def selected(views: List[MarkdownView]) -> Optional[Tuple[str, str]]:
    """The words selected in the document, and the heading they stand under ('' for none: the last that ends before them);
    None with nothing but spaces selected."""
    for at, block in _blocks(views):
        for part in _parts(block):
            if isinstance(part, Gtk.TextView):
                bounds = part.get_buffer().get_selection_bounds()
                start, end = (each.get_offset() for each in bounds) if bounds else (0, 0)
            else:
                _some, start, end = part.get_selection_bounds()
            words = _text(part)[start:end]
            if words.strip():
                return words, _under(views, at, part, start)
    return None


def shown_at(piece: Piece) -> Gtk.Widget:
    """The widget that shows a part's text: for a diagram whose source is shown, that source's view."""
    if isinstance(piece.widget, DiagramBlock) and piece.widget.code.get_visible():
        return _source_view(piece.widget) or piece.widget
    return piece.widget


def located(views: List[MarkdownView], headings: List[Heading], each: dict) -> Tuple[Optional[Piece], int, Optional[Heading]]:
    """Where a comment's passage is: its part and the place in its text, the first under its heading, else the first at all;
    and the heading. None for what the document does not have."""
    heading = next((found for found in headings if found.words == each['heading']), None) if each['heading'] else None
    found = pieces(views)
    if not each['quote']:
        return None, 0, heading
    begins = next(((piece.block, _offset(heading)) for piece in found if piece.widget is heading.label), (0, 0)) \
        if heading is not None else (0, 0)
    for after in (begins, (0, 0)):
        for piece in found:
            if piece.block >= after[0]:
                at = plan_comments.find(plan_comments.sought(each), piece.text, after[1] if piece.block == after[0] else 0)
                if at is not None:
                    return piece, 0 if each.get('named') else at, heading
    return None, 0, heading


# The comments.

class Comments:
    """What a plan's window asks of the person's comments on the plan that no agent read: `all` of them, the oldest first; whether they are
    being sent (`sending`); and why the last thing failed (`failure`). `changed` is the window's, told when they change."""

    def __init__(self) -> None:
        self.all: List[dict] = []
        self.changed: Optional[Callable[[], None]] = None
        self.failure = ''
        self.sending = False

    def _tell(self) -> None:
        if self.changed is not None:
            self.changed()

    def written(self, each: dict, was: Optional[dict] = None) -> Callable[[str, Callable[[str], None]], None]:
        """What the form gives its words to (`CommentForm.open`): a new comment like `each` with them, or the one there `was` with them.
        One that was sent or removed meanwhile is a new one."""
        raise NotImplementedError

    def remove(self, *these: dict) -> None:
        raise NotImplementedError

    def on_its_way(self, each: dict) -> str:
        """What is said of a comment that was sent and is not read yet, which can be neither changed nor removed; '' for any other."""
        return ''


class PlanComments(Comments):
    """See the module. The tab's: `saved()` keeps them with its draft, `where()` says where they can go now, `steer(text,
    done)` sends a message to the run at work and calls `done(error)`, `put(text)` puts one into the composer, and `writes()`
    says whether the agent they go to may write the plan."""

    def __init__(self, saved: Callable[[], None], where: Callable[[], str],
                 steer: Callable[[str, Callable[[Any], None]], None], put: Callable[[str], None],
                 writes: Callable[[], bool]) -> None:
        super().__init__()
        self.where, self.writes = where, writes
        self._saved, self._steer, self._put = saved, steer, put
        self._back: Optional[tuple] = None  # sent back with the plan: the question's id, the words, the comments

    def _keep(self) -> None:
        self._saved()
        self._tell()

    def restore(self, value: Any) -> None:
        """Those a draft holds, read back."""
        self.all = plan_comments.kept(value)
        self._tell()

    def add(self, each: dict) -> None:
        self.all.append(each)
        self._keep()

    def written(self, each: dict, was: Optional[dict] = None) -> Callable[[str, Callable[[str], None]], None]:
        def save(text: str, taken: Callable[[str], None]) -> None:
            new = {**each, 'text': text.strip()}
            at = next((index for index, known in enumerate(self.all) if known is was), None)
            if at is None:
                self.add(new)
            else:
                self.all[at] = new
                self._keep()
            taken('')
        return save

    def remove(self, *these: dict) -> None:
        self.all = [each for each in self.all if not any(each is gone for gone in these)]
        self._keep()

    # Sending: they go from the list once they were taken, those written or changed since stay.

    def sent_back(self, interrupt_id: str, text: str) -> None:
        """They are on their way as the words the plan is sent back with."""
        self.failure = ''
        self._back = (interrupt_id, text, list(self.all))

    def moved(self, session) -> None:
        """The session's runs moved: whether the plan's question was answered with the comments sent."""
        if self._back is None or session is None:
            return
        interrupt_id, text, these = self._back
        item = next((item for run in session.runs.values() for item in walk(run.root) if item.kind == rd.INTERRUPT
                     and item.fields.get('interruptId') == interrupt_id), None)
        if item is None or item.fields.get('state') == rd.OPEN and not item.fields.get('ended'):
            return
        self._back = None
        payload = item.fields.get('payload')
        if item.fields.get('state') == ev.RESOLVED and isinstance(payload, dict) and payload.get('message') == text:
            self.remove(*these)

    def send(self, text: str) -> None:
        """Send Comments: to the run at work, as the tab's Send Message."""
        these, self.sending, self.failure = list(self.all), True, ''

        def done(error) -> None:
            self.sending = False
            if error is None:
                self.remove(*these)
                return
            log.warning('The comments on a plan could not be sent: %s', error)
            self.failure = _('The comments could not be sent: {0}').format(error)
            self._tell()
        self._tell()
        self._steer(text, done)

    def put(self, text: str) -> None:
        """Put Comments in the Next Message: the composer keeps them from now on."""
        self.failure = ''
        self.all = []
        self._put(text)
        self._keep()


# The widgets.

def _label(text: str = '', *classes: str, **more: Any) -> Gtk.Label:
    return Gtk.Label(label=text, xalign=0, wrap=True, wrap_mode=Pango.WrapMode.WORD_CHAR, css_classes=list(classes), **more)


def quoted(quote: str) -> Gtk.Label:
    """A comment's quote on two lines at most, or that it is on the whole plan."""
    return _label(plan_comments.folded(quote) or _('On the whole plan'), 'dim-label', lines=2,
                  ellipsize=Pango.EllipsizeMode.END)


class CommentRow(Gtk.ListBoxRow):
    """A comment in the list: its quote, the heading and the version where it is another, its words, whether the version
    shown has the quote no longer, and Edit and Remove, or that it is on its way (`going`). Read out with its quote and its words."""

    def __init__(self, each: dict, version: int, gone: bool, edit: Callable[[dict], None],
                 remove: Callable[[dict], None], going: str = '') -> None:
        super().__init__()
        self.comment = each
        self.quote = quoted(each['quote'])
        # Translators: beside a comment on a plan document that was written on another version than the one shown.
        on = _('on version {n}').format(n=each['version']) if each['version'] != version else ''
        self.under = _label(' · '.join(part for part in (each['heading'], on) if part), 'caption', 'dim-label')
        self.under.set_visible(bool(self.under.get_text()))
        self.words = _label(each['text'])
        # Translators: under a comment whose quoted words the version of the plan document shown does not have.
        self.gone = _label(_('Not in version {n}.').format(n=version) if gone else '', 'caption', visible=gone)
        self.edit = Gtk.Button(label=_('Edit'), css_classes=['flat'])
        self.edit.connect('clicked', lambda _button: edit(each))
        self.remove = Gtk.Button(label=_('Remove'), css_classes=['flat'])
        self.remove.connect('clicked', lambda _button: remove(each))
        self.going = _label(going, 'caption', 'dim-label', visible=bool(going))
        buttons = Adw.WrapBox(child_spacing=6, line_spacing=6, visible=not going)
        buttons.append(self.edit)
        buttons.append(self.remove)
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=3, margin_top=6, margin_bottom=6)
        for child in (self.quote, self.under, self.words, self.gone, self.going, buttons):
            box.append(child)
        self.set_child(box)
        said = '\n'.join(part.get_text() for part in (self.quote, self.under, self.words, self.gone, self.going) if part.get_text())
        self.update_property([Gtk.AccessibleProperty.LABEL], [said])


def _focused(within: Gtk.Widget) -> Optional[Gtk.Widget]:
    """What has the keyboard's focus of the window, where that is in `within`."""
    root = within.get_root()
    focus = root.get_focus() if isinstance(root, Gtk.Window) else None
    return focus if focus is not None and (focus is within or focus.is_ancestor(within)) else None


def handed_on(within: Gtk.Widget, to: Gtk.Widget) -> None:
    """Before what is in `within` is taken out: the keyboard's focus handed to `to` where it is there (to nothing where `to`
    cannot take it). A focused widget that is removed is left for GTK to move the focus from after the next frame, and
    GTK 4.22 then reads that widget once it is freed where the next one forward is a label that can be selected or that has
    links (`gtk_label_grab_focus` keeps the old focus without a reference of its own): it ended test runs at a fault."""
    if _focused(within) is not None and not (to.get_mapped() and to.grab_focus()):
        within.get_root().set_focus(None)


def emptied(rows: Gtk.ListBox, to: Gtk.Widget) -> None:
    """Take every row out of `rows`, the focus handed to `to` first (`handed_on`)."""
    handed_on(rows, to)
    rows.remove_all()


class Beside(NamedTuple):
    """What a plan's window puts round the button that sends the comments: `before` it, `after` it and what it says under it, and what has
    the button `watch`ed, `watch(button, pressed)`, where not each press of it counts."""
    before: Sequence[Gtk.Widget] = ()
    after: Sequence[Gtk.Widget] = ()
    watch: Optional[Callable[[Gtk.Button, Callable[[], None]], None]] = None


class CommentList(Gtk.Box):
    """Comments (n), in the side column: the list, Comment on the Whole Plan, and the one button that sends them. `go(each)`
    brings a comment's passage into view, `edit(each)` opens the form (None: on the whole plan), `remove(each)` takes one
    away and `send()` sends them all.

    Drawn anew, it keeps the keyboard's focus at the comment that had it, or where that is gone at the one in its place: at its row, never
    at a button that would take away one more. With no comment left, and from the button as it goes or cannot be pressed, the focus goes to
    Comment on the Whole Plan, or where that is not there to the window's `rest()`."""

    def __init__(self, go: Callable[[dict], None], edit: Callable[[Optional[dict]], None], remove: Callable[[dict], None],
                 send: Callable[[], None], rest: Callable[[], Gtk.Widget], beside: Beside = Beside()) -> None:
        super().__init__(orientation=Gtk.Orientation.VERTICAL, spacing=6, visible=False)
        self._edit, self._remove, self._rest, self._after = edit, remove, rest, beside.after
        self.title = _label(_('Comments'), 'caption-heading', margin_start=6)
        self.list = Gtk.ListBox(selection_mode=Gtk.SelectionMode.NONE, css_classes=['navigation-sidebar'])
        self.list.update_property([Gtk.AccessibleProperty.LABEL], [_('Comments')])
        self.list.connect('row-activated', lambda _box, row: go(row.comment))
        self.whole = Gtk.Button(child=_label(_('Comment on the Whole Plan'), justify=Gtk.Justification.CENTER))
        self.whole.connect('clicked', lambda _button: edit(None))
        self.send_words = _label(justify=Gtk.Justification.CENTER)
        self.send = Gtk.Button(child=self.send_words, visible=False)
        if beside.watch is not None:
            beside.watch(self.send, send)
        else:
            self.send.connect('clicked', lambda _button: send())
        self.note = _label('', 'dim-label', 'caption', visible=False)
        for button in (self.whole, self.send):
            button.get_child().set_xalign(0.5)
            button.set_margin_start(6)
            button.set_margin_end(6)
        self.note.set_margin_start(6)
        for child in (self.title, self.list, self.whole, *beside.before, self.send, self.note, *beside.after):
            self.append(child)
        self.rows: List[CommentRow] = []
        self._drawn: Optional[tuple] = None  # the version the rows are of, and its text

    def _next(self) -> Gtk.Widget:
        return self.whole if self.whole.get_mapped() else self._rest()

    def says(self) -> bool:
        """Whether something is said of comments that were sent, which are in the list no longer."""
        return any(each.get_visible() for each in self._after)

    def draw(self, comments: List[dict], version: int, drawn: str, on_its_way: Callable[[dict], str] = lambda _each: '') -> None:
        if (version, drawn) == self._drawn and [id(row.comment) for row in self.rows] == [id(each) for each in comments]:
            return
        self._drawn = version, drawn
        at = next((index for index, row in enumerate(self.rows) if _focused(row) is not None), None)
        had = self.rows[at].comment if at is not None else None
        emptied(self.list, self._next())
        self.rows = [CommentRow(each, version, plan_comments.missing(each, version, drawn), self._edit, self._remove, on_its_way(each))
                     for each in comments]
        for row in self.rows:
            self.list.append(row)
        self.list.set_visible(bool(self.rows))
        if at is not None and self.rows:
            next((row for row in self.rows if row.comment == had), self.rows[min(at, len(self.rows) - 1)]).grab_focus()
        if not self.rows:
            handed_on(self.send, self._next())
        self.send.set_visible(bool(self.rows))
        # Translators: over the comments on a plan document; {n} is how many there are.
        self.title.set_text(ngettext('Comments ({n})', 'Comments ({n})', len(comments)).format(n=len(comments))
                            if comments else _('Comments'))

    def offer(self, words: str, ready: bool, note: str = '', there: bool = True) -> None:
        """The button's words, which say where the comments go; whether it may be pressed; why not; and whether it is there at all, as it is beside comments alone."""
        self.send_words.set_text(words)
        if not (ready and there):
            handed_on(self.send, self._next())
        self.send.set_sensitive(ready)
        self.send.set_visible(there and bool(self.rows))
        self.note.set_text(note)
        self.note.set_visible(bool(note) and bool(self.rows))


class CommentForm(Gtk.Box):
    """The form a comment is written in, under the document: what it is on, its words, Cancel, and Add, or Save for one
    edited. `open(quote, words, done)`: `done(text, taken)` is given the words, and calls `taken('')` once they are kept, on which the
    form closes; or it says why they are not, and the form stays with them. One with words in it is not opened on another."""

    def __init__(self, closed: Callable[[], None]) -> None:
        super().__init__(orientation=Gtk.Orientation.VERTICAL, spacing=6, margin_top=6, margin_bottom=6, visible=False,
                         accessible_role=Gtk.AccessibleRole.GROUP)
        self.update_property([Gtk.AccessibleProperty.LABEL], [_('Comment')])
        self._closed = closed
        self._done: Optional[Callable[[str, Callable[[str], None]], None]] = None
        self._began = ''  # the words it was opened with
        self.waiting = False  # its words are being kept
        self.answered: Optional[Callable[[], None]] = None  # told once that is over
        self.quote = quoted('')
        self.words = Gtk.TextView(wrap_mode=Gtk.WrapMode.WORD_CHAR, accepts_tab=False, top_margin=6, bottom_margin=6,
                                  left_margin=6, right_margin=6)
        self.words.update_property([Gtk.AccessibleProperty.LABEL], [_('Comment')])
        self.cancel = Gtk.Button(label=_('Cancel'))
        self.cancel.connect('clicked', lambda _button: self.give_up())
        self.add = Gtk.Button(css_classes=['suggested-action'], sensitive=False)
        self.add.connect('clicked', lambda _button: self._add())
        self.words.get_buffer().connect('changed', lambda _buffer: self.add.set_sensitive(bool(self.text().strip())))
        buttons = Adw.WrapBox(child_spacing=6, line_spacing=6, align=1.0)
        buttons.append(self.cancel)
        buttons.append(self.add)
        # Why its words are not kept, read out as it comes.
        self.refused = Gtk.Label(xalign=0, wrap=True, wrap_mode=Pango.WrapMode.WORD_CHAR, css_classes=['error'], visible=False,
                                 accessible_role=Gtk.AccessibleRole.STATUS)
        self.append(self.quote)
        self.append(Gtk.Frame(child=Gtk.ScrolledWindow(child=self.words, min_content_height=72, max_content_height=160,
                                                       propagate_natural_height=True,
                                                       hscrollbar_policy=Gtk.PolicyType.NEVER)))
        self.append(self.refused)
        self.append(buttons)

    def text(self) -> str:
        buffer = self.words.get_buffer()
        return buffer.get_text(*buffer.get_bounds(), True)

    @property
    def unsaved(self) -> bool:
        """Whether words stand in it that are not kept."""
        text = self.text().strip()
        return self.get_visible() and bool(text) and text != self._began.strip()

    def open(self, quote: str, words: str, done: Callable[[str, Callable[[str], None]], None]) -> None:
        if self.get_visible() and self.text().strip():
            self.words.grab_focus()  # one is being written: kept
            return
        self._done, self._began = done, words
        self.quote.set_text(plan_comments.folded(quote) or _('On the whole plan'))
        self.words.get_buffer().set_text(words)
        self.add.set_label(_('Save') if words else _('Add'))
        self.set_visible(True)
        self.words.grab_focus()

    def give_up(self) -> None:
        """Cancel, and Escape: nothing while its words are being kept, which may be refused."""
        if not self.waiting:
            self.close()

    def close(self, back: bool = True) -> None:
        """Close it; `back`, whether the keyboard's focus goes back to the document."""
        self._done = None
        self.set_visible(False)
        self._wait(False)
        self.words.get_buffer().set_text('')
        if back:
            self._closed()
        self._told()

    def _wait(self, waiting: bool, refused: str = '') -> None:
        """Whether its words are being kept, in which nothing is written then; else why they are not, '' for no reason."""
        self.waiting = waiting
        self.words.set_editable(not waiting)
        self.refused.set_text(refused)
        self.refused.set_visible(bool(refused))

    def _told(self) -> None:
        answered, self.answered = self.answered, None
        if answered is not None:
            answered()

    def _add(self) -> None:
        done, text = self._done, self.text()
        if done is None or self.waiting or not text.strip():
            return
        self._wait(True)

        def taken(refused: str) -> None:
            if self._done is not done:
                return  # it was closed meanwhile, or is open on another
            if not refused and self.text() == text:
                self.close(_focused(self) is not None)  # the person may have gone on elsewhere
            else:
                self._wait(False, refused)
                self._told()
        done(text, taken)


__all__ = ['HELD', 'NEXT', 'RUN', 'Beside', 'CommentForm', 'CommentList', 'CommentRow', 'Comments', 'PlanComments', 'diagrams', 'located',
           'on_diagram', 'pieces', 'selectable', 'selected', 'shown_at']
