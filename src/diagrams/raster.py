"""A diagram's SVG as pixels, by librsvg and cairo: for the window's picture of it (`pixels`), for the part of it in view at
full size (`part`) and for a PNG file (`png`).
No widgets, so that the daemon and the command may use it too; it loads nothing else of this package's.

It is given Mermaid's own SVG alone, never one a model or a site wrote. The SVG is read as data, with no address of its
own: librsvg then fetches nothing that it names."""
import io
import math
from typing import Any, Optional, Tuple

# The light window's colour (`settings.COLOURS`), which a file is drawn on.
LIGHT_WINDOW = '#fafafb'
# A PNG is drawn at twice the diagram's size.
PNG_SCALE = 2.0
# The most pixels a file has, four bytes each while it is drawn, and the longest side: cairo's own is 32,767.
PNG_PIXELS = 32_000_000
LONGEST_SIDE = 16_384
# The longest side a diagram has at the scale a part of it is drawn at: cairo counts to 8,388,608 pixels, and past that a
# far shape would come up in the wrong place.
FURTHEST = 8_000_000


class Unavailable(Exception):
    """librsvg or cairo is not on this installation."""


def fitted(width: float, height: float, scale: float, most: int) -> float:
    """The scale a diagram is drawn at: `scale`, or less where it would have more than `most` pixels or too long a side."""
    return min(scale, LONGEST_SIDE / max(width, height), math.sqrt(most / (width * height)))


def _drawn(svg: str, across: Tuple[float, float], down: Tuple[float, float], wide: int, high: int,
           background: Optional[str]) -> Any:
    """A surface of `wide` by `high` pixels with the whole SVG drawn at a place and a length `across` and `down`, which may
    reach past the surface."""
    try:
        import cairo
        import gi
        gi.require_version('Rsvg', '2.0')
        from gi.repository import Rsvg
    except (ImportError, ValueError) as error:
        raise Unavailable(str(error)) from error
    if not (across[1] > 0 and down[1] > 0):
        raise ValueError('The diagram has no size')
    handle = Rsvg.Handle.new_from_data(svg.encode('utf-8'))
    viewport = Rsvg.Rectangle()
    (viewport.x, viewport.width), (viewport.y, viewport.height) = across, down
    surface = cairo.ImageSurface(cairo.FORMAT_ARGB32, wide, high)
    context = cairo.Context(surface)
    if background is not None:
        context.set_source_rgb(*(int(background[at:at + 2], 16) / 255 for at in (1, 3, 5)))
        context.paint()
    handle.render_document(context, viewport)
    surface.flush()
    return surface


def pixels(svg: str, width: float, height: float, scale: float, most: int, background: Optional[str] = None) -> Any:
    """The SVG, whose natural size is `width` by `height`, drawn at `scale` (`fitted`) as a cairo surface, transparent or on
    `background` (`#rrggbb`). `Unavailable` without librsvg; another exception for what it cannot draw."""
    if width > 0 and height > 0:
        scale = fitted(width, height, scale, most)
    return _drawn(svg, (0, width * scale), (0, height * scale), max(1, math.ceil(width * scale)),
                  max(1, math.ceil(height * scale)), background)


def part(svg: str, width: float, height: float, scale: float, x: int, y: int, wide: int, high: int,
         background: Optional[str] = None) -> Any:
    """Of the SVG drawn at `scale`, the `wide` by `high` pixels from `x` and `y`: no more than those is ever a surface."""
    return _drawn(svg, (-x, width * scale), (-y, height * scale), wide, high, background)


def png(svg: str, width: float, height: float, scale: float = PNG_SCALE, background: Optional[str] = LIGHT_WINDOW) -> bytes:
    """A PNG file of the SVG, whose natural size is `width` by `height`."""
    file = io.BytesIO()
    pixels(svg, width, height, scale, PNG_PIXELS, background).write_to_png(file)
    return file.getvalue()
