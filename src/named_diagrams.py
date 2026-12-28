"""The named diagrams a plan document shows (step 20, WP-401): a fenced block of the language `diagram` whose one line is a
diagram's name stands for that diagram (`markdown_syntax.named_diagram`). What such a name is a source of (`read`), and a
document that stands alone, each such block the diagram itself (`standing`). No widgets and no store: it asks the engine, on a
worker.

**Which version:** the newest, and in the text the person approved the one the approval names (`sessions/plan`'s `approval`,
`diagrams`), with the number of the newest where that is a later one. A diagram the approval does not name, drawn after it, is at its
newest too. A name the session does not have, or whose diagram was removed, is `None`."""
from typing import Any, Dict, NamedTuple, Optional

from .engine.errors import InvalidParamsError
from .markdown_syntax import named_blocks

# How many names of one document are looked up, each a call: as many as a session may have.
MOST = 50


class Shown(NamedTuple):
    """The version of a named diagram a document shows; `newer`, the number of its newest version where the document was approved
    with this one."""
    name: str
    version: int
    source: str
    title: str
    newer: Optional[int] = None


# What the names of a document are: each a version, or None where the session has no such diagram.
Names = Dict[str, Optional[Shown]]


def read(engine: Any, context_id: str, text: Optional[str], approved: Optional[dict] = None) -> Names:
    """What each name in `text` is of the session `context_id`; `approved`: the versions the approval names, for the text it is
    of. A call of the engine for each name, on a worker."""
    found: Names = {}
    for name in list(dict.fromkeys(block.source for block in named_blocks(text or '')))[:MOST]:
        version = (approved or {}).get(name)
        params = {'contextId': context_id, 'name': name}
        try:
            answer = engine.session_diagram(params if version is None else {**params, 'version': version})
        except InvalidParamsError:
            found[name] = None  # no name a diagram can have
            continue
        row = answer.get('diagram')
        if row is None and version is not None:
            row = engine.session_diagram(params).get('diagram')
        if row is None or not row.get('source'):
            found[name] = None
            continue
        newest = next((each for each in answer.get('versions') or () if not each.get('superseded')), None)
        newer = newest['version'] if version is not None and newest is not None and newest.get('size') \
            and newest['version'] > row['version'] else None
        found[name] = Shown(name, row['version'], row['source'], row.get('title') or '', newer)
    return found


def standing(text: str, names: Names) -> str:
    """The document with each block that names a diagram as that diagram's own `mermaid` block, as far in as it stood; one whose
    name is of none stays as it is."""
    lines, kept, at = text.split('\n'), [], 0
    for block in named_blocks(text):
        shown = names.get(block.source)
        if shown is None:
            continue
        ending = '\r' if lines[block.start].endswith('\r') else ''
        fence = '```'
        while fence in shown.source:
            fence += '`'
        kept += lines[at:block.start]
        kept += [f'{block.lead}{line}{ending}' for line in (f'{fence}mermaid', *shown.source.strip('\n').split('\n'), fence)]
        at = block.end
        if at == len(lines) and at > block.start + 1 and not lines[-1]:
            at -= 1  # a fence that is not closed: the text's last line break is not the block's
    return '\n'.join([*kept, *lines[at:]])


__all__ = ['MOST', 'Names', 'Shown', 'read', 'standing']
