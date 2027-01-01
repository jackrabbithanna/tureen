"""Where a path an OS tool is given lies (step 7, WP-171): taken against the run's working folder, its `..` and links
followed, and checked against the folders the run may reach. Headless and pure but for reading the file system.

**Resolving** (`resolve`): a relative path is joined to the working folder; then every link is followed and every `..`
taken (`os.path.realpath`), so that the answer is by where the path ends. For a path that does not exist yet, as a
`write` gives, the deepest part that exists is resolved and the rest appended. A path through a link that leaves the
folders is outside; one through a link that stays in them, or comes into them from outside, is where it ends.

**The answer** (`Folders.where`, a `Where`): inside or outside; the granted folder that holds the path, the deepest
where folders nest, with its trust level (`TRUST`, S20); and whether the path is protected: `.git` at any depth, the
entry itself and anything under it (`GIT`), and so is a bare repository a granted folder's record holds (its
`Grant.bare`, WP-179: a remote the git tool may fetch from and push to, changed through git alone), or one of
Tureen's own folders (`TUREEN`). Tureen's own folders
(`own_folders`: its data, configuration, state, cache and runtime folders) are never inside, even under a folder
granted whole, such as `~/.local/share`: a path in them is outside and protected, so a read of one asks every time
and a write is refused. **The one exception is the Flatpak's workspace** (WP-185, C34, `workspace_of`): the folder
`workspaces/default` in Tureen's data folder, where the Flatpak's agent works when nothing else is granted. A run's
`Folders.workspace` names it, in the Flatpak alone; a path in it is not one of Tureen's own (`owned`), and nothing
else of the data folder is let in by it.

**A run's folders** (`run_folders`): its working folder and further allowed folders, each with the trust level of the
granted folder that holds it, and every granted folder inside one of them with its own. A run's folder that no
granted folder holds is not inside; with no working folder, nothing is. A command's run may carry folders granted
for it alone (`with_run_grants`, WP-184): each at `ask`, kept with the run and never in the store. `folders_of_run` is the
one way they are made from a run's record, for what is held and for what its agent is told of them alike, and `grants_of_run` the
grants they are made from.

**A run that reviews a task of a project's plan** (step 25, WP-467) is given each of them read-only (`Grant.held`), so that a read-only folder's
own rules hold it, unless the person lets it change files; then they are as the person gave them. Either way the run is known for a review
(`Folders.reviews`), which the git tool goes by, whatever the folder's trust.

**Opening what was checked** (`open_checked`, `open_parent`): a resolved path holds no link, so a tool opens it one
part at a time from `/`, each with `O_NOFOLLOW`: a part that became a link since the check, or a folder that became
something else, fails (`PathChanged`), and nothing is opened through it. What this does not close is written in
the open function's own words.

**Another's links** (`follow`): a path in a folder another person wrote, a skill's, is followed here and not by
`os.path.realpath`, which has no bound of links and calls itself for each: at most `LINKS_MOST` of them, the kernel's
own, in a time, and never by recursion.

**The Flatpak's document portal** (WP-186): a folder chosen in the file dialog is opened at another path than its
real one (`seen`, under the portal's mount), and every path a person or a model reads is the real one. The daemon's
table of (real, seen) pairs is the granted folders' (`set_views`, kept by the store of folders, `agent_folders`), and
two functions map with it, one each way, by whole parts of a path (`flatpak.to_seen`, `flatpak.to_real`): `seen`, as
a path is opened (`open_parent`, `open_checked`), and `real`, as one is resolved (`resolve`): a path given real or
seen is mapped to the path opened, its links and `..` followed there, then mapped back, so that `Where.path` and
everything said from it is real. A seen path no pair holds (another document) stays as it is, outside the folders.
Natively the table is empty and nothing is mapped."""
import errno
import os
import pwd
import stat
import time
from dataclasses import dataclass, field, replace
from typing import Any, Iterable, Mapping, Optional

from .. import flatpak

TRUST = ('read_only', 'ask', 'trusted')
GIT = 'git'
TUREEN = 'tureen'
# The folders programs keep skills in, in a project and in the home folder alike, each as the parts of its path (step
# 13): `skills.places` takes them from here, the agents', Claude's and Codex's in this order.
SKILLS = (('.agents', 'skills'), ('.claude', 'skills'), ('.codex', 'skills'))
# Where an administrator keeps skills for every user, Codex's folder for them; and the folder of Tureen's data folder that
# is its library of skills (`skill_store`).
SYSTEM_SKILLS = '/etc/codex/skills'
LIBRARY = 'skills'
# Tureen's own folders under each base: XDG's variable, and its default under the home folder.
BASES = (('XDG_DATA_HOME', ('.local', 'share')), ('XDG_CONFIG_HOME', ('.config',)),
         ('XDG_STATE_HOME', ('.local', 'state')), ('XDG_CACHE_HOME', ('.cache',)))
NAME = 'tureen'
# The Flatpak's workspace (WP-185, C34): one, `default`, in the folder `workspaces` of Tureen's data folder.
WORKSPACES, WORKSPACE = 'workspaces', 'default'
# A part of a path opened by `open_parent`: a folder, never followed through a link.
_FOLDER = os.O_DIRECTORY | os.O_NOFOLLOW | os.O_CLOEXEC | getattr(os, 'O_PATH', os.O_RDONLY)


# The daemon's (real, seen) pairs (see the module): empty natively.
_views: tuple = ()


def set_views(pairs: Iterable[tuple]) -> None:
    """Keep the table of (real, seen) pairs the granted folders give (see the module)."""
    global _views
    _views = tuple((str(real), str(seen)) for real, seen in pairs)


def views() -> tuple:
    """The table of (real, seen) pairs kept now."""
    return _views


def seen(path: str) -> str:
    """The path Tureen opens for `path` (see the module); `path` itself where no granted folder maps it."""
    return flatpak.to_seen(path, _views)


def real(path: str) -> str:
    """The real path of `path`, a path Tureen opens (see the module); `path` itself where no granted folder maps it."""
    return flatpak.to_real(path, _views)


class PathError(ValueError):
    """A path that cannot be taken: the words, in English, are for the model."""


class PathChanged(OSError):
    """A path that changed since it was checked: a part of it is now a link, or no longer a folder."""


@dataclass(frozen=True)
class Grant:
    """A folder a run may reach, resolved: its trust level (`TRUST`), the id of the granted folder it comes from
    (`agent_folders`) and whether its contained commands have the network; `bare`, the bare repositories its granted
    folder's record holds (WP-179), protected as a `.git` is; `show_secrets`, whether its contained commands may read
    the files in it that may hold secrets, which are otherwise covered (WP-191, `tools.contain`). `held`: it is
    `read_only` to this run alone, which reviews (see the module), and not by the person's choice."""
    path: str
    trust: str
    folder_id: Optional[int] = None
    network: bool = False
    bare: tuple = field(default=(), compare=False)
    show_secrets: bool = False
    held: bool = False


@dataclass(frozen=True)
class Where:
    """Where a resolved path lies: the `Grant` that holds it (None: outside), and why it is protected (`GIT`,
    `TUREEN`), or None."""
    path: str
    grant: Optional[Grant] = None
    protected: Optional[str] = None

    @property
    def inside(self) -> bool:
        return self.grant is not None

    @property
    def trust(self) -> Optional[str]:
        return self.grant.trust if self.grant is not None else None


def within(path: str, folder: str) -> bool:
    """Whether `path` is `folder` or under it; both resolved."""
    return path == folder or path.startswith(folder.rstrip('/') + '/')


def whole(path) -> bool:
    """Whether an entry of a rule's folders is a folder at all: the text of a whole path."""
    return isinstance(path, str) and path.startswith('/')


def holds_in(given: Iterable[str], have: Iterable[str]) -> list:
    """Where a project's allowance for a command holds: given for the folders `given`, in a project that has the folders `have`
    now. What is inside both, each a real path as it was kept, and never resolved again: the inner of two that lie in one
    another, so [] is nowhere. An entry that is no whole path's text is no folder, on either side. The match goes by this
    (`rule_store`), and so does whatever says where such a rule holds, the words before a project's folders are changed among
    them (`rule_words.change_words`), which the window says: so it is here and not with the store."""
    have = [each for each in have if whole(each)]
    found: dict = {}
    for one in filter(whole, given):
        for other in have:
            if within(one, other):
                found[one] = None
            elif within(other, one):
                found[other] = None
    return list(found)


def resolve(path: str, working: Optional[str] = None) -> str:
    """`path` taken against `working` (an absolute path) when it is relative, with every link and `..` followed.
    PathError for a path that is not text, and for a relative one with no working folder."""
    if not isinstance(path, str) or not path or '\0' in path:
        raise PathError('A path is text that is not empty.')
    if not os.path.isabs(path):
        if working is None:
            raise PathError(f'{path} is relative, and this run has no working folder; give a full path.')
        path = os.path.join(working, path)
    return real(os.path.realpath(seen(path)))


def there(path: str) -> bool:
    """Whether there is a folder at `path`, or something that keeps it from being looked at: False says it is gone."""
    try:
        return stat.S_ISDIR(os.stat(path).st_mode)
    except (FileNotFoundError, NotADirectoryError):
        return False
    except (OSError, ValueError):
        return True


# The links followed for one path, the kernel's own bound; the longest path taken, in bytes; and the time it may take.
LINKS_MOST = 40
PATH_MOST = 4096
FOLLOW_SECONDS = 2.0


def follow(path: str, strict: bool = False, end: Optional[float] = None) -> str:
    """`path` with every link and `..` followed, as `os.path.realpath` gives it, within a bound (see the module). An
    OSError past it: ELOOP past `LINKS_MOST` links, a ring among them; ENAMETOOLONG for a path past `PATH_MOST`;
    TimeoutError past `FOLLOW_SECONDS`, or past `end`, a time of `time.monotonic()`, where that is sooner. With
    `strict`, a part that is not there is an OSError too; without, what follows it is taken as written."""
    if len(os.fsencode(path)) >= PATH_MOST:
        raise OSError(errno.ENAMETOOLONG, os.strerror(errno.ENAMETOOLONG))
    late = time.monotonic() + FOLLOW_SECONDS
    late = late if end is None else min(late, end)
    rest = (path if os.path.isabs(path) else os.path.join(os.getcwd(), path)).split('/')[::-1]
    at, links = '/', 0
    while rest:
        if time.monotonic() > late:
            raise TimeoutError(errno.ETIMEDOUT, 'its links could not be followed in time')
        part = rest.pop()
        if part in ('', '.'):
            continue
        if part == '..':
            at = os.path.dirname(at)
            continue
        found = os.path.join(at, part)
        try:
            target = os.readlink(found) if stat.S_ISLNK(os.lstat(found).st_mode) else None
        except OSError:
            if strict:
                raise
            target = None
        if target is None:
            at = found
            continue
        links += 1
        if links > LINKS_MOST:
            raise OSError(errno.ELOOP, os.strerror(errno.ELOOP))
        rest += target.split('/')[::-1]
        at = '/' if target.startswith('/') else at
    return at


def is_git(path: str) -> bool:
    """Whether a resolved path is `.git` or under one, at any depth (case aside, for a file system that ignores it)."""
    return any(part.casefold() == '.git' for part in path.split('/'))


def in_skills(path: str, places: Iterable[str] = ()) -> bool:
    """Whether an absolute, normalised path is a folder of skills or in one: two of its parts are one of `SKILLS`, one
    after the other, at any depth (case aside, on every file system, as `is_git`), or it is or lies in one of `places`,
    where skills are kept besides."""
    parts = [part.casefold() for part in path.split('/')]
    return any(pair in SKILLS for pair in zip(parts, parts[1:])) or any(within(path, place) for place in places)


def home_folder(environ: Optional[Mapping[str, str]] = None) -> str:
    """The home folder, resolved: `HOME`, else the user's entry."""
    environ = os.environ if environ is None else environ
    return os.path.realpath(environ.get('HOME', '') or pwd.getpwuid(os.getuid()).pw_dir)


def own_folders(environ: Optional[Mapping[str, str]] = None, data: Optional[str] = None) -> tuple:
    """Tureen's own folders, resolved: `tureen` under XDG's data, configuration, state and cache folders (each its
    variable when it is absolute, else its default under the home folder) and under `XDG_RUNTIME_DIR`; in the
    Flatpak, the app's own folders under `~/.var/app` and the runtime folder; and `data`, the folder of the store
    in use, wherever it is."""
    environ = os.environ if environ is None else environ
    home = home_folder(environ)
    found = []
    for variable, default in BASES:
        base = environ.get(variable, '')
        found.append(os.path.join(base if os.path.isabs(base) else os.path.join(home, *default), NAME))
    runtime = environ.get('XDG_RUNTIME_DIR', '')
    app = environ.get('FLATPAK_ID', '')
    if os.path.isabs(runtime):
        found.append(os.path.join(runtime, 'app', app) if app else os.path.join(runtime, NAME))
    if app:
        found.append(os.path.join(home, '.var', 'app', app))
    if data:
        found.append(data)
    return tuple(dict.fromkeys(os.path.realpath(path) for path in found))


def workspace_of(data: str) -> str:
    """The Flatpak's workspace in the data folder `data` (resolved): `workspaces/default` in it."""
    return os.path.join(os.path.realpath(data), WORKSPACES, WORKSPACE)


def owned(path: str, own: Iterable[str], workspace: Optional[str] = None) -> bool:
    """Whether a resolved `path` is or lies in one of Tureen's `own` folders, the `workspace` (the Flatpak's, or None)
    and what it holds aside."""
    return any(within(path, folder) for folder in own) and not (workspace is not None and within(path, workspace))


# Why a folder may not be bound back into the sandbox (`bind_fault`).
BIND_FORM, BIND_HOME, BIND_OWN = 'form', 'home', 'own'


def bind_fault(path, home: str, own: Iterable[str]) -> Optional[str]:
    """Why `path` may not be a folder bound back into the sandbox (C32), or None: `BIND_FORM`, not a full path as
    `os.path.normpath` leaves it; `BIND_HOME`, not strictly inside the home folder `home` (resolved); `BIND_OWN`, it
    is, holds or lies inside one of Tureen's `own` folders."""
    if not isinstance(path, str) or '\0' in path or not os.path.isabs(path) or os.path.normpath(path) != path:
        return BIND_FORM
    if path == home or not within(path, home):
        return BIND_HOME
    if any(within(path, folder) or within(folder, path) for folder in own):
        return BIND_OWN
    return None


@dataclass(frozen=True)
class Folders:
    """The folders of one run, as `ToolContext.folders` carries them: the working folder (None: none), the `Grant`s
    the run may reach, and Tureen's own folders, all resolved; and in the Flatpak its workspace, the one folder in
    Tureen's own that is not kept out (`workspace_of`; None natively). `reviews`: the run reviews a task of a
    project's plan (see the module)."""
    working: Optional[str] = None
    granted: tuple = ()
    own: tuple = ()
    workspace: Optional[str] = None
    reviews: bool = False

    def resolve(self, path: str) -> str:
        return resolve(path, self.working)

    def where(self, path: str) -> Where:
        """Where `path` lies, resolved against the working folder (see the module). PathError as `resolve`."""
        found = self.resolve(path)
        if owned(found, self.own, self.workspace):
            return Where(found, None, TUREEN)
        holders = [grant for grant in self.granted if within(found, grant.path)]
        holder = max(holders, key=lambda grant: len(grant.path)) if holders else None
        bare = any(within(found, repository) for grant in self.granted for repository in grant.bare)
        return Where(found, holder, GIT if is_git(found) or bare else None)

    def place(self, path: str) -> str:
        """Where the granted folder `path` lies in the Flatpak (`flatpak.place`: the workspace, a folder of the file
        dialog, or one seen through a filesystem permission), by the path Tureen opens it at."""
        return flatpak.place(seen(path), self.workspace, flatpak.doc_mounts())

    def bare(self) -> tuple:
        """Every bare repository the records of the run's granted folders hold, once."""
        return tuple(dict.fromkeys(repository for grant in self.granted for repository in grant.bare))


def run_folders(working: Optional[str], allowed: Iterable[str], grants: Iterable[Grant], own: Iterable[str] = (),
                workspace: Optional[str] = None) -> Folders:
    """A run's `Folders`: `working` and `allowed` (the request's `folder` and `allowedFolders`; one that is not an
    absolute path is left out) resolved, each with the trust level of the deepest of `grants` that holds it, and each
    of `grants` inside one of them; `own`, Tureen's own folders (`own_folders`); `workspace`, the Flatpak's."""
    grants = list(grants)
    working = resolve(working) if isinstance(working, str) and os.path.isabs(working) else None
    run = [working] if working is not None else []
    run += [resolve(path) for path in allowed or () if isinstance(path, str) and os.path.isabs(path)]
    granted: dict = {}
    for folder in dict.fromkeys(run):
        holders = [grant for grant in grants if within(folder, grant.path)]
        if holders:
            holder = max(holders, key=lambda grant: len(grant.path))
            granted.setdefault(folder, Grant(folder, holder.trust, holder.folder_id, holder.network, holder.bare,
                                             holder.show_secrets))
        for grant in grants:
            if within(grant.path, folder):
                granted.setdefault(grant.path, grant)
    return Folders(working, tuple(granted.values()), tuple(own), workspace)


# The trust level of a folder granted for one run alone (WP-184), as the window grants a folder.
RUN_TRUST = 'ask'


def with_run_grants(grants: Iterable[Grant], given) -> list:
    """`grants`, and for each folder a command's run was granted for itself alone (the request's `runGrants`, each
    `{path}`, resolved and checked as the run started) that none of `grants` holds, a `Grant` at `RUN_TRUST` with no
    folder id, the network off and the files that may hold secrets covered. Such a grant is kept nowhere but in the run's record, and lasts while the run does;
    one that a granted folder holds now takes that folder's trust."""
    made = list(grants)
    for entry in given or ():
        path = entry.get('path') if isinstance(entry, dict) else None
        if isinstance(path, str) and os.path.isabs(path) and not any(within(path, grant.path) for grant in made):
            made.append(Grant(path, RUN_TRUST))
    return made


def grants_of_run(request: Mapping[str, Any], store: Any) -> list:
    """The grants the run whose record is `request` goes by: the granted folders' as they are now (`store`, `AgentFolderDatabase`; None
    for none) and its own (`with_run_grants`)."""
    return with_run_grants(store.grants() if store is not None else (), request.get('runGrants'))


def folders_of_run(request: Mapping[str, Any], store: Any, review: Any = None) -> Folders:
    """The folders of the run whose record is `request` (see the module), `store` as `grants_of_run` has it. `review` is the review the run is for
    (`project_store.Work`), None for a run that is for none."""
    found = run_folders(request.get('folder'), request.get('allowedFolders') or (), grants_of_run(request, store),
                        store.own() if store is not None else (), store.workspace() if store is not None else None)
    if review is None:
        return found
    granted = found.granted if review.may_change else tuple(
        grant if grant.trust == TRUST[0] else replace(grant, trust=TRUST[0], held=True) for grant in found.granted)
    return replace(found, granted=granted, reviews=True)


def open_parent(path: str, make: bool = False) -> tuple:
    """(a descriptor of the folder `path` is in, the last part's name), for a resolved, absolute path, walked from `/`
    one folder at a time, never through a link; with `make`, a folder missing on the way is made (mode 0o777, less
    the umask). The descriptor is `O_PATH` where the system has it: use it as `dir_fd` and close it. PathChanged for a
    part that is now a link or not a folder; FileNotFoundError for one missing without `make`.

    What is left open: a folder walked through that is moved elsewhere while the walk goes on takes the walk with
    it; a hard link to a file outside the folders is that file; and a mount made over a part since the check is
    entered. The trust level answered is that of the check."""
    if not os.path.isabs(path) or path != os.path.normpath(path) or path == '/':
        raise PathError(f'{path} is not a resolved path of a file.')
    given, path = path, seen(path)
    *folders, name = path.split('/')[1:]
    fd = os.open('/', _FOLDER)
    try:
        for part in folders:
            try:
                found = os.open(part, _FOLDER, dir_fd=fd)
            except FileNotFoundError:
                if not make:
                    raise
                try:
                    os.mkdir(part, dir_fd=fd)
                except FileExistsError:
                    pass
                found = os.open(part, _FOLDER, dir_fd=fd)
            except OSError as exc:
                if exc.errno in (errno.ELOOP, errno.ENOTDIR):
                    raise PathChanged(exc.errno, f'{given} changed since it was checked') from None
                raise
            os.close(fd)
            fd = found
    except BaseException:
        os.close(fd)
        raise
    return fd, name


def open_checked(path: str, flags: int = os.O_RDONLY, mode: int = 0o666, make: bool = False) -> int:
    """A descriptor of a resolved path, opened with `flags` (and `O_NOFOLLOW`, `O_CLOEXEC`) from its folder as
    `open_parent` reaches it, so that what is opened is what was checked: PathChanged where a part became a link
    since. The caller closes it."""
    parent, name = open_parent(path, make)
    try:
        return os.open(name, flags | os.O_NOFOLLOW | os.O_CLOEXEC, mode, dir_fd=parent)
    except OSError as exc:
        if exc.errno == errno.ELOOP:
            raise PathChanged(exc.errno, f'{path} changed since it was checked') from None
        raise
    finally:
        os.close(parent)
