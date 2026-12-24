"""What is on, what is hidden and what is changed, of the skills found outside a project (step 13, WP-296), from what
was found (`places`) and what the person said of each (`skill_store`'s rows). It writes nothing. No widgets.

- **On:** what the row says, else the place's rule (`places.on_unsaid`). A name kept for Tureen's own skills is never
  on elsewhere.
- **Hidden:** the first skill that is on has its name; each later one that is on is hidden by it. One that is off
  hides nothing.
- **Changed:** the files' hash is no longer the one the row keeps. The skill stays on.
- **Its scripts may run** where the row says so, the hash is still the row's and the skill is watched (`files`): a
  change takes that away with nothing written. A built-in skill's may always, and it is never changed.
- **Two folders of one name in one place** have one row between them: it is the one's whose files have the row's hash,
  else the first's. The others are never on, are hidden by that same place, and never run a script.

**The files' work** is all in `Look`. `states` does it for every skill, in at most `SECONDS_MOST` for them all, those
the person said something of first; `named` does it for one skill alone, as whether another is on and what hides what
need no file; `settled` does it for folders of one name in one place alone, for what a run is offered. A skill whose
files were not looked at, for want of time or because another was asked about, has None for `changed` and
`has_scripts`, which is neither yes nor no, and its scripts may not run."""
import dataclasses
import time
from dataclasses import dataclass
from typing import Iterable, Mapping, Optional

from . import files
from .places import BUILTIN, Found, Place, on_unsaid, reserved

# How long the files of all the skills together may take (see `places.SECONDS_MOST`).
SECONDS_MOST = 6.0
# By a name of its own: a field named `files` hides the module in its class, where Python before 3.14 reads the hint.
Files = files.Files


@dataclass(frozen=True)
class Look:
    """What a skill's files say: whether one is a script, their hash (empty where none was asked for), whether the
    skill is watched and whether every file's content is in the hash; and the files, where they are kept."""
    scripts: bool
    hash: str
    watched: bool
    whole: bool
    files: Optional[Files] = None


@dataclass(frozen=True)
class State:
    """A skill found and how it stands: `hidden_by` is the place of the skill that has its name, None for none;
    `changed` and `has_scripts` are None where its files were not looked at; `look` is what its files say, for a skill
    asked about by name."""
    found: Found
    on: bool
    reserved: bool
    hidden_by: Optional[Place]
    changed: Optional[bool]
    has_scripts: Optional[bool]
    scripts_allowed: bool
    look: Optional[Look] = None


def _look(found: Found, hashed: bool, most: Optional[int] = None, end: Optional[float] = None) -> Look:
    looked = files.look(found.skill.folder, most, end)
    hash, whole = files.digest(looked, end) if hashed else ('', False)
    return Look(files.has_scripts(looked, end), hash, looked.watched, whole, looked)


def _kept(found: Found, said: Mapping) -> str:
    """The hash the row of a skill keeps; empty where there is none, and for a built-in one."""
    row = said.get(found.key)
    return '' if row is None or found.place.code == BUILTIN else row['hash']


def _said(rows: Iterable[dict]) -> dict:
    return {(row['place'], row['path'], row['name']): row for row in rows}


def _stand(skills: list, said: Mapping, looks: Mapping) -> list:
    """Each skill's state, from what was said and from `looks`, by a skill's index. No file is touched."""
    whose: dict = {}
    matched: set = set()
    for index, found in enumerate(skills):
        whose.setdefault(found.key, index)
        kept, look = _kept(found, said), looks.get(index)
        if kept and look is not None and look.hash == kept and found.key not in matched:
            matched.add(found.key)
            whose[found.key] = index
    holders: dict = {}
    made = []
    for index, found in enumerate(skills):
        look, held = looks.get(index), reserved(found)
        scripts = None if look is None else look.scripts
        if whose[found.key] != index:
            made.append(State(found, False, held, found.place, False, scripts, False, look))
            continue
        row, kept = said.get(found.key), _kept(found, said)
        on = not held and (row['is_on'] if row is not None else on_unsaid(found.place))
        changed = False if not kept else None if look is None else look.hash != kept
        allowed = found.place.code == BUILTIN or bool(
            row is not None and row['scripts'] and kept and look is not None and look.watched and not changed)
        made.append(State(found, on, held, holders.get(found.skill.name) if on else None, changed, scripts, allowed,
                          look))
        if on:
            holders.setdefault(found.skill.name, found.place)
    return made


def settled(skills: Iterable[Found], rows: Iterable[dict], end: Optional[float] = None) -> tuple:
    """(each skill's state, in the order given; the keys (`Found.key`) nothing could be told of in time), for what a
    run is offered. Whether a skill is on and what hides it need no file, so `changed` and `has_scripts` are not known.
    Files are looked at only where a name that is on and not hidden is several folders' of one place and its row keeps
    a hash: those folders' alone, until one has it, in at most `SECONDS_MOST` for all such names, and no later than
    the caller's `end`, a time of `time.monotonic()`. Of a name not told in
    time, the first folder stands as the one with the row."""
    skills, said = list(skills), _said(rows)
    made = _stand(skills, said, {})
    same: dict = {}
    for index, found in enumerate(skills):
        same.setdefault(found.key, []).append(index)
    several = [indexes for indexes in same.values() if len(indexes) > 1 and _kept(skills[indexes[0]], said)
               and made[indexes[0]].on and made[indexes[0]].hidden_by is None]
    if not several:
        return made, frozenset()
    looks: dict = {}
    late: set = set()
    until = time.monotonic() + SECONDS_MOST
    until = until if end is None else min(until, end)
    for indexes in several:
        key = skills[indexes[0]].key
        kept = _kept(skills[indexes[0]], said)
        try:
            for index in indexes:
                look = _look(skills[index], True, end=until)
                if look.hash == kept:
                    looks[index] = dataclasses.replace(look, files=None)
                    break
        except files.Late:
            late.add(key)
    return _stand(skills, said, looks), frozenset(late)


def states(skills: Iterable[Found], rows: Iterable[dict]) -> list:
    """Each skill's state, in the order given, which is the order a name is taken from. A skill's files are hashed only
    where its row keeps a hash."""
    skills, said = list(skills), _said(rows)
    end = time.monotonic() + SECONDS_MOST
    looks: dict = {}
    try:
        for index in sorted(range(len(skills)), key=lambda index: not _kept(skills[index], said)):
            hashed = bool(_kept(skills[index], said))
            look = _look(skills[index], hashed, None if hashed else files.SCRIPT_NAMES_MOST, end)
            looks[index] = dataclasses.replace(look, files=None)  # a list may hold thousands
    except files.Late:
        pass
    return _stand(skills, said, looks)


def named(skills: Iterable[Found], rows: Iterable[dict], key: tuple, before: Optional[State] = None,
          end: Optional[float] = None) -> Optional[State]:
    """The state of the one skill `key` (`Found.key`) names, None for none. Its files alone are looked at, and those of
    the others of its name in its place until one has the row's hash; none where `before` is given, what this gave
    earlier for the same `skills`. No other of its name is begun past `SECONDS_MOST`. Past the caller's `end`, a time of
    `time.monotonic()`, it raises `files.Late`; with none, one skill's files take the time they need."""
    skills, said = list(skills), _said(rows)
    same = [index for index, found in enumerate(skills) if found.key == key]
    if not same:
        return None
    looks: dict = {}
    if before is not None:
        looks = {index: before.look for index in same if skills[index] is before.found}
    else:
        kept, until = _kept(skills[same[0]], said), time.monotonic() + SECONDS_MOST
        until = until if end is None else min(until, end)
        for index in same if kept else same[:1]:
            if looks and time.monotonic() > until:
                break
            look = _look(skills[index], skills[index].place.code != BUILTIN, end=end)
            if look.hash == kept or not looks:
                looks = {index: look}
            if look.hash == kept:
                break
    made = _stand(skills, said, looks)
    return next(made[index] for index in same if made[index].look is not None)
