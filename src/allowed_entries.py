"""The allowed models' lists as entries, each (host id or None, model or None), and how two lists combine: what
both allow, never what either does. Pure, so the settings store and the window share it (`settings_store`,
`widgets.session_guards`)."""
from typing import Iterable, Optional


def meet(first: tuple, second: tuple) -> Optional[tuple]:
    """What two allowed entries both allow, as one entry; None for nothing."""
    if first[0] is None:
        return second
    if second[0] is None:
        return first
    if first[0] != second[0]:
        return None
    if first[1] is None:
        return second
    return first if second[1] is None or second[1] == first[1] else None


def merged(entries: Iterable[tuple], *narrowing: Optional[list]) -> list:
    """The entries of `entries` that each list of `narrowing` also allows (the intersection, never the union), in
    their order, none twice and none another already covers. A list that is None narrows nothing."""
    found = list(entries)
    for others in narrowing:
        if others is not None:
            found = [both for entry in found for other in others if (both := meet(entry, other)) is not None]
    kept: list = []
    for entry in found:
        if entry not in kept and not any(other != entry and meet(other, entry) == entry for other in found):
            kept.append(entry)
    return kept
