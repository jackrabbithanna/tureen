"""The named diagrams a plan document shows (step 20, WP-401): a fenced block of the language `diagram` whose one line is a
diagram's name stands for that diagram (`markdown_syntax.named_diagram`). What such a name is a source of (`read`, `read_project`), and a
document that stands alone, each such block the diagram itself (`standing`). No widgets and no store: it asks the engine, on a
worker.

**Where a name is looked for** (step 25, WP-468): in the plan of a project, among the project's diagrams alone (`read_project`); in a session's own document,
among the session's and, for a name of none of those, then the project's it is in (`read`). Those are two calls of two kinds of caller: no call on a session gives a
diagram of a project.

**Which version:** the newest, and in the text the person approved the one the approval names (`sessions/plan`'s `approval`,
`diagrams`, or a project plan's `approved`), with the number of the newest where that is a later one. A diagram the approval does not name, drawn after it, is at its
newest too, and so is a project's in the document a session's person approved, which names the session's alone. An approved one is given also where it was removed since. A name of
none, or whose diagram was removed and is not approved, is `None`."""
from typing import Any, Callable, Dict, NamedTuple, Optional

from .engine.errors import InvalidParamsError
from .markdown_syntax import named_blocks

# How many names of one document are looked up, each a call: as many as a session may have.
MOST = 50


class Shown(NamedTuple):
    """The version of a named diagram a document shows; `newer`, the number of its newest version where the document was approved
    with this one; `of_project`, that it is the project's and not the session's."""
    name: str
    version: int
    source: str
    title: str
    newer: Optional[int] = None
    of_project: bool = False


# What the names of a document are: each a version, or None where there is no such diagram.
Names = Dict[str, Optional[Shown]]


def _shown(ask: Callable[[dict], dict], name: str, version: Optional[int] = None, of_project: bool = False) -> Optional[Shown]:
    """A name's diagram as `ask` gives it, a call of the engine with the `name` and a `version`: the version, or else the newest; None for none."""
    try:
        answer = ask({'name': name} if version is None else {'name': name, 'version': version})
    except InvalidParamsError:
        return None  # no name a diagram can have
    row = answer.get('diagram')
    if row is None and version is not None:
        row = ask({'name': name}).get('diagram')
    if row is None or not row.get('source'):
        return None
    newest = next((each for each in answer.get('versions') or () if not each.get('superseded')), None)
    newer = newest['version'] if version is not None and newest is not None and newest.get('size') and newest['version'] > row['version'] else None
    return Shown(name, row['version'], row['source'], row.get('title') or '', newer, of_project)


def _names(text: Optional[str]) -> list:
    return list(dict.fromkeys(block.source for block in named_blocks(text or '')))[:MOST]


def read(engine: Any, context_id: str, text: Optional[str], approved: Optional[dict] = None, project_id: Optional[str] = None) -> Names:
    """What each name in `text`, a document of the session `context_id`, is; `approved`: the versions the approval names, for the text it is
    of; `project_id`: the project the session is in. A call of the engine for each name, and a second for one the session has no diagram of, on a worker."""
    found: Names = {}
    for name in _names(text):
        found[name] = _shown(lambda params: engine.session_diagram({'contextId': context_id, **params}), name, (approved or {}).get(name))
        if found[name] is None and project_id is not None:
            found[name] = _of_project(engine, project_id, name)
    return found


def _of_project(engine: Any, project_id: str, name: str, version: Optional[int] = None) -> Optional[Shown]:
    return _shown(lambda params: engine.get_project_diagram({'projectId': project_id, **params}), name, version, True)


def read_project(engine: Any, project_id: str, text: Optional[str], approved: Optional[dict] = None) -> Names:
    """What each name in `text`, the document of a plan of the project, is; `approved`: the versions the plan's approval names, for the text it is of. A call of the engine
    for what the project has, and one for each of those the text names, on a worker: every one of them, whatever else stands before it, since an approval names them all
    (`ProjectPlanDatabase.approve`)."""
    names = list(dict.fromkeys(block.source for block in named_blocks(text or '')))
    there = {*(approved or {}), *(each['name'] for each in engine.list_project_diagrams({'projectId': project_id})['diagrams'])} if names else set()
    return {name: _of_project(engine, project_id, name, (approved or {}).get(name)) if name in there else None for name in names}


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


__all__ = ['MOST', 'Names', 'Shown', 'read', 'read_project', 'standing']
