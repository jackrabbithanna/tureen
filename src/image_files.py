"""Image files decoded and made smaller with Gdk's loaders and cairo, which need no display: for the headless modules
that store them, and the views that show them. Gdk is imported where it is used.

`texture` is the one decoding of a file's image in Tureen: every view, Open With, a tool's image and the knowledge
library's import decode through it, and the PNG made for a host (`image_convert`) checks through `bounded` first, so
that no image is decoded past the bound on its pixels (`image_bounds`)."""
import logging

import gi
from gi.repository import GLib

from . import image_bounds

log = logging.getLogger(__name__)


def bounded(data):
    """Nothing for image bytes within the bound on pixels (`image_bounds.check`), or of a format it does not read;
    raises GLib.Error, as a decoder does for an image it cannot read, for one over it or whose size cannot be read.
    The log says the size declared and the bound, never the bytes."""
    try:
        image_bounds.check(data)
    except image_bounds.Refused as refused:
        gi.require_version('Gdk', '4.0')
        from gi.repository import Gdk
        if isinstance(refused, image_bounds.TooLarge):
            log.info('A %s image declaring %d × %d pixels is not decoded: more than %d', refused.kind, refused.width,
                     refused.height, image_bounds.MOST_PIXELS)
            code, words = Gdk.TextureError.TOO_LARGE, f'Image size {refused.width}x{refused.height} too large'
        else:
            log.info('A %s image whose size cannot be read is not decoded', refused.kind)
            code, words = Gdk.TextureError.CORRUPT_IMAGE, f'Could not read the size of a {refused.kind} image'
        raise GLib.Error.new_literal(Gdk.TextureError.quark(), words, int(code)) from None


def texture(data):
    """The `Gdk.Texture` of encoded image bytes, decoded once `bounded` has passed them. Safe on a worker; raises
    GLib.Error for bytes no loader reads, and for an image over the bound."""
    gi.require_version('Gdk', '4.0')
    from gi.repository import Gdk
    bounded(data)
    return Gdk.Texture.new_from_bytes(GLib.Bytes.new(data))


def reduced(texture, side):
    """The texture, or a copy no longer than `side` on its longer side."""
    gi.require_version('Gdk', '4.0')
    from gi.repository import Gdk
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


def reduced_png(raw, side):
    """The image in `raw` as PNG bytes no longer than `side` on its longer side, with its width and height.

    Safe on a worker. Raises GLib.Error for bytes no loader reads, and for an image over the bound (`texture`).
    """
    made = reduced(texture(raw), side)
    return bytes(made.save_to_png_bytes().get_data()), made.get_width(), made.get_height()
