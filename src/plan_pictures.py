"""A plan document saved with its diagrams as pictures (step 20, WP-399): the document, with a line that shows a picture in
place of each `mermaid` block that is drawn, and each picture in a file beside it. No widgets: the plan's window asks for the
folder and calls this on a worker.

**What is replaced** (`drawn`): a block that is drawn, from its fence to its fence, as far in as it stood. One that is not, a
faulty one or one past the bounds, which are those a version's diagrams are checked by (`agent.diagram_faults`), stays the
block it was; every other byte of the document is as it was written.

**Where it is written** (`save`): the document under its name, and its pictures as `NAME-1.svg`, `NAME-2.svg`…, in the
document's order. Nothing that exists is replaced: where one of the names is taken, a number is added to the document's until
all are free. The document is written last, and where one cannot be written those written before it are removed."""
import time
from typing import Callable, Dict, List, NamedTuple, Tuple

from gi.repository import Gio, GLib

from .agent.diagram_faults import MOST, SECONDS
from .diagrams import files
from .markdown_syntax import DiagramText, diagram_blocks

ENDING = '.md'
# How many names are tried.
NAMES = 1000


class Drawn(NamedTuple):
    """A document whose diagrams were drawn: its text, the kind of the pictures, each block drawn with its words and its
    file, and how many blocks were left."""
    text: str
    kind: str
    pictures: List[Tuple[DiagramText, str, bytes]]
    left: int

    def named(self, name: str) -> Dict[str, bytes]:
        """The files as they are called where the document is `name`, by their names, the document last."""
        lines, made, at = self.text.split('\n'), {}, 0
        kept: List[str] = []
        for number, (block, words, data) in enumerate(self.pictures, 1):
            called = f'{name}-{number}.{self.kind}'
            made[called] = data
            ending = '\r' if lines[block.start].endswith('\r') else ''
            kept += [*lines[at:block.start], f'{block.lead}{files.picture_line(words, called)}{ending}']
            at = block.end
            if at == len(lines) and at > block.start + 1 and not lines[-1]:
                at -= 1  # a fence that is not closed: the text's last line break is not the diagram's
        made[name + ENDING] = '\n'.join([*kept, *lines[at:]]).encode('utf-8', 'replace')
        return made


def drawn(text: str, kind: str, draw: Callable[[str], dict]) -> Drawn:
    """The document with its diagrams drawn as `kind` (`files.KINDS`), in light; `draw(source)` gives `diagrams/draw`'s
    answer."""
    pictures, blocks = [], diagram_blocks(text)
    until = time.monotonic() + SECONDS
    for block in blocks[:MOST]:
        if time.monotonic() > until:
            break
        result = draw(block.source)
        if 'error' not in result:
            pictures.append((block, files.label_of(result), files.made(result, kind).data))
        elif result['error']['reason'] == 'unavailable':
            break
    return Drawn(text, kind, pictures, len(blocks) - len(pictures))


def _written(folder: Gio.File, made: Dict[str, bytes]) -> bool:
    """The files written into `folder`; False, with none of them left there, where one of the names is taken."""
    done: List[Gio.File] = []
    try:
        for name, data in made.items():
            file = folder.get_child(name)
            stream = file.create(Gio.FileCreateFlags.NONE, None)
            done.append(file)
            try:
                stream.write_all(data, None)
            finally:
                stream.close(None)
    except BaseException as error:
        for file in done:
            try:
                file.delete(None)
            except GLib.Error:
                pass
        if isinstance(error, GLib.Error) and error.matches(Gio.io_error_quark(), Gio.IOErrorEnum.EXISTS):
            return False
        raise
    return True


def save(found: Drawn, folder: Gio.File, name: str) -> str:
    """Write a document and its pictures into `folder`; the document's file's name. `name` is without an ending."""
    for number in range(1, NAMES + 1):
        called = name if number == 1 else f'{name}-{number}'
        made = found.named(called)
        if not any(folder.get_child(each).query_exists(None) for each in made) and _written(folder, made):
            return called + ENDING
    raise FileExistsError(name + ENDING)


__all__ = ['Drawn', 'drawn', 'save']
