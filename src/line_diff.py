"""The lines that differ between two texts, each change with a few of the lines round it: what the file tools show before an
edit (`tools.os_write`, as a unified diff), and what the review of a skill's update shows of its `SKILL.md` (step 13,
WP-310). Pure, with the standard library alone.

`opcodes` says which are the same and which not (a plan document's blocks too, WP-332, `plan_compare`); `parts` finds them, by `difflib`'s own matcher; `unified` writes what it finds in the form of `difflib.unified_diff`, letter for
letter. With an `end`, a time of `time.monotonic()`, the comparing is given up (`Late`) once that has passed: two texts whose
lines are few and repeated cost `difflib` the square of their length and more. The time is looked at before each block that
is searched for, and at each line within the search, on the caller's own thread: nothing is left working."""
import difflib
import time
from typing import Any, Iterator, List, NamedTuple, Optional, Sequence

CONTEXT = 3
SAME, ADDED, REMOVED = KINDS = 'same', 'added', 'removed'
_SIGNS = {SAME: ' ', ADDED: '+', REMOVED: '-'}


class Late(Exception):
    """The texts were not compared in time."""


class Part(NamedTuple):
    """A stretch of lines that differ and those round them: where it begins in the old text and in the new, counted from
    0, how many lines of each it holds, and the lines, each a kind of `KINDS` and the line."""
    old_at: int
    new_at: int
    old_count: int
    new_count: int
    lines: List[tuple]


class _Watched(dict):
    """A matcher's index of the new lines (`difflib.SequenceMatcher.b2j`), which it asks for each old line it compares:
    `Late` once `end` has passed, so that one search among many repeated lines is stopped too."""
    def __init__(self, index: dict, end: float):
        super().__init__(index)
        self._until = end

    def get(self, *args: Any) -> Any:
        if time.monotonic() > self._until:
            raise Late()
        return super().get(*args)


class _Matcher(difflib.SequenceMatcher):
    def __init__(self, old: Sequence[str], new: Sequence[str], end: Optional[float]):
        self._until = end
        super().__init__(None, old, new)
        if end is not None:
            self.b2j: Any = _Watched(self.b2j, end)

    def find_longest_match(self, *args: Any, **more: Any) -> Any:
        if self._until is not None and time.monotonic() > self._until:
            raise Late()
        return super().find_longest_match(*args, **more)


def opcodes(old: Sequence[str], new: Sequence[str], end: Optional[float] = None) -> List[tuple]:
    """How the old lines become the new, as `difflib.SequenceMatcher.get_opcodes` says it; `Late` past `end`."""
    return list(_Matcher(old, new, end).get_opcodes())


def parts(old: Sequence[str], new: Sequence[str], end: Optional[float] = None) -> Iterator[Part]:
    """Each stretch of the lines that differ, in order; none for two texts that are the same. `Late` past `end`."""
    for group in _Matcher(old, new, end).get_grouped_opcodes(CONTEXT):
        lines: list = []
        for tag, old_from, old_to, new_from, new_to in group:
            if tag == 'equal':
                lines += [(SAME, line) for line in old[old_from:old_to]]
            else:
                lines += [(REMOVED, line) for line in old[old_from:old_to]]
                lines += [(ADDED, line) for line in new[new_from:new_to]]
        first, last = group[0], group[-1]
        yield Part(first[1], first[3], last[2] - first[1], last[4] - first[3], lines)


def _range(at: int, count: int) -> str:
    """Where a stretch is, as a unified diff has it: an empty one is named by the line before it."""
    return f'{at + 1}' if count == 1 else f'{at + 1 if count else at},{count}'


def unified(old: Sequence[str], new: Sequence[str], old_name: str, new_name: str,
            end: Optional[float] = None) -> List[str]:
    """The unified diff of two texts, given as their lines without an ending; [] where they are the same. `Late` past
    `end`."""
    made: list = []
    for part in parts(old, new, end):
        if not made:
            made += [f'--- {old_name}', f'+++ {new_name}']
        made.append(f'@@ -{_range(part.old_at, part.old_count)} +{_range(part.new_at, part.new_count)} @@')
        made += [_SIGNS[kind] + line for kind, line in part.lines]
    return made
