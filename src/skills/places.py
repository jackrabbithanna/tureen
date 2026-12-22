"""The places skills are kept outside a project (step 13, WP-296), and what is found in each; it writes nothing, and
offers nothing to a run. No widgets.

**The places** (`outside`), in the order a name is taken from (`CODES`): Tureen's library, the folder handed in (the
store's own, `skill_store`); the folders other programs keep in the home folder, `~/.agents/skills`,
`~/.claude/skills` and `~/.codex/skills`, the home folder being the given environment's (`paths.home_folder`);
`/etc/codex/skills`, an administrator's (`SYSTEM`); each further folder the person named (`skills.folders`), `~` made
the home folder; and the built-in skills' folder, where the caller gives one. Only a built-in skill is on with nothing
said of it (`on_unsaid`).

**A walk** (`find`) finds each folder that holds a `SKILL.md`, or a `skill.md`, strictly under a place, at most
`LEVELS` deep, through at most `FOLDERS_MOST` folders and `ENTRIES_MOST` names, the nearest first and by name, so that
the order is the same each time. A folder whose name begins with a dot is not entered, nor what is inside a skill. A
link to a folder is followed, as other programs install by link: each real folder once in a place, one that leads back
up, or to the place's own top or above it, not at all, and a skill two paths end at, in one place or in two, is the first one's alone (but a built-in, which no
link takes from its place). A place that is missing, a file or cannot be read has nothing in it, and its `state` says
which; one past a bound, or past its time, is `cut`, what was found kept. **The time:** the places that are there share
`SECONDS_MOST`, each given an equal part of what is left when its turn comes, so that a slow one takes no other's and a
quick one leaves the later ones more. The built-in skills are read before all of them, in a time of their own
(`BUILTIN_SECONDS`), and stay last in the order: nothing in another's folder can hide them.

Each folder found is read (`reading.read_skill`): a skill, or none with its reason. What is kept of a skill here has no
body, no metadata and no unused fields: a place may hold thousands."""
import dataclasses
import os
import stat
import time
from collections import deque
from dataclasses import dataclass
from itertools import chain
from pathlib import Path
from typing import Iterable, Mapping, Optional

from ..tools.paths import SKILLS, SYSTEM_SKILLS, home_folder, within
from .reading import FILE, LOWER_FILE, NoSkill, Note, Skill, read_skill

LIBRARY, AGENTS, CLAUDE, CODEX, SYSTEM_PLACE, FOLDER, BUILTIN = CODES = (
    'library', 'agents', 'claude', 'codex', 'system', 'folder', 'builtin')
# The home folder's, by code; the names are kept beside what asks about a write into one (`paths.in_skills`).
HOME = dict(zip((AGENTS, CLAUDE, CODEX), SKILLS))
# Read as it is asked for: the tests' entry points name a folder of their own here (`tests/skill_kit.py`).
SYSTEM = SYSTEM_SKILLS
LEVELS = 4
FOLDERS_MOST = 2000
# The names read of all a place's folders together, files among them, so that a folder of a million files ends too.
ENTRIES_MOST = 50000
# How long the places together may take, and the built-in skills' own: with the time for the skills' files
# (`state.SECONDS_MOST`) below a call's own deadline (`engine.connection.CALL_SECONDS`).
SECONDS_MOST = 16.0
BUILTIN_SECONDS = 4.0
# Tureen's own skills, a folder each, beside this module in the source tree and installed (`src/meson.build` names each
# file). None of them has a script.
BUILTIN_FOLDER = str(Path(__file__).with_name('builtin'))
# What a place is: a folder that was read; none there; something else than a folder; one that cannot be read; a further
# folder written as no full path.
READ, MISSING, NOT_A_FOLDER, UNREADABLE, NOT_ABSOLUTE = STATES = (
    'read', 'missing', 'not_a_folder', 'unreadable', 'not_absolute')
# The names kept for Tureen's own skills.
RESERVED = 'tureen-'


@dataclass(frozen=True)
class Place:
    """A place: its code (`CODES`) and its path (as written, for a further folder that is no full path)."""
    code: str
    path: str

    @property
    def key(self) -> tuple:
        """What tells it from another in the store: the code, and for a further folder its path."""
        return self.code, self.path if self.code == FOLDER else ''


@dataclass(frozen=True)
class Looked:
    """A place looked through: what it is (`STATES`), and whether the walk ended at a bound."""
    place: Place
    state: str
    cut: bool = False


@dataclass(frozen=True)
class Found:
    """A skill found, and its place."""
    place: Place
    skill: Skill

    @property
    def key(self) -> tuple:
        """What the store finds its row by: the place's key and the name."""
        return (*self.place.key, self.skill.name)


@dataclass(frozen=True)
class Unread:
    """A folder that is no skill, why, and its place."""
    place: Place
    folder: NoSkill


@dataclass(frozen=True)
class Everything:
    """What `find` found: each place, the skills in the order a name is taken from, and the folders that are none."""
    places: tuple
    skills: tuple
    unread: tuple


def on_unsaid(place: Place) -> bool:
    """Whether a skill of a place is on where nothing was said of it: a built-in one alone."""
    return place.code == BUILTIN


def reserved(found: Found) -> bool:
    """Whether a skill outside the built-in ones has a name kept for them, whatever its case."""
    return found.place.code != BUILTIN and found.skill.name.casefold().startswith(RESERVED)


def _full(path: str) -> bool:
    """Whether a path is a full one, and one a file system can have."""
    try:
        return os.path.isabs(path) and b'\0' not in os.fsencode(path)
    except UnicodeError:
        return False


def _further(path: str, home: str) -> str:
    """A further folder's path, `~` made the home folder and normalised; as written where it is no full path."""
    made = home + path[1:] if path == '~' or path.startswith('~/') else path
    return os.path.normpath(made) if _full(made) else path


def outside(library: str, environ: Optional[Mapping[str, str]] = None, folders: Iterable[str] = (),
            builtin: Optional[str] = None) -> tuple:
    """The places outside a project, in the order a name is taken from. `library` is Tureen's own folder of skills,
    `environ` gives the home folder (`os.environ` when None), `folders` are the further ones as the setting has them,
    each once, `builtin` the built-in skills' folder."""
    home = home_folder(environ)
    places = [Place(LIBRARY, library), *(Place(code, os.path.join(home, *parts)) for code, parts in HOME.items()),
              Place(SYSTEM_PLACE, SYSTEM),
              *(Place(FOLDER, path) for path in dict.fromkeys(_further(path, home) for path in folders))]
    if builtin is not None:
        places.append(Place(BUILTIN, builtin))
    return tuple(places)


def _state(place: Place) -> str:
    if not _full(place.path):
        return NOT_ABSOLUTE
    try:
        return READ if stat.S_ISDIR(os.stat(place.path).st_mode) else NOT_A_FOLDER
    except (FileNotFoundError, NotADirectoryError):
        return MISSING
    except OSError:
        return UNREADABLE


def _holds(folder: str) -> bool:
    """Whether a folder holds a skill's file, or may: one that cannot be looked into is the reader's to say so of."""
    for name in (FILE, LOWER_FILE):
        try:
            os.lstat(os.path.join(folder, name))
            return True
        except PermissionError:
            return True
        except OSError:
            continue
    return False


def _folders(path: str, most: int) -> tuple:
    """The folders in a folder, links to folders among them, by name, as (name, whether a link); how many names were
    read, and whether there are more than `most`."""
    found: list = []
    count = 0
    with os.scandir(path) as entries:
        for entry in entries:
            if count >= most:
                return sorted(found), count, True
            count += 1
            try:
                if not entry.name.startswith('.') and entry.is_dir():
                    found.append((entry.name, entry.is_symlink()))
            except OSError:
                continue
    return sorted(found), count, False


def _walk(place: Place, state: str, end: float) -> tuple:
    """A place looked through until `end` (`time.monotonic()`): what it is, the folders that hold a skill's file as
    (path, real path), and the folders that could not be read, as `NoSkill`."""
    if state != READ:
        return Looked(place, state), [], []
    top = os.path.realpath(place.path)
    seen, waiting = {top}, deque([(place.path, top, 1)])
    holding: list = []
    unread: list = []
    folders = names = 0
    cut = False
    while waiting and not cut:
        path, real, level = waiting.popleft()
        try:
            inside, count, cut = _folders(path, ENTRIES_MOST - names)
        except OSError as error:
            if level == 1:
                return Looked(place, UNREADABLE), [], []
            unread.append(NoSkill(path, '', Note('unreadable', {'error': error.strerror or str(error)}), ()))
            continue
        names += count
        for name, link in inside:
            if folders >= FOLDERS_MOST or time.monotonic() > end:
                cut = True
                break
            folders += 1
            child = os.path.join(path, name)
            child_real = os.path.realpath(child) if link else os.path.join(real, name)
            if child_real in seen or link and (within(real, child_real) or within(top, child_real)):
                continue
            seen.add(child_real)
            if _holds(child):
                holding.append((child, child_real))
            elif level < LEVELS:
                waiting.append((child, child_real, level + 1))
    return Looked(place, READ, cut), holding, unread


def _read(place: Place, state: str, end: float, taken: set) -> tuple:
    """A place walked and its skills read until `end`: (what it is, the skills, the folders that are none). A real
    folder in `taken` is passed over, and each one read is added to it."""
    made, holding, faults = _walk(place, state, end)
    skills: list = []
    unread = [Unread(place, fault) for fault in faults]
    for path, real in holding:
        if real in taken:
            continue
        if time.monotonic() > end:
            made = dataclasses.replace(made, cut=True)
            break
        taken.add(real)
        read = read_skill(path)
        if isinstance(read, NoSkill):
            unread.append(Unread(place, read))
        else:
            skills.append(Found(place, dataclasses.replace(read, body='', metadata={}, unused={})))
    return made, skills, unread


def find(places: Iterable[Place]) -> Everything:
    """Every skill in `places`, read, in their order."""
    places = list(places)
    # In a time and with folders of their own: nothing before them can take either.
    made = {index: _read(place, _state(place), time.monotonic() + BUILTIN_SECONDS, set())
            for index, place in enumerate(places) if place.code == BUILTIN}
    end = time.monotonic() + SECONDS_MOST
    states = {index: _state(place) for index, place in enumerate(places) if index not in made}
    left = sum(state == READ for state in states.values())
    taken: set = set()
    for index, state in states.items():
        now = time.monotonic()
        made[index] = _read(places[index], state, now + (end - now) / max(left, 1), taken)
        left -= state == READ
    looked, skills, unread = zip(*(made[index] for index in range(len(places)))) if places else ((), (), ())
    return Everything(tuple(looked), tuple(chain.from_iterable(skills)), tuple(chain.from_iterable(unread)))
