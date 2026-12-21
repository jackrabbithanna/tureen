"""Which skills a run is offered, of those outside a project (step 13, WP-298): the ones that are on, hidden by none and
not reserved (`state.settled`), by name. It reads no file of a skill but the header the walk reads, so neither whether
one has changed nor whether it has scripts is asked here; but of folders of one name in one place, the one the person
switched on is known by its files' hash alone, and those folders' files are looked at, for a bounded time. No
widgets.

`everything` is the one finding of the places from the settings and the store, which the engine's calls
(`engine.skills`) and an agent's run (`agent.skill_list`) share.

**Left out, and logged:** a skill whose folder's path is no UTF-8, which no log can keep; and folders of one name in one
place where that time was over before it was known which of them the person switched on."""
import logging
from dataclasses import dataclass
from typing import Any, Iterable

from ..settings_registry import SKILL_FOLDERS
from . import places, state

log = logging.getLogger(__name__)

# The most skills one run is offered, the first by the places' order.
MOST = 2000


@dataclass(frozen=True)
class Offered:
    """The skills a run is offered (`places.Found`), by name, and how many past `MOST` were left out."""
    skills: tuple
    left: int = 0


def everything(settings: Any, store: Any) -> places.Everything:
    """Every skill outside a project, read now: `settings` a `SettingsDatabase`, for the further folders, `store` a
    `SkillDatabase`, for Tureen's library and the home folder."""
    folders = settings.resolve_global(SKILL_FOLDERS, 'tab').value
    return places.find(places.outside(store.library, store.environ, folders, builtin=places.BUILTIN_FOLDER))


def _kept(path: str) -> bool:
    """Whether a log can keep a path."""
    try:
        path.encode('utf-8')
        return True
    except UnicodeError:
        return False


def offered(skills: Iterable[places.Found], rows: Iterable[dict]) -> Offered:
    """What a run is offered of the `skills` found, in the order a name is taken from, by what the person said of each
    (`rows`, the store's)."""
    made = []
    stand, late = state.settled(skills, rows)
    for each in stand:
        if not each.on or each.reserved or each.hidden_by is not None:
            continue
        if each.found.key in late:
            log.warning('The skill %s is offered to no run: several folders of its place have that name, and which was '
                        'switched on could not be told in time', each.found.skill.name)
        elif not _kept(each.found.skill.folder):
            log.warning('The skill %s is offered to no run: its folder’s path is no UTF-8', each.found.skill.name)
        else:
            made.append(each.found)
    return Offered(tuple(sorted(made[:MOST], key=lambda found: found.skill.name)), max(len(made) - MOST, 0))
