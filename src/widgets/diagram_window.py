"""A diagram at full size (step 20, WP-397), in a window of its own: read whole with the mouse alone, or with the keyboard
alone, however large it is. It is seen here and never edited.

**What it is given** is a source and a title, for a diagram that has none of its own; not the block it was opened from. It
asks the engine for the SVG itself (`diagram_block.drawings`) and keeps it while it is open. It is transient for the window
it was opened from and closes with it, but for a diagram of a project (WP-469), which is over none. `open_diagram` is a block's **Open**: the window that shows the same source over the
same window already is presented, so that a block made anew, as a row of a timeline is, finds the one it opened.

**What is drawn** (`DiagramView`). The window opens at Fit, the whole diagram and never past its own size. What is seen is
drawn anew by librsvg at the zoom shown (`raster.part`): only the part in view with `MARGIN` of the view on each side, on the
window's own colour, so no more than 2.25 times the pixels of the view at any zoom, and never more than `SURFACE_PIXELS`.
Until a new part is there the one at hand stands in its place, scaled, and beneath it the whole diagram as it was drawn at
Fit; so no zoom and no move waits, and none shows an empty place.

**Threads.** The SVG and the parts are made on a worker of the window's process (`Drawings.submit`), one part at a time and
always the one wanted now. `Drawer` stands between: a worker holds that alone and never a widget, and once the window has
closed it tells nobody.

**A named diagram** (WP-401) is shown in the same window, given no source but `named`, which makes the versions' controller
(a side of `diagram_versions.Versions`): it says which version is shown (`show_version`) and which stands beside it (`compare`). Two
versions are two sides (`Side`), each with its version over it, held together (`DiagramView.join`): **one zoom** for both, Fit
the lesser of the two; and moving one moves the other to **the same share of its own way**, across and down, so that both are at
their beginnings together and at their ends together, whatever their sizes. What is drawn is bounded for the two together: each
draws half of `SURFACE_PIXELS` at most."""
from gettext import gettext as _
import logging
import math
from typing import Any, Callable, Dict, List, NamedTuple, Optional, Tuple, Union

from gi.repository import Adw, Gdk, GLib, GObject, Graphene, Gsk, Gtk, Pango

from ..diagram_block import (SaveAs, drawings, fault_words, label_of, said_of, save_diagram, scheme, texture_of)
from ..diagrams import raster, settings
from .feedback import copy_text
from .json_view import DiffList, code_view

log = logging.getLogger(__name__)

# The window's least width and height, and the width under which the pane lies over the diagram, as the plan's window's.
LEAST = (360, 400)
FOLDS = 'max-width: 700sp'
# The zoom: the least, or Fit where that is less; the most; and what one step of it multiplies by.
LEAST_ZOOM, MOST_ZOOM, ZOOM_STEP = 0.1, 8.0, 1.25
# How far a touchpad's fingers move, in pixels, for one step.
TOUCHPAD_STEP = 40.0
# How much of the view is drawn past each of its sides, and the most pixels of one surface, four bytes each: a screen of
# 7680 by 4320.
MARGIN = 0.25
SURFACE_PIXELS = 7680 * 4320
# How far an arrow key moves, in pixels, and how much of the view a page is.
ARROW, PAGE = 60.0, 0.9


class Part(NamedTuple):
    """A part of a diagram drawn: the number of the SVG it is of, its scale (the display's pixels for one of the diagram's),
    and its place and size in pixels at that scale."""
    of: int
    scale: float
    x: int
    y: int
    wide: int
    high: int

    def holds(self, other: 'Part') -> bool:
        return (self[:2] == other[:2] and self.x <= other.x and self.y <= other.y
                and self.x + self.wide >= other.x + other.wide and self.y + self.high >= other.y + other.high)


class Piece(NamedTuple):
    part: Part
    texture: Gdk.Texture


# A part as a texture, or the reason why there is none.
Made = Union[Gdk.Texture, str]


class Drawer:
    """The SVG of one source, and parts of it as textures, made on a worker. `given(result)` is told of the engine's answer,
    and `drawn(part, made)` of each part: its texture, or why it could not be drawn (`own.DIAGRAM_REASONS`); both on the main loop, and neither once
    this is closed. Every method but `_ask` and `_make` is the main loop's."""

    def __init__(self, source: str, given: Callable[[dict], None], drawn: Callable[[Part, Made], None]):
        self.source = source
        self.of = 0  # the number of the SVG at hand
        self._told: Optional[Tuple[Callable, Callable]] = (given, drawn)
        self._result: dict = {}
        self.background = ''  # the colour it is drawn on
        self._asked = 0

    def close(self) -> None:
        self._told = None
        self._result = {}

    def drop(self) -> None:
        """The answer on its way is of no use any more."""
        self._asked += 1

    def ask(self) -> None:
        """Have the SVG made in the colours of the style now; an answer to an earlier asking is dropped."""
        self._asked += 1
        number, colours, known = self._asked, scheme(), drawings()
        if known is None:
            GLib.idle_add(self._answered, number, colours, {'error': {'reason': 'failed'}})
        else:
            known.submit('open', lambda: self._ask(known.engine, number, colours))

    def draw(self, part: Part) -> None:
        known, result, background = drawings(), self._result, self.background
        if known is None:
            GLib.idle_add(self._made, part, 'failed')
        else:
            known.submit('part', lambda: self._make(part, result, background))

    # On a worker.

    def _ask(self, engine: Any, number: int, colours: str) -> None:
        try:
            result = engine.draw_diagram({'source': self.source, 'scheme': colours})
        except Exception:
            log.debug('A diagram was not drawn: the engine did not answer', exc_info=True)
            result = {'error': {'reason': 'failed'}}
        GLib.idle_add(self._answered, number, colours, result)

    def _make(self, part: Part, result: dict, background: str) -> None:
        made: Made = 'failed'
        if self._told is not None:
            try:
                made = texture_of(raster.part(result['svg'], result['width'], result['height'], part.scale, part.x, part.y,
                                              part.wide, part.high, background))
            except raster.Unavailable:
                made = 'unavailable'
            except Exception:
                log.warning('A part of a diagram could not be drawn', exc_info=True)
        GLib.idle_add(self._made, part, made)

    # On the main loop again.

    def _answered(self, number: int, colours: str, result: dict) -> bool:
        if self._told is not None and number == self._asked:
            if 'error' not in result and not (result['width'] > 0 and result['height'] > 0):
                result = {'error': {'reason': 'failed'}}
            if 'error' not in result:
                self.of, self._result = number, result
                self.background = settings.COLOURS[colours]['background']
            self._told[0](result)
        return False

    def _made(self, part: Part, made: Made) -> bool:
        if self._told is not None:
            self._told[1](part, made)
        return False


class DiagramView(Gtk.Widget, Gtk.Scrollable):
    """The diagram at a zoom, moved in a `Gtk.ScrolledWindow`. `draw(part)` has a part drawn, which `drawn` is then told of;
    `zoomed()` is told that the zoom is another."""
    __gtype_name__ = 'TureenDiagramView'

    hscroll_policy = GObject.Property(type=Gtk.ScrollablePolicy, default=Gtk.ScrollablePolicy.MINIMUM)
    vscroll_policy = GObject.Property(type=Gtk.ScrollablePolicy, default=Gtk.ScrollablePolicy.MINIMUM)

    def __init__(self, draw: Callable[[Part], None], zoomed: Callable[[], None]) -> None:
        self._across: Optional[Gtk.Adjustment] = None
        self._down: Optional[Gtk.Adjustment] = None
        self._heard: Dict[Gtk.Adjustment, int] = {}
        self._setting = False  # the adjustments are being set: no move of the person's
        super().__init__(focusable=True, hexpand=True, vexpand=True, overflow=Gtk.Overflow.HIDDEN,
                         accessible_role=Gtk.AccessibleRole.IMG, css_classes=['diagram-view'])
        self._draw, self._zoomed = draw, zoomed
        self.of = 0  # the number of the SVG shown, and the diagram's own size
        self.size: Tuple[float, float] = (0.0, 0.0)
        self.zoom = 1.0
        self._background = Gdk.RGBA()  # of the whole view, so that no edge is seen where a part ends
        self.fitting = True  # the zoom follows the window's size
        self.sharp: Optional[Piece] = None  # the part drawn last for what is seen
        self.whole: Optional[Piece] = None  # all of the diagram, small
        self._asked: Optional[Tuple[Part, bool]] = None  # the part being drawn, and whether it is for `whole`
        self._failed: Optional[Part] = None
        self._pointer = (0.0, 0.0)
        self._from = (0.0, 0.0)  # where a drag began
        self._pinched = 1.0
        self._telling = 0
        self._past = 0  # the SVGs up to this number are of a diagram no longer shown
        self.partner: Optional['DiagramView'] = None  # the one it is held together with, and whether it follows that
        self.follows = False
        motion = Gtk.EventControllerMotion()
        motion.connect('motion', lambda _motion, x, y: self._pointed(x, y))
        self.wheel = Gtk.EventControllerScroll(flags=Gtk.EventControllerScrollFlags.VERTICAL)
        self.wheel.connect('scroll', self._wheeled)
        self.drag = Gtk.GestureDrag(button=Gdk.BUTTON_PRIMARY)
        self.drag.connect('drag-begin', self._drag_begun)
        self.drag.connect('drag-update', self._dragged)
        self.drag.connect('drag-end', lambda *_args: self._point_hand())
        self.pinch = Gtk.GestureZoom()
        self.pinch.connect('begin', self._pinch_begun)
        self.pinch.connect('scale-changed', self._pinching)
        for controller in (motion, self.wheel, self.drag, self.pinch):
            self.add_controller(controller)
        self.connect('notify::scale-factor', lambda *_args: self._moved())

    # The scroll bars.

    @GObject.Property(type=Gtk.Adjustment)
    def hadjustment(self) -> Optional[Gtk.Adjustment]:
        return self._across

    @hadjustment.setter  # type: ignore[no-redef]
    def hadjustment(self, adjustment: Optional[Gtk.Adjustment]) -> None:
        self._listen(self._across, adjustment)
        self._across = adjustment
        self.queue_allocate()

    @GObject.Property(type=Gtk.Adjustment)
    def vadjustment(self) -> Optional[Gtk.Adjustment]:
        return self._down

    @vadjustment.setter  # type: ignore[no-redef]
    def vadjustment(self, adjustment: Optional[Gtk.Adjustment]) -> None:
        self._listen(self._down, adjustment)
        self._down = adjustment
        self.queue_allocate()

    def _listen(self, before: Optional[Gtk.Adjustment], after: Optional[Gtk.Adjustment]) -> None:
        if before is not None:
            before.disconnect(self._heard.pop(before))
        if after is not None:
            self._heard[after] = after.connect('value-changed', lambda _adjustment: self._moved())

    def _moved(self) -> None:
        if not self._setting:
            self._want()
            self.queue_draw()
            if self.partner is not None:
                self.partner._follow(self)

    # Two together.

    def join(self, other: 'DiagramView') -> None:
        """Hold `other` together with this one from here on: at its zoom, and moved as it is."""
        self.partner, other.partner, other.follows = other, self, True
        other._follow(self)
        self.queue_allocate()
        other.queue_allocate()

    def part(self) -> None:
        """Hold it alone again, where it is."""
        if self.partner is not None:
            self.partner.partner, self.partner.follows = None, False
            self.partner, self.follows = None, False
            self.queue_allocate()

    def _follow(self, other: 'DiagramView') -> None:
        self.fitting, self.zoom = other.fitting, other.zoom
        if self.size[0] and self.get_width():
            self._set(self._places(other))
            self._want()
            self.queue_draw()

    def _places(self, other: 'DiagramView') -> List[float]:
        """Where the scroll bars stand at the same share of their way as `other`'s; one it does not have stays."""
        found = []
        for mine, its, own, page in zip((self._across, self._down), (other._across, other._down), self.size,
                                        (self.get_width(), self.get_height())):
            way = its.get_upper() - its.get_page_size() if its is not None else 0.0
            if its is not None and way > 0.001:
                found.append(its.get_value() / way * max(0.0, own * self.zoom - page))
            else:
                found.append(mine.get_value() if mine is not None else 0.0)
        return found

    # What is shown.

    def show(self, of: int, size: Tuple[float, float], background: str) -> None:
        """The SVG numbered `of`, of this size and drawn on this colour, from here on; what is drawn of another stands until
        this one is."""
        self.of, self.size, self._failed = of, size, None
        self._background.parse(background)
        self.queue_allocate()
        if self.partner is not None:
            self.partner.queue_allocate()  # Fit may be another

    def forget(self, size: bool = False) -> None:
        """Another diagram is to be shown: nothing of the one before is drawn any more. The zoom and the place are kept for it;
        with `size`, there is none to come."""
        self._past, self.of = max(self._past, self.of), 0
        self.sharp = self.whole = self._failed = None
        if size:
            self.size = (0.0, 0.0)
            if self.partner is not None:
                self.partner.queue_allocate()
        self.queue_draw()

    def past(self, part: Part) -> bool:
        """Whether a part is of a diagram no longer shown."""
        return part.of <= self._past

    def clear(self) -> None:
        """Nothing any more: the window has closed."""
        self.sharp = self.whole = None
        self.size = (0.0, 0.0)
        if self._telling:
            GLib.source_remove(self._telling)
            self._telling = 0

    @property
    def ready(self) -> bool:
        """Whether what is seen is as it should be: drawn for this zoom, and nothing on its way."""
        return (self._asked is None and self.sharp is not None and bool(self.get_width())
                and self.sharp.part.holds(self._part(0)))

    def drawn(self, part: Part, made: Made) -> None:
        asked, self._asked = self._asked, None
        if self.past(part):
            pass
        elif isinstance(made, str):
            self._failed = part
        else:
            piece = Piece(part, made)
            if asked is None or not asked[1]:
                self.sharp = piece
            if self._all(part.scale) == part:
                self.whole = piece
            elif self.whole is not None and self.whole.part.of != part.of:
                self.whole = None  # in the colours of before
        self._want()
        self.queue_draw()

    # The zoom.

    @property
    def fit(self) -> float:
        """The zoom at which the whole diagram is in view, and never past its own size; of two held together, both."""
        return min(self._fits(), self.partner._fits()) if self.partner is not None else self._fits()

    def _fits(self) -> float:
        width, height = self.get_width(), self.get_height()
        if not (width and height and self.size[0]):
            return 1.0
        return min(1.0, width / self.size[0], height / self.size[1])

    @property
    def least(self) -> float:
        return min(self.fit, LEAST_ZOOM)

    @property
    def most(self) -> float:
        longest = max(1.0, *self.size, *(self.partner.size if self.partner is not None else ()))
        return max(self.least, min(MOST_ZOOM, raster.FURTHEST / (longest * self.get_scale_factor())))

    def zoom_to(self, zoom: float, at: Optional[Tuple[float, float]] = None) -> None:
        """Another zoom, what is at the point `at` of the view staying there; with none, what is in its middle."""
        self.fitting = False
        self._zoom_to(max(self.least, min(zoom, self.most)), at)

    def zoom_by(self, steps: float, at: Optional[Tuple[float, float]] = None) -> None:
        """So many steps in, or out for a negative number; one that passes the diagram's own size stops there."""
        zoom = self.zoom * ZOOM_STEP ** steps
        self.zoom_to(1.0 if min(self.zoom, zoom) < 1.0 < max(self.zoom, zoom) else zoom, at)

    def zoom_to_fit(self) -> None:
        self.fitting = True
        self._zoom_to(self.fit, None)

    def _zoom_to(self, zoom: float, at: Optional[Tuple[float, float]]) -> None:
        if not (self.size[0] and self.get_width()):
            return
        at = at or (self.get_width() / 2, self.get_height() / 2)
        places = [(point - begin) / self.zoom for point, begin in zip(at, self._exactly())]  # in the diagram's own pixels
        self.zoom = zoom
        self._set([place * zoom - point for place, point in zip(places, at)])
        self._moved()  # the partner first, which the window may read its zoom of
        self._zoomed()

    def _set(self, values: Any) -> None:
        """The scroll bars for this zoom, moved to `values`."""
        self._setting = True
        try:
            for adjustment, value, own, page in zip((self._across, self._down), values, self.size,
                                                    (self.get_width(), self.get_height())):
                if adjustment is not None:
                    long = own * self.zoom
                    upper = long if long > page + 0.001 else page
                    adjustment.configure(max(0.0, min(value, upper - page)), 0, upper, ARROW, page * PAGE, page)
        finally:
            self._setting = False
        self._point_hand()

    def _begins(self) -> Tuple[float, float]:
        """`_exactly`, on a whole pixel of the display, so that no part is shown between two."""
        fine = self.get_scale_factor()
        across, down = (round(begin * fine) / fine for begin in self._exactly())
        return across, down

    def _exactly(self) -> Tuple[float, float]:
        """Where the diagram begins in the view, across and down: in the middle where it is the smaller."""
        across, down = (
            (page - own * self.zoom) / 2 if own * self.zoom <= page else
            -(adjustment.get_value() if adjustment is not None else 0)
            for adjustment, own, page in zip((self._across, self._down), self.size, (self.get_width(), self.get_height())))
        return across, down

    # What is drawn.

    def _all(self, scale: float) -> Part:
        return Part(self.of, scale, 0, 0, *(max(1, math.ceil(own * scale)) for own in self.size))

    def _part(self, margin: float) -> Part:
        """What is seen, with so much of the view past each side as the diagram has there."""
        fine = self.get_scale_factor()
        whole, found = self._all(self.zoom * fine), []
        for begin, page, long in zip(self._begins(), (self.get_width(), self.get_height()), (whole.wide, whole.high)):
            first = min(long - 1, max(0, math.floor((-begin - margin * page) * fine)))
            found.append((first, max(1, min(long, math.ceil((page - begin + margin * page) * fine)) - first)))
        (x, wide), (y, high) = found
        return Part(self.of, whole.scale, x, y, wide, high)

    def _want(self) -> None:
        """Have drawn what is wanted now, if anything is: what is seen, before its margin runs out; then the whole."""
        if self._asked is not None or not (self.of and self.size[0] and self.get_width() and self.get_height()):
            return
        margin, part = MARGIN, self._part(MARGIN)
        bound = SURFACE_PIXELS if self.partner is None else SURFACE_PIXELS // 2
        if part.wide * part.high > bound or max(part.wide, part.high) > raster.LONGEST_SIDE:
            margin, part = 0.0, self._part(0)
            wide = min(part.wide, raster.LONGEST_SIDE)
            part = part._replace(wide=wide, high=min(part.high, raster.LONGEST_SIDE, bound // wide))
        small = False
        if self.sharp is not None and (self.sharp.part == part or self.sharp.part.holds(self._part(margin / 2))):
            if self.whole is not None and self.whole.part.of == self.of:
                return
            part, small = self._all(self.fit * self.get_scale_factor()), True
        if part != self._failed:
            self._asked = (part, small)
            self._draw(part)

    def do_measure(self, _orientation: Gtk.Orientation, _for_size: int) -> Tuple[int, int, int, int]:
        return 0, 0, -1, -1

    def do_size_allocate(self, _width: int, _height: int, _baseline: int) -> None:
        if self.fitting and self.zoom != self.fit:
            self.zoom = self.fit
            self._tell_later()
        elif self.fitting and self.partner is not None and self.partner.zoom != self.zoom:
            self._tell_later()
        self._set(self._places(self.partner) if self.partner is not None and self.follows else
                  [adjustment.get_value() if adjustment is not None else 0 for adjustment in (self._across, self._down)])
        self._want()

    def _tell_later(self) -> None:
        if not self._telling:  # a label changed while the window is laid out would not be
            self._telling = GLib.idle_add(self._tell)

    def _tell(self) -> bool:
        self._telling = 0
        self._zoomed()
        if self.partner is not None and self.partner.fitting and self.partner.zoom != self.partner.fit:
            self.partner.queue_allocate()  # it was laid out while this one had another size
        return False

    def do_snapshot(self, snapshot: Gtk.Snapshot) -> None:
        if not (self.size[0] and self.get_width()):
            return
        snapshot.append_color(self._background, Graphene.Rect().init(0, 0, self.get_width(), self.get_height()))
        begins, fine = self._begins(), self.get_scale_factor()
        pieces = [piece for piece in (self.whole, self.sharp) if piece is not None]
        if self.sharp is not None and self.sharp.part.holds(self._part(0)):
            pieces = [self.sharp]
        for part, texture in pieces:
            times = self.zoom / part.scale
            smaller = times * fine < 0.999
            snapshot.append_scaled_texture(
                texture, Gsk.ScalingFilter.TRILINEAR if smaller else Gsk.ScalingFilter.LINEAR,
                Graphene.Rect().init(begins[0] + part.x * times, begins[1] + part.y * times, part.wide * times,
                                     part.high * times))

    # The mouse and the fingers.

    def _pointed(self, x: float, y: float) -> None:
        self._pointer = (x, y)

    def _wheeled(self, wheel: Gtk.EventControllerScroll, _dx: float, dy: float) -> bool:
        """The wheel with Control held zooms about the pointer; without, it is the scrolled window's."""
        if not wheel.get_current_event_state() & Gdk.ModifierType.CONTROL_MASK:
            return False
        self.zoom_by(-dy / (TOUCHPAD_STEP if wheel.get_unit() == Gdk.ScrollUnit.SURFACE else 1), self._pointer)
        return True

    def _drag_begun(self, drag: Gtk.GestureDrag, _x: float, _y: float) -> None:
        device = drag.get_device()
        if device is not None and device.get_source() == Gdk.InputSource.TOUCHSCREEN:
            drag.set_state(Gtk.EventSequenceState.DENIED)  # a finger moves it by the scrolled window
            return
        self.grab_focus()
        if self._across is not None and self._down is not None:
            self._from = (self._across.get_value(), self._down.get_value())
            if self._larger():
                self.set_cursor_from_name('grabbing')

    def _dragged(self, _drag: Gtk.GestureDrag, dx: float, dy: float) -> None:
        if self._across is not None and self._down is not None:
            self._across.set_value(self._from[0] - dx)
            self._down.set_value(self._from[1] - dy)

    def _larger(self) -> bool:
        return any(each is not None and each.get_upper() > each.get_page_size() for each in (self._across, self._down))

    def _point_hand(self) -> None:
        self.set_cursor_from_name('grab' if self._larger() else None)

    def _pinch_begun(self, _pinch: Gtk.GestureZoom, _sequence: Any) -> None:
        self._pinched = self.zoom

    def _pinching(self, pinch: Gtk.GestureZoom, scale: float) -> None:
        found, x, y = pinch.get_bounding_box_center()
        self.zoom_to(self._pinched * scale, (x, y) if found else None)


class Side(Gtk.Box):
    """One diagram in the window: its picture, or in its place what is wrong or `show_words`' line; with `heading` over it where
    two are compared. `given(result)` is told of the engine's answer of a diagram that is drawn, and `changed()` that the zoom or
    what is shown is another."""

    def __init__(self, given: Callable[[dict], None], changed: Callable[[], None]) -> None:
        super().__init__(orientation=Gtk.Orientation.VERTICAL)
        self._told, self._changed = given, changed
        self.source: Optional[str] = None  # the one shown, None for a line in its place
        self.name = ''  # said of a diagram that has no title
        self.drawer = Drawer('', self._given, self._drawn)
        self.view = DiagramView(self.drawer.draw, changed)
        self.heading = Gtk.Label(wrap=True, wrap_mode=Pango.WrapMode.WORD_CHAR, visible=False, margin_top=6, margin_bottom=6,
                                 margin_start=6, margin_end=6, css_classes=['heading'])
        # Its scroll bars go one way in every language.
        self.scrolled = Gtk.ScrolledWindow(child=self.view, hexpand=True, vexpand=True)
        self.scrolled.set_direction(Gtk.TextDirection.LTR)
        self.scrolled.add_controller(self._moving_keys())
        self.waiting = Adw.Spinner(halign=Gtk.Align.CENTER, valign=Gtk.Align.CENTER, width_request=32, height_request=32)
        self.picture = Gtk.Overlay(child=self.scrolled)
        self.picture.add_overlay(self.waiting)
        self.fault = Gtk.Label(wrap=True, wrap_mode=Pango.WrapMode.WORD_CHAR, selectable=True, visible=False, vexpand=True,
                               hexpand=True, margin_top=24, margin_bottom=24, margin_start=24, margin_end=24)
        for child in (self.heading, self.picture, self.fault):
            self.append(child)

    @property
    def shows(self) -> bool:
        """Whether a diagram is shown."""
        return bool(self.view.size[0]) and self.picture.get_visible()

    def show_source(self, source: str) -> None:
        """Draw this source from here on; nothing of the one before stands in its place."""
        if source != self.source:
            self.source = self.drawer.source = source
            self.view.forget()
            self.fault.set_visible(False)
            self.picture.set_visible(True)
            self.waiting.set_visible(True)
            self.drawer.ask()

    def show_words(self, words: str) -> None:
        """A line in place of a diagram."""
        self.source = None
        self.drawer.drop()
        self._say(words)

    def restyle(self) -> None:
        if self.source is not None:
            self.drawer.ask()

    def close(self) -> None:
        self.drawer.close()
        self.view.part()
        self.view.clear()

    def _given(self, result: dict) -> None:
        error = result.get('error')
        if error is not None:
            if self.view.sharp is None:  # else the one drawn before stands
                self._say(fault_words(error))
            return
        self.fault.set_visible(False)
        self.picture.set_visible(True)
        label = result.get('title') or self.name or label_of(result)
        self.view.update_property([Gtk.AccessibleProperty.LABEL, Gtk.AccessibleProperty.DESCRIPTION],
                                  [label, said_of(result)])
        self.view.show(self.drawer.of, (result['width'], result['height']), self.drawer.background)
        self._told(result)
        self._changed()

    def _drawn(self, part: Part, made: Made) -> None:
        self.view.drawn(part, made)
        if self.view.past(part):
            return
        if self.view.sharp is None and isinstance(made, str):
            self._say(fault_words({'reason': made}))
        self.waiting.set_visible(False)

    def _say(self, words: str) -> None:
        self.view.forget(size=True)
        self.waiting.set_visible(False)
        self.picture.set_visible(False)
        self.fault.set_text(words)
        self.fault.set_visible(True)
        self._changed()

    def _moving_keys(self) -> Gtk.ShortcutController:
        """The keys that move the diagram and that a scrolled window has not itself: it has Page Up, Page Down, Home and End,
        and takes the arrow keys, and those four sideways, with Control alone."""
        keys = Gtk.ShortcutController()
        back, on = Gtk.ScrollType.STEP_BACKWARD, Gtk.ScrollType.STEP_FORWARD
        for trigger, how, sideways in (
                ('Up', back, False), ('Down', on, False), ('Left', back, True), ('Right', on, True),
                ('<Shift>Page_Up', Gtk.ScrollType.PAGE_BACKWARD, True), ('<Shift>Page_Down', Gtk.ScrollType.PAGE_FORWARD, True),
                ('<Shift>Home', Gtk.ScrollType.START, True), ('<Shift>End', Gtk.ScrollType.END, True)):
            def move(*_args: Any, how: Gtk.ScrollType = how, sideways: bool = sideways) -> bool:
                self.scrolled.emit('scroll-child', how, sideways)
                return True
            keys.add_shortcut(Gtk.Shortcut(trigger=Gtk.ShortcutTrigger.parse_string(trigger),
                                           action=Gtk.CallbackAction.new(move)))
        return keys


class DiagramWindow(Adw.Window):
    """See the module. `title` is said where the diagram has none; `opener`, the button that opened it, has the focus again
    once it is closed. `named(window)` makes the controller of a named diagram's versions, which then says what is shown; the
    source is None until it has. One of a project is over no window (`parent` None) and is the `application`'s."""
    __gtype_name__ = 'TureenDiagramWindow'

    def __init__(self, parent: Optional[Gtk.Window], source: Optional[str], title: str = '', opener: Optional[Gtk.Widget] = None,
                 named: Optional[Callable[['DiagramWindow'], Any]] = None, application: Optional[Gtk.Application] = None) -> None:
        super().__init__(transient_for=parent, title=title or _('Diagram'), default_width=960,
                         default_height=720, width_request=LEAST[0], height_request=LEAST[1])
        self.source, self.opener = source, opener
        self.of = ''  # the agent or the run it is of (`open_diagram`)
        self.given = title
        self.title = title  # the name a file is offered under
        self.text: Optional[str] = None  # the text form
        self.closed = False
        self.side = Side(self._given, self._changed)
        self.side.name = title
        self.other: Optional[Side] = None  # the version compared with, at its side
        self.drawer, self.view, self.scrolled = self.side.drawer, self.side.view, self.side.scrolled
        self.waiting, self.picture, self.fault = self.side.waiting, self.side.picture, self.side.fault
        self._build()
        self._style = Adw.StyleManager.get_default()
        self._styled = self._style.connect('notify::dark', lambda *_args: self._restyle())
        self.connect('close-request', self._closing)
        # A window destroyed is unmapped at once, but `destroy` comes only as the last that holds it lets go.
        self.connect('unmap', lambda _window: self._ended())
        self._over = parent
        if parent is not None:
            self._over_heard = parent.connect('unmap', lambda _parent: self._parent_closed())
        else:
            self.set_application(application)
        self._arrange()
        self.set_focus(self.view)
        if source is not None:
            self.side.show_source(source)
        self.named = named(self) if named is not None else None

    # The widgets.

    def _build(self) -> None:
        self.toast_overlay = Adw.ToastOverlay()  # `feedback.toast` finds it
        view = Adw.ToolbarView()
        view.add_top_bar(Adw.HeaderBar())
        self.zoom_out = Gtk.Button(icon_name='zoom-out-symbolic', tooltip_text=_('Zoom Out (-)'))
        self.zoom_out.update_property([Gtk.AccessibleProperty.LABEL], [_('Zoom Out')])
        # Read out by a reader of the screen as it changes, which the focus, left where it is, would not say.
        self.percent = Gtk.Label(width_chars=6, css_classes=['numeric'], accessible_role=Gtk.AccessibleRole.STATUS)
        self.zoom_in = Gtk.Button(icon_name='zoom-in-symbolic', tooltip_text=_('Zoom In (+)'))
        self.zoom_in.update_property([Gtk.AccessibleProperty.LABEL], [_('Zoom In')])
        # Translators: a button that makes a diagram as large as the window shows whole.
        self.fit = Gtk.Button(label=_('Fit'), tooltip_text=_('Fit in the Window (0)'))
        self.own_size = Gtk.Button(label=_('{0}%').format(100), tooltip_text=_('Actual Size (1)'))
        does = ((self.zoom_out, lambda: self._leading().zoom_by(-1)), (self.zoom_in, lambda: self._leading().zoom_by(1)),
                (self.fit, lambda: self._leading().zoom_to_fit()), (self.own_size, lambda: self._leading().zoom_to(1.0)))
        for button, act in does:
            button.set_focus_on_click(False)  # the keys that move the diagram stay its own
            button.connect('clicked', lambda _button, act=act: act())
        self.save_as = SaveAs(lambda kind: save_diagram(self, kind, self.source or '', self.title, lambda _words: None))
        self.save_as.set_tooltip_text(_('Save As… (Ctrl+S)'))
        # Translators: a button that shows a pane with a diagram's source and the diagram drawn in characters.
        self.beside = Gtk.ToggleButton(label=_('Source and Text'), tooltip_text=_('Source and Text (F9)'))
        zoom = Gtk.Box(spacing=6)
        for child in (self.zoom_out, self.percent, self.zoom_in, self.fit, self.own_size):
            zoom.append(child)
        tools = Adw.WrapBox(child_spacing=12, line_spacing=6, margin_start=12, margin_end=12, margin_bottom=6)
        for child in (zoom, self.save_as, self.beside):
            tools.append(child)
        view.add_top_bar(tools)
        # The diagram, and beside it the version it is compared with, which is the one before; in a narrow window under one
        # another.
        self.sides = Gtk.Box(spacing=6, homogeneous=True)
        self.sides.append(self.side)
        self.content = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
        self.content.append(self.sides)
        self.split = Adw.OverlaySplitView(sidebar_position=Gtk.PackType.END, show_sidebar=False, min_sidebar_width=280,
                                          max_sidebar_width=480, sidebar_width_fraction=0.4, content=self.content,
                                          sidebar=self._pane())
        self.split.bind_property('show-sidebar', self.beside, 'active',
                                 GObject.BindingFlags.BIDIRECTIONAL | GObject.BindingFlags.SYNC_CREATE)
        self.split.connect('notify::show-sidebar', lambda *_args: self._fill())
        view.set_content(self.split)
        self.bars = view
        self.toast_overlay.set_child(view)
        self.set_content(self.toast_overlay)
        narrow = Adw.Breakpoint.new(Adw.BreakpointCondition.parse(FOLDS))
        narrow.add_setter(self.split, 'collapsed', True)
        narrow.add_setter(self.sides, 'orientation', Gtk.Orientation.VERTICAL)
        self.add_breakpoint(narrow)
        keys = Gtk.ShortcutController(scope=Gtk.ShortcutScope.MANAGED)
        for triggers, act in (
                ('Escape', self._escape), ('<Control>w', self.close), ('plus|equal|KP_Add', does[1][1]),
                ('minus|KP_Subtract', does[0][1]), ('0|KP_0', does[2][1]), ('1|KP_1', does[3][1]),
                ('<Control>s', lambda: self.save_as.popup() if self.save_as.get_sensitive() else None), ('F9', lambda: self.beside.set_active(not self.beside.get_active()))):
            keys.add_shortcut(Gtk.Shortcut(trigger=Gtk.ShortcutTrigger.parse_string(triggers),
                                           action=Gtk.CallbackAction.new(lambda *_args, act=act: act() or True)))
        self.add_controller(keys)

    def _pane(self) -> Gtk.Widget:
        """The source, as the block shows it, and the text form, whose lines are never wrapped."""
        pane = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6, margin_top=6, margin_bottom=12, margin_start=12,
                       margin_end=12)
        self.copy_source, self.copy_words = Gtk.Button(label=_('Copy')), Gtk.Button(label=_('Copy'))
        self.copy_source.connect('clicked', lambda button: copy_text(button, self.source or ''))
        self.copy_words.connect('clicked', lambda button: copy_text(button, self.text or ''))
        self.source_view, self.text_view = code_view(language='mermaid'), code_view(language='mermaid')
        self.source_view.get_buffer().set_text(self.source or '')
        self.text_view.set_wrap_mode(Gtk.WrapMode.NONE)
        # Translators: over the Mermaid text a diagram is drawn from.
        self.source_part = self._part_of_pane(_('Source'), self.copy_source, self.source_view, Gtk.PolicyType.NEVER)
        # Translators: over a diagram drawn in characters.
        self.words = self._part_of_pane(_('Text Form'), self.copy_words, self.text_view, Gtk.PolicyType.AUTOMATIC)
        self.no_words = Gtk.Label(label=_('This diagram has no text form.'), xalign=0, wrap=True, visible=False,
                                  css_classes=['dim-label'])
        # In place of the source while two versions are compared: what changed in it.
        self.diff = DiffList()
        self.same = Gtk.Label(label=_('No differences'), xalign=0, wrap=True, visible=False, css_classes=['dim-label'])
        self.diff_scrolled = Gtk.ScrolledWindow(child=self.diff, vexpand=True, hscrollbar_policy=Gtk.PolicyType.NEVER,
                                                css_classes=['editor-frame'])
        self.diff_part = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6, vexpand=True, visible=False)
        # Translators: over the lines of a diagram's Mermaid text that are not the same in two versions of it.
        self.diff_part.append(Gtk.Label(label=_('Changes in the Source'), xalign=0, css_classes=['heading']))
        self.diff_part.append(self.same)
        self.diff_part.append(self.diff_scrolled)
        for child in (self.source_part, self.diff_part, self.words, self.no_words):
            pane.append(child)
        return pane

    @staticmethod
    def _part_of_pane(title: str, copy: Gtk.Button, view: Gtk.TextView, sideways: Gtk.PolicyType) -> Gtk.Widget:
        view.set_monospace(True)
        view.update_property([Gtk.AccessibleProperty.LABEL], [title])
        head = Gtk.Box(spacing=6)
        head.append(Gtk.Label(label=title, xalign=0, hexpand=True, css_classes=['heading']))
        head.append(copy)
        part = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6, vexpand=True)
        part.append(head)
        part.append(Gtk.ScrolledWindow(child=view, vexpand=True, hscrollbar_policy=sideways, css_classes=['editor-frame']))
        return part

    # What is shown.

    def _leading(self) -> DiagramView:
        """The view the buttons and the keys zoom: the one shown, or where that has no diagram the one beside it."""
        return self.other.view if self.other is not None and not self.side.shows else self.view

    def show_version(self, source: Optional[str], title: str, words: str = '') -> None:
        """Another version in place of the one shown; for None the line `words`. The zoom and the place are kept."""
        self.source, self.given, self.side.name = source, title, title
        self.title, self.text = title, None
        self.set_title(title or _('Diagram'))
        self.source_view.get_buffer().set_text(source or '')
        self.text_view.get_buffer().set_text('')
        if source is None:
            self.side.show_words(words)
        else:
            self.side.show_source(source)
        self._arrange()

    def compare(self, source: Optional[str], words: str, diff: str) -> None:
        """A version beside the one shown, or the line `words` for None, and in the pane what changed from it to the one
        shown."""
        if self.other is None:
            self.other = Side(lambda _result: None, self._changed)
            self.sides.prepend(self.other)
            self.view.join(self.other.view)
        if source is None:
            self.other.show_words(words)
        else:
            self.other.show_source(source)
        self.diff.show_diff(diff)
        self.diff_scrolled.set_visible(bool(diff))
        self.same.set_visible(not diff)
        self._arrange()

    def alone(self) -> None:
        """No version beside the one shown any more."""
        if self.other is not None:
            focused = self.get_focus()
            if focused is not None and focused.is_ancestor(self.other):
                self.view.grab_focus()
            other, self.other = self.other, None
            self.sides.remove(other)
            other.close()
        self._arrange()

    def _restyle(self) -> None:
        for side in (self.side, self.other):
            if side is not None:
                side.restyle()

    def _given(self, result: dict) -> None:
        self.title, self.text = result.get('title') or self.given, result.get('text') or ''
        self.set_title(self.title or label_of(result))
        self._fill()

    def _fill(self) -> None:
        """The text form, put into the pane once that is shown: it may be long."""
        if self.text and self.split.get_show_sidebar():
            buffer = self.text_view.get_buffer()
            if buffer.get_char_count() != len(self.text):
                buffer.set_text(self.text)

    def _changed(self) -> None:
        if not self.closed:
            self._arrange()

    def _arrange(self) -> None:
        view = self._leading()
        shown, zoom = self.side.shows or (self.other is not None and self.other.shows), view.zoom
        percent = f'{zoom * 100:.0f}' if zoom >= 0.0995 else f'{zoom * 100:.1f}'
        self.percent.set_text(_('{0}%').format(percent) if shown else '')
        for button, wanted in ((self.zoom_out, zoom > view.least), (self.zoom_in, zoom < view.most),
                               (self.fit, True), (self.own_size, True)):
            button.set_sensitive(shown and wanted)
        self.words.set_visible(bool(self.text))
        self.no_words.set_visible(self.text == '')
        self.save_as.set_sensitive(self.source is not None)
        self.source_part.set_visible(self.other is None and self.source is not None)
        self.diff_part.set_visible(self.other is not None)

    # Closing.

    def _escape(self) -> None:
        """Escape folds the pane away where it lies over the diagram, else closes the window."""
        if self.split.get_collapsed() and self.split.get_show_sidebar():
            self.split.set_show_sidebar(False)
        else:
            self.close()

    def _closing(self, *_args: Any) -> bool:
        self._ended()
        if self.opener is not None and self.opener.get_mapped():
            self.opener.grab_focus()
        return False

    def _parent_closed(self) -> None:
        self.opener = None
        self.close()

    def _ended(self) -> None:
        if not self.closed:
            self.closed = True
            self._style.disconnect(self._styled)
            if self._over is not None:
                self._over.disconnect(self._over_heard)
            for side in (self.other, self.side):
                if side is not None:
                    side.close()
            if self.named is not None:
                self.named.close()


def open_diagram(opener: Gtk.Widget, source: str, title: str = '', of: str = '') -> DiagramWindow:
    """The window of a diagram shown over the window `opener` is in, made or presented. `of` is the agent or the run the
    diagram is of, where it is of one: the window it has with another source, an older one, is closed."""
    parent = opener.get_root()
    for window in Gtk.Window.list_toplevels():
        if (isinstance(window, DiagramWindow) and window.source == source and window.of == of and window.named is None
                and not window.closed and window.get_transient_for() is parent):
            window.opener = opener
            window.present()
            return window
        if of and isinstance(window, DiagramWindow) and window.of == of and window.get_transient_for() is parent:
            window.close()
    window = DiagramWindow(parent, source, title, opener)
    window.of = of
    window.present()
    return window


def show_flow(opener: Gtk.Widget, call: Callable, read: Callable, of: str, said: Callable) -> None:
    """The diagram of an agent or a run (`of`, its id), which `read()` writes (`diagrams.agentflow`), on a worker by
    `call(work, then)`: `(title, source)`, or None where there is none any more. Its window over the one `opener` is in, or
    `said(result, error)`; nothing where `opener` is in none any more."""
    def shown(found, error):
        if error is not None or found is None:
            said(found, error)
        elif opener.get_root() is not None:
            open_diagram(opener, found[1], found[0], of)
    call(read, shown)


__all__ = ['DiagramView', 'DiagramWindow', 'Drawer', 'Part', 'Side', 'open_diagram', 'show_flow']
