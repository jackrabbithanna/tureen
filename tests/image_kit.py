"""For the tests of the bound on an image's pixels (`image_bounds`) at each place that decodes: a PNG that declares a
picture of 30000 × 30000 pixels in a few dozen bytes, and Gdk's and GdkPixbuf's loaders watched, so that a test sees
whether such an image reached one. It never decodes: the watch refuses it as a loader refuses an image it cannot
read, and every other image is decoded by the real loader."""
import struct
import zlib
from contextlib import ExitStack, contextmanager
from unittest.mock import patch

import gi
from gi.repository import Gdk, GLib


def huge_png(side=30000):
    """The signature and IHDR, with its CRC, of a PNG of `side` × `side` pixels, and no pixel: 33 bytes."""
    header = struct.pack('>IIBBBBB', side, side, 8, 6, 0, 0, 0)
    return (b'\x89PNG\r\n\x1a\n' + struct.pack('>I', 13) + b'IHDR' + header
            + struct.pack('>I', zlib.crc32(b'IHDR' + header)))


HUGE = huge_png()


def _huge(data):
    return bytes(data).startswith(HUGE[:24])


@contextmanager
def watched_decoding():
    """Gdk's `Texture.new_from_bytes` and GdkPixbuf's `PixbufLoader` watched: the bytes handed to each are appended
    to the list given. The huge PNG, were it handed over, is refused with GLib.Error and never decoded."""
    seen: list = []
    original = Gdk.Texture.new_from_bytes

    def new_from_bytes(raw):
        data = bytes(raw.get_data() or b'')
        seen.append(data)
        if _huge(data):
            raise GLib.Error('watched: the huge image reached a decoder')
        return original(raw)
    with ExitStack() as stack:
        stack.enter_context(patch.object(Gdk.Texture, 'new_from_bytes', side_effect=new_from_bytes))
        try:
            gi.require_version('GdkPixbuf', '2.0')
            from gi.repository import GdkPixbuf
        except (ImportError, ValueError):
            GdkPixbuf = None
        if GdkPixbuf is not None:
            loader = GdkPixbuf.PixbufLoader

            class Watched:
                """A PixbufLoader whose bytes are seen first."""
                def __init__(self, *args, **kwargs):
                    self.loader = loader(*args, **kwargs)

                def write(self, data):
                    seen.append(bytes(data))
                    if _huge(data):
                        raise GLib.Error('watched: the huge image reached a decoder')
                    return self.loader.write(data)

                def __getattr__(self, name):
                    return getattr(self.loader, name)
            stack.enter_context(patch.object(GdkPixbuf, 'PixbufLoader', Watched))
        yield seen


def reached(seen):
    """Whether the huge PNG reached a decoder in what `watched_decoding` saw."""
    return any(_huge(data) for data in seen)
