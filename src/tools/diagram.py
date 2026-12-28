"""`render_diagram` (step 20, WP-400): an outside MCP client has a Mermaid diagram drawn. Of a source of its own
(`registry.CLIENTS`), listed for such a client alone (`tools/list` with `clients`) and never for a chat, an agent or a
recipe: inside Tureen a diagram lives in a reply, a plan or a file, and is seen there. It writes no file and is of the `read`
class.

**What it gives,** in words a model reads: the diagram's type, its size, its title where it has one, and its text form, for a
model that cannot see the picture; a text form longer than one result is stored and cut (`types.how_to_read`). **The picture**
is a PNG by `diagrams.files.made`, stored as any image a tool makes, so that the MCP server puts it into the result
(`mcp.server.INLINE_MOST`). A client's context pays for it: its longest side is at most `LONGEST` pixels and the file at
most `MOST_BYTES`, past which it is drawn smaller, never left out. A faulty diagram is an error with its line, Mermaid's
message and Tureen's hint, as every tool says them (`agent.diagram_faults`)."""
import logging
from gettext import gettext as _
from typing import Any

from .types import READ, Tool, ToolContext, ToolResult, how_to_read, result_bytes

log = logging.getLogger(__name__)

NAME = 'render_diagram'
# The longest side of the picture in pixels, about what a model that sees looks at, and the most bytes of its file: the most
# the MCP server puts into a result (`mcp.server.INLINE_MOST`).
LONGEST = 1600
MOST_BYTES = 1024 * 1024
# How much smaller each time a picture of too many bytes is drawn, and how often at most: by then it is a hundredth.
SMALLER, TRIES = 0.7, 14
TITLE_MOST = 200
# What of a result's measure the words around a text form that is cut may take, in bytes.
AROUND = 1200

FAULTY = 'The diagram is faulty, so nothing was drawn:\n{0}\nMend source and call render_diagram again.'
NOT_DRAWN = 'The diagram could not be drawn: {0}'
NO_ANSWER = 'it took too long, or the process that draws did not answer.'
NONE_HERE = 'Diagrams cannot be drawn on this computer.'
NO_PICTURE = 'Its picture cannot be made on this computer.'
NO_TEXT = 'This type of diagram has no text form.'


def picture(found: dict, scheme: str) -> Any:
    """The PNG (`diagrams.files.File`) of a diagram drawn, within the bounds."""
    from ..diagrams import files
    from ..diagrams.raster import PNG_SCALE
    scale = min(PNG_SCALE, LONGEST / max(found['width'], found['height'], 1))
    made = files.made(found, files.PNG, scheme, scale)
    for _again in range(TRIES):
        if len(made.data) <= MOST_BYTES:
            break
        scale *= SMALLER
        made = files.made(found, files.PNG, scheme, scale)
    return made


class RenderDiagram(Tool):
    """See the module."""
    name = NAME
    description = ('Draw a Mermaid diagram, of any type Mermaid 13 has, and get it back as a PNG picture with its type, its '
                   'size and the same diagram drawn in characters. Use it to see a diagram, or to check it before you put its '
                   'source in a document. A faulty diagram is an error that names the line and what to mend. It is drawn on '
                   'the user\'s computer with nothing fetched from the web, and no file is written.')
    input_schema = {
        'type': 'object',
        'properties': {
            'source': {'type': 'string', 'minLength': 1, 'description': 'The Mermaid text, without a fence.'},
            'scheme': {'type': 'string', 'enum': ['light', 'dark'],
                       'description': 'The colours, with a background of their own. Default: light.'},
        },
        'required': ['source'],
        'additionalProperties': False,
    }
    kind = 'image'
    read_only = True
    as_written = True  # `{{…}}` is a shape of Mermaid's

    def __init__(self) -> None:
        self.title = _('Render Diagram')

    def risk(self, args, ctx):
        return READ

    def run(self, args, ctx: ToolContext, cancel) -> ToolResult:
        from ..agent import diagram_faults
        draw, scheme = ctx.draw_diagram, args.get('scheme', 'light')
        if draw is None or ctx.store_artifact is None:
            return ToolResult(error=NONE_HERE)
        found = diagram_faults.drawn(args['source'], lambda source: draw(source, scheme), cancel)
        if found is None:
            return ToolResult(error=NOT_DRAWN.format(NO_ANSWER))
        error = found.get('error')
        if error is not None:
            if error['reason'] == 'unavailable':
                return ToolResult(error=NONE_HERE)
            return ToolResult(error=(NOT_DRAWN if error['reason'] == 'failed' else FAULTY).format(
                diagram_faults.fault(error)))
        return self._made(found, scheme, ctx)

    @staticmethod
    def _made(found: dict, scheme: str, ctx: ToolContext) -> ToolResult:
        from ..diagrams.files import type_word
        assert ctx.store_artifact is not None
        title = ' '.join(found.get('title', '').split())
        if len(title) > TITLE_MOST:
            title = title[:TITLE_MOST - 1].rstrip() + '…'
        words = [f'A Mermaid diagram of the type {type_word(found)}, {found["width"]:g} by {found["height"]:g} pixels'
                 + (f', titled "{title}".' if title else '.')]
        handle = None
        try:
            made = picture(found, scheme)
            handle = ctx.store_artifact('image', data=made.data, media_type='image/png')
            words.append(f'Its picture is {handle}, a PNG of {made.width} by {made.height} pixels.')
        except Exception:  # librsvg is missing, or could not draw it: the words are given all the same
            log.warning('A diagram could not be made a picture', exc_info=True)
            words.append(NO_PICTURE)
        text = found.get('text')
        if not text:
            return ToolResult(artifact=handle, summary=' '.join([*words, NO_TEXT]))
        return ToolResult(artifact=handle, summary=' '.join(words) + '\n\n' + _shown(text, ctx))


def _shown(text: str, ctx: ToolContext) -> str:
    """The text form, whole where one result has room for it; else its first lines, the whole stored."""
    from .tureen import page_cut
    room = max(result_bytes(ctx) - AROUND, AROUND)
    if len(text.encode('utf-8')) <= room or ctx.store_artifact is None:
        return f'Drawn in characters:\n{text}'
    handle = ctx.store_artifact('text', text=text)
    cut = page_cut(text, len(text), room)
    return (f'Drawn in characters, its first {len(cut)} of {len(text)} characters:\n{cut}\n'
            f'… (cut here; the whole is {handle}) {how_to_read(handle, ctx, offset=len(cut))}')


def client_tools() -> list:
    """The tools for outside MCP clients alone, to register under `registry.CLIENTS`."""
    return [RenderDiagram()]


__all__ = ['FAULTY', 'LONGEST', 'MOST_BYTES', 'NAME', 'NONE_HERE', 'NOT_DRAWN', 'NO_PICTURE', 'NO_TEXT', 'RenderDiagram',
           'client_tools', 'picture']
