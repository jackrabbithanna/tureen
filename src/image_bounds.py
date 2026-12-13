"""The bound on an image's pixels: the width and height an image file declares, read from its first bytes before
anything decodes it, so that a small file that declares a huge picture is refused as one that cannot be read
(`image_files.texture`, the one decoding of a file's image). Tureen's own reader of the headers, as no decoder of the
runtime tells a size without decoding the whole image first. Headless, no `gi`.

The formats read: PNG, JPEG, GIF, WebP, TIFF (BigTIFF too) and BMP. Bytes of none of these are not this module's to
judge (`size` is None and `check` passes): a decoder takes them, bounded by the bytes alone. Bytes that are one of
these by their signature but whose size cannot be read (cut short, a marker missing, a zero or absurd field) are
refused, `Unreadable`, as a decoder would refuse them after reading more.

Nothing here decompresses, recurses or allocates by a declared size: every loop is bounded, by the data's length and
by a count of its own."""
import re
import struct
from typing import Iterator, List, Optional, Tuple, Union

# The most pixels, width times height, an image may declare to be decoded.
MOST_PIXELS = 64_000_000
# The most markers a JPEG is read through before its frame, the most blocks and sub-blocks a GIF is read through
# before its first image, and the most chunks of a WebP read: far more than any real file holds, so that the reading
# ends quickly whatever the bytes.
MOST_STEPS = 65536
# The most entries of a TIFF directory read (a classic directory's count cannot exceed it; a BigTIFF's can).
MOST_ENTRIES = 65535

Data = Union[bytes, bytearray]

PNG = b'\x89PNG\r\n\x1a\n'
JPEG = b'\xff\xd8'
GIFS = (b'GIF87a', b'GIF89a')
TIFFS = {b'II*\x00': ('<', False), b'MM\x00*': ('>', False), b'II+\x00': ('<', True), b'MM\x00+': ('>', True)}
BMP = b'BM'
# A JPEG's frame markers, SOF0 to SOF15 but DHT (C4), JPG (C8) and DAC (CC), which carry the frame's size.
JPEG_FRAMES = frozenset(range(0xC0, 0xD0)) - {0xC4, 0xC8, 0xCC}
# The markers with a length that come before the frame and are stepped over: DHT, DAC, DQT, DNL, DRI, APPn, COM.
JPEG_SKIPPED = frozenset({0xC4, 0xCC, 0xDB, 0xDC, 0xDD, 0xFE, *range(0xE0, 0xF0)})
# A run of a JPEG's 0xFF bytes: the one before a marker and the fill bytes before it.
FILL = re.compile(rb'\xff+')
# The markers with no length that libjpeg passes over: TEM and RST0 to RST7.
JPEG_ALONE = frozenset({0x01, *range(0xD0, 0xD8)})
# The sizes of a BMP's information header, beside the core one of 12 bytes: OS/2's, BITMAPINFOHEADER and its V2 to V5.
BMP_INFO = frozenset({16, 40, 52, 56, 64, 108, 124})


class Refused(ValueError):
    """An image refused before it is decoded: its `kind` ('PNG', 'JPEG', ...) and the `width` and `height` it
    declares, None where they could not be read."""

    def __init__(self, kind: str, width: Optional[int] = None, height: Optional[int] = None):
        self.kind, self.width, self.height = kind, width, height
        super().__init__(f'{kind} image of {width} × {height} pixels, more than {MOST_PIXELS}' if width is not None
                         else f'{kind} image whose size cannot be read')


class TooLarge(Refused):
    """An image that declares more than `MOST_PIXELS` pixels."""


class Unreadable(Refused):
    """An image of a known format by its signature whose size cannot be read from its header."""


class _Short(Exception):
    """A read past the data's end, or a field the header may not hold: the size cannot be read."""


def _field(data: Data, at: int, form: str) -> int:
    """The number of struct `form` at `at` in `data`; `_Short` when it lies past the data's end."""
    if at < 0 or at + struct.calcsize(form) > len(data):
        raise _Short()
    return struct.unpack_from(form, data, at)[0]


def _positive(*values: int) -> Tuple[int, ...]:
    """The values, each above zero, else `_Short`."""
    if any(value <= 0 for value in values):
        raise _Short()
    return values


def _png(data: Data) -> Tuple[int, ...]:
    """IHDR, the first chunk: its length (13), its type, then the width and height, big-endian, each 1 to 2³¹-1."""
    if _field(data, 8, '>I') != 13 or bytes(data[12:16]) != b'IHDR':
        raise _Short()
    width, height = _field(data, 16, '>I'), _field(data, 20, '>I')
    if width >= 2 ** 31 or height >= 2 ** 31:
        raise _Short()
    return _positive(width, height)


def _jpeg(data: Data) -> Tuple[int, ...]:
    """The first frame marker's height and width, the markers read as libjpeg reads them, forward only: bytes up to
    the next 0xFF passed over, 0xFF fill bytes too, and 0xFF 0x00 passed over as data; a marker with a length stepped
    over by it (two at least); TEM and RST passed. A scan, the image's end, a second start or a marker libjpeg does
    not take before the frame, or no frame in the data, is a size that cannot be read; so are more than
    `MOST_STEPS` markers. A frame of zero height (one told later, by DNL) is not read either, as libjpeg reads none."""
    at = 2
    for _step in range(MOST_STEPS):
        at = data.find(b'\xff', at)
        if at < 0:
            raise _Short()
        fill = FILL.match(data, at)
        at = fill.end() if fill else at + 1
        if at >= len(data):
            raise _Short()
        marker = data[at]
        at += 1
        if marker == 0x00 or marker in JPEG_ALONE:
            continue
        if marker in JPEG_FRAMES:
            _length, _precision = _field(data, at, '>H'), _field(data, at + 2, 'B')
            height, width = _field(data, at + 3, '>H'), _field(data, at + 5, '>H')
            return _positive(width, height)
        if marker not in JPEG_SKIPPED:
            raise _Short()
        length = _field(data, at, '>H')
        if length < 2:
            raise _Short()
        at += length
    raise _Short()


def _gif(data: Data) -> Tuple[int, ...]:
    """The logical screen's width and height, or the first image's extent where it reaches further, as a decoder
    grows the screen to it: the global colour table stepped over, then extensions, each a label and sub-blocks of a
    length byte each, up to the first image descriptor (left, top, width, height). No image before the data's end,
    the trailer or another block, or more than `MOST_STEPS` blocks and sub-blocks, is a size that cannot be read."""
    width, height = _field(data, 6, '<H'), _field(data, 8, '<H')
    packed = _field(data, 10, 'B')
    at = 13 + (3 * 2 ** ((packed & 0x07) + 1) if packed & 0x80 else 0)
    steps = 0
    while steps < MOST_STEPS:
        block = _field(data, at, 'B')
        if block == 0x2C:
            left, top = _field(data, at + 1, '<H'), _field(data, at + 3, '<H')
            across, down = _field(data, at + 5, '<H'), _field(data, at + 7, '<H')
            return _positive(max(width, left + across), max(height, top + down))
        if block != 0x21:
            raise _Short()
        at += 2  # the introducer and the extension's label
        while steps < MOST_STEPS:
            steps += 1
            length = _field(data, at, 'B')
            at += 1 + length
            if not length:
                break
    raise _Short()


def _u24(data: Data, at: int) -> int:
    """A 24-bit little-endian number at `at`."""
    return _field(data, at, '<H') | _field(data, at + 2, 'B') << 16


def _frame(data: Data, chunk: bytes, at: int) -> Tuple[int, ...]:
    """The width and height of a WebP bitstream whose payload begins at `at`: VP8's key frame (the frame tag, the
    start code 9D 01 2A, then each side in 14 bits) or VP8L's (the signature 0x2F, then each side less one in 14
    bits). A frame that is not a key frame, or a start code or signature missing, cannot be read."""
    if chunk == b'VP8 ':
        if _field(data, at, 'B') & 0x01 or bytes(data[at + 3:at + 6]) != b'\x9d\x01\x2a':
            raise _Short()
        return _positive(_field(data, at + 6, '<H') & 0x3FFF, _field(data, at + 8, '<H') & 0x3FFF)
    if _field(data, at, 'B') != 0x2F:
        raise _Short()
    bits = _field(data, at + 1, '<I')
    return (bits & 0x3FFF) + 1, (bits >> 14 & 0x3FFF) + 1


FRAMES = (b'VP8 ', b'VP8L')


def _chunks(data: Data, at: int, end: int, steps: List[int]) -> Iterator[Tuple[bytes, int, int]]:
    """The chunks from `at` to `end` (or the data's end): each its four letters and where its payload begins and
    ends, a payload of odd size followed by a pad byte; ended quietly where a chunk's header runs past the end. More
    than `MOST_STEPS` chunks in all, counted in `steps`, cannot be read."""
    end = min(end, len(data))
    while at + 8 <= end:
        steps[0] += 1
        if steps[0] > MOST_STEPS:
            raise _Short()
        length = _field(data, at + 4, '<I')
        yield bytes(data[at:at + 4]), at + 8, at + 8 + length
        at += 8 + length + (length & 1)


def _webp(data: Data) -> Tuple[int, ...]:
    """The first chunk after RIFF's header: a simple image's VP8 or VP8L frame (`_frame`), or VP8X's canvas (each
    side less one, 24 bits) and then every chunk at the top level, as the frame inside may not match the canvas and a
    decoder may decode it before it compares: a VP8 or VP8L chunk's own size, and an animation frame's (ANMF: its X
    and Y offsets, 24 bits each, times two, at 0 and 3, its width and height less one, 24 bits each, at 6 and 9) with
    its offsets added, and so the first VP8 or VP8L among its own chunks (from 16; an ALPH may come first). Each side
    is the largest of the canvas and all of these; a frame that cannot be read makes the image one that cannot be.
    Another first chunk cannot be read."""
    chunk = bytes(data[12:16])
    if chunk in FRAMES:
        return _frame(data, chunk, 20)
    if chunk != b'VP8X':
        raise _Short()
    across, down = _u24(data, 24) + 1, _u24(data, 27) + 1
    steps = [0]
    length = _field(data, 16, '<I')
    for name, start, stop in _chunks(data, 20 + length + (length & 1), len(data), steps):
        if name in FRAMES:
            wide, high = _frame(data, name, start)
            across, down = max(across, wide), max(down, high)
        elif name == b'ANMF':
            left, top = _u24(data, start) * 2, _u24(data, start + 3) * 2
            wide, high = _u24(data, start + 6) + 1, _u24(data, start + 9) + 1
            across, down = max(across, left + wide), max(down, top + high)
            inner = next(((inner, at) for inner, at, _stop in _chunks(data, start + 16, stop, steps)
                          if inner in FRAMES), None)
            if inner is not None:
                wide, high = _frame(data, *inner)
                across, down = max(across, left + wide), max(down, top + high)
    return across, down


def _tiff(data: Data, order: str, big: bool) -> Tuple[int, ...]:
    """The first directory's ImageWidth (256) and ImageLength (257), SHORT, LONG or (BigTIFF) LONG8, each held in its
    entry: a classic directory a count of 16 bits and entries of 12 bytes, a BigTIFF's (its offsets' size 8, then 0)
    a count of 64 bits and entries of 20. Only the first directory is read, by offset inside the data, its entries
    until both are found, at most `MOST_ENTRIES`; a value held elsewhere, a type of another kind, a tag missing or one
    of the two given again before both are found (libtiff keeps the first, a later one would pass a large image as a
    small one) cannot be read."""
    if big:
        if _field(data, 4, order + 'H') != 8 or _field(data, 6, order + 'H') != 0:
            raise _Short()
        directory, count_form, entry_size, value_form = _field(data, 8, order + 'Q'), 'Q', 20, 'Q'
    else:
        directory, count_form, entry_size, value_form = _field(data, 4, order + 'I'), 'H', 12, 'I'
    value_size = struct.calcsize(value_form)
    sizes = {3: 'H', 4: 'I', **({16: 'Q'} if big else {})}
    count = min(_field(data, directory, order + count_form), MOST_ENTRIES)
    first = directory + struct.calcsize(count_form)
    found = {}
    for index in range(count):
        entry = first + index * entry_size
        tag = _field(data, entry, order + 'H')
        if tag not in (256, 257):
            continue
        kind = _field(data, entry + 2, order + 'H')
        many = _field(data, entry + 4, order + value_form)
        if tag in found or kind not in sizes or not 1 <= many <= value_size // struct.calcsize(sizes[kind]):
            raise _Short()  # a tag given twice too: libtiff keeps the first, so neither can be trusted
        found[tag] = _field(data, entry + 4 + value_size, order + sizes[kind])
        if len(found) == 2:
            return _positive(found[256], found[257])
    raise _Short()


def _bmp(data: Data) -> Tuple[int, ...]:
    """The DIB header after the file's header of 14 bytes: its size, then the width and height, 16 bits unsigned in
    the core header (12 bytes) and 32 bits signed in the information headers; a height below zero is a picture drawn
    from the top, its size the same. A width below one or a header of another size cannot be read."""
    header = _field(data, 14, '<I')
    if header == 12:
        return _positive(_field(data, 18, '<H'), _field(data, 20, '<H'))
    if header not in BMP_INFO:
        raise _Short()
    return _positive(_field(data, 18, '<i'), abs(_field(data, 22, '<i')))


def kind(data: Data) -> Optional[str]:
    """The format `data` is by its signature, among those read here ('PNG', 'JPEG', 'GIF', 'WebP', 'TIFF', 'BMP'),
    or None."""
    head = bytes(data[:16])
    if head.startswith(PNG):
        return 'PNG'
    if head.startswith(JPEG):
        return 'JPEG'
    if head.startswith(GIFS):
        return 'GIF'
    if head.startswith(b'RIFF') and head[8:12] == b'WEBP':
        return 'WebP'
    if head[:4] in TIFFS:
        return 'TIFF'
    if head.startswith(BMP):
        return 'BMP'
    return None


def size(data: Data) -> Optional[Tuple[int, int]]:
    """The width and height `data` declares, read from its header; None for bytes of no format read here. Raises
    `Unreadable` for bytes of one of them whose size cannot be read; never anything else."""
    found = kind(data)
    if found is None:
        return None
    try:
        if found == 'TIFF':
            width, height = _tiff(data, *TIFFS[bytes(data[:4])])
        else:
            width, height = {'PNG': _png, 'JPEG': _jpeg, 'GIF': _gif, 'WebP': _webp, 'BMP': _bmp}[found](data)
    except _Short:
        raise Unreadable(found) from None
    return width, height


def check(data: Data) -> None:
    """Nothing for bytes of a format not read here or that declare at most `MOST_PIXELS` pixels; raises `TooLarge`
    for more, with the width and height, and `Unreadable` for a known format whose size cannot be read."""
    declared = size(data)
    if declared is not None and declared[0] * declared[1] > MOST_PIXELS:
        raise TooLarge(kind(data) or '', *declared)


__all__ = ['MOST_PIXELS', 'Refused', 'TooLarge', 'Unreadable', 'check', 'kind', 'size']
