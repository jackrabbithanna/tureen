"""A pane at the end of a view, chosen by a strip of buttons that stays in view (step 22, WP-412).

`SidePane` stands around the view's content and knows nothing of what its panels show: each is a widget with a name, an
icon and a title (`add_panel`), and a count under its button (`set_count`). Until it has a panel it is its content alone.
The window widens for the pane and takes the width back (`TureenWindow._pane_moved`); whether the pane is open and how
wide it is are one to all of a window's (`PaneState`), the panel chosen is each one's own."""
from gettext import gettext as _
from typing import Any, Dict, Tuple

from gi.repository import Gdk, GObject, Graphene, Gtk

from ..window_state import PANE_LEAST, PANE_WIDTH, RUN_LEAST

STRIP_WIDTH = 46
# How far one press of an arrow key moves the handle.
STEP = 16


class PaneState(GObject.Object):
    """What every side pane of a window shares: whether it is open, and its width."""
    open = GObject.Property(type=bool, default=False)
    width = GObject.Property(type=int, default=PANE_WIDTH)

    def share(self, side: 'SidePane') -> None:
        flags = GObject.BindingFlags.BIDIRECTIONAL | GObject.BindingFlags.SYNC_CREATE
        self.bind_property('width', side, 'pane-width', flags)
        self.bind_property('open', side, 'open', flags)


class _SideLayout(Gtk.LayoutManager):
    """The layout of a `SidePane`, which says the sizes and the places itself (`measured`, `place`)."""

    def do_get_request_mode(self, _widget: Gtk.Widget) -> Gtk.SizeRequestMode:
        return Gtk.SizeRequestMode.HEIGHT_FOR_WIDTH

    def do_measure(self, widget: Any, orientation: Gtk.Orientation, for_size: int) -> Tuple[int, int, int, int]:
        return (*widget.measured(orientation, for_size), -1, -1)

    def do_allocate(self, widget: Any, width: int, height: int, _baseline: int) -> None:
        widget.place(width, height)


class SidePane(Gtk.Box):
    """`content`, the pane beside it and the strip of buttons at the end edge: the other side in a right-to-left language.

    The content gives the pane its room, down to `RUN_LEAST` (or its own least width); where that would leave it less, the
    pane lies over it (`over`) and the content keeps the whole width. The pane's own width never keeps the window wide:
    the least width asked for is the content's and the strip's. Nothing slides: the pane is there at once, so that a window
    that widens for it leaves the content still.

    A handle at the pane's inner edge drags that edge, or moves it by the arrow keys while it has the focus; the width is
    told (`pane-width`) as the drag ends, and at each key."""
    __gtype_name__ = 'TureenSidePane'

    open = GObject.Property(type=bool, default=False)
    pane_width = GObject.Property(type=int, default=PANE_WIDTH)

    def __init__(self, content: Gtk.Widget) -> None:
        super().__init__(hexpand=True, vexpand=True, overflow=Gtk.Overflow.HIDDEN)
        self.set_layout_manager(_SideLayout())
        self.content = content
        self.buttons: Dict[str, Gtk.ToggleButton] = {}
        self.counts: Dict[str, Gtk.Label] = {}
        self.chosen = ''
        self.over = False
        self.dismissed = False  # the person has closed the pane here, so that nothing opens it by itself again
        self._shown = False
        self._width = self.pane_width  # as a drag has it now, `pane-width` once it ends
        self._grabbed = 0.0
        self.handle = Gtk.Separator(orientation=Gtk.Orientation.VERTICAL, focusable=True, css_classes=['side-pane-handle'])
        self.handle.update_property([Gtk.AccessibleProperty.LABEL], [_('Side Pane Width')])
        self.handle.set_cursor_from_name('col-resize')
        self.drag = Gtk.GestureDrag(button=Gdk.BUTTON_PRIMARY)
        self.drag.connect('drag-begin', self._drag_begun)
        self.drag.connect('drag-update', self._dragged)
        self.drag.connect('drag-end', lambda *_args: self.set_property('pane-width', self._width))
        self.handle.add_controller(self.drag)
        self.keys = Gtk.EventControllerKey()
        self.keys.connect('key-pressed', self._key_pressed)
        self.handle.add_controller(self.keys)
        self.stack = Gtk.Stack(hexpand=True, hhomogeneous=False, vhomogeneous=False)
        self.pane = Gtk.Box(visible=False, overflow=Gtk.Overflow.HIDDEN, css_classes=['side-pane'])
        self.pane.append(self.handle)
        self.pane.append(self.stack)
        self.strip = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6, width_request=STRIP_WIDTH, visible=False,
                             css_classes=['side-strip'])
        for child in (content, self.pane, self.strip):  # in the order they are drawn: the pane over the content
            self.append(child)
        self.connect('notify::open', lambda *_args: self._show())
        self.connect('notify::pane-width', self._width_told)

    # The panels.

    def add_panel(self, name: str, title: str, icon: str, widget: Gtk.Widget) -> None:
        """One more panel, `widget`, under a button of its own after the others; `title` is the button's tooltip and its
        name to a screen reader."""
        button = Gtk.ToggleButton(icon_name=icon, tooltip_text=title, halign=Gtk.Align.CENTER, css_classes=['flat'])
        button.update_property([Gtk.AccessibleProperty.LABEL], [title])
        button.connect('clicked', lambda _button: self._pressed(name))
        count = Gtk.Label(visible=False, css_classes=['caption', 'dim-label', 'numeric'])
        held = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
        held.append(button)
        held.append(count)
        self.buttons[name], self.counts[name] = button, count
        self.strip.append(held)
        self.strip.set_visible(True)
        self.stack.add_named(widget, name)
        self.chosen = self.chosen or name
        self._show()

    def set_count(self, name: str, words: str) -> None:
        """What stands under a panel's button, as "2/5"; '' for nothing."""
        self.counts[name].set_text(words)
        self.counts[name].set_visible(bool(words))
        self.buttons[name].update_property([Gtk.AccessibleProperty.DESCRIPTION], [words])

    def show_panel(self, name: str) -> None:
        """The pane open at this panel."""
        self.chosen = name
        self._show()
        self.open = True

    def toggle(self) -> None:
        """The pane opened at the panel chosen last, or closed, as its key does; nothing without a panel."""
        if self.buttons:
            self.dismissed = self.dismissed or self.open
            self.open = not self.open

    @GObject.Property(type=bool, default=False, flags=GObject.ParamFlags.READABLE)
    def shown(self) -> bool:
        """Whether the pane is there to see: open, and with a panel to show."""
        return self._shown

    def _pressed(self, name: str) -> None:
        if self.open and self.chosen == name:
            self.toggle()
        else:
            self.show_panel(name)

    def _show(self) -> None:
        shown = self.open and bool(self.buttons)
        if not shown and self.pane.get_visible():
            root = self.get_root()
            focus = root.get_focus() if root is not None else None
            if focus is not None and focus.is_ancestor(self.pane):
                self.buttons[self.chosen].grab_focus()  # before what holds it is hidden, which would leave it nowhere
        if self.chosen:
            self.stack.set_visible_child_name(self.chosen)
        for name, button in self.buttons.items():
            button.set_active(shown and name == self.chosen)
        self.pane.set_visible(shown)
        if shown != self._shown:
            self._shown = shown
            self.notify('shown')

    # The layout.

    def _strip_width(self) -> int:
        return self.strip.measure(Gtk.Orientation.HORIZONTAL, -1)[0] if self.strip.get_visible() else 0

    def _content_least(self) -> int:
        return max(RUN_LEAST, self.content.measure(Gtk.Orientation.HORIZONTAL, -1)[0])

    def _pane_least(self) -> int:
        return self.pane.measure(Gtk.Orientation.HORIZONTAL, -1)[0]

    def fits(self, name: str, width: int) -> bool:
        """Whether the pane, closed now, would stand beside the content and not over it, opened at a panel in `width`."""
        panel = self.stack.get_child_by_name(name)
        least = sum(part.measure(Gtk.Orientation.HORIZONTAL, -1)[0] for part in (self.handle, panel) if part is not None)
        return width - self._strip_width() - max(self._width, least) >= self._content_least()

    def _widths(self, width: int) -> Tuple[int, int, int, bool]:
        """The widths of the content, the pane and the strip in `width`, and whether the pane lies over the content."""
        strip = self._strip_width()
        room = width - strip
        if not self._shown:
            return room, 0, strip, False
        least = self._pane_least()
        wide = max(self._width, least)
        if room - wide >= self._content_least():
            return room - wide, wide, strip, False
        return room, max(least, min(wide, room)), strip, True  # past the other edge it is clipped

    def measured(self, orientation: Gtk.Orientation, for_size: int) -> Tuple[int, int]:
        if orientation == Gtk.Orientation.HORIZONTAL:
            strip = self._strip_width()
            least, natural = self.content.measure(orientation, -1)[:2]
            return least + strip, natural + strip + (self._width if self._shown else 0)
        widths = self._widths(for_size)[:3] if for_size >= 0 else (-1, -1, -1)
        found = [child.measure(orientation, -1 if wide < 0 else max(wide, child.measure(Gtk.Orientation.HORIZONTAL, -1)[0]))
                 for child, wide in zip((self.content, self.pane, self.strip), widths) if child.get_visible()]
        return max((each[0] for each in found), default=0), max((each[1] for each in found), default=0)

    def place(self, width: int, height: int) -> None:
        content, pane, strip, self.over = self._widths(width)
        if self.over != self.pane.has_css_class('over'):
            (self.pane.add_css_class if self.over else self.pane.remove_css_class)('over')
        mirrored = self.get_direction() == Gtk.TextDirection.RTL
        for child, x, wide in ((self.content, 0, content), (self.pane, width - strip - pane, pane),
                               (self.strip, width - strip, strip)):
            if child.get_visible():
                given = Gdk.Rectangle()
                given.x, given.width, given.height = width - x - wide if mirrored else x, wide, height
                child.size_allocate(given, -1)

    # The handle.

    def _width_told(self, *_args: Any) -> None:
        self._width = max(PANE_LEAST, self.pane_width)
        self.queue_resize()

    def _drag_begun(self, drag: Gtk.GestureDrag, x: float, _y: float) -> None:
        drag.set_state(Gtk.EventSequenceState.CLAIMED)
        self._grabbed = x

    def _dragged(self, _drag: Gtk.GestureDrag, dx: float, _dy: float) -> None:
        """The pane's inner edge where the pointer has it. The handle moves with the edge, and a drag's figures are the
        handle's own, so the place is read in the whole."""
        found, at = self.handle.compute_point(self, Graphene.Point().init(self._grabbed + dx, 0))
        if not found:
            return
        strip = self._strip_width()
        room = self.get_width() - strip
        if self.get_direction() == Gtk.TextDirection.RTL:
            wide = at.x + self.handle.get_width() - self._grabbed - strip
        else:
            wide = room - (at.x - self._grabbed)
        self._widen(round(wide))

    def _widen(self, wide: int) -> None:
        """The pane made `wide`, within its least and what it may have: one beside the content is never made to lie over
        it."""
        _content, _pane, strip, over = self._widths(self.get_width())
        room = self.get_width() - strip
        self._width = max(PANE_LEAST, self._pane_least(), min(wide, room if over else room - self._content_least()))
        self.queue_resize()

    def _key_pressed(self, _keys: Gtk.EventControllerKey, key: int, _code: int, _state: Gdk.ModifierType) -> bool:
        """An arrow moves the pane's inner edge its way: away from the strip, the pane is wider."""
        left = key in (Gdk.KEY_Left, Gdk.KEY_KP_Left)
        if not left and key not in (Gdk.KEY_Right, Gdk.KEY_KP_Right):
            return False
        wider = left != (self.get_direction() == Gtk.TextDirection.RTL)
        self._widen(self._widths(self.get_width())[1] + (STEP if wider else -STEP))
        self.pane_width = self._width
        return True
