"""Which skills a run is offered (step 13, WP-298), by name: of those outside a project, the ones that are on, hidden by
none and not reserved (`state.settled`); and those of its project, where the person said they are read (WP-302,
`skills.project`), which nothing in the store says anything of and which come first among those of one name. It reads no
file of a skill but the header the walk reads, so neither whether one has changed nor whether it has scripts is asked
here; but of folders of one name in one place, the one the person
switched on is known by its files' hash alone, and those folders' files are looked at, for a bounded time. No
widgets.

`everything` is the one finding of the places from the settings and the store, which the engine's calls
(`engine.skills`) and an agent's run (`agent.skill_list`) share.

**By name** (WP-303): a recipe names the skills its run is offered, and an import says which of those a document names
are not on here (`not_on`): neither switches one on.

**Left out, and logged:** a skill whose folder's path is no UTF-8, which no log can keep; and folders of one name in one
place where that time was over before it was known which of them the person switched on."""
import logging
import os
from dataclasses import dataclass, field
from typing import Any, Collection, Iterable, Mapping, Optional

from ..settings_registry import SKILL_FOLDERS
from ..tools import paths
from . import places, state
from .project import Project

log = logging.getLogger(__name__)

# The most skills one run is offered, the first by the places' order.
MOST = 2000
# Why a skill named is not offered: none of that name was found, it is off, its name is kept for Tureen's own, or it
# could not be told in time, or kept.
NOT_INSTALLED, OFF, RESERVED, UNTOLD = 'notInstalled', 'off', 'reserved', 'untold'


@dataclass(frozen=True)
class Offered:
    """The skills a run is offered (`places.Found`), by name, and how many past `MOST` were left out; and what was found
    of its project's, None where they are not read; and, where the skills were named, those named that are not offered,
    each with why."""
    skills: tuple
    left: int = 0
    project: Optional[Project] = None
    absent: Mapping = field(default_factory=dict)


def kept_in(settings: Any, store: Any) -> tuple:
    """The places outside a project (`places.Place`), the further folders of the setting as it is now."""
    folders = settings.resolve_global(SKILL_FOLDERS, 'tab').value
    return places.outside(store.library, store.environ, folders, builtin=places.BUILTIN_FOLDER)


def everything(settings: Any, store: Any, end: Optional[float] = None) -> places.Everything:
    """Every skill outside a project, read now: `settings` a `SettingsDatabase`, for the further folders, `store` a
    `SkillDatabase`, for Tureen's library and the home folder; no later than `end` (`places.find`)."""
    return places.find(kept_in(settings, store), end)


def outside(settings: Any, store: Any) -> tuple:
    """The folders skills are kept in outside a project, Tureen's library and its own aside, as given and as each ends, so
    that one that is a link is known by its real path too; the further folders of the setting as it is now."""
    further = settings.resolve_global(SKILL_FOLDERS, 'tab').value
    kept: dict = {}
    for place in places.outside('', store.environ if store is not None else None, further or ()):
        if place.code != places.LIBRARY and os.path.isabs(place.path):
            kept[place.path] = None
            try:
                kept[paths.resolve(place.path)] = None
            except ValueError:  # no path a file system can have
                pass
    return tuple(kept)


def _kept(path: str) -> bool:
    """Whether a log can keep a path."""
    try:
        path.encode('utf-8')
        return True
    except UnicodeError:
        return False


def _why(name: str, stand: Iterable[state.State]) -> str:
    """Why no skill named `name` is offered."""
    found = [each for each in stand if each.found.skill.name == name]
    if not found:
        return NOT_INSTALLED
    if any(each.on for each in found):
        return UNTOLD
    return RESERVED if all(each.reserved for each in found) else OFF


def not_on(names: Iterable[str], settings: Any, store: Any) -> list:
    """Those of `names` that are not on here outside a project, now: not installed, off, or with a name kept for
    Tureen's own. No place is looked through where there is no name."""
    names = list(dict.fromkeys(names))
    return list(offered(everything(settings, store).skills, store.rows(), None, names).absent) if names else []


def offered(skills: Iterable[places.Found], rows: Iterable[dict], project: Optional[Project] = None,
            only: Optional[Collection[str]] = None, end: Optional[float] = None) -> Offered:
    """What a run is offered of the `skills` found outside a project, in the order a name is taken from, by what the
    person said of each (`rows`, the store's), and of its `project`'s, before them; `only` those of these names, where
    it is given. No file is looked at past `end`, a time of `time.monotonic()`, where one is given."""
    made = []
    for found in project.skills if project is not None else ():
        if _kept(found.skill.folder):
            made.append(found)
        else:
            log.warning('The skill %s of the project is offered to no run: its folder’s path is no UTF-8', found.skill.name)
    taken = {found.skill.name for found in made}
    stand, late = state.settled(skills, rows, end)
    for each in stand:
        if not each.on or each.reserved or each.hidden_by is not None or each.found.skill.name in taken:
            continue
        if each.found.key in late:
            log.warning('The skill %s is offered to no run: several folders of its place have that name, and which was '
                        'switched on could not be told in time', each.found.skill.name)
        elif not _kept(each.found.skill.folder):
            log.warning('The skill %s is offered to no run: its folder’s path is no UTF-8', each.found.skill.name)
        else:
            made.append(each.found)
    absent = {}
    if only is not None:
        made = [found for found in made if found.skill.name in only]
        there = {found.skill.name for found in made}
        absent = {name: _why(name, stand) for name in only if name not in there}
    return Offered(tuple(sorted(made[:MOST], key=lambda found: found.skill.name)), max(len(made) - MOST, 0),
                   project, absent)
