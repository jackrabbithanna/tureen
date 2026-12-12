"""Images made PNG for a host that takes only some formats, with no display and no widgets. Neither way decodes an
image past the bound on its pixels (`image_files.bounded`)."""
import base64
import gi
from gi.repository import GLib
from .image_files import bounded, texture
from .providers.systemone import bare, image_kind


def pixbuf_png(data):
    """The PNG of encoded image bytes, read and written by GdkPixbuf; raises GLib.Error for one it cannot read, and
    for one over the bound."""
    gi.require_version('GdkPixbuf', '2.0')
    from gi.repository import GdkPixbuf
    bounded(data)
    loader = GdkPixbuf.PixbufLoader()
    try:
        loader.write(data)
    except GLib.Error:
        try:
            loader.close()
        except GLib.Error:
            pass
        raise
    loader.close()
    pixbuf = loader.get_pixbuf()
    if pixbuf is None:
        raise ValueError('Not an image')
    return bytes(pixbuf.save_to_bufferv('png', [], [])[1])


def texture_png(data):
    """The PNG of encoded image bytes, read by Gdk where GdkPixbuf cannot (`image_files.texture`); needs no
    display."""
    return bytes(texture(data).save_to_png_bytes().get_data())


def to_png(image):
    """A base64 image as PNG; one that cannot be read is returned as it is, for the server to refuse."""
    try:
        data = base64.b64decode(bare(image))
    except ValueError:
        return image
    try:
        bounded(data)  # once for both ways, which each check again
    except GLib.Error:
        return image
    for convert in (pixbuf_png, texture_png):
        try:
            return base64.b64encode(convert(data)).decode('ascii')
        except (ImportError, ValueError, GLib.Error):
            continue
    return image


def in_formats(images, formats):
    """The images, each made PNG unless it is already in one of the named `formats`. Safe on a worker."""
    return [image if image_kind(image) in formats else to_png(image) for image in images]
