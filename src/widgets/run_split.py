"""A tab's two parts with a handle between them, the lower one folded away and opened again, and what stands in the lower
part or in the side pane in a scroller of its own: an agent's tab (`agent_view`) and the editor of a chat, a response and a
comparison (`tab.ChatEditor`) share them."""
from typing import Callable, Optional

from gi.repository import GLib, Gtk

# The split (WP-237, `RunSplit`): the least height of a run's timeline, which shows an approval card's buttons, and of
# the scroller of the form or of a page of the settings, a few lines of them, in pixels.
RUN_AREA_LEAST = 160
FORM_LEAST = 96
# How far above where the opened editor's least would put it a folded editor's handle must be dragged to open it
# (`RunSplit`), so that a drag held at the fold neither opens nor folds it at each move.
OPEN_DRAG = 12


def page_scroller(child: Gtk.Widget, framed: bool = False) -> Gtk.ScrolledWindow:
    """`child` in a scroller of its own, which scrolls only up and down, for a page of a switcher, a panel of the
    side pane or an agent's folders. `framed`: `child` is a field, which scrolls itself, framed and kept off what is over
    it as the others' rows are."""
    scroller = Gtk.ScrolledWindow(child=child, hscrollbar_policy=Gtk.PolicyType.NEVER,
                                  vscrollbar_policy=Gtk.PolicyType.AUTOMATIC, min_content_height=FORM_LEAST,
                                  vexpand=True)
    if framed:
        scroller.add_css_class('editor-frame')
        scroller.set_margin_top(12)
    else:
        child.set_margin_top(12)
        child.set_margin_bottom(12)
    return scroller


class RunSplit(Gtk.Paned):
    """A tab's two parts (WP-237): the run's area above (`top`: the timeline and the run's lines and controls) and
    the editor below (an agent's: the session's task, Run and its folders, or a scroller of the recipe's form above Run; a
    chat's: its message and its pages), with the handle between them to drag. The run's area takes the height the
    window gains; neither part is made smaller than its least height, the editor's being its scroller's least and its
    rows'.

    The handle is placed once, at the first allocation with a height (`placed`). With `share` (a third for a
    session's tab, half for a chat's) the editor has that share of the height, or its least height where that is
    more. Else (recipe mode) the editor is at its natural
    height where that leaves the run's area at least half of the height, else the run's area at half; the editor's
    natural height is found from what it holds at that moment: the folder picker's parts, read from `folders/list` on a
    worker, may come after, and then scroll with the form. After that the handle is the person's; it is kept for the
    life of the tab and stored nowhere.

    The editor folds and opens again (WP-269, `fold`, its owner hiding and showing what is folded away): folded, the
    handle is at the bottom and the run's area takes whatever the window gains or loses; opened, the editor has the
    height it had as it was folded, or where a drag folded it, its first height again. A drag of the handle to its lowest
    folds it, and one of a folded editor's handle up past where the opened editor's least would put it opens it there
    (`dragged`, told whether it folded); a smaller one leaves it folded.

    An agent's folded editor is one line, and has its least height. With `opens` (a chat's, WP-378) what stays of a folded
    editor may grow, a message as it is typed: it has its natural height, the run's area giving it down to its own least,
    and opened at first it stands a little above its least, so that a drag down folds it. `opens` says how much more than
    a folded editor's least height the opened one's is: it may be folded before it was ever open."""

    def __init__(self, top: Gtk.Widget, editor: Gtk.Widget, share: Optional[float] = None,
                 dragged: Optional[Callable[[bool], None]] = None, opens: Optional[Callable[[], int]] = None) -> None:
        super().__init__(orientation=Gtk.Orientation.VERTICAL, start_child=top, end_child=editor,
                         resize_start_child=True, resize_end_child=False, shrink_start_child=False,
                         shrink_end_child=False, vexpand=True)
        self.share = share
        self.placed = self._forgotten = False
        self._placing = 0
        # Folded: the editor's height to open to (None: its first height again), and the opened editor's least with
        # the handle, as the height under the handle (None: not known, so a drag does not open it).
        self.folded = False
        self._kept: Optional[int] = None
        self._least: Optional[int] = None
        self.dragged = dragged
        self.opens = opens
        self._allocating = self._moving = False
        self.connect('notify::position', lambda *_args: self._moved())

    def do_size_allocate(self, width: int, height: int, baseline: int) -> None:
        self._allocating = True  # a position the allocation keeps within the least heights is no drag
        try:
            Gtk.Paned.do_size_allocate(self, width, height, baseline)
            if self.opens is not None and self.folded and self.placed and height > 0:
                bottom = self._bottom()
                if bottom != self.get_position():  # what stays of the folded editor has grown, or is less again
                    self.set_position(bottom)
                    Gtk.Paned.do_size_allocate(self, width, height, baseline)
        finally:
            self._allocating = False
        if not self.placed and not self._forgotten and not self._placing and height > 0:
            # Placed after this allocation, not within it: a position set here would allocate again.
            self._placing = GLib.idle_add(self._place)

    def _place(self) -> bool:
        """The first position (see the class), once the paned and its editor have been allocated."""
        self._placing = 0
        editor = self.get_end_child()
        if self.placed or editor is None or self.get_height() <= 0 or editor.get_height() <= 0:
            return GLib.SOURCE_REMOVE
        self._move(self.get_height() if self.folded else self._first())
        self.placed = True
        return GLib.SOURCE_REMOVE

    def _handle(self) -> int:
        """The handle's height: what the two children's allocations, with the editor's margins, leave of the height."""
        editor = self.get_end_child()
        given = editor.get_height() + editor.get_margin_top() + editor.get_margin_bottom()
        return max(0, self.get_height() - self.get_start_child().get_height() - given)

    def _bottom(self) -> int:
        """Where a folded editor's handle is: at the bottom, or, for one that may grow, above its natural height, the
        run's area keeping its least."""
        if self.opens is None:
            return self.get_height()
        natural = self.get_end_child().measure(Gtk.Orientation.VERTICAL, self.get_width())[1]
        return max(self.get_property('min-position'), self.get_height() - self._handle() - natural)

    def _first(self) -> int:
        """The first position: the editor's share of the height, or in recipe mode the editor's natural height where that
        leaves the run's area at least half (see the class)."""
        height, editor, handle = self.get_height(), self.get_end_child(), self._handle()
        if self.share is not None:
            position = height - handle - int((height - handle) * self.share)
            if self.opens is None:
                return position
            least = editor.measure(Gtk.Orientation.VERTICAL, self.get_width())[0]
            return max(self.get_property('min-position'), min(position, height - handle - least - OPEN_DRAG))
        natural = editor.measure(Gtk.Orientation.VERTICAL, self.get_width())[1]
        return max((height + 1) // 2, height - handle - natural)

    def _move(self, position: int) -> None:
        """The handle put at `position` by the tab, which is no drag."""
        self._moving = True
        try:
            self.set_position(position)
        finally:
            self._moving = False

    def fold(self, folded: bool, dragged: bool = False) -> None:
        """Fold the editor, what is folded away hidden already, keeping its height to open to; or open it, what it holds
        shown already, to that height. Folded or opened by a drag, the drag's position is kept: opened later, the
        editor has its first height again."""
        if folded == self.folded:
            return
        self.folded = folded
        height = self.get_height()
        if not self.placed or height <= 0:
            self._kept = self._least = None  # placed folded, or as a new tab, once it has a height (`_place`)
            return
        if folded:
            self._kept = None if dragged else height - self.get_position()
            self._least = height - self.get_property('max-position')
            self._move(height if self.opens is None else self._bottom())  # an agent's at its least once allocated
        elif not dragged:
            self._move(self._first() if self._kept is None else height - self._kept)

    def _opening(self) -> Optional[int]:
        """The position a folded editor's handle must be dragged above to open it; None where that is not known."""
        height = self.get_height()
        if self.opens is None:
            return None if self._least is None else height - self._least - OPEN_DRAG
        least = self.get_end_child().measure(Gtk.Orientation.VERTICAL, self.get_width())[0] + self.opens()
        # A message of many lines may stand higher than the opened editor's least already.
        return min(height - self._handle() - least, self._bottom()) - OPEN_DRAG

    def _moved(self) -> None:
        """The handle dragged, or moved by its keys: to its lowest it folds the editor; a folded one's stays at the
        bottom unless moved past where the opened editor's least would put it (see the class)."""
        if self._allocating or self._moving or not self.placed or self._forgotten or self.dragged is None:
            return
        position = self.get_position()
        if not self.folded:
            if position >= self.get_property('max-position'):
                self.dragged(True)
            return
        opening = self._opening()
        if opening is not None and position < opening:
            self.dragged(False)
        else:
            self._move(self._bottom())

    def forget(self) -> None:
        """No placing after the tab is closed."""
        self._forgotten = True
        if self._placing:
            GLib.source_remove(self._placing)
            self._placing = 0
