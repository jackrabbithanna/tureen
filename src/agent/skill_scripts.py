"""Whether the scripts of a run's skills may run (step 13, WP-301), for the tools that run commands. No widgets.

**A script may run** (`standing`, `Scripts`) for a skill of the run's list (`agent.skill_list.kept`) that the agent whose
call it is has loaded (`agent.skill_tools.loaded`: its text is in what that agent is sent), that the person has not
switched off since, and whose scripts the person allowed for its files as they are now (`skills.state`; a built-in
skill's always, where its folder truly is one of Tureen's own: the word in the log's entry is not enough). For any
other, `WHY` says which it is not. **Loaded goes by the name alone,** as a run's list holds a name once: what was loaded
is not compared with the folder's files, which still need the row and the hash of their own.

**Asked at each command, from the log:** nothing is kept between two, so a load whose result is not in the log yet, one
of the same reply, is none. No place is walked: a skill is found by the folder the list keeps, and only one a command
names has its files looked at, all of them together in `SECONDS`; past that, a skill's scripts may not run, and a path
that could not be followed to its end is taken for a skill's.

**A path is a skill's** by where it says it is and by where it ends: its text, `..` taken out, is in the folder the list
keeps or in that folder's real one, or its links followed lead there. Either is enough to refuse. Only a path that
truly ends in the real folder of a skill whose scripts may run is `free`. **But a path that ends inside the run's own
folders is the run's matter** (`inside`), a file of its project whether a skill holds it or not, and is no skill's here.

**A project's skill is judged by none of this** (WP-302): its scripts are the project's files, its trust the granted folder's
switch, and the skills' table has no row for it. A command that names a path of one is as in a run with no list, never
refused for it: one above the run's folders is asked about as any path outside them. A sandbox alone is told of it, below.

**What a sandbox shows** (`Scripts.shown`): every loaded skill whose scripts may run, the first loaded first, looked at
together in `SECONDS` of their own; one there was no time for is not shown. Tureen's own are left out: they are part of
the installed program, seen where that is, and have no script. A command that names one that is not shown is refused, in
the words of `UNSHOWN`. A skill of the project is among them while its granted folder's switch says yes and its folder still
ends where a project's skill may lie and holds it (`project_skills.Project.reach`), with no row and no hash asked for, so
that one of a folder above the run's, whose scripts the project's commands run, is there for them; one in the run's folders
is seen there already, and the tool hands no such one on (`tools.os_shell`).

The executor hands `Scripts` to the tools (`ToolContext.skill_scripts`), whose modules know nothing of this one, and
only in a run whose log has a list. A sub-agent is judged by what it has loaded itself, as any agent is."""
import dataclasses
import os
import stat
import time
from dataclasses import dataclass
from typing import Any, Callable, Iterable, Optional

from ..skills import files, places, state
from ..skills.places import FOLDER, Found, Place
from ..skills.reading import Skill, read_with_text
from ..tools import paths
from . import owner as owners
from . import presets
from .skill_list import given

# How long the files' work of one command may take, for every skill it names together.
SECONDS = 2.0
# Why a skill's scripts may not run: it is not loaded; or it is not, and is at `off` for the run (`skill_choice`), whose
# model could not load it; the person switched it off since the run began, or has not allowed its scripts; it has no
# script, which nobody can allow; its files are not those they were allowed for; some of them cannot be watched; they
# could not be looked at in time; its folder holds it no more.
NOT_LOADED, NOT_OFFERED, OFF, NOT_ALLOWED, NO_SCRIPT, CHANGED, NOT_WATCHED, LATE, GONE = WHY = (
    'notLoaded', 'notOffered', 'off', 'notAllowed', 'noScript', 'changed', 'notWatched', 'late', 'gone')

# Words a model reads: English. What is refused and why, then what to do instead.
_LOAD, _READ, _SEARCH = presets.SKILL_TOOLS
_HEAD = 'The command was not run: it names a path of the skill {0}, '
_INSTEAD = (f' Read a file of it with {_READ}. Do by hand what the skill says its script does, or tell the user what you '
            'could not do')
WORDS = {
    NOT_LOADED: _HEAD + f'which is not loaded. Load it first, with {_LOAD}, and read a file of it with {_READ}.',
    NOT_OFFERED: _HEAD + 'which is not offered to this run. Go on without it.',
    OFF: _HEAD + 'which the user has switched off since this run began. Go on without it.',
    NOT_ALLOWED: _HEAD + 'and the user has not allowed that skill\'s scripts to run.' + _INSTEAD
    + ': they can allow its scripts in the Skill Manager.',
    NO_SCRIPT: f'The command was not run: it names a path of the skill {{0}}. Read a file of it with {_READ}.',
    CHANGED: _HEAD + 'whose files have changed since the user allowed its scripts to run.' + _INSTEAD
    + ': they can look at it and allow its scripts again in the Skill Manager.',
    NOT_WATCHED: _HEAD + 'and Tureen cannot watch every file of that skill for changes, so its scripts may not run.'
    + _INSTEAD + '.',
    LATE: _HEAD + 'whose files could not be checked in time, so its scripts may not run now.' + _INSTEAD + '.',
    GONE: _HEAD + 'whose folder no longer holds that skill. Go on without it.',
}
# A path of no skill known, where it or a skill's folder could not be followed to its end in time.
UNTOLD = ('The command was not run: it could not be told in time whether a path it names is one of a skill whose scripts '
          'may not run. Try again, or name the file by its own path.')
# Why a sandbox does not show a skill whose scripts may run: more are loaded than one command is shown, in this computer's
# sandbox and in the Flatpak's; its folder may not be shown; it could not be looked at in time with the others.
MANY, MANY_FLATPAK, KEPT, NO_TIME = 'many', 'manyFlatpak', 'kept', 'noTime'
UNSHOWN = {
    MANY: _HEAD + 'and the sandbox shows a command the folders of {1} loaded skills at most, the first loaded first, which '
    'leaves this one out.' + _INSTEAD + '.',
    MANY_FLATPAK: _HEAD + 'and the Flatpak shows a command ten folders at most: the run\'s own, the .git folders, folders '
    'of skills and folders of linked files in them, then the skills loaded first, which leaves this one out.' + _INSTEAD
    + '.',
    KEPT: _HEAD + 'whose folder is, holds or lies in one the sandbox keeps from a command, or holds a folder of this run, '
    'so its scripts cannot run here.' + _INSTEAD + '.',
    NO_TIME: WORDS[LATE],
}


@dataclass(frozen=True)
class In:
    """A path of a skill of the run's list: the skill, empty for one that is not known; `why` its scripts may not run (`WHY`), None where they may; the
    words that refuse a command which names it, empty where they may; whether the path truly ends in the skill's real
    folder and its scripts may run (`free`), and then its real path, whether that is a regular file and whether it is a
    script; and whether it is one of Tureen's own (`built_in`), which no sandbox is told of."""
    skill: str
    why: Optional[str]
    words: str = ''
    free: bool = False
    real: str = ''
    file: bool = False
    script: bool = False
    built_in: bool = False


def key(entry: dict) -> tuple:
    """What the store finds the row of a skill of the list by (`places.Found.key`)."""
    return entry['place'], entry.get('path', '') if entry['place'] == FOLDER else '', entry['name']


def standing(entry: dict, rows: Iterable[dict], end: Optional[float] = None) -> tuple:
    """(why the scripts of a skill of the list may not run, None where they may, were it loaded; its folder's real path,
    None where that was not found), from what the person said (`rows`, the store's) and the skill's files now, looked at
    until `end`. A built-in skill has no row; an entry that says it is one, of a folder that is not Tureen's own, is a
    skill nobody said anything of."""
    rows = list(rows)
    row = next((row for row in rows if (row['place'], row['path'], row['name']) == key(entry)), None)
    if row is not None and not row['is_on']:
        return OFF, None
    place = Place(*key(entry)[:2])
    try:
        top = paths.follow(entry['folder'], strict=True, end=end)
        if state.on_unsaid(place):
            rows, allowed = [], _built_in(top, end)
        else:
            allowed = row is not None and bool(row['scripts'] and row['hash'])
        skill = read_with_text(entry['folder'], top)[0]
        if not isinstance(skill, Skill) or skill.name != entry['name']:
            return GONE, None
        if not allowed:
            looked = files.look(top, files.SCRIPT_NAMES_MOST, end)
            return NOT_ALLOWED if files.has_scripts(looked, end) else NO_SCRIPT, None
        found = Found(place, dataclasses.replace(skill, folder=top))
        now = state.named([found], rows, found.key, end=end)
    except (files.Late, TimeoutError):
        return LATE, None
    except OSError:
        return GONE, None
    if now is None or now.look is None:
        return GONE, None
    if now.scripts_allowed:
        return None, top
    if not now.look.scripts:
        return NO_SCRIPT, None
    return CHANGED if now.changed else NOT_WATCHED, None


def _built_in(top: str, end: Optional[float]) -> bool:
    """Whether the real path of a skill's folder is in the folder of Tureen's own skills."""
    folder = places.BUILTIN_FOLDER
    own = paths.follow(folder, strict=True, end=end) if folder else None
    return own is not None and top != own and paths.within(top, own)


def _of_project(entry: dict, reach: Any, end: float) -> Optional[str]:
    """The real path of the folder of a project's skill that still ends within `reach` (`skills.project.Reach`) and still
    holds the skill; None for one that does not, or not in time."""
    try:
        folder = paths.seen(entry['folder'])
        top = paths.follow(folder, strict=True, end=end)
        if not reach.holds(top):
            return None
        skill = read_with_text(folder, top)[0]
    except OSError:
        return None
    return paths.real(top) if isinstance(skill, Skill) and skill.name == entry['name'] else None


class Scripts:
    """What a run's skills are to the commands of one agent of it: the list its log keeps (`value`), the agent's
    `context`, the skills' table (`store`) and the run's `project` (`agent.project_skills.Project`; None: none of a project
    is shown). `entries` are the skills a command's paths are judged by, `ours` the project's."""

    def __init__(self, value: dict, context: Any, store: Any, project: Any = None):
        kept = [entry for entry in value.get('skills') or () if isinstance(entry.get('folder'), str)]
        self.entries = [entry for entry in kept if entry['place'] != places.PROJECT]
        self.ours = {entry['name']: entry for entry in kept if entry['place'] == places.PROJECT}
        self.context, self.store, self.project = context, store, project

    def __call__(self, named: Iterable[str], inside: Callable[[str], bool] = lambda real: False) -> list:
        """What each absolute path of `named` is: an `In` for one of a skill of the list, else None. `inside` says of a
        real path whether it lies in the run's own folders; one that does is no skill's."""
        end = time.monotonic() + SECONDS
        # The command's own paths first, so that a skill's folder slow to follow keeps no command of the project from
        # running.
        ends = [(path, *_ending(path, end)) for path in named]
        folders = self._folders(end)
        judge = _Judge(self, end)
        return [self._one(path, real, late, folders, judge, inside) for path, real, late in ends]

    def shown(self) -> tuple:
        """The loaded skills whose scripts may run, the project's among them, each (its name, its folder's real path), the
        first loaded first: what a sandbox shows, Tureen's own left out (see the module)."""
        end = time.monotonic() + SECONDS
        judge = _Judge(self, end)
        entries = {entry['name']: entry for entry in self.entries if entry['place'] != places.BUILTIN}
        loaded = judge.loaded()
        reach = self.project.reach() if self.project is not None and any(name in self.ours for name in loaded) else None
        found = []
        for name in loaded:
            if name in entries:
                why, top = judge(entries[name])
                if why is None:
                    found.append((name, top))
            elif name in self.ours and reach is not None:
                top = _of_project(self.ours[name], reach, end)
                if top is not None:
                    found.append((name, top))
        return tuple(found)

    def unshown(self, why: str, name: str, most: int = 0) -> str:
        """The words that refuse a command which names a skill a sandbox does not show (`UNSHOWN`), `most` the skills it
        shows."""
        return UNSHOWN[why].format(name, most)

    def _folders(self, end: float) -> tuple:
        """The list's skills by the folder it keeps, and by that folder's real path; and whether one of those could not be
        followed in time. A folder's parent is followed once for all the skills in it."""
        kept: dict = {}
        tops: dict = {}
        parents: dict = {}
        late = False
        for entry in self.entries:
            folder = os.path.normpath(entry['folder'])
            kept.setdefault(folder, entry)
            parent, name = os.path.split(folder)
            if parent not in parents:
                parents[parent] = None
                try:
                    parents[parent] = _real(parent, end)
                except TimeoutError:
                    late = True
            if parents[parent] is None:
                continue
            top: Optional[str] = os.path.join(parents[parent], name)
            try:
                if stat.S_ISLNK(os.lstat(paths.seen(str(top))).st_mode):
                    top = _real(str(top), end)
            except TimeoutError:
                late = True
                continue
            except OSError:
                continue
            if top is not None:
                tops.setdefault(top, entry)
        return kept, tops, late

    def _one(self, path: str, real: Optional[str], late: bool, folders: tuple, judge: '_Judge',
             inside: Callable[[str], bool]) -> Optional[In]:
        kept, tops, cut = folders
        late = late or cut
        plain = os.path.normpath(path)
        ends = _holder(real, tops) if real is not None else None
        holders = [ends, _holder(plain, kept), _holder(plain, tops), _holder(real, kept) if real is not None else None]
        if not late and not any(holders) or real is not None and inside(real):
            return None
        found = None
        for entry in holders:
            if entry is None:
                continue
            why, _top = judge(entry)
            if why is not None:
                return In(entry['name'], why, WORDS[why].format(entry['name']))
            found = found or entry
        if found is None:
            return In('', LATE, UNTOLD)
        if late:
            return In(found['name'], LATE, WORDS[LATE].format(found['name']))
        if ends is None or real is None:
            return In(found['name'], None, built_in=found['place'] == places.BUILTIN)
        file, script = _file(judge(ends)[1], real)
        return In(ends['name'], None, free=True, real=real, file=file, script=script,
                  built_in=ends['place'] == places.BUILTIN)


class _Judge:
    """Whether the scripts of a skill of the list may run for the agent of `scripts`, each worked out once for a command,
    until `end`; the log and the store are read for the first skill a command names, and not before."""

    def __init__(self, scripts: Scripts, end: float):
        self.context, self.store, self.end = scripts.context, scripts.store, end
        self.owner = owners.of(scripts.context)
        self.made: dict = {}
        self.names: Optional[dict] = None
        self.hidden = {entry['name'] for entry in (*scripts.entries, *scripts.ours.values()) if not given(entry)}
        self.rows: Optional[list] = None

    def loaded(self) -> dict:
        """The names of the skills the agent has loaded, the first loaded first; one at `off` for the run where this run
        loaded it alone, or the person named it for this run (`skill_tools.mine`)."""
        from .skill_tools import loaded, mine  # which imports this module
        if self.names is None:
            self.names = dict.fromkeys(
                load.name for load in reversed(loaded(self.context.context_details(), self.owner))
                if load.name not in self.hidden or mine(load, self.context))
        return self.names

    def __call__(self, entry: dict) -> tuple:
        name = entry['name']
        if name not in self.made:
            if self.rows is None:
                self.rows = self.store.rows()
            if name in self.loaded():
                self.made[name] = standing(entry, self.rows, self.end)
            else:
                off = any((row['place'], row['path'], row['name']) == key(entry) and not row['is_on'] for row in self.rows)
                self.made[name] = (OFF if off else NOT_OFFERED if name in self.hidden else NOT_LOADED), None
        return self.made[name]


def _real(path: str, end: float) -> Optional[str]:
    """The real path a path ends at; None for one that cannot be followed there. TimeoutError for one not in time."""
    try:
        return paths.real(paths.follow(paths.seen(path), end=end))
    except TimeoutError:
        raise
    except (OSError, ValueError):
        return None


def _ending(path: str, end: float) -> tuple:
    """(the real path a path ends at, or None; whether it could not be followed in time)."""
    try:
        return _real(path, end), False
    except TimeoutError:
        return None, True


def _holder(path: str, folders: dict) -> Optional[dict]:
    """The skill of the deepest of `folders` that is `path` or holds it."""
    while path not in folders:
        parent = os.path.dirname(path)
        if parent == path:
            return None
        path = parent
    return folders[path]


def _file(top: str, real: str) -> tuple:
    """(whether the real path `real` of a skill's real folder `top` is a regular file, whether it is a script)."""
    try:
        info = os.lstat(paths.seen(real))
    except OSError:
        return False, False
    if not stat.S_ISREG(info.st_mode):
        return False, False
    file = files.File(os.path.relpath(real, top), files.REGULAR, info.st_size, stat.S_IMODE(info.st_mode))
    return True, files.has_scripts(files.Files(top, (file,), False, True))


def offered(value: Optional[dict], context: Any, store: Any, project: Any = None) -> Optional[Scripts]:
    """What the executor hands the tools of a call: None in a run whose log has no list (`value`)."""
    return Scripts(value, context, store, project) if value is not None and store is not None else None


__all__ = ['CHANGED', 'GONE', 'In', 'KEPT', 'LATE', 'MANY', 'MANY_FLATPAK', 'NOT_ALLOWED', 'NOT_LOADED',
           'NOT_OFFERED', 'NOT_WATCHED', 'NO_SCRIPT', 'NO_TIME', 'OFF', 'SECONDS', 'Scripts', 'UNSHOWN', 'UNTOLD',
           'WHY', 'WORDS', 'key', 'offered', 'standing']
