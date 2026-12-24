"""A project's skills (step 13, WP-302): those in the folders of skills (`paths.SKILLS`) of a run's working folder and of
the folders above it, up to its repository's root. It writes nothing, asks nobody and offers nothing: whether they are read
is the granted folder's switch (`agent.project_skills`). No widgets.

**Where** (`folders`): from the working folder up to the nearest folder that holds an entry named `.git`, a folder, a file
(a worktree's) or a link, which is not followed; the working folder alone where none does. Never above the granted folder
that holds the working folder (`Reach.granted`), a `.git` above it counting for nothing. The `FOLDERS_MOST` nearest the
working folder are looked in.

**What** (`find`): in each, the nearest first, `.agents/skills`, `.claude/skills` and `.codex/skills`, each walked and read
as a place is (`places.read_place`), but that nothing is reached through a link that leads out: each of the three and each
folder in them must end where `Reach.holds`, inside the granted folder and outside `.git`, a bare repository, Tureen's own
folders and every place skills are kept in outside a project (a home folder granted whole holds some), whose skills go by
the person's word on each, or it is as if it were not there. At most `SKILLS_MOST` are read, in `SECONDS` for all of it.

**One name twice:** the first in that order stands, the nearest to the working folder, and the others are hidden by it. A
name kept for Tureen's own skills (`places.reserved`) stands for none, and hides nothing.

In the Flatpak each folder is opened as the folder's record says (`paths.seen`), and every path given is the real one."""
import dataclasses
import os
import stat
import time
from dataclasses import dataclass
from typing import Iterator, Optional

from ..tools import paths
from . import places

FOLDERS_MOST = 32
SKILLS_MOST = 500
SECONDS = 2.0


@dataclass(frozen=True)
class Reach:
    """Where a project's skills may lie: in the folder `granted`, but not in Tureen's `own` folders (the Flatpak's
    `workspace` aside), nor in git's, the `bare` repositories its record holds among them, nor in one of the `places` skills
    are kept in outside a project. Each path resolved, a place as given and as it ends."""
    granted: str
    own: tuple = ()
    workspace: Optional[str] = None
    bare: tuple = ()
    places: tuple = ()

    def holds(self, path: str) -> bool:
        """Whether a path with no link in it, as Tureen opens it, is one a project's skill may be at."""
        path = paths.real(path)
        return (paths.within(path, self.granted) and not paths.is_git(path)
                and not paths.owned(path, self.own, self.workspace)
                and not any(paths.within(path, each) for each in (*self.bare, *self.places)))


@dataclass(frozen=True)
class Project:
    """What was found: the `skills` that stand (`places.Found`), the nearest first; the names of those `hidden` by a nearer
    one and of those `reserved`, each once, by name; how many folders `above` were past the bound; and whether skills
    past a bound, or past the time, were not read (`cut`)."""
    skills: tuple = ()
    hidden: tuple = ()
    reserved: tuple = ()
    above: int = 0
    cut: bool = False


def _repository(folder: str) -> bool:
    """Whether a folder holds an entry `.git` that makes it a repository's root."""
    try:
        mode = os.lstat(os.path.join(paths.seen(folder), '.git')).st_mode
    except OSError:
        return False
    return stat.S_ISDIR(mode) or stat.S_ISREG(mode) or stat.S_ISLNK(mode)


def _upward(working: str, granted: str) -> Iterator[str]:
    while paths.within(working, granted):
        yield working
        if working == '/':
            return
        working = os.path.dirname(working)


def folders(working: str, granted: str, end: float) -> tuple:
    """(the folders looked in, the nearest to `working` first; how many more are past the bound; whether the root could not
    be looked for in time, the working folder then alone)."""
    passed = []
    for folder in _upward(working, granted):
        if time.monotonic() > end:
            return (working,), 0, True
        passed.append(folder)
        if _repository(folder):
            return tuple(passed[:FOLDERS_MOST]), max(len(passed) - FOLDERS_MOST, 0), False
    return tuple(passed[:1]), 0, False


def find(working: str, reach: Reach, last: Optional[float] = None) -> Project:
    """The skills of the project a run works in, `working` its working folder, resolved; read no later than `last`, a time
    of `time.monotonic()`, where one is given."""
    end = time.monotonic() + SECONDS
    end = end if last is None else min(end, last)
    looked, above, cut = folders(working, reach.granted, end)
    read: list = []
    taken: set = set()
    for path in (os.path.join(paths.seen(folder), *parts) for folder in looked for parts in paths.SKILLS):
        if time.monotonic() > end:
            cut = True
            break
        place, skills, _unread = places.read_place(places.Place(places.PROJECT, path), places.READ, end, taken,
                                                   reach.holds, SKILLS_MOST - len(read))
        read += skills
        cut = cut or place.cut
    standing: dict = {}
    hidden: set = set()
    reserved: set = set()
    for found in read:
        name = found.skill.name
        if places.reserved(found):
            reserved.add(name)
        elif name in standing:
            hidden.add(name)
        else:
            standing[name] = dataclasses.replace(
                found, skill=dataclasses.replace(found.skill, folder=paths.real(found.skill.folder)))
    return Project(tuple(standing.values()), tuple(sorted(hidden)), tuple(sorted(reserved)), above, cut)
