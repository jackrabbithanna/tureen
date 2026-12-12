"""Image files decoded and made smaller with Gdk's loaders and cairo, which need no display: for the headless modules
that store them, and the views that show them. Gdk is imported where it is used."""
import gi
from gi.repository import GLib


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

    Safe on a worker. Raises GLib.Error for bytes no loader reads.
    """
    gi.require_version('Gdk', '4.0')
    from gi.repository import Gdk
    texture = reduced(Gdk.Texture.new_from_bytes(GLib.Bytes.new(raw)), side)
    return bytes(texture.save_to_png_bytes().get_data()), texture.get_width(), texture.get_height()
