"""A Mermaid block of a reply or a plan, drawn (step 20, WP-396): the widget (`DiagramBlock`), which `MarkdownView` makes for
a fenced block whose language is `mermaid`, and the window's side of drawing (`Drawings`), which every block asks.

**The engine** is the process's one: whoever makes or receives it says so (`tell`: the main window, Quick Ask, the plan's
window). With none told, a block stays code.

**A drawing** is asked of the engine (`diagrams/draw`) and made into a texture on a thread of the window's own, which ends
once there is nothing left to draw; the main loop only takes the result. Whoever asked may go meanwhile (`withdraw`): a
block does as it leaves the screen, and asks again as it comes back.

**At full size** a diagram is seen in a window of its own (`widgets.diagram_window`), which **Open** opens.

**What is kept,** so that a row bound again has its height, and mostly its picture, at once: the size of each diagram drawn,
or what is wrong with it (`PLACES`), and the pictures shown last (`KEPT_BYTES`). A block lets go of its own picture when it
leaves the screen, so that views that have closed hold none."""
from gettext import gettext as _
import hashlib
import logging
import math
import time
from collections import OrderedDict
from typing import Any, Callable, Dict, List, NamedTuple, Optional, Tuple, Union

from gi.repository import Adw, Gdk, Gio, GLib, Graphene, Gsk, Gtk, Pango

from .diagrams import files, raster
from .diagrams.files import label_of
from .lanes import HostLanes
from .named_diagrams import Names, Shown

log = logging.getLogger(__name__)

# How many diagrams' sizes and faults are kept, some 300 bytes each and a fault's words; and the bytes of the pictures.
PLACES = 4096
KEPT_BYTES = 64 * 1024 * 1024
# The most pixels of one picture, four bytes each: a larger diagram is drawn at a smaller scale.
PICTURE_PIXELS = 8 * 1024 * 1024
# A fault that may pass is asked about again, by a block made anew, after so many seconds.
PASSING = ('timeout', 'failed', 'unavailable')
PASSING_SECONDS = 60.0
# The most characters shown of Mermaid's message, and of a hint.
WORDS_MOST = 1000


class Picture(NamedTuple):
    """A diagram drawn: its texture, its own size in pixels, its title or '', and what a screen reader calls it and says."""
    texture: Gdk.Texture
    width: int
    height: int
    title: str
    label: str
    said: str

    @property
    def bytes(self) -> int:
        return 4 * self.texture.get_width() * self.texture.get_height() + 4 * len(self.said)


class Fault(NamedTuple):
    """Why a diagram is not drawn: the reason (`own.DIAGRAM_REASONS`), the words under its source, and when it was said."""
    reason: str
    words: str
    at: float

    @property
    def passed(self) -> bool:
        return self.reason in PASSING and time.monotonic() - self.at >= PASSING_SECONDS


Size = Tuple[int, int]
Key = Tuple[bytes, str, int]
Answered = Callable[[Union[Picture, Fault, None]], None]


def scheme() -> str:
    return 'dark' if Adw.StyleManager.get_default().get_dark() else 'light'


def fault_words(error: dict) -> str:
    """What is wrong with a diagram, for a person: Mermaid's message and its line, with Tureen's hint, which are English;
    for every other reason a sentence of the window's own."""
    reason = error['reason']
    if reason == 'syntax':
        said = error['message'][:WORDS_MOST]
        if error.get('line'):
            said = _('Line {0}: {1}').format(error['line'], said)
        return '\n'.join([said, *([error['hint'][:WORDS_MOST]] if error.get('hint') else [])])
    if reason == 'unavailable':
        return _('Diagrams cannot be drawn on this installation.')
    if reason == 'unsupported':
        return _('Tureen cannot draw this type of diagram.')
    if reason == 'limit':
        return _('This diagram is too large to draw.')
    if reason == 'timeout':
        return _('This diagram took too long to draw.')
    return _('This diagram could not be drawn.')


def said_of(result: dict) -> str:
    """What a screen reader says of a diagram: its description and its text form, where it has them."""
    return '\n'.join(text for text in (result.get('description'), result.get('text')) if text)


def texture_of(surface: Any) -> Gdk.Texture:
    """A cairo surface as a texture; off the main loop too."""
    return Gdk.MemoryTexture.new(surface.get_width(), surface.get_height(), Gdk.MemoryFormat.B8G8R8A8_PREMULTIPLIED,
                                 GLib.Bytes.new(bytes(surface.get_data())), surface.get_stride())


class Asked:
    """A drawing on its way, and who waits for it."""

    def __init__(self, key: Key, answered: Answered) -> None:
        self.key = key
        self.wanted: List[Answered] = [answered]


class Drawings:
    """The diagrams of this process, drawn by `engine`. Every method but `_draw` and `_made` is the main loop's."""

    def __init__(self, engine: Any) -> None:
        self.engine = engine
        self._lanes = HostLanes(2, 'Diagram')
        self._places: 'OrderedDict[bytes, Union[Size, Fault]]' = OrderedDict()
        self._pictures: 'OrderedDict[Key, Picture]' = OrderedDict()
        self._bytes = 0
        self._asked: Dict[Key, Asked] = {}

    @property
    def idle(self) -> bool:
        return self._lanes.idle

    def place(self, digest: bytes) -> Union[Size, Fault, None]:
        """What is known of a diagram: its size, or its fault."""
        found = self._places.get(digest)
        if found is not None:
            self._places.move_to_end(digest)
        return found

    def picture(self, key: Key) -> Optional[Picture]:
        found = self._pictures.get(key)
        if found is not None:
            self._pictures.move_to_end(key)
        return found

    def ask(self, key: Key, source: str, answered: Answered) -> Asked:
        """Have `source` drawn; `answered` is told on the main loop: a picture, a fault, or None where the engine did not
        answer."""
        asked = self._asked.get(key)
        if asked is None:
            asked = self._asked[key] = Asked(key, answered)
            begun = asked
            self.submit('draw', lambda: self._made(begun, source))
        else:
            asked.wanted.append(answered)
        return asked

    def withdraw(self, asked: Asked, answered: Answered) -> None:
        """Whoever asked has gone: it is told nothing. A drawing nobody waits for is not begun; one begun is kept."""
        if answered in asked.wanted:
            asked.wanted.remove(answered)
        if not asked.wanted and self._asked.get(asked.key) is asked:
            del self._asked[asked.key]

    def submit(self, lane: str, work: Callable[[], None]) -> None:
        self._lanes.submit(lane, work)

    # On a worker.

    def _made(self, asked: Asked, source: str) -> None:
        made: Union[Picture, Fault, None] = None
        if asked.wanted:
            try:
                made = self._draw(source, asked.key[1], asked.key[2])
            except Exception:
                log.debug('A diagram was not drawn: the engine did not answer', exc_info=True)
        GLib.idle_add(self._answered, asked, made)

    def _draw(self, source: str, colours: str, scale: int) -> Union[Picture, Fault]:
        result = self.engine.draw_diagram({'source': source, 'scheme': colours})
        error = result.get('error')
        if error is None:
            try:
                surface = raster.pixels(result['svg'], result['width'], result['height'], scale, PICTURE_PIXELS)
                return Picture(texture_of(surface), math.ceil(result['width']), math.ceil(result['height']),
                               result.get('title', ''), label_of(result), said_of(result))
            except raster.Unavailable:
                error = {'reason': 'unavailable'}
            except Exception:
                log.warning('A diagram’s picture could not be made', exc_info=True)
                error = {'reason': 'failed'}
        return Fault(error['reason'], fault_words(error), time.monotonic())

    # On the main loop again.

    def _answered(self, asked: Asked, made: Union[Picture, Fault, None]) -> bool:
        if self._asked.get(asked.key) is asked:
            del self._asked[asked.key]
        if made is not None:
            self._keep(asked.key, made)
        for answered in asked.wanted:
            answered(made)
        return False

    def _keep(self, key: Key, made: Union[Picture, Fault]) -> None:
        digest = key[0]
        if isinstance(made, Picture):
            self._places[digest] = (made.width, made.height)
            before = self._pictures.pop(key, None)
            self._bytes += made.bytes - (before.bytes if before is not None else 0)
            self._pictures[key] = made
            while self._bytes > KEPT_BYTES:
                self._bytes -= self._pictures.popitem(last=False)[1].bytes
        elif digest not in self._places or isinstance(self._places[digest], Fault):
            self._places[digest] = made  # one drawn once keeps its size
        self._places.move_to_end(digest)
        while len(self._places) > PLACES:
            self._places.popitem(last=False)


_drawings: Optional[Drawings] = None


def tell(engine: Any) -> None:
    """The engine this process draws its diagrams with, from here on."""
    global _drawings
    if _drawings is None or _drawings.engine is not engine:
        _drawings = Drawings(engine)


def drawings() -> Optional[Drawings]:
    return _drawings


class DiagramPicture(Gtk.Widget):
    """A diagram at its own size, or shrunk to the width it is given, in its shape. Until its texture is there, the source
    stands in its place."""
    __gtype_name__ = 'TureenDiagramPicture'

    def __init__(self) -> None:
        super().__init__(halign=Gtk.Align.CENTER, overflow=Gtk.Overflow.HIDDEN, accessible_role=Gtk.AccessibleRole.IMG)
        self.size: Size = (0, 0)
        self.texture: Optional[Gdk.Texture] = None
        self.waiting = Gtk.Inscription(css_classes=['monospace'], xalign=0, yalign=0, wrap_mode=Pango.WrapMode.WORD_CHAR,
                                       text_overflow=Gtk.InscriptionOverflow.CLIP)
        self.waiting.set_parent(self)
        self.connect('destroy', DiagramPicture._ended)

    def _ended(self) -> None:
        child = self.get_first_child()
        if child is not None:
            child.unparent()

    def show(self, size: Size, texture: Optional[Gdk.Texture], source: str) -> None:
        if size != self.size:
            self.size = size
            self.queue_resize()
        self.texture = texture
        self.waiting.set_text(source if texture is None else '')
        self.waiting.set_visible(texture is None)
        self.queue_draw()

    def do_get_request_mode(self) -> Gtk.SizeRequestMode:
        return Gtk.SizeRequestMode.HEIGHT_FOR_WIDTH

    def do_measure(self, orientation: Gtk.Orientation, for_size: int) -> Tuple[int, int, int, int]:
        width, height = self.size
        if orientation == Gtk.Orientation.HORIZONTAL:
            return 0, width, -1, -1
        if width and 0 <= for_size < width:
            height = math.ceil(height * for_size / width)
        return height if for_size >= 0 else 0, height, -1, -1  # the narrower, the lower

    def do_size_allocate(self, width: int, height: int, baseline: int) -> None:
        if self.waiting.get_visible():
            least = [self.waiting.measure(way, -1)[0] for way in (Gtk.Orientation.HORIZONTAL, Gtk.Orientation.VERTICAL)]
            self.waiting.allocate(max(width, least[0]), max(height, least[1]), -1, None)

    def do_snapshot(self, snapshot: Gtk.Snapshot) -> None:
        width, height = self.get_width(), self.get_height()
        if self.texture is None:
            self.snapshot_child(self.waiting, snapshot)
        elif width and height:
            # In its shape in whatever room it was given, and never past its own size.
            scale = min(width / self.size[0], height / self.size[1], 1.0)
            wide, high = self.size[0] * scale, self.size[1] * scale
            smaller = wide * self.get_scale_factor() < self.texture.get_width() - 1
            snapshot.append_scaled_texture(
                self.texture, Gsk.ScalingFilter.TRILINEAR if smaller else Gsk.ScalingFilter.LINEAR,
                Graphene.Rect().init((width - wide) / 2, 0, wide, high))


def save_diagram(root: Any, kind: str, source: str, title: str, failed: Callable[[str], None]) -> None:
    """Save As…: a diagram written where the person chooses, as `svg` or `png`, in light (`diagrams.files`), or
    `mmd` (the source). What came of it is said in the window, `root`; where it has no toasts,
    `failed` is told why a saving failed, or '' for one that did not."""
    from .export import choose_save, diagram_file_name
    from .widgets.feedback import toast
    known = drawings()
    if known is None:
        return
    engine = known.engine

    def data() -> bytes:
        if kind == 'mmd':
            return source.encode('utf-8', 'replace')
        result = engine.draw_diagram({'source': source, 'scheme': 'light'})
        if 'error' in result:
            raise ValueError(fault_words(result['error']))
        return files.made(result, kind).data

    def done(error: Optional[str]) -> None:
        words = _('Diagram saved') if error is None else _('The diagram could not be saved: {0}').format(error)
        if getattr(root, 'toast_overlay', None) is None:
            failed(words if error is not None else '')
        elif root.get_mapped():  # else closed meanwhile
            toast(root, words)
    choose_save(root, lambda work: known.submit('save', work), _('Save Diagram'), diagram_file_name(title, kind), data, done)


class SaveAs(Gtk.MenuButton):
    """**Save As…**, with a menu of the three kinds; `save(kind)` is told of the one chosen."""
    __gtype_name__ = 'TureenDiagramSaveAs'

    def __init__(self, save: Callable[[str], None]) -> None:
        menu = Gio.Menu()
        for words, kind in ((_('SVG Image'), 'svg'), (_('PNG Image'), 'png'), (_('Mermaid Text'), 'mmd')):
            menu.append(words, f'diagram.save::{kind}')
        super().__init__(label=_('Save As…'), menu_model=menu)
        action = Gio.SimpleAction.new('save', GLib.VariantType.new('s'))
        action.connect('activate', lambda _action, kind: save(kind.get_string()))
        actions = Gio.SimpleActionGroup()
        actions.add_action(action)
        self.insert_action_group('diagram', actions)


class DiagramBlock(Gtk.Box):
    """See the module. `code` is the source as the code block it would have been, made by the view, and `update_code` puts
    another source into it; `toolbar` is that block's own, which gives way to the diagram's while there is one."""
    __gtype_name__ = 'TureenDiagramBlock'

    def __init__(self, code: Gtk.Widget, toolbar: Gtk.Widget, update_code: Callable[[str], None]) -> None:
        super().__init__(orientation=Gtk.Orientation.VERTICAL, spacing=6)
        self.code, self._toolbar, self._update_code = code, toolbar, update_code
        self.source: Optional[str] = None
        self.whole = False  # the source is no longer being written
        self.fault: Optional[Fault] = None
        self.title = ''  # the diagram's, once it has been drawn
        self._failure = ''  # why the last saving failed, where the window has no toasts
        self._digest = b''
        self._shown: Optional[Key] = None  # what the texture shown is of
        self._asked: Optional[Asked] = None
        self._asked_of: Optional[Drawings] = None
        self.picture = DiagramPicture()
        self.note = Gtk.Label(xalign=0, wrap=True, wrap_mode=Pango.WrapMode.WORD_CHAR, css_classes=['caption'])
        self.show_source = Gtk.ToggleButton(label=_('Show Source'))
        self.show_source.connect('toggled', lambda _button: self._arrange())
        self.copy_source = Gtk.Button(label=_('Copy Source'))
        from .widgets.feedback import copy_text
        self.copy_source.connect('clicked', lambda button: copy_text(button, self.source))
        self.save_as = SaveAs(self.save)
        self.open = Gtk.Button(label=_('Open'))
        self.open.connect('clicked', lambda _button: self._open())
        # One that stands for a named diagram of a session (WP-401) or of a project (WP-468): its name, and once that is read the version shown.
        self.name = ''
        self.shown: Optional[Shown] = None
        self.opened: Optional[Callable[..., None]] = None  # opens the diagram in its window with its versions
        self.said = Gtk.Label(xalign=0, wrap=True, wrap_mode=Pango.WrapMode.WORD_CHAR, visible=False,
                              css_classes=['caption', 'dim-label'])
        self.offered: Optional[Gtk.Button] = None  # the one of whoever shows the block (`offer`)
        self.bar = Adw.WrapBox(child_spacing=6, line_spacing=6, halign=Gtk.Align.END)
        for button in (self.show_source, self.copy_source, self.save_as, self.open):
            self.bar.append(button)
        for widget in (self.picture, self.code, self.note, self.said, self.bar):
            self.append(widget)
        self.connect('map', lambda _block: self._look())
        self.connect('unmap', lambda _block: self._leave())
        self.connect('notify::scale-factor', lambda *_args: self.restyle())
        self._arrange()

    def set(self, source: str, whole: bool) -> None:
        """The source, and whether it is `whole`: nothing is drawn of one still being written."""
        self._set(source, whole)

    def set_named(self, name: str, text: str, names: Names, opened: Optional[Callable[..., None]], of_project: bool = False) -> None:
        """Stand for the diagram `name`: drawn as the version `names` has of it. One it has none of, or not yet, is the code
        `text`; the first with a line that says so, of the project where the text is a plan `of_project`."""
        self.name, self.shown, self.opened = name, names.get(name), opened
        words = ''
        if self.shown is None and name in names and of_project:
            # Translators: under a block of a project's plan that names a diagram the project has not; {0} is the name.
            words = _('This project has no diagram named {0}.').format(name)
        elif self.shown is None and name in names:
            # Translators: under a block of a plan that names a diagram of the session's which is not there; {0} is the name.
            words = _('This session has no diagram named {0}.').format(name)
        elif self.shown is not None and self.shown.newer is not None:
            # Translators: under a diagram in the approved text of a plan; {0} is the number of the version shown, {1} of the
            # diagram's newest.
            words = _('As approved: version {0}. Version {1} is newer.').format(self.shown.version, self.shown.newer)
            if of_project:
                words += ' ' + _('To approve the plan with the newer one, take the approval back first.')
        self.said.set_text(words)
        self.said.set_visible(bool(words))
        self._set(self.shown.source if self.shown is not None else text, self.shown is not None)

    def _set(self, source: str, whole: bool) -> None:
        if source == self.source and whole == self.whole:
            return
        if source != self.source:
            self._withdraw()
            self.source = source
            self._digest = hashlib.sha256(source.encode('utf-8', 'surrogatepass')).digest()
            self._update_code(source)
            self.show_source.set_active(False)
            self._clear()
        self.whole = whole
        self._look()

    def restyle(self) -> None:
        """The style or the display's scale changed: drawn again, the picture shown standing until then."""
        self._withdraw()
        self._look()

    # Asking.

    def _key(self) -> Key:
        return self._digest, scheme(), self.get_scale_factor()

    def _look(self) -> None:
        """Show what is known of the source, and ask for the picture where it is not kept and the block is on screen."""
        known = drawings()
        if known is None or not self.whole or not (self.source or '').strip():
            self._clear()
            self._arrange()
            return
        key = self._key()
        if self._asked is not None and self._asked.key == key and self._asked_of is known or self._shown == key:
            return
        found, place = known.picture(key), known.place(self._digest)
        if found is not None and self.get_mapped():
            self._show(key, found)
            return
        if isinstance(place, Fault):
            if self.picture.texture is None:
                self.fault = place
            if not place.passed:
                self._arrange()
                return
        elif place is not None and self.picture.texture is None:
            self.fault = None
            self.picture.show(place, None, self.source or '')
        self._arrange()
        if self.get_mapped():
            self._asked, self._asked_of = known.ask(key, self.source or '', self._answer), known

    def _answer(self, made: Union[Picture, Fault, None]) -> None:
        asked, self._asked, self._asked_of = self._asked, None, None
        if asked is None:
            return
        if isinstance(made, Picture):
            self._show(asked.key, made)
        elif self.picture.texture is None:  # else the one drawn before stands
            self._clear()
            self.fault = made
            self._arrange()

    def _withdraw(self) -> None:
        if self._asked is not None and self._asked_of is not None:
            self._asked_of.withdraw(self._asked, self._answer)
        self._asked = self._asked_of = None

    def _leave(self) -> None:
        """Off the screen: nothing more is waited for, and the texture is `Drawings`' alone to keep. The place stays."""
        self._withdraw()
        if self.picture.texture is not None:
            self._shown = None
            self.picture.show(self.picture.size, None, self.source or '')

    # Showing.

    def _show(self, key: Key, made: Picture) -> None:
        self.fault, self._shown, self.title = None, key, made.title
        self.picture.show((made.width, made.height), made.texture, '')
        self.picture.update_property([Gtk.AccessibleProperty.LABEL, Gtk.AccessibleProperty.DESCRIPTION],
                                     [made.label, made.said])
        self._arrange()

    def _clear(self) -> None:
        self.fault, self._shown, self.title, self._failure = None, None, '', ''
        self.picture.show((0, 0), None, '')

    @property
    def drawn(self) -> bool:
        """Whether the diagram has its place: its picture, or its size while the picture is on its way."""
        return self.picture.size != (0, 0)

    def _arrange(self) -> None:
        drawn, source = self.drawn, self.show_source.get_active()
        self.picture.set_visible(drawn and not source)
        self.code.set_visible(not drawn or source)
        self._toolbar.set_visible(not drawn)
        self.bar.set_visible(drawn)
        words = self.fault.words if self.fault is not None and not drawn else self._failure
        self.note.set_visible(bool(words))
        self.note.set_text(words)
        quiet = self.fault is not None and self.fault.reason == 'unavailable'
        for name, wanted in (('dim-label', quiet), ('error', not quiet)):
            (self.note.add_css_class if wanted else self.note.remove_css_class)(name)

    def offer(self, words: str, does: Callable[['DiagramBlock'], None]) -> None:
        """A button more in this block's bar, for whoever shows it: `does` is given the block. Offered again, it stands in
        place of the one before."""
        if self.offered is not None:
            self.bar.remove(self.offered)
        self.offered = Gtk.Button(label=words)
        self.offered.connect('clicked', lambda _button: does(self))
        self.bar.append(self.offered)

    def withdraw(self) -> None:
        """Take that button away, where there is one: a block is drawn again with another diagram, and keeps it."""
        if self.offered is not None:
            self.bar.remove(self.offered)
            self.offered = None

    # What its buttons do.

    def _open(self) -> None:
        if self.shown is not None and self.opened is not None:
            self.opened(self.shown.name, self.shown.version, *([True] if self.shown.of_project else []))
            return
        from .widgets.diagram_window import open_diagram
        open_diagram(self.open, self.source or '', self.shown.title if self.shown is not None else self.title)

    def save(self, kind: str) -> None:
        source = self.source or ''

        def failed(words: str) -> None:
            if source == self.source:
                self._failure = words
                self._arrange()
        save_diagram(self.get_root(), kind, source, self.title or (self.shown.title if self.shown is not None else ''), failed)


__all__ = ['DiagramBlock', 'DiagramPicture', 'Drawings', 'SaveAs', 'drawings', 'fault_words', 'label_of', 'said_of',
           'save_diagram', 'scheme', 'tell', 'texture_of']
