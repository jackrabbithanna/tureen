"""Images made PNG for a host that takes only some formats, by GdkPixbuf or else Gdk, with no display."""
import base64
import os
import struct
import subprocess
import sys
import threading
import unittest
from pathlib import Path
from unittest.mock import patch

from gi.repository import GLib

import image_kit
from src import image_convert
from src.image_convert import in_formats, pixbuf_png, texture_png, to_png

ROOT = Path(__file__).resolve().parents[1]
# A real JPEG, 5 by 3 pixels.
JPEG = ('/9j/4AAQSkZJRgABAgAAAQABAAD/wAARCAADAAUDAREAAhEBAxEB/9sAQwAQCwwODAoQDg0OEhEQExgoGhgWFhgxIyUdKDozPTw5Mzg3QEhcTkBE'
        'V0U3OFBtUVdfYmdoZz5NcXlwZHhcZWdj/9sAQwEREhIYFRgvGhovY0I4QmNjY2NjY2NjY2NjY2NjY2NjY2NjY2NjY2NjY2NjY2NjY2NjY2NjY2Nj'
        'Y2NjY2NjY2Nj/8QAHwAAAQUBAQEBAQEAAAAAAAAAAAECAwQFBgcICQoL/8QAtRAAAgEDAwIEAwUFBAQAAAF9AQIDAAQRBRIhMUEGE1FhByJxFDKB'
        'kaEII0KxwRVS0fAkM2JyggkKFhcYGRolJicoKSo0NTY3ODk6Q0RFRkdISUpTVFVWV1hZWmNkZWZnaGlqc3R1dnd4eXqDhIWGh4iJipKTlJWWl5iZ'
        'mqKjpKWmp6ipqrKztLW2t7i5usLDxMXGx8jJytLT1NXW19jZ2uHi4+Tl5ufo6erx8vP09fb3+Pn6/8QAHwEAAwEBAQEBAQEBAQAAAAAAAAECAwQF'
        'BgcICQoL/8QAtREAAgECBAQDBAcFBAQAAQJ3AAECAxEEBSExBhJBUQdhcRMiMoEIFEKRobHBCSMzUvAVYnLRChYkNOEl8RcYGRomJygpKjU2Nzg5'
        'OkNERUZHSElKU1RVVldYWVpjZGVmZ2hpanN0dXZ3eHl6goOEhYaHiImKkpOUlZaXmJmaoqOkpaanqKmqsrO0tba3uLm6wsPExcbHyMnK0tPU1dbX'
        '2Nna4uPk5ebn6Onq8vP09fb3+Pn6/9oADAMBAAIRAxEAPwDPryj6I//Z')
# Only the head of a GIF: its format is known, but it cannot be read.
BROKEN_GIF = base64.b64encode(b'GIF89a' + b'\0' * 16).decode()


def png_size(image):
    """The width and height of a base64 PNG, read from its header; fails for anything else."""
    data = base64.b64decode(image)
    assert data.startswith(b'\x89PNG\r\n\x1a\n') and data[12:16] == b'IHDR', data[:16]
    return struct.unpack('>II', data[16:24])


def failing(*args):
    raise GLib.Error('Loader process exited early')


class ImageConvertTests(unittest.TestCase):
    def test_images_in_a_taken_format_are_kept_as_they_are(self):
        real = to_png(JPEG)
        made = in_formats([real, JPEG], ('png', 'jpeg'))
        self.assertIs(made[0], real)
        self.assertIs(made[1], JPEG)

    def test_other_formats_are_made_png(self):
        made = in_formats([JPEG, 'data:image/jpeg;base64,' + JPEG], ('png',))
        self.assertEqual([png_size(image) for image in made], [(5, 3), (5, 3)])

    def test_an_image_that_cannot_be_read_is_returned_as_it_is(self):
        self.assertEqual(in_formats([BROKEN_GIF, 'not base64!'], ('png', 'jpeg')), [BROKEN_GIF, 'not base64!'])
        with patch.object(image_convert, 'pixbuf_png', failing), patch.object(image_convert, 'texture_png', failing):
            self.assertIs(to_png(JPEG), JPEG)

    def test_gdkpixbuf_converts_on_its_own(self):
        try:
            pixbuf_png(base64.b64decode(JPEG))
        except GLib.Error as error:
            self.skipTest(f'GdkPixbuf cannot decode a JPEG in this environment: {error.message}')
        with patch.object(image_convert, 'texture_png', failing):
            self.assertEqual(png_size(to_png(JPEG)), (5, 3))

    def test_gdk_converts_when_gdkpixbuf_cannot(self):
        self.assertEqual(png_size(base64.b64encode(texture_png(base64.b64decode(JPEG)))), (5, 3))
        for error in (GLib.Error('Loader process exited early'), ImportError('No GdkPixbuf')):
            def unusable(data, error=error):
                raise error
            with self.subTest(error=type(error).__name__), patch.object(image_convert, 'pixbuf_png', unusable):
                self.assertEqual(png_size(to_png(JPEG)), (5, 3))

    def test_an_image_over_the_bound_is_returned_as_it_is_and_never_decoded(self):
        # Refused as an image that cannot be read is: neither way decodes it, and the host is sent it as it came.
        huge = base64.b64encode(image_kit.HUGE).decode('ascii')
        with image_kit.watched_decoding() as seen:
            self.assertIs(to_png(huge), huge)
            self.assertEqual(in_formats([huge, JPEG], ('png',))[0], huge)
            for convert in (pixbuf_png, texture_png):
                with self.subTest(convert=convert.__name__), self.assertRaises(GLib.Error):
                    convert(image_kit.HUGE)
            # A small image still converts.
            self.assertEqual(png_size(to_png(JPEG)), (5, 3))
        self.assertFalse(image_kit.reached(seen))
        self.assertIn(base64.b64decode(JPEG), seen)

    def test_converts_on_a_worker_thread(self):
        made = []
        worker = threading.Thread(target=lambda: made.extend(in_formats([JPEG], ('png',))))
        worker.start()
        worker.join(30)
        self.assertEqual([png_size(image) for image in made], [(5, 3)])

    def test_converts_with_no_display(self):
        environment = {key: value for key, value in os.environ.items()
                       if key not in ('DISPLAY', 'WAYLAND_DISPLAY', 'BROADWAY_DISPLAY', 'GDK_BACKEND')}
        code = ("import base64, struct, sys\n"
                "from src.image_convert import in_formats\n"
                "made = base64.b64decode(in_formats([sys.argv[1]], ('png',))[0])\n"
                "assert made.startswith(b'\\x89PNG\\r\\n\\x1a\\n'), made[:16]\n"
                "assert struct.unpack('>II', made[16:24]) == (5, 3)\n"
                "loaded = [m for m in ('gi.repository.Gtk', 'gi.repository.Adw') if m in sys.modules]\n"
                "assert not loaded, loaded\n")
        result = subprocess.run([sys.executable, '-c', code, JPEG], cwd=ROOT, env=environment, capture_output=True,
                                text=True, timeout=60)
        self.assertEqual(result.returncode, 0, result.stderr)


if __name__ == '__main__':
    unittest.main()
