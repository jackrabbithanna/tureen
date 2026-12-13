"""The bound on an image's pixels, read from its header (`image_bounds`), headless and with no `gi`: for each format
read, a header the test builds from bytes declaring a small size, a huge one, exactly the bound and one pixel over;
a header cut short at every length; bytes of no format read; and some thousands of headers spoiled at random, each
answered quickly with a size, None or the module's own refusal. No image is decoded and none is large: an image
"over the bound" is a few dozen bytes that only declare a size."""
import random
import struct
import subprocess
import sys
import time
import unittest
from pathlib import Path

from src import image_bounds
from src.image_bounds import MOST_PIXELS, Refused, TooLarge, Unreadable, check, kind, size

ROOT = Path(__file__).resolve().parents[1]


def png(width, height):
    """The signature, then IHDR: its length 13, its type, the width and height (big-endian), bit depth 8, colour type
    6 and three zeroes; its CRC (not read) left out. 24 bytes are read: through the height."""
    return b'\x89PNG\r\n\x1a\n' + struct.pack('>I', 13) + b'IHDR' + struct.pack('>IIBBBBB', width, height, 8, 6, 0, 0, 0)


# APP0, JFIF: FF E0, its length 16, 'JFIF\0', version 1.1, units 0, density 1 × 1, no thumbnail.
JFIF = b'\xff\xe0' + struct.pack('>H', 16) + b'JFIF\x00\x01\x01\x00' + struct.pack('>HH', 1, 1) + b'\x00\x00'
# APP1, Exif with no thumbnail: FF E1, its length 22, 'Exif\0\0', a big-endian TIFF header whose directory (at 8) has
# no entry and no next directory.
EXIF = b'\xff\xe1' + struct.pack('>H', 22) + b'Exif\x00\x00' + b'MM\x00*' + struct.pack('>IHI', 8, 0, 0)
# DQT, its length 67: one table of 64 values.
DQT = b'\xff\xdb' + struct.pack('>HB', 67, 0) + bytes(range(1, 65))


def jpeg(width, height, frame=0xC0, before=JFIF + EXIF + DQT):
    """SOI, the segments `before`, then the frame marker `frame` (SOF0, baseline; SOF2, progressive): its length 17,
    precision 8, the height and the width (big-endian), then three components (not read). Read through the width."""
    return (b'\xff\xd8' + before + bytes([0xFF, frame]) + struct.pack('>HBHHB', 17, 8, height, width, 3)
            + b'\x01\x22\x00\x02\x11\x01\x03\x11\x01')


def gif(width, height, frame=None):
    """GIF89a, the logical screen (width, height, little-endian; a global colour table of two colours; background
    and aspect 0) and its table of six bytes, a graphic control extension (21 F9, a sub-block of 4, the terminator),
    then the first image descriptor: 2C, left, top, width, height (each 16 bits), packed 0. The image is the screen's
    size unless `frame` gives (left, top, width, height). Read through the descriptor's height."""
    left, top, across, down = frame or (0, 0, width, height)
    return (b'GIF89a' + struct.pack('<HHBBB', width, height, 0x80, 0, 0) + b'\x00' * 6
            + b'\x21\xf9\x04\x00\x00\x00\x00\x00' + b'\x2c' + struct.pack('<HHHHB', left, top, across, down, 0))


def riff(chunk, payload):
    """RIFF, the file's size less 8, WEBP, then one chunk: its four letters, its size, its payload."""
    body = b'WEBP' + chunk + struct.pack('<I', len(payload)) + payload
    return b'RIFF' + struct.pack('<I', len(body)) + body


def webp_extended(width, height):
    """VP8X: flags and three reserved bytes, then the canvas's width less one and height less one, 24 bits each.
    Read through the height: 30 bytes."""
    return riff(b'VP8X', b'\x00' * 4 + (width - 1).to_bytes(3, 'little') + (height - 1).to_bytes(3, 'little'))


def webp_lossy(width, height):
    """VP8: the frame tag (three bytes, its lowest bit 0 for a key frame), the start code 9D 01 2A, then the width and
    height in 14 bits each (no scaling). Read through the height: 30 bytes."""
    return riff(b'VP8 ', b'\x50\x01\x00' + b'\x9d\x01\x2a' + struct.pack('<HH', width, height))


def webp_lossless(width, height):
    """VP8L: the signature 2F, then 32 bits: the width less one (14 bits), the height less one (14), alpha, version.
    Read through them: 25 bytes."""
    return riff(b'VP8L', b'\x2f' + struct.pack('<I', (width - 1) | (height - 1) << 14))


def tiff(width, height, order='<', kinds=(4, 4)):
    """A classic TIFF in `order` ('<' II, '>' MM): its signature, the first directory's offset (8), then the
    directory: a count of 3 and entries of 12 bytes (tag, type, count, value): NewSubfileType (254), ImageWidth (256)
    and ImageLength (257), each of the type in `kinds` (3 SHORT, 4 LONG), a SHORT left in its field's first two bytes;
    then the next directory's offset, 0. Read through ImageLength's value."""
    def entry(tag, type_, value):
        field = struct.pack(order + 'HH', value, 0) if type_ == 3 else struct.pack(order + 'I', value)
        return struct.pack(order + 'HHI', tag, type_, 1) + field
    head = b'II*\x00' if order == '<' else b'MM\x00*'
    return (head + struct.pack(order + 'IH', 8, 3) + entry(254, 4, 0) + entry(256, kinds[0], width)
            + entry(257, kinds[1], height) + struct.pack(order + 'I', 0))


def bigtiff(width, height, order='<'):
    """A BigTIFF: its signature, the offsets' size 8 and 0, the first directory's offset (16, 64 bits), then a count
    of 2 (64 bits) and entries of 20 bytes (tag, type, count of 64 bits, value of 64 bits): ImageWidth and ImageLength
    as LONG; then the next directory's offset, 0."""
    head = b'II+\x00' if order == '<' else b'MM\x00+'

    def entry(tag, value):
        return struct.pack(order + 'HHQ', tag, 4, 1) + struct.pack(order + 'I', value) + b'\x00' * 4
    return (head + struct.pack(order + 'HHQQ', 8, 0, 16, 2) + entry(256, width) + entry(257, height)
            + struct.pack(order + 'Q', 0))


def tiff_tags(entries, order='<', big=False):
    """A TIFF (BigTIFF with `big`) whose first directory holds `entries`, each (tag, LONG value), in that order."""
    if big:
        head = (b'II+\x00' if order == '<' else b'MM\x00+') + struct.pack(order + 'HHQQ', 8, 0, 16, len(entries))
        body = b''.join(struct.pack(order + 'HHQI', tag, 4, 1, value) + b'\x00' * 4 for tag, value in entries)
        return head + body + struct.pack(order + 'Q', 0)
    head = (b'II*\x00' if order == '<' else b'MM\x00*') + struct.pack(order + 'IH', 8, len(entries))
    return head + b''.join(struct.pack(order + 'HHII', tag, 4, 1, value) for tag, value in entries) + b'\x00' * 4


def chunk(name, payload):
    """A RIFF chunk: its four letters, its size (little-endian), its payload, and a pad byte where the size is odd."""
    return name + struct.pack('<I', len(payload)) + payload + b'\x00' * (len(payload) & 1)


def webp(*chunks):
    """RIFF, its size, WEBP, then the chunks."""
    body = b'WEBP' + b''.join(chunks)
    return b'RIFF' + struct.pack('<I', len(body)) + body


def canvas(width, height):
    """VP8X: flags and three reserved bytes, then the canvas's sides less one, 24 bits each."""
    return chunk(b'VP8X', b'\x10\x00\x00\x00' + (width - 1).to_bytes(3, 'little') + (height - 1).to_bytes(3, 'little'))


def lossless(width, height):
    """A VP8L chunk of a frame of this size (its signature and its 32 bits of sides; no pixel)."""
    return chunk(b'VP8L', b'\x2f' + struct.pack('<I', (width - 1) | (height - 1) << 14))


def lossy(width, height):
    """A VP8 chunk of a key frame of this size (its tag, start code and sides; no pixel)."""
    return chunk(b'VP8 ', b'\x50\x01\x00\x9d\x01\x2a' + struct.pack('<HH', width, height))


def frame(left, top, width, height, *inner):
    """An ANMF chunk: X and Y offsets halved, the width and height less one (24 bits each), a duration (24 bits) and
    flags (one byte), then its own chunks."""
    header = b''.join(value.to_bytes(3, 'little') for value in (left // 2, top // 2, width - 1, height - 1, 100))
    return chunk(b'ANMF', header + b'\x00' + b''.join(inner))


ALPH = chunk(b'ALPH', b'\x00' * 5)
# An animation's own chunk: a background colour and a count of loops.
ANIM = chunk(b'ANIM', b'\x00' * 6)


def bmp(width, height):
    """BM, the file's size, two reserved, the pixels' offset (54); BITMAPINFOHEADER: its size 40, the width and height
    (32 bits signed: a height below zero is drawn from the top), planes 1, 24 bits. Read through the height: 26."""
    return b'BM' + struct.pack('<IHHI', 54, 0, 0, 54) + struct.pack('<IiiHH', 40, width, height, 1, 24)


def bmp_core(width, height):
    """BM and its file header, then BITMAPCOREHEADER: its size 12, the width and height (16 bits unsigned), planes 1,
    24 bits. Read through the height: 22."""
    return b'BM' + struct.pack('<IHHI', 26, 0, 0, 26) + struct.pack('<IHHHH', 12, width, height, 1, 24)


# Each form read: its name, its builder, the bytes of its signature and how many bytes are read for its size.
FORMS = [
    ('PNG', png, 8, 24),
    ('JPEG', jpeg, 2, len(jpeg(1, 1)) - 10),
    ('JPEG progressive', lambda w, h: jpeg(w, h, 0xC2), 2, len(jpeg(1, 1)) - 10),
    ('JPEG bare', lambda w, h: jpeg(w, h, before=b''), 2, 11),
    ('GIF', gif, 6, len(gif(1, 1)) - 1),
    ('WebP VP8X', webp_extended, 12, 30),
    ('WebP VP8', webp_lossy, 12, 30),
    ('WebP VP8L', webp_lossless, 12, 25),
    ('TIFF II', tiff, 4, len(tiff(1, 1)) - 4),
    ('TIFF MM', lambda w, h: tiff(w, h, '>'), 4, len(tiff(1, 1)) - 4),
    ('TIFF II SHORT', lambda w, h: tiff(w, h, '<', (3, 3)), 4, len(tiff(1, 1)) - 6),
    ('TIFF MM SHORT', lambda w, h: tiff(w, h, '>', (3, 3)), 4, len(tiff(1, 1)) - 6),
    ('TIFF MM LONG and SHORT', lambda w, h: tiff(w, h, '>', (4, 3)), 4, len(tiff(1, 1)) - 6),
    ('BigTIFF II', bigtiff, 4, len(bigtiff(1, 1)) - 12),
    ('BigTIFF MM', lambda w, h: bigtiff(w, h, '>'), 4, len(bigtiff(1, 1)) - 12),
    ('BMP', bmp, 2, 26),
    ('BMP core', bmp_core, 2, 22),
]
# VP8 and VP8L hold each side in 14 bits, at most 16383 and 16384: their huge image is the largest they can say.
HUGE = {'WebP VP8': 16383, 'WebP VP8L': 16384}


class ImageBoundsTests(unittest.TestCase):
    def test_each_form_says_its_size(self):
        for name, build, _signature, _read in FORMS:
            with self.subTest(form=name):
                self.assertEqual(size(build(640, 480)), (640, 480))
                self.assertEqual(size(build(1, 1)), (1, 1))
                self.assertIsNone(check(build(640, 480)))

    def test_a_huge_image_is_refused_with_its_size(self):
        for name, build, _signature, _read in FORMS:
            side = HUGE.get(name, 30000)
            with self.subTest(form=name), self.assertRaises(TooLarge) as refused:
                check(build(side, side))
            self.assertEqual((refused.exception.width, refused.exception.height), (side, side))
            self.assertEqual(refused.exception.kind, kind(build(1, 1)))

    def test_the_bound_itself_passes_and_one_pixel_over_does_not(self):
        self.assertEqual(MOST_PIXELS, 64_000_000)
        for name, build, _signature, _read in FORMS:
            with self.subTest(form=name):
                self.assertIsNone(check(build(8000, 8000)))
                with self.assertRaises(TooLarge):
                    check(build(8000, 8001))
                with self.assertRaises(TooLarge):
                    check(build(8001, 8000))

    def test_a_bmp_drawn_from_the_top_has_the_height_s_absolute_value(self):
        self.assertEqual(size(bmp(640, -480)), (640, 480))
        self.assertIsNone(check(bmp(8000, -8000)))
        with self.assertRaises(TooLarge):
            check(bmp(30000, -30000))

    def test_a_gif_whose_first_image_reaches_past_its_screen_is_as_large_as_the_image(self):
        self.assertEqual(size(gif(100, 100, (50, 10, 200, 20))), (250, 100))
        with self.assertRaises(TooLarge):
            check(gif(100, 100, (0, 0, 30000, 30000)))

    def test_a_jpeg_s_segments_before_its_frame_are_stepped_over_as_libjpeg_does(self):
        # Fill bytes before a marker, bytes that are not one (with a warning, in libjpeg), an escaped FF 00 and a
        # restart marker are passed over.
        self.assertEqual(size(jpeg(64, 32, before=b'\xff\xff' + JFIF + b'junk\xff\x00\xff\xd0' + EXIF)), (64, 32))
        # A scan, the image's end or a second start before the frame: no size.
        for marker in (0xDA, 0xD9, 0xD8, 0xC8, 0x02):
            with self.subTest(marker=hex(marker)), self.assertRaises(Unreadable):
                size(jpeg(64, 32, before=JFIF + bytes([0xFF, marker]) + b'\x00\x04\x00\x00'))
        # A height of zero (one told later, by DNL) is not read.
        with self.assertRaises(Unreadable):
            size(jpeg(64, 0))

    def test_zero_and_absurd_fields_are_refused_as_unreadable(self):
        spoiled = {
            'PNG zero width': png(0, 5), 'PNG width of 2³¹': png(2 ** 31, 5),
            'PNG with another first chunk': png(5, 5).replace(b'IHDR', b'CgBI'),
            'GIF of no size': gif(0, 0),
            'GIF with no image': gif(5, 5)[:-10] + b'\x3b',
            'WebP of another chunk': webp_extended(5, 5).replace(b'VP8X', b'ALPH'),
            'VP8 not a key frame': webp_lossy(5, 5).replace(b'\x50\x01\x00', b'\x51\x01\x00'),
            'VP8 zero width': webp_lossy(0, 5),
            'VP8L without its signature': webp_lossless(5, 5).replace(b'\x2f', b'\x30', 1),
            'TIFF zero height': tiff(5, 0),
            'TIFF of RATIONAL width': tiff(5, 5, kinds=(5, 4)),
            'TIFF without ImageLength': tiff(5, 5).replace(struct.pack('<H', 257), struct.pack('<H', 258)),
            'BigTIFF of offsets of 4': bigtiff(5, 5).replace(b'II+\x00\x08', b'II+\x00\x04'),
            'BMP of width below zero': bmp(-5, 5),
            'BMP of a header of 20': bmp(5, 5).replace(struct.pack('<I', 40), struct.pack('<I', 20), 1),
            'BMP core of zero height': bmp_core(5, 0),
        }
        for name, data in spoiled.items():
            with self.subTest(name), self.assertRaises(Unreadable) as refused:
                check(data)
            self.assertIsNone(refused.exception.width)
            self.assertIsInstance(refused.exception, Refused)

    def test_a_tiff_tag_given_twice_is_refused_as_libtiff_keeps_the_first(self):
        twice = [(256, 60000), (256, 10), (257, 60000)]
        for order in ('<', '>'):
            for big in (False, True):
                with self.subTest(order=order, big=big):
                    with self.assertRaises(Unreadable):
                        check(tiff_tags(twice, order, big))
                    with self.assertRaises(Unreadable):
                        check(tiff_tags([(257, 60000), (257, 10), (256, 60000)], order, big))
                    self.assertEqual(size(tiff_tags([(254, 0), (256, 60), (257, 40)], order, big)), (60, 40))

    def test_a_webp_canvas_is_as_large_as_any_frame_inside_it(self):
        refused = {
            'VP8L past the canvas': webp(canvas(10, 10), lossless(16383, 16383)),
            'VP8 past the canvas': webp(canvas(10, 10), lossy(16383, 16383)),
            'ALPH first': webp(canvas(10, 10), ALPH, lossless(16383, 16383)),
            'an odd chunk first': webp(canvas(10, 10), chunk(b'ICCP', b'abc'), lossless(16383, 16383)),
            'an animation frame of 9000': webp(canvas(10, 10), ANIM, frame(0, 0, 9000, 9000, lossless(10, 10))),
            'an animation frame placed far': webp(canvas(10, 10), ANIM, frame(8000, 8000, 100, 100, lossless(100, 100))),
            'a frame inside an animation frame': webp(canvas(10, 10), ANIM,
                                                      frame(0, 0, 10, 10, ALPH, lossless(16383, 16383))),
            'the second animation frame': webp(canvas(10, 10), ANIM, frame(0, 0, 10, 10, lossless(10, 10)),
                                               frame(0, 0, 10, 10, lossy(16383, 16383))),
        }
        for name, data in refused.items():
            with self.subTest(name), self.assertRaises(TooLarge):
                check(data)
        honest = {
            'a still': webp(canvas(64, 32), ALPH, lossless(64, 32)),
            'an animation': webp(canvas(64, 32), ANIM, frame(0, 0, 64, 32, lossy(64, 32)),
                                 frame(2, 2, 62, 30, ALPH, lossless(62, 30))),
            'an odd chunk first': webp(canvas(64, 32), chunk(b'ICCP', b'abc'), lossless(64, 32)),
            'the canvas alone': webp(canvas(64, 32)),
            'a chunk of size 0': webp(canvas(64, 32), chunk(b'JUNK', b''), lossless(64, 32)),
            'a chunk of size 2³²-1': webp(canvas(64, 32), b'EXIF' + struct.pack('<I', 0xFFFFFFFF) + b'tail'),
            'a canvas chunk that points nowhere': webp(canvas(64, 32)).replace(struct.pack('<I', 10),
                                                                               struct.pack('<I', 0xFFFFFFFF), 1)
            + lossless(16383, 16383),
        }
        for name, data in honest.items():
            with self.subTest(name):
                self.assertEqual(size(data), (64, 32))
        # A frame that cannot be read makes the image one that cannot be; so do more chunks than are read.
        for name, data in (('a frame cut short', webp(canvas(10, 10), lossless(10, 10))[:-3]),
                           ('a lossy frame not a key frame', webp(canvas(10, 10), lossy(10, 10).replace(
                               b'\x50\x01\x00', b'\x51\x01\x00'))),
                           ('chunks of size 0 for ever', webp(canvas(10, 10)) + chunk(b'JUNK', b'') * 70000)):
            with self.subTest(name), self.assertRaises(Unreadable):
                check(data)

    def test_a_header_cut_short_at_every_length_is_refused(self):
        for name, build, signature, read in FORMS:
            data = build(640, 480)
            with self.subTest(form=name):
                self.assertEqual(size(data[:read]), (640, 480))
                for length in range(signature, read):
                    with self.assertRaises(Unreadable, msg=length):
                        check(data[:length])

    def test_bytes_of_no_format_read_pass(self):
        noise = random.Random(221)
        others = [b'', b'\x89PN', b'Hello, world.\n', b'<?xml version="1.0"?>\n<svg xmlns="http://www.w3.org/2000/svg">',
                  b'<svg width="99999" height="99999">', b'%PDF-1.7\n', b'RIFF\x00\x00\x00\x00WAVEfmt ', b'GIF8',
                  b'\x00\x00\x00\x1cftypavif', b'\x00' + bytes(noise.randrange(256) for _ in range(500))]
        for data in others:
            with self.subTest(data=data[:12]):
                self.assertIsNone(kind(data))
                self.assertIsNone(size(data))
                self.assertIsNone(check(data))

    def test_a_bytearray_is_read_as_bytes_are(self):
        self.assertEqual(size(bytearray(jpeg(7, 3))), (7, 3))
        self.assertEqual(size(bytearray(tiff(7, 3, '>'))), (7, 3))

    def test_spoiled_headers_end_quickly_with_a_size_none_or_a_refusal(self):
        noise = random.Random(9221)
        extremes = (b'\x00\x00', b'\xff\xff', b'\x00\x00\x00\x00', b'\xff\xff\xff\xff', b'\x00\x02', b'\x7f\xff\xff\xff')
        headers = [build(noise.randrange(1, 9000), noise.randrange(1, 9000)) for _name, build, _s, _r in FORMS] * 40
        headers += [webp(canvas(64, 32), ALPH, chunk(b'ICCP', b'abc'), lossless(64, 32)),
                    webp(canvas(64, 32), ANIM, frame(0, 0, 64, 32, lossy(64, 32)), frame(2, 2, 62, 30, ALPH,
                                                                                         lossless(62, 30))),
                    tiff_tags([(256, 60000), (256, 10), (257, 60000)], '>', True)] * 80
        started = time.monotonic()
        answered = 0
        for header in headers:
            for spoil in range(4):
                data = bytearray(header)
                if spoil == 0:
                    for _flip in range(noise.randrange(1, 5)):
                        data[noise.randrange(len(data))] = noise.randrange(256)
                elif spoil == 1:
                    data = data[:noise.randrange(len(data))]
                elif spoil == 2:
                    extreme = noise.choice(extremes)
                    at = noise.randrange(len(data))
                    data[at:at + len(extreme)] = extreme
                else:
                    data += bytes(noise.randrange(256) for _ in range(noise.randrange(64)))
                    data[noise.randrange(len(header))] ^= 0xFF
                for each in (bytes(data), data):
                    try:
                        found = size(each)
                        self.assertTrue(found is None or len(found) == 2 and min(found) > 0, found)
                        check(each)
                    except Refused:
                        pass
                    answered += 1
        self.assertGreater(answered, 4000)
        self.assertLess(time.monotonic() - started, 5)

    def test_endless_structures_end(self):
        started = time.monotonic()
        # A JPEG whose segments are each of length 2, for a mebibyte: ended by the count of markers.
        endless = b'\xff\xd8' + b'\xff\xfe\x00\x02' * (1 << 18)
        # Fill bytes alone, and escaped FF 00 forever.
        fill = b'\xff\xd8' + b'\xff' * (1 << 20)
        escaped = b'\xff\xd8' + b'\xff\x00' * (1 << 19)
        # A TIFF directory at its own header's place, one that points at itself and one of 65535 entries it lacks.
        own = b'II*\x00' + struct.pack('<IH', 0, 0)
        itself = b'II*\x00' + struct.pack('<IH', 8, 1) + struct.pack('<HHII', 254, 4, 1, 8) + struct.pack('<I', 8)
        lacking = b'II*\x00' + struct.pack('<IH', 8, 0xFFFF) + b'\x00' * 120
        # A BigTIFF of 2⁶⁴-1 entries, all of another tag, for a mebibyte and a half.
        many = (b'II+\x00' + struct.pack('<HHQQ', 8, 0, 16, 2 ** 64 - 1)
                + struct.pack('<HHQQ', 254, 4, 1, 0) * 70000)
        # A GIF of one comment of sub-blocks of one byte, for a mebibyte.
        comment = gif(5, 5)[:19] + b'\x21\xfe' + b'\x01\x00' * (1 << 19)
        for name, data in (('jpeg', endless), ('fill', fill), ('escaped', escaped), ('own', own),
                           ('itself', itself), ('lacking', lacking), ('many', many), ('comment', comment)):
            with self.subTest(name), self.assertRaises(Unreadable):
                check(data)
        self.assertLess(time.monotonic() - started, 5)

    def test_the_reader_loads_no_gi(self):
        code = "import sys, src.image_bounds; sys.exit('gi' in sys.modules)"
        result = subprocess.run([sys.executable, '-c', code], cwd=ROOT, capture_output=True, text=True, timeout=60)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertNotIn('gi', image_bounds.__dict__)


if __name__ == '__main__':
    unittest.main()
