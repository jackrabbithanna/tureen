"""Handles in a tool call's arguments: what a model writes to name an artifact of its session, replaced before the tool
runs. Nothing here reaches a store: the caller hands in a lookup.

A handle is `<kind>#<n>` (`text#1`, `image#2`, `decision#3`, `passages#4`), the `name` of a row in `artifacts`,
numbered for its kind within its session. It is written two ways:

- **In text,** `{{text#1}}` anywhere inside a string, spaces inside the braces allowed: replaced by the artifact's text
  (`text_of`). A path after the handle, `{{decision#3.answers.age_fit.answer}}` or `{{passages#4.hits[0].text}}`, is
  followed into the artifact's JSON and replaced by what it reaches: a string as it is, anything else as compact
  JSON. What is put in is not read again for handles. Braces that do not hold a handle (`{{ name }}`, `{{x#y}}`) are
  left as they are.
- **Kept as written,** `{{=text#1}}`: the braces themselves are meant, not the artifact, and one `=` is taken away, so
  the tool gets `{{text#1}}`, and for `{{==text#1}}` it gets `{{=text#1}}`. Nothing is looked up, so there need be no
  such artifact, and what is left is not read again. A kept form has one `=` or more straight after the two opening
  braces and, after them, what would be a handle there, with or without a path, spaces round it allowed as in a handle
  and kept (`{{= text#1 }}` gives `{{ text#1 }}`). Anything else is left as it is, its `=` too: `{{=name}}`, `{{=x#y}}`,
  and `{{ =text#1}}`, with a space before the `=`. A kept form names no artifact: no reader of handles counts it as one.
- **As a value,** `{"ref": "image#2"}`, an object with that one member: replaced by the artifact as a tool takes one
  (`ref_value`), `{"ref", "artifactId", "url", "mediaType", "size"}`. Its bytes are not in it: a tool reads them with
  `ToolContext.read_artifact(artifactId)`. An object whose `ref` is no handle is left as it is.

A handle the lookup does not find, a path that leads nowhere, an artifact that is not text put into text, and one
whose bytes cannot be read raise `HandleError`, in words a model reads (English, not translated). Raised for a handle in
text (`resolve_text`), they end by naming the kept form of that handle.

`replaced` is the one reading of both forms, for whoever puts texts in: a call (`resolve_text`, or `put_in`, which also
says what was put in: each handle, its path and how many characters, never the text), a recipe's step
(`agent.recipe.fill`) and a call opened as a tab (`widgets.agent_view`). `IN_TEXT` matches a handle alone.
"""
import json
import re
from dataclasses import dataclass
from typing import Any, Callable, Optional

from ..artifact_ids import artifact_url

HANDLE = re.compile(r'[a-z]+#[0-9]+')
# A path into an artifact: `.name` (a member, or an item by its number) and `[n]` (an item), any number of them.
_STEP = r'(?:\.[^\s.\[\]{}]+|\[[0-9]+\])'
_NAMED = r'\s*([a-z]+#[0-9]+)(' + _STEP + r'*)\s*\}\}'
IN_TEXT = re.compile(r'\{\{' + _NAMED)
# A handle in text, or a kept form of one: the `=`s it has, none for a handle.
_EITHER = re.compile(r'\{\{(=*)' + _NAMED)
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


@dataclass
class Put:
    """A text put in for a handle: the handle, its path ('' for none), how many characters (Unicode) went in each time,
    the id of the artifact it came from, and how many times the handle stands so in the arguments."""
    handle: str
    path: str
    characters: int
    artifact_id: str
    count: int = 1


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


def replaced(value: Any, put: Callable[[str, str], Optional[str]]) -> Any:
    """`value` (any JSON) with each handle in its strings replaced by what `put(handle, path)` gives, None leaving it as
    it is written, and each kept form (`{{=text#1}}`) with one `=` less; both in one pass, so what is put in is not read
    again. A copy, the value itself left as it was. Object keys are not read."""
    def one(match) -> str:
        if match.group(1):
            return '{{' + match.group(0)[3:]
        text = put(match.group(2), match.group(3))
        return match.group(0) if text is None else text
    if isinstance(value, str):
        return _EITHER.sub(one, value) if '{{' in value else value
    if isinstance(value, dict):
        return {key: replaced(inner, put) for key, inner in value.items()}
    if isinstance(value, list):
        return [replaced(inner, put) for inner in value]
    return value


def kept(value: Any) -> Any:
    """`value` written so that `replaced` gives it back as it is: each handle in its strings, and each kept form, with one
    `=` more. A copy; object keys are left."""
    if isinstance(value, str):
        return _EITHER.sub(lambda match: '{{=' + match.group(0)[2:], value)
    if isinstance(value, dict):
        return {key: kept(inner) for key, inner in value.items()}
    if isinstance(value, list):
        return [kept(inner) for inner in value]
    return value


def put_in(value: Any, lookup: Lookup) -> tuple:
    """(`value` as `resolve_text` gives it, what was put into it): a `Put` for each distinct handle with its path, in the
    order first written. A kept form is none, and neither is a `{"ref"}`: no text was put in for it."""
    found: dict = {}

    def put(handle: str, path: str) -> str:
        try:
            artifact = _found(handle, lookup)
            text = text_of(artifact, path)
        except HandleError as exc:
            raise HandleError(f'{exc} To send the braces themselves, write {{{{={handle}{path}}}}}.') from None
        if (handle, path) in found:
            found[handle, path].count += 1
        else:
            found[handle, path] = Put(handle, path, len(text), artifact.artifact_id)
        return text
    return replaced(value, put), list(found.values())


def resolve_text(value: Any, lookup: Lookup) -> Any:
    """`value` (any JSON) with each `{{handle}}` in its strings replaced by the artifact's text and each kept form with
    one `=` less (`replaced`). The error of a handle that cannot be put in says how its braces are kept."""
    return put_in(value, lookup)[0]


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


__all__ = ['Artifact', 'HANDLE', 'HandleError', 'IN_TEXT', 'Lookup', 'PATH', 'Put', 'follow', 'is_ref', 'kept', 'put_in',
           'ref_value', 'replaced', 'resolve_refs', 'resolve_text', 'text_of', 'value_at']
