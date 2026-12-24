"""Handles in a tool call's arguments: what a model writes to name an artifact of its session, replaced before the tool
runs. Nothing here reaches a store: the caller hands in a lookup.

A handle is `<kind>#<n>` (`text#1`, `image#2`, `decision#3`, `passages#4`), the `name` of a row in `artifacts`,
numbered for its kind within its session. It is written two ways:

- **In text,** `{{text#1}}` anywhere inside a string, spaces inside the braces allowed: replaced by the artifact's text
  (`text_of`). A path after the handle, `{{decision#3.answers.age_fit.answer}}` or `{{passages#4.hits[0].text}}`, is
  followed into the artifact's JSON and replaced by what it reaches: a string as it is, anything else as compact
  JSON. What is put in is not read again for handles. Braces that do not hold a handle (`{{ name }}`, `{{x#y}}`) are
  left as they are.
- **As a value,** `{"ref": "image#2"}`, an object with that one member: replaced by the artifact as a tool takes one
  (`ref_value`), `{"ref", "artifactId", "url", "mediaType", "size"}`. Its bytes are not in it: a tool reads them with
  `ToolContext.read_artifact(artifactId)`. An object whose `ref` is no handle is left as it is.

A handle the lookup does not find, a path that leads nowhere, an artifact that is not text put into text, and one
whose bytes cannot be read raise `HandleError`, in words a model reads (English, not translated).
"""
import json
import re
from dataclasses import dataclass
from typing import Any, Callable, Optional

from ..artifact_ids import artifact_url

HANDLE = re.compile(r'[a-z]+#[0-9]+')
# A path into an artifact: `.name` (a member, or an item by its number) and `[n]` (an item), any number of them.
_STEP = r'(?:\.[^\s.\[\]{}]+|\[[0-9]+\])'
IN_TEXT = re.compile(r'\{\{\s*([a-z]+#[0-9]+)(' + _STEP + r'*)\s*\}\}')
_STEPS = re.compile(r'\.([^\s.\[\]{}]+)|\[([0-9]+)\]')
# A whole path, as a tool takes one apart from a handle (`read_result`'s `path`): its steps and nothing else.
PATH = re.compile(_STEP + '+')


class HandleError(ValueError):
    """A handle in the arguments that cannot be put in: the words a model reads."""


@dataclass(frozen=True)
class Artifact:
    """What a lookup finds for a handle: the artifact's id, media type and size, and `read`, a function of none
    giving its bytes (called only when the text is wanted; it may raise)."""
    handle: str
    artifact_id: str
    media_type: str
    size: int
    read: Callable[[], bytes]


Lookup = Callable[[str], Optional[Artifact]]


def _media(artifact: Artifact) -> str:
    return artifact.media_type.split(';')[0].strip().lower()


def _found(handle: str, lookup: Lookup) -> Artifact:
    found = lookup(handle)
    if found is None:
        raise HandleError(f'There is no artifact {handle} in this session. Use a handle that a tool result in this '
                          'session gave.')
    return found


def _bytes(artifact: Artifact) -> bytes:
    try:
        return artifact.read()
    except Exception:
        raise HandleError(f'The artifact {artifact.handle} cannot be read.') from None


def _compact(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, separators=(',', ':'))


def _passages(hits: Any) -> Optional[str]:
    """Hits joined as a chat's search puts them before a turn (`knowledge.passage`); None when they are not hits."""
    if not isinstance(hits, list) or not all(isinstance(hit, dict) and isinstance(hit.get('title'), str)
                                             and isinstance(hit.get('text'), str) for hit in hits):
        return None
    from ..knowledge import passage  # late: the rules of a search, not needed to resolve any other handle
    return '\n\n'.join(passage(number, hit) for number, hit in enumerate(hits, 1))


def _value(artifact: Artifact, path: str) -> Any:
    """The JSON the artifact holds, for a path to be followed into: an `application/json` artifact's, or a text
    artifact's whose text is JSON."""
    media = _media(artifact)
    if media != 'application/json' and not media.startswith('text/'):
        raise HandleError(f'{artifact.handle} is {media}, not structured data, so the path {path} cannot be '
                          'followed into it.')
    try:
        return json.loads(_bytes(artifact).decode('utf-8'))
    except (UnicodeDecodeError, ValueError):
        raise HandleError(f'{artifact.handle} holds plain text, not structured data, so the path {path} cannot be '
                          'followed into it.') from None


def follow(value: Any, path: str, handle: str = '') -> Any:
    """What `path` (`.answers.age_fit.answer`, `.hits[0].text`) reaches in a JSON value: a member by its name, an item
    by its number. `HandleError` when it leads nowhere."""
    reached = ''
    for match in _STEPS.finditer(path):
        name, number = match.group(1), match.group(2)
        if isinstance(value, dict) and name is not None and name in value:
            value = value[name]
        elif isinstance(value, list) and (number or (name or '')).isdigit() and int(number or name) < len(value):
            value = value[int(number or name)]
        else:
            raise HandleError(f'The path {path} leads nowhere in {handle}: there is no {match.group(0)} in '
                              f'{handle}{reached}.')
        reached += match.group(0)
    return value


def value_at(artifact: Artifact, path: str) -> Any:
    """What `path` (`hits[3]`, `.hits[3].text`; a first member's dot may be left out) reaches in the JSON the artifact
    holds. `HandleError` for a path that is not one, an artifact that holds no JSON, or a path that leads nowhere."""
    path = path.strip()
    written = path if path[:1] in ('.', '[') else '.' + path
    if not PATH.fullmatch(written):
        raise HandleError(f'{path} is not a path: write one as hits[3], hits[3].text or title.')
    return follow(_value(artifact, path), written, artifact.handle)


def text_of(artifact: Artifact, path: str = '') -> str:
    """The artifact as text, as `{{handle}}` puts it in: a text artifact's text; a decision's answers, and any other
    structured data, as compact JSON; passages joined as a chat's search joins them. With `path`, what the path
    reaches inside it."""
    handle = artifact.handle
    if path:
        reached = follow(_value(artifact, path), path, handle)
        return reached if isinstance(reached, str) else _compact(reached)
    media = _media(artifact)
    if media.startswith('text/'):
        return _bytes(artifact).decode('utf-8', errors='replace')
    if media != 'application/json':
        raise HandleError(f'{handle} is {media}, not text, so it cannot be put into text. Pass it as '
                          f'{{"ref": "{handle}"}} where the tool takes one.')
    try:
        value = json.loads(_bytes(artifact).decode('utf-8'))
    except (UnicodeDecodeError, ValueError):
        raise HandleError(f'The artifact {handle} cannot be read.') from None
    kind = handle.split('#', 1)[0]
    if kind == 'decision' and isinstance(value, dict) and 'answers' in value:
        value = value['answers']
    if kind == 'passages' and isinstance(value, dict):
        joined = _passages(value.get('hits'))
        if joined is not None:
            return joined
    return value if isinstance(value, str) else _compact(value)


def ref_value(artifact: Artifact) -> dict:
    """The artifact as a tool takes one in place of `{"ref": handle}`: its handle, id, URL, media type and size."""
    return {'ref': artifact.handle, 'artifactId': artifact.artifact_id, 'url': artifact_url(artifact.artifact_id),
            'mediaType': artifact.media_type, 'size': artifact.size}


def is_ref(value: Any) -> bool:
    """Whether a value is the value form of a handle: `{"ref": "<kind>#<n>"}` and nothing else."""
    return (isinstance(value, dict) and len(value) == 1 and isinstance(value.get('ref'), str)
            and HANDLE.fullmatch(value['ref']) is not None)


def resolve_text(value: Any, lookup: Lookup) -> Any:
    """`value` (any JSON) with each `{{handle}}` in its strings replaced; a copy, the value itself left as it was.
    Object keys are not read."""
    if isinstance(value, str):
        if '{{' not in value:
            return value
        return IN_TEXT.sub(lambda match: text_of(_found(match.group(1), lookup), match.group(2)), value)
    if isinstance(value, dict):
        return {key: resolve_text(inner, lookup) for key, inner in value.items()}
    if isinstance(value, list):
        return [resolve_text(inner, lookup) for inner in value]
    return value


def resolve_refs(value: Any, lookup: Lookup) -> Any:
    """`value` with each `{"ref": handle}` replaced by the artifact as a tool takes one; a copy. Strings are left as
    they are: what text replacement put in is not read again."""
    if is_ref(value):
        return ref_value(_found(value['ref'], lookup))
    if isinstance(value, dict):
        return {key: resolve_refs(inner, lookup) for key, inner in value.items()}
    if isinstance(value, list):
        return [resolve_refs(inner, lookup) for inner in value]
    return value


__all__ = ['Artifact', 'HANDLE', 'HandleError', 'IN_TEXT', 'Lookup', 'PATH', 'follow', 'is_ref', 'ref_value',
           'resolve_refs', 'resolve_text', 'text_of', 'value_at']
