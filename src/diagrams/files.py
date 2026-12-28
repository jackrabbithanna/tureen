"""A diagram as a file (step 20, WP-399): an SVG that stands alone, or a PNG at twice the size (`made`), for the agent's tool
(`tools.os_write.ExportDiagram`), for Save As… and for a plan saved with its pictures; and the line of Markdown that shows
one (`picture_line`). No widgets.

**The SVG** is the renderer's, for the scheme, with what a viewer needs that has only the file: its size in pixels, since
Mermaid's is as wide as the page, and where it stands in an `<img>` nothing else says it; a rectangle of the scheme's window
colour behind everything, so that a light diagram is read on a dark page (a `background` in the root's style does the same
in a browser, but librsvg draws none); and other fonts to take where Adwaita Sans is not. The rectangle comes after the title
and the description, which a reader of the screen looks for first."""
from gettext import gettext as _
import re
from typing import NamedTuple
from urllib.parse import quote

from . import raster, settings

SVG, PNG = 'svg', 'png'
KINDS = (SVG, PNG)
FONTS = 'Adwaita Sans, Inter, sans-serif'

_ROOT = re.compile(r'(<svg\b[^>]*>)((?:<title[^>]*>[^<]*</title>)?(?:<desc[^>]*>[^<]*</desc>)?)')
_VIEW = re.compile(r'\sviewBox="([^"]*)"')
# What Markdown would read as syntax in the words of a picture.
_SYNTAX = re.compile(r'([\\`*_\[\]<>&~$|])')


class File(NamedTuple):
    """A diagram's file, and its size in pixels."""
    data: bytes
    width: int
    height: int


def _alone(svg: str, background: str) -> File:
    root = _ROOT.match(svg)
    view = _VIEW.search(root[1]) if root is not None else None
    if root is None or view is None:
        raise ValueError('The diagram has no size')
    x, y, width, height = view[1].split()
    opened = re.sub(r'\s(?:width|height|style|font-family)="[^"]*"', '', root[1])
    opened = f'{opened[:-1]} width="{width}" height="{height}" font-family="{FONTS}">'
    behind = f'<rect x="{x}" y="{y}" width="{width}" height="{height}" fill="{background}"/>'
    return File((opened + root[2] + behind + svg[root.end():]).encode('utf-8'), round(float(width)), round(float(height)))


def made(result: dict, kind: str, scheme: str = settings.LIGHT, scale: float = raster.PNG_SCALE) -> File:
    """The file of a diagram drawn for `scheme` (`diagrams/draw`'s answer), of one of `KINDS`, a PNG at `scale` times the
    diagram's size. `raster.Unavailable` for a PNG without librsvg."""
    background = settings.COLOURS[scheme]['background']
    if kind == SVG:
        return _alone(result['svg'], background)
    data = raster.png(result['svg'], result['width'], result['height'], background, scale)
    width, height = (int.from_bytes(data[at:at + 4], 'big') for at in (16, 20))  # its first chunk's
    return File(data, width, height)


def type_word(result: dict) -> str:
    """The word for a diagram's type, of Mermaid's name of it (`flowchart` of `flowchart-v2`)."""
    return re.sub(r'(?:-v\d+|Diagram)$', '', result['type'])


def label_of(result: dict) -> str:
    """What a diagram is called where it is not seen: its title, else the word for one with its type."""
    return result.get('title') or _('Diagram ({0})').format(type_word(result))


# The most characters of a title that stand for a picture.
MOST_WORDS = 200


def picture_line(words: str, name: str) -> str:
    """The line of Markdown that shows the file `name`, beside the document, with `words`, their first `MOST_WORDS` characters,
    in place of the picture for those who do not see it."""
    words = ' '.join(words.split())
    if len(words) > MOST_WORDS:
        words = words[:MOST_WORDS - 1].rstrip() + '…'
    said = _SYNTAX.sub(r'\\\1', words)
    return f'![{said}]({quote(name)})'


__all__ = ['File', 'KINDS', 'PNG', 'SVG', 'label_of', 'made', 'picture_line', 'type_word']
