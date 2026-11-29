"""The images of a decision: read once and kept small, and shown at a bounded size."""
import base64
import hashlib
from collections import OrderedDict
from dataclasses import dataclass
from gi.repository import Gdk, GLib, GObject, Gtk
from ..providers.systemone import bare

# The longest side kept of an image that is shown, in pixels; twice what the largest view of one asks for.
KEPT_SIDE = 960
THUMBNAIL = 80
# The images read last, by a digest of their data, and who waits for one being read.
RECENT = 16
_seen: OrderedDict = OrderedDict()
_waiting: dict = {}


@dataclass(frozen=True)
class Seen:
    """An image as it is shown, and the size it was sent at."""
    texture: Gdk.Texture
    width: int
    height: int


class Bounded(GObject.Object, Gdk.Paintable):
    """A texture that asks for at most `side` pixels either way and keeps its shape."""
    def __init__(self, texture, side):
        super().__init__()
        self.texture = texture
        scale = min(1, side / max(texture.get_width(), texture.get_height()))
        self.width = max(1, round(texture.get_width() * scale))
        self.height = max(1, round(texture.get_height() * scale))

    def do_get_intrinsic_width(self):
        return self.width

    def do_get_intrinsic_height(self):
        return self.height

    def do_get_intrinsic_aspect_ratio(self):
        return self.texture.get_intrinsic_aspect_ratio()

    def do_get_flags(self):
        return Gdk.PaintableFlags.SIZE | Gdk.PaintableFlags.CONTENTS

    def do_snapshot(self, snapshot, width, height):
        self.texture.snapshot(snapshot, width, height)


def reduced(texture, side=KEPT_SIDE):
    """The texture, or a copy no longer than `side` on its longer side."""
    width, height = texture.get_width(), texture.get_height()
    scale = side / max(width, height)
    if scale >= 1:
        return texture
    try:
        import cairo
    except ImportError:
        return texture
    downloader = Gdk.TextureDownloader.new(texture)
    downloader.set_format(Gdk.MemoryFormat.B8G8R8A8_PREMULTIPLIED)
    data, stride = downloader.download_bytes()
    source = cairo.ImageSurface.create_for_data(bytearray(data.get_data()), cairo.FORMAT_ARGB32, width, height, stride)
    small = cairo.ImageSurface(cairo.FORMAT_ARGB32, max(1, round(width * scale)), max(1, round(height * scale)))
    context = cairo.Context(small)
    context.scale(small.get_width() / width, small.get_height() / height)
    context.set_source_surface(source)
    context.get_source().set_filter(cairo.FILTER_GOOD)
    context.paint()
    small.flush()
    return Gdk.MemoryTexture.new(small.get_width(), small.get_height(), Gdk.MemoryFormat.B8G8R8A8_PREMULTIPLIED,
                                 GLib.Bytes.new(bytes(small.get_data())), small.get_stride())


def load(image, done, submit=None, read=None):
    """Hand `done` the Seen of an image, or None for one that cannot be read.

    `image` is the image as base64; or, with `read`, a name for it (an artifact's id), and `read()` returns its
    bytes, raising for bytes that cannot be had. Only the reduced texture is kept, never the bytes; a read that
    raised is not kept either, so the next load of the name reads again.

    Call on the main context. With `submit` the image is read on a worker and
    `done` is called later; an image read lately is handed over at once.
    """
    key = hashlib.blake2b((image if read is None else 'read:' + image).encode(), digest_size=16).digest()
    if key in _seen:
        _seen.move_to_end(key)
        done(_seen[key])
        return
    if key in _waiting:
        _waiting[key].append(done)
        return
    _waiting[key] = [done]

    def made():
        """(seen, whether it may be kept)."""
        try:
            data = base64.b64decode(bare(image)) if read is None else read()
        except Exception:
            # Base64 that is not is so for good; bytes that could not be had now may be had later.
            return None, read is None
        try:
            texture = Gdk.Texture.new_from_bytes(GLib.Bytes.new(data))
        except (ValueError, GLib.Error):
            return None, True
        return Seen(reduced(texture), texture.get_width(), texture.get_height()), True

    def ready(outcome):
        seen, kept = outcome
        if kept:
            _seen[key] = seen
            while len(_seen) > RECENT:
                _seen.popitem(last=False)
        for waiting in _waiting.pop(key):
            waiting(seen)
        return False
    if submit:
        submit(lambda: GLib.idle_add(ready, made()))
    else:
        ready(made())


def thumbnail(image, label, submit=None, read=None):
    """A small picture of an image (base64, or a name and its `read`, as `load` takes them), empty until it is
    read and for good if it cannot be."""
    picture = Gtk.Picture(can_shrink=False, halign=Gtk.Align.START, valign=Gtk.Align.START, alternative_text=label,
                          visible=False)

    def show(seen):
        if seen:
            picture.set_paintable(Bounded(seen.texture, THUMBNAIL))
            picture.set_visible(True)
    load(image, show, submit, read)
    return picture
