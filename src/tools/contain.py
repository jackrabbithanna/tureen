"""Containing commands (step 7): the bubblewrap profile a command runs in (WP-176), and the start-up check that decides
whether commands are contained at all (WP-170). Headless.

**The profile** (`arguments`) is data, a list of arguments, in D2's order, since a tmpfs must come before the binds
that open paths inside it: the system read-only; private `/dev`, `/proc`, `/tmp` and `/run`; the home folder hidden by
an empty tmpfs unless `agent.hide_home` is off (then it is seen read-only, as the rest of the system is); `/var/snap`
hidden where it exists (the CUPS snap's socket, D15); with the network on, the file `/etc/resolv.conf` leads to bound
back read-only when the profile hides it (D15); the bind-backs the user confirmed, read-only; each of the run's folders
at its own path, writable, or read-only for a `read_only` one, shallow first and the working folder first among equals;
over them, read-only, the folders that hold files linked to files outside (C33), every `.git` (C31) and every bare
repository (a folder holding `HEAD`, `objects` and `refs`, met by the walk, and every one a granted folder's record
holds, `paths.Folders.bare`: a remote the git tool reaches, WP-179); each Unix
socket in the run's folders and bind-backs covered by `/dev/null` (bubblewrap binds over a socket file: a connect then
meets a device, and the socket can be neither removed nor renamed); and Tureen's own folders hidden by an empty tmpfs
wherever they would be seen, inside a granted folder or a bind-back included. A stored bind-back that is not strictly
inside the home folder, or is, holds or lies inside one of Tureen's own folders (`paths.bind_fault`, the same test
`agent_folders` makes as one is added), is left out with a line in the log.
Then user, PID and IPC namespaces, and the network's unless the folder's network is on; a new session; ended with its
parent; no capabilities; started in the call's folder. Only the distribution's `/usr/bin/bwrap` is used, never another
path or a copy of Tureen's own, which AppArmor refuses on Ubuntu (D2).

**What a run's folders may not be** (`fit`), as the command is asked for: a folder that is or holds one of `HIDDEN`
(it would bring back, bound over it, what the profile hides), or that lies inside `/proc`, `/dev`, `/sys` or `/run`;
a folder that is or lies inside a `.git`; and a writable folder that holds one of Tureen's own folders that exists (a
command could move it out from under its tmpfs; a read-only one keeps the tmpfs). Each is refused, in words. A
folder inside `/tmp` or `/var/tmp` is bound alone, over the tmpfs, and stays allowed; a folder that holds the home
folder is WP-171's twice-confirmed case and stays too.

**Just before the arguments are made** (`_still`), every path to be bound is looked at again, from `/` one part at a
time with `O_NOFOLLOW` at every part (`paths.open_checked`, as the file tools open): each folder of the run and each
bind-back must still be a folder reached through no link, and each merged folder, `.git` and socket found must still
be there and not a link. A nested grant is added by its stored path and never resolved again, so a command that moved
a folder and left a link in its place would otherwise have the next command bind the link's target; that is refused,
in words naming the path. What is left open is the moment between this look and bubblewrap's own mounts.

**What the profile must look for** (`scan`), in each writable folder of the run, by one walk that follows no link and
enters neither `.git` nor Tureen's own folders nor another of the run's folders (each walked as its own, or read-only
whole): every `.git`, folder or file, at any depth, and the folder a `.git` file or link names when it lies in a
writable folder; and every regular file with more than one name (`st_nlink > 1`). Inside the walk Tureen counts the
names it meets of each file (by device and inode); a file whose names it met are fewer than its count has a name
elsewhere: outside the run's writable folders, in a `read_only` one, in `.git` or one of Tureen's folders. Where that
other name is cannot be known from inside (a file has no list of its names), so every such file is taken as a link
out; one whose names all lie in the walked folders is an ordinary file. The linked files are grouped, as WP-170
measured, into the fewest binds that make no ordinary file read-only, then merged upward to `MOST_BINDS` (C33): while
there are more, every bind under one folder becomes that folder, the folder that frees the most binds for each
ordinary file it makes read-only. Never the granted folder itself: a folder that would need it, or that the walk
cannot finish within `WALK_ENTRIES` entries or `WALK_SECONDS` (the English words say which), is refused for commands,
in words (`Refused`); so is one holding a folder that cannot be listed but can be entered, or that its owner could
open again (in a writable folder), since what it holds cannot be checked. The same walk, through the run's read-only
folders and the bind-backs too, finds the Unix sockets, each one bind, counted with the linked files against
`MOST_BINDS`. A walk
costs one `lstat` a file, about 6 microseconds a file when the tree is in memory (D15: 294 ms for 50,000), more from
a cold disk. Nothing is cached: anything outside the sandbox (an install the user runs, the git tool) can add a link
or a repository between two commands, and nothing cheaper tells, so each command walks again. The git tool (WP-178)
takes the repositories a folder holds by the same walk (`repositories`).

**Files that may hold secrets** (WP-191, decided by the user on 2026-12-05): the same walk, through every folder of the
run (writable or read-only; not the bind-backs, toolchains that hold none, nor `.git`, which it does not enter), finds
the files whose paths match the patterns the file tools ask about (`tools.os.secret`: `SECRET_PATTERNS` and the user's
`agent.guarded_files`, one definition), and each is covered by `/dev/null`, as a socket is, after every other bind,
so that a writable or read-only bind cannot uncover it. A command then sees a character device that it cannot open,
to read or to write ("Permission denied": bubblewrap's binds are `nodev`), nor remove, rename or replace (the mount is
busy); renaming a folder above it takes the mount along, still covered. A folder everything under which matches (a
pattern ending in `/*`, as `.ssh/*`) is covered whole by an empty tmpfs made read-only, so that a file a command
writes there is refused rather than lost; the walk still goes through it, for the next point. A file with more than
one name, one of them covered, has its other names met by the walk covered too; a name outside the walked folders is
not known (the run's links out, above, are read-only, not covered). A link whose name matches has its target covered
where that lies in the run's folders and their flag covers it (bubblewrap would bind over the target anyway, and a
link that leads nowhere would fail the command or make a file); one that leads out of them is left (the home folder
is hidden unless `agent.hide_home` is off, and then every file there can be read). A link whose target matches has
that target covered by its own path, which reading through the link reaches. Each granted folder decides for the
files that the deepest grant holds (`paths.Grant.show_secrets`: the folder's switch, off by default; a folder granted
for one run alone has none and is covered); a folder that would be covered whole and holds another granted folder is
covered file by file. What `.git` holds is not covered: no pattern matches there, and it stays readable, read-only.
Past `MOST_COVERS` the command is refused, in words, as it is past the walk's own bounds: never run uncovered. **A
file that appears after the command starts** (a command that writes a `.env`, or renames a file to such a name) is not
covered: that command made it, or could already read it. **Not contained** (ask by rule), nothing is covered: a
command that names such a file asks every time (`tools.os_shell`), and the mode's words say commands can read them.

**The contained form** (`form`) is the runner's (`tools.runner.Form`): the profile, then `/bin/sh -c`, and where the
command runs, in words for the model: the network, the folders made read-only for linked files (and a writable folder
of the run that one of them covers), and how many sockets were covered. The ending is the runner's: `reaper.end` on bubblewrap's one PID, which takes
everything inside with it (`--unshare-pid`, `--die-with-parent`).

**Bind-backs** (C32): `BIND_BACKS` is the shipped table of toolchains and the folders each keeps in the home folder,
none of which holds credentials. `suggest` gives those whose marker is in a folder and whose folder exists, and that
the user has not confirmed. A confirmed bind-back is a row of `agent_folder_binds` (`agent_folders`); a suggestion is
none, made again each time it is asked for (WP-183 shows it and confirms it). Only confirmed ones reach the profile.

**Landlock** (D15, decided on 2026-11-28): where the kernel has ABI `LANDLOCK_SOCKETS`, a folder with the network on
was to reach the internet and not this computer's own services. The rules are not built (step 7, left open): the
kernel's ABI is read (`System.landlock_abi`) and kept with the start-up check, and with the network on a command
reaches services on this computer and on the local network whatever the ABI, as `local_services` says.

**The check** (`check`) runs the profile once, with a real folder and the command `true`, through `reaper.spawn`, for
at most `CHECK_SECONDS`; a sandbox that outlasts it is ended by `reaper.end`, its one PID. It answers with the mode:
contained; natively, where it fails, "ask by rule" (decision 2); in the Flatpak, where bubblewrap cannot start, no
`shell` (C38), and nothing is started. A failure's cause is told apart by what the system says (`System`), not by
bubblewrap's message, which differs for the same refusal with the arguments; that message is kept for the log only.
`decide` is the daemon's, as it starts and when `agent.contain` changes: the check, or "ask by rule" without starting
anything when that setting is off.

What the model reads is English; what a person reads is translated.
"""
import ctypes
import logging
import os
import re
import shutil
import stat
import tempfile
import time
from dataclasses import dataclass
from gettext import gettext as _
from typing import Any, Iterable, NamedTuple, Optional

from .. import flatpak
from ..engine import reaper
from ..settings_registry import HIDE_HOME
from . import paths
from .os import guarded as patterns
from .runner import Form

log = logging.getLogger(__name__)

BWRAP = '/usr/bin/bwrap'
CHECK_SECONDS = 5.0
# How long `reaper.end` waits after SIGTERM, and after SIGKILL, for a check that outlasted its time.
ENDING_SECONDS = (0.0, 1.0)
KILL_SECONDS = 2.0
APPARMOR_FOLDER = '/etc/apparmor.d'
SNAP_DATA = '/var/snap'
# What the profile hides or makes anew: a folder of a run that is or holds one of `HIDDEN` would bring it back, bound
# over it; and one inside `SYSTEM` is the system's own (a folder inside `/tmp` or `/var/snap` is bound alone, over
# the tmpfs).
HIDDEN = ('/tmp', '/run', '/proc', '/dev', '/sys', SNAP_DATA)
SYSTEM = ('/proc', '/dev', '/sys', '/run')
RESOLV_CONF = '/etc/resolv.conf'
# The most read-only binds for linked files and sockets (C33), and how far a walk of a run's folders goes: entries,
# and seconds.
MOST_BINDS = 100
# The most files and folders that may hold secrets the profile covers, each one more mount and three more arguments.
MOST_COVERS = 2000
WALK_ENTRIES = 200_000
WALK_SECONDS = 10.0
# The bytes of a `.git` file read for the folder it names.
GITDIR_BYTES = 4096
# The Landlock ABI that can refuse a Unix socket by path, and Landlock's call for its ABI (the same number on every
# architecture), asked with `LANDLOCK_CREATE_RULESET_VERSION`.
LANDLOCK_SOCKETS = 9
LANDLOCK_CREATE_RULESET = 444
LANDLOCK_CREATE_RULESET_VERSION = 1

CONTAINED, ASK_BY_RULE, NO_SHELL = 'contained', 'ask_by_rule', 'no_shell'
FLATPAK, MISSING, USERNS_OFF, APPARMOR, OTHER, SWITCHED_OFF = (
    'flatpak', 'missing', 'userns_off', 'apparmor', 'other', 'switched_off')
# Why a folder is refused for commands (`Refused.reason`).
NO_FOLDER, TOO_LARGE, TOO_LINKED, STOPPED = 'no_folder', 'too_large', 'too_linked', 'stopped'
HIDES, GIT, OWN, CHANGED, UNREADABLE, SOCKETS = 'hides', 'git', 'own', 'changed', 'unreadable', 'sockets'
TOO_GUARDED = 'too_guarded'

# Where a contained command runs, in words for the model and the record (CF6).
NO_NETWORK = 'in a sandbox with no network'
NETWORK = ('in a sandbox with the network on, from which services on this computer and on the local network, a model '
           'server among them, can be reached')

# Toolchains and the folders under the home folder each keeps its programs or its downloads in (C32): (name, marker
# files at the top of a project, the folder relative to the home folder). None holds credentials; each line says why.
BIND_BACKS = (
    # rustup's toolchains and its settings file: compilers and standard libraries, no tokens (cargo keeps those in
    # ~/.cargo/credentials.toml, which is not bound).
    ('rustup', ('Cargo.toml', 'rust-toolchain', 'rust-toolchain.toml'), '.rustup'),
    # cargo's installed programs (`cargo`, `rustc` as rustup's proxies): programs only; ~/.cargo itself is not bound.
    ('cargo', ('Cargo.toml',), '.cargo/bin'),
    # The Node versions nvm installed, with their global packages: programs only; npm's tokens are in ~/.npmrc.
    ('nvm', ('package.json', '.nvmrc'), '.nvm/versions'),
    # pyenv: its own scripts, its shims and the Python versions it built; it keeps no tokens (pip's are in
    # ~/.pypirc and ~/.config/pip, not bound).
    ('pyenv', ('.python-version',), '.pyenv'),
    # Go's module cache: downloaded module sources, read-only by Go's own design; no tokens (those are in ~/.netrc
    # or a credential helper).
    ('go', ('go.mod',), 'go/pkg/mod'),
    # deno's program: one binary; deno takes its tokens from DENO_AUTH_TOKENS, never from this folder.
    ('deno', ('deno.json', 'deno.jsonc'), '.deno/bin'),
)


class Check(NamedTuple):
    """What the start-up check found: the mode; on failure its cause and the words for the user; for the log, what
    bubblewrap said (its exit status and last line, or that it ran out of time); and the kernel's Landlock ABI, 0
    where it has none."""
    mode: str
    cause: Optional[str] = None
    sentence: str = ''
    detail: str = ''
    landlock: int = 0


class Refused(Exception):
    """A folder in which commands cannot be contained: the words, in English, are for the model and the log;
    `sentence` is a person's, translated; `reason` is one of `NO_FOLDER`, `TOO_LARGE`, `TOO_LINKED`, `STOPPED`,
    `HIDES`, `GIT`, `OWN`, `CHANGED`, `UNREADABLE`, `SOCKETS`, `TOO_GUARDED`."""

    def __init__(self, words: str, reason: str, sentence: str = ''):
        super().__init__(words)
        self.reason, self.sentence = reason, sentence or words


@dataclass(frozen=True)
class Call:
    """What one contained command is given: the run's folders (`paths.Folders`: the working folder, the grants, and
    Tureen's own folders), the home folder (resolved), where it starts (the working folder when None), whether its
    folder's network is on, whether the home folder is hidden (`agent.hide_home`), the bind-backs the user
    confirmed for the working folder, and the patterns of files that hold secrets the user added
    (`agent.guarded_files`, beside `tools.os.SECRET_PATTERNS`)."""
    folders: paths.Folders
    home: str
    cwd: Optional[str] = None
    network: bool = False
    hide_home: bool = True
    binds: tuple = ()
    guarded: tuple = ()


class Scan(NamedTuple):
    """What a walk of a run's folders found to cover: every `.git` (and the folder a `.git` file names), and the
    linked files merged into folders, to bind read-only; how many ordinary files those folders made read-only; the
    Unix sockets, each covered by `/dev/null`; and the files that may hold secrets, each covered by `/dev/null`, and
    the folders everything under which may, each covered by an empty read-only tmpfs."""
    gits: tuple = ()
    links: tuple = ()
    made_read_only: int = 0
    sockets: tuple = ()
    guarded: tuple = ()
    guarded_folders: tuple = ()

    @property
    def covered(self) -> int:
        """How many files and folders that may hold secrets are covered."""
        return len(self.guarded) + len(self.guarded_folders)


class System:
    """The facts the profile and the check read, one method each, so that a test can give its own."""

    def in_flatpak(self) -> bool:
        return flatpak.in_flatpak()

    def exists(self, path: str) -> bool:
        return os.path.exists(path)

    def is_dir(self, path: str) -> bool:
        return os.path.isdir(path)

    def sysctl(self, name: str) -> Optional[str]:
        try:
            with open('/proc/sys/' + name.replace('.', '/'), encoding='ascii') as file:
                return file.read().strip()
        except OSError:
            return None

    def apparmor_attaches(self, path: str) -> bool:
        """Whether a profile in `APPARMOR_FOLDER` attaches to `path`, as Ubuntu's `bwrap-userns-restrict` does to
        `/usr/bin/bwrap`."""
        heading = re.compile(r'^\s*profile\s+\S+\s+' + re.escape(path) + r'(\s|$)', re.M)
        try:
            names = sorted(os.listdir(APPARMOR_FOLDER))
        except OSError:
            return False
        for name in names:
            try:
                with open(os.path.join(APPARMOR_FOLDER, name), encoding='utf-8', errors='replace') as file:
                    if heading.search(file.read()):
                        return True
            except OSError:
                continue  # a folder, or a file this user cannot read
        return False

    def real_path(self, path: str) -> str:
        return os.path.realpath(path)

    def landlock_abi(self) -> int:
        """The kernel's Landlock ABI, by Landlock's own call for it (it makes nothing); 0 where the kernel, or a
        filter around this process, has none. Nothing in /sys says the ABI, only whether Landlock is on."""
        try:
            libc = ctypes.CDLL(None, use_errno=True)
            found = libc.syscall(LANDLOCK_CREATE_RULESET, None, ctypes.c_size_t(0),
                                 ctypes.c_uint32(LANDLOCK_CREATE_RULESET_VERSION))
        except (OSError, AttributeError):
            return 0
        return found if isinstance(found, int) and found > 0 else 0

    def spawn(self, args: list, **options) -> reaper.Child:
        return reaper.spawn(args, **options)


def hides_home(settings: Optional[dict]) -> bool:
    """Whether a run's `settings` hide the home folder from its commands (`agent.hide_home`, on unless set off)."""
    return (settings or {}).get(HIDE_HOME) is not False


def local_services() -> str:
    """What a person is told of a folder whose network is on, on its switch and on every card: services on this
    computer are reachable. True on every kernel until Landlock's rules are built (see the module)."""
    return _('With the network on, commands in this folder can also reach services on this computer and on the local '
             'network, a model server among them.')


def contained_sentence(hide_home: bool) -> str:
    """Where contained commands run and what they reach, as `folders/list` says it (CF6), with the home folder
    hidden from them or not (`agent.hide_home`)."""
    if hide_home:
        return _('Commands run in a sandbox: they can change only the run’s folders, they see neither your home folder '
                 'nor Tureen’s own data, and the network is off unless a folder turns it on.')
    return _('Commands run in a sandbox: they can change only the run’s folders and can read the rest of your home '
             'folder, keys and passwords kept there included, but not Tureen’s own data. The network is off unless a '
             'folder turns it on; there, a command can send out what it reads.')


def suggest(folder: str, home: str, confirmed: Iterable[str] = (), system: Optional[System] = None) -> tuple:
    """The bind-backs to suggest for `folder`: from `BIND_BACKS`, each whose marker is at the top of `folder` and
    whose folder exists under `home`, full paths, less those `confirmed`."""
    system = system or System()
    kept = {os.path.normpath(path) for path in confirmed}
    found = []
    for _name, markers, under in BIND_BACKS:
        path = os.path.join(home, under)
        if path not in kept and path not in found and system.is_dir(path) \
                and any(system.exists(os.path.join(folder, marker)) for marker in markers):
            found.append(path)
    return tuple(found)


def _writable(folders: paths.Folders) -> list:
    return [grant.path for grant in folders.granted if grant.trust != 'read_only']


def _binds(call: Call) -> list:
    """The bind-backs of `call` the profile uses: none with the home folder shown; else each stored one that may be
    bound (`paths.bind_fault`), a row written before that check skipped with a line in the log."""
    if not call.hide_home:
        return []
    kept = []
    for path in call.binds:
        fault = paths.bind_fault(path, call.home, call.folders.own)
        if fault is None:
            kept.append(path)
        else:
            log.warning('The folder %r bound back is skipped (%s): it may not be bound back', path, fault)
    return kept


class _TooLarge(Exception):
    pass


class _Unreadable(Exception):
    pass


def _stopped(cancel: Any) -> bool:
    return cancel is not None and cancel.is_cancelled()


def fit(call: Call, system: Optional[System] = None):
    """Refused, in words, for a run whose folders a command may not be given (see the module): one that is, holds or
    lies inside what the profile hides (`HIDDEN`, `SYSTEM`); one that is or lies inside a `.git`; a writable one that
    holds one of Tureen's own folders that exists."""
    system = system or System()
    for grant in call.folders.granted:
        folder = grant.path
        hidden = next((path for path in HIDDEN if paths.within(path, folder)), None) or \
            next((path for path in SYSTEM if paths.within(folder, path)), None)
        if hidden is not None:
            raise Refused(f'Commands cannot run with {folder} among their folders: it is, holds or lies inside '
                          f'{hidden}, which the sandbox keeps out of their reach.', HIDES,
                          _('Commands cannot run with {folder} among their folders: it is, holds or lies inside '
                            '{path}, which the sandbox keeps out of their reach.').format(folder=folder, path=hidden))
        if paths.is_git(folder):
            raise Refused(f'Commands cannot run with {folder} among their folders: it is or lies inside a .git '
                          'folder, which commands may not change.', GIT,
                          _('Commands cannot run with {folder} among their folders: it is or lies inside a .git '
                            'folder, which commands may not change.').format(folder=folder))
        if grant.trust == 'read_only':
            continue
        own = next((path for path in call.folders.own if path != folder and paths.within(path, folder)
                    and system.is_dir(path)), None)
        if own is not None:
            raise Refused(f'Commands cannot run with {folder} among their folders: it is writable and holds {own}, '
                          'one of Tureen\'s own folders, which a command could move out from under its hiding. A '
                          'narrower folder, or this one read-only, can be given.', OWN,
                          _('Commands cannot run with {folder} among their folders: it holds {own}, Tureen’s own '
                            'data or settings, which a command could move out of hiding. Grant a narrower folder, '
                            'or make this one read-only.').format(folder=folder, own=own))


def scan(folders: paths.Folders, cancel: Any = None, entries: int = WALK_ENTRIES, seconds: float = WALK_SECONDS,
         budget: int = MOST_BINDS, binds: Iterable[str] = (), guarded: Iterable[str] = (),
         most: int = MOST_COVERS) -> Scan:
    """Walk the folders of a run and say what to bind read-only and what to cover (see the module): in its writable
    folders `.git` and the files linked to outside; in those, its read-only folders and the bind-backs `binds`, Unix
    sockets; in the run's folders, the files that may hold secrets (`tools.os.SECRET_PATTERNS` and the user's
    `guarded`) where the deepest grant that holds them does not show them (`paths.Grant.show_secrets`). Refused, in
    words, for a folder the walk cannot finish or list, whose linked files and sockets need more than `budget` binds,
    or whose files that may hold secrets are more than `most`; `cancel` (anything with `is_cancelled()`) stops it, as
    `Refused` too."""
    writable = sorted(dict.fromkeys(_writable(folders)))
    granted = {grant.path: grant for grant in folders.granted}
    read_only = sorted(path for path in granted if path not in writable)
    others = sorted(path for path in dict.fromkeys(binds) if path not in granted)
    walk = _Walk(writable, set(granted), tuple(folders.own), cancel, time.monotonic() + seconds, entries,
                 patterns(tuple(str(pattern) for pattern in guarded)))
    links: list = []
    made, root = 0, ''
    try:
        for root in writable:
            walk.folder(root, True, covering=not granted[root].show_secrets)
        for root in read_only:
            walk.folder(root, False, covering=not granted[root].show_secrets)
        for root in others:
            walk.folder(root, False, run=False)
        if len(walk.sockets) > budget:
            raise Refused(f'Commands cannot run with {root} among their folders: their folders hold '
                          f'{len(walk.sockets)} Unix sockets, more than the {budget} the sandbox can cover.',
                          SOCKETS, _('Commands cannot run with {folder} among their folders: they hold more sockets '
                                     'than the sandbox can cover.').format(folder=root))
        each = max(1, (budget - len(walk.sockets)) // max(1, len(writable)))
        for root in writable:
            units, lost = walk.merged(root, each)
            if units is None or len(links) + len(units) + len(walk.sockets) > budget:
                raise Refused(f'Commands cannot run in {root}: it holds files with other names outside the folders a '
                              f'command may change in more places than {budget} read-only folders can cover, so a '
                              'command could change those files. Use a smaller folder, or remove the links.',
                              TOO_LINKED,
                              _('Commands cannot run in {path}: it holds files that also have names outside it, in '
                                'too many places to keep them from being changed. Grant a smaller folder, or remove '
                                'the links.').format(path=root))
            links += units
            made += lost
    except _Unreadable as unreadable:
        path = str(unreadable)
        raise Refused(f'Commands cannot run with {root} among their folders: {path} cannot be listed, so what it '
                      'holds cannot be checked, and a command could still reach it.', UNREADABLE,
                      _('Commands cannot run with {folder} among their folders: {path} cannot be listed, so what it '
                        'holds cannot be checked.').format(folder=root, path=path)) from None
    except _TooLarge:
        if walk.hit == STOPPED:
            raise Refused('The command was stopped while its folders were being checked.', STOPPED) from None
        bound = f'{entries} entries' if walk.hit == 'entries' else f'{seconds:g} seconds'
        raise Refused(f'Commands cannot run with {root} among their folders: checking them for files linked to files '
                      f'outside, for sockets and for files that may hold secrets went past {bound}, and a command is '
                      'not run with such files uncovered. Use a smaller folder.', TOO_LARGE,
                      _('Commands cannot run in {path}: it is too large to check for files linked to files outside '
                        'it and for files that may hold secrets. Grant a smaller folder, or work in a smaller '
                        'one.').format(path=root)) from None
    # The bare repositories the records hold, where one no longer looks bare to the walk: bound read-only all the same.
    recorded = [path for path in folders.bare() if any(paths.within(path, root) for root in writable)
                and os.path.isdir(path) and not os.path.islink(path)]
    files, whole = walk.covers(folders)
    if len(files) + len(whole) > most:
        counted: dict = {}
        for path in (*files, *whole):
            holder = folders.where(path).grant
            if holder is not None:
                counted[holder.path] = counted.get(holder.path, 0) + 1
        root = max(counted, key=lambda path: counted[path]) if counted else folders.working or ''
        raise Refused(f'Commands cannot run with {root} among their folders: they hold {len(files) + len(whole)} '
                      f'files and folders that may hold secrets, more than the {most} the sandbox can hide, and a '
                      'command is not run with such files uncovered. Use a smaller folder, or the user can let '
                      'commands read such files in this folder.', TOO_GUARDED,
                      _('Commands cannot run in {path}: it holds more files that may hold secrets than the sandbox '
                        'can hide. Turn on Let Commands Read Secret Files for this folder, or grant a smaller '
                        'folder.').format(path=root))
    return Scan(tuple(dict.fromkeys([*walk.gits, *recorded])), tuple(links), made,
                tuple(dict.fromkeys(walk.sockets)), files, whole)


def repositories(folder: str, own: Iterable[str] = (), cancel: Any = None, entries: int = WALK_ENTRIES,
                 seconds: float = WALK_SECONDS) -> tuple:
    """Every entry named `.git` under `folder`, at any depth, a folder, a file or a link (its own path), and every
    folder that holds a bare repository's `HEAD`, `objects` and `refs` (`BARE`), sorted: the repositories it holds, by
    `scan`'s walk with its bounds, which enters no `.git` and none of Tureen's `own` folders (the git tool's record of a
    granted folder, WP-178). Refused, in words, as `scan` refuses a folder the walk cannot finish or list."""
    return git_entries(folder, own, cancel, entries, seconds)[0]


def git_entries(folder: str, own: Iterable[str] = (), cancel: Any = None, entries: int = WALK_ENTRIES,
                seconds: float = WALK_SECONDS) -> tuple:
    """(the repositories `folder` holds, as `repositories` gives them; every `.gitattributes` file in it, sorted), by
    one walk."""
    walk = _Walk([folder], {folder}, tuple(own), cancel, time.monotonic() + seconds, entries)
    try:
        walk.folder(folder, True)
    except _Unreadable as unreadable:
        raise Refused(f'{folder} cannot be looked through for repositories: {unreadable} cannot be listed.',
                      UNREADABLE, _('{folder} cannot be looked through for repositories: {path} cannot be listed.')
                      .format(folder=folder, path=str(unreadable))) from None
    except _TooLarge:
        if walk.hit == STOPPED:
            raise Refused('The call was stopped while the folder was looked through.', STOPPED) from None
        bound = f'{entries} entries' if walk.hit == 'entries' else f'{seconds:g} seconds'
        raise Refused(f'{folder} cannot be looked through for repositories: it went past {bound}. Use a smaller '
                      'folder.', TOO_LARGE, _('{folder} is too large to look through for repositories. Grant a smaller '
                                              'folder.').format(folder=folder)) from None
    return tuple(sorted(set(walk.named))), tuple(sorted(set(walk.attributes)))


# What a folder holding a bare repository has (the git tool's record, WP-178): `HEAD`, not a folder, and the folders
# `objects` and `refs`.
BARE = frozenset(('HEAD', 'objects', 'refs'))


def _parts(path: str) -> list:
    return [part.casefold() for part in path.split('/') if part]


class _Walk:
    """One walk of a run's folders: in the writable ones, each folder's linked and ordinary files and the `.git` met;
    in every one, the Unix sockets; in the run's own, where they are covered (`covering`), the files that may hold
    secrets by `guard` (`tools.os.Guarded`), the links named so, and the files with more than one name."""

    def __init__(self, roots: list, skip: set, own: tuple, cancel: Any, deadline: float, most: int,
                 guard: Any = None):
        self.roots, self.skip, self.own, self.cancel = roots, skip, own, cancel
        self.deadline, self.most = deadline, most
        self.guard = guard
        self.run = True  # whether the folder walked now is one of the run's (else a bind-back: sockets alone)
        self.covering = False  # whether the files that may hold secrets of the folder walked now are covered
        self.whole: dict = {}  # folder -> whether every file in it may hold secrets (one a granted folder lies in)
        self.hidden: set = set()  # folders covered whole, and every folder under one
        self.guarded: list = []  # the files to cover
        self.guarded_folders: list = []  # the folders to cover whole
        self.pointing: list = []  # links whose own names may hold secrets: their targets are covered (`covers`)
        self.shared: list = []  # (path, (device, inode)) of every other file with more than one name
        self.guarded_keys: set = set()  # (device, inode) of the files covered with more than one name
        self.met = 0
        self.hit = ''  # the bound the walk went past: 'entries', 'seconds', or `STOPPED`
        self.gits: list = []
        self.named: list = []  # every entry named `.git` met in a writable folder, a link's own path too, and every
        # folder holding a bare repository's `HEAD`, `objects` and `refs` (`BARE`)
        self.attributes: list = []  # every `.gitattributes` met in a writable folder
        self.bare: dict = {}  # folder -> the names of `BARE` met in it
        self.sockets: list = []
        self.parent: dict = {}  # folder -> the folder it is in (None for a root)
        self.top: dict = {}  # folder -> the root its walk began at
        self.ordinary: dict = {}  # folder -> its files with one name
        self.linked: dict = {}  # folder -> [(path, (device, inode))] of its files with more than one
        self.names: dict = {}  # (device, inode) -> [the names met, the count of names]

    def _look(self):
        self.met += 1
        if self.met > self.most:
            self.hit = 'entries'
        elif self.met % 256 == 0 and _stopped(self.cancel):
            self.hit = STOPPED
        elif self.met % 256 == 0 and time.monotonic() > self.deadline:
            self.hit = 'seconds'
        if self.hit:
            raise _TooLarge()

    def _unlisted(self, folder: str, writable: bool):
        """A folder that cannot be listed: refused (`_Unreadable`) where a command could still reach what it holds
        (it may be entered) or change that (in a writable folder, its owner can give it back its mode); left where
        neither (another user's folder, closed to this one)."""
        try:
            mine = os.stat(folder).st_uid == os.getuid()
        except OSError:
            return  # gone since it was met
        if os.access(folder, os.X_OK) or writable and mine:
            raise _Unreadable(folder)

    def folder(self, root: str, writable: bool, run: bool = True, covering: bool = False):
        """Walk down from `root`: a writable folder of the run (`.git`, linked files and sockets) or a read-only one
        (sockets), both with the files that may hold secrets where `covering`; or a bind-back (`run` False: sockets
        alone)."""
        self.run = run
        self.covering = covering and run and self.guard is not None
        if self.covering:
            self.whole[root] = self.guard.folder(root)
        if writable:
            self.parent[root], self.top[root] = None, root
        waiting = [root]
        while waiting:
            folder = waiting.pop()
            if writable:
                self.ordinary[folder], self.linked[folder] = 0, []
            try:
                listing = os.scandir(folder)
            except FileNotFoundError:
                continue
            except OSError:
                self._unlisted(folder, writable)
                continue
            with listing:
                while True:
                    try:
                        entry = next(listing)
                    except StopIteration:
                        break
                    except OSError:
                        self._unlisted(folder, writable)
                        break
                    self._look()
                    try:
                        self._entry(entry, folder, root, writable, waiting)
                    except OSError:
                        continue  # gone since it was listed
            if writable and self.bare.pop(folder, None) == BARE:
                self.named.append(folder)
                self.gits.append(folder)  # a bare repository: bound read-only, as a `.git` is

    def _entry(self, entry: os.DirEntry, folder: str, root: str, writable: bool, waiting: list):
        path = entry.path
        if writable and entry.name in BARE and (entry.name == 'HEAD') != entry.is_dir(follow_symlinks=False):
            self.bare.setdefault(folder, set()).add(entry.name)
        if writable and entry.name == '.gitattributes':
            self.attributes.append(path)
        if entry.name.casefold() == '.git':
            if writable:
                self.named.append(path)
                self._git(entry)
        elif entry.is_dir(follow_symlinks=False):
            if path not in self.skip and not any(paths.within(path, own) for own in self.own):
                if writable:
                    self.parent[path], self.top[path] = folder, root
                if folder in self.hidden:
                    self.hidden.add(path)
                elif self.covering and (self.whole.get(folder) or self.guard.ends(_parts(path))):
                    if any(paths.within(granted, path) for granted in self.skip):
                        self.whole[path] = True  # a granted folder inside it decides for itself: covered file by file
                    else:
                        self.guarded_folders.append(path)
                        self.hidden.add(path)
                waiting.append(path)
        elif entry.is_file(follow_symlinks=False):
            if not writable and not self.run:
                return
            found = entry.stat(follow_symlinks=False)
            hidden = folder in self.hidden
            guarded = hidden or self.covering and (self.whole.get(folder) or self.guard.name(path))
            if guarded and not hidden:
                self.guarded.append(path)
            if found.st_nlink > 1:
                key = (found.st_dev, found.st_ino)
                if guarded:
                    self.guarded_keys.add(key)
                else:
                    self.shared.append((path, key))
            if not writable:
                return
            if found.st_nlink > 1:
                self.names.setdefault(key, [0, found.st_nlink])[0] += 1
                self.linked[folder].append((path, key))
            else:
                self.ordinary[folder] += 1
        elif entry.is_symlink():
            if self.covering and folder not in self.hidden and (
                    self.whole.get(folder) or self.guard.name(path) or self.guard.ends(_parts(path))):
                self.pointing.append(path)
        elif stat.S_ISSOCK(entry.stat(follow_symlinks=False).st_mode):
            self.sockets.append(path)

    def _git(self, entry: os.DirEntry):
        """A `.git`: a folder or a file bound read-only where it is; the folder a file or a link names, when it lies
        in a writable folder of the run and not already under a `.git`."""
        path = entry.path
        if entry.is_symlink():
            named: Optional[str] = os.path.realpath(path)
        else:
            self.gits.append(path)
            named = None
            if entry.is_file(follow_symlinks=False):
                fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK | os.O_CLOEXEC)
                try:
                    first = os.read(fd, GITDIR_BYTES).decode('utf-8', 'replace').splitlines()[:1]
                finally:
                    os.close(fd)
                if first and first[0].startswith('gitdir:'):
                    named = os.path.realpath(os.path.join(os.path.dirname(path), first[0][7:].strip()))
        if named is not None and os.path.exists(named) and not paths.is_git(named) \
                and any(paths.within(named, root) for root in self.roots):
            self.gits.append(named)

    def covers(self, folders: paths.Folders) -> tuple:
        """(the files to cover, the folders to cover whole), sorted: the files that may hold secrets met; every other
        name met of one with more than one name; and the target of a link named so, where it lies in a folder of the
        run that covers its files (the deepest grant that holds it), a file, or a folder that is no granted folder and
        holds none. Nothing inside a folder covered whole."""
        files = set(self.guarded) | {path for path, key in self.shared if key in self.guarded_keys}
        whole = set(self.guarded_folders)
        for link in self.pointing:
            target = os.path.realpath(link)
            holder = folders.where(target).grant
            if holder is None or holder.show_secrets or target == holder.path:
                continue
            if os.path.isfile(target):
                files.add(target)
            elif os.path.isdir(target) and not any(paths.within(granted, target) for granted in self.skip):
                whole.add(target)
        whole = {path for path in whole if not any(paths.within(path, other) and path != other for other in whole)}
        files = {path for path in files if not any(paths.within(path, folder) for folder in whole)}
        return tuple(sorted(files)), tuple(sorted(whole))

    def merged(self, root: str, budget: int) -> tuple:
        """(The read-only binds for `root`'s linked files, merged to `budget`; the ordinary files they make
        read-only), or (None, 0) where that needs `root` itself."""
        folders = [folder for folder in self.parent if self.top[folder] == root]
        out = {key for key, (met, count) in self.names.items() if met < count}
        below_linked = {folder: sum(1 for _path, key in self.linked.get(folder, ()) if key in out)
                        for folder in folders}
        below_ordinary = {folder: self.ordinary.get(folder, 0) + len(self.linked.get(folder, ())) - below_linked[folder]
                          for folder in folders}
        kids: dict = {}
        for folder in reversed(folders):  # a folder is listed after the one it is in
            up = self.parent[folder]
            if up is not None and folder != root:
                below_linked[up] += below_linked[folder]
                below_ordinary[up] += below_ordinary[folder]
                if below_linked[folder]:
                    kids.setdefault(up, []).append(folder)
        if not below_linked.get(root):
            return [], 0
        units: list = []
        waiting = [root]
        while waiting:
            folder = waiting.pop()
            if below_linked[folder] and not below_ordinary[folder]:
                units.append(folder)
                continue
            units += [path for path, key in self.linked.get(folder, ()) if key in out]
            waiting += kids.get(folder, ())
        if root in units:
            return None, 0
        units = sorted(set(units))
        while len(units) > budget:
            if _stopped(self.cancel):
                self.hit = STOPPED
            elif time.monotonic() > self.deadline:
                self.hit = 'seconds'
            if self.hit:
                raise _TooLarge()
            under: dict = {}
            for unit in units:
                folder = os.path.dirname(unit)
                while folder != root and self._in(folder, root):
                    under.setdefault(folder, []).append(unit)
                    folder = os.path.dirname(folder)
            best = None
            for folder, held in under.items():
                if len(held) < 2:
                    continue
                lost = below_ordinary[folder] - sum(below_ordinary.get(unit, 0) for unit in held)
                key = ((len(held) - 1) / (lost + 1), folder.count('/'))
                if best is None or key > best[0]:
                    best = (key, folder, held)
            if best is None:
                return None, 0
            _key, folder, held = best
            units = sorted((set(units) - set(held)) | {folder})
        return units, sum(below_ordinary.get(unit, 0) for unit in units)

    @staticmethod
    def _in(path: str, root: str) -> bool:
        return path.startswith(root.rstrip('/') + '/')


def _under(path: str, folders: Iterable[str]) -> bool:
    return any(paths.within(path, folder) for folder in folders)


def arguments(call: Call, found: Scan = Scan(), system: Optional[System] = None) -> list:
    """The arguments that start a command for `call`, contained (see the module), with what `scan` `found` covered;
    the command line follows them. Pure, but for the facts `system` gives: whether `/var/snap` and each of Tureen's
    own folders exist, and where `/etc/resolv.conf` leads; a stored bind-back that may not be bound is left out, and
    logged."""
    system = system or System()
    folders = call.folders
    working = folders.working
    hidden = ['/tmp', '/run'] + ([call.home] if call.hide_home else [])
    if system.is_dir(SNAP_DATA):
        hidden.append(SNAP_DATA)
    args = [BWRAP, '--ro-bind', '/', '/', '--dev', '/dev', '--proc', '/proc']
    for folder in hidden:
        args += ['--tmpfs', folder]
    if call.network:
        target = system.real_path(RESOLV_CONF)
        if target != RESOLV_CONF and _under(target, hidden):
            args += ['--ro-bind-try', target, target]
    binds = _binds(call)
    for path in binds:
        args += ['--ro-bind-try', path, path]
    grants = sorted(folders.granted, key=lambda grant: (grant.path.count('/'), grant.path != working, grant.path))
    for grant in grants:
        args += ['--ro-bind' if grant.trust == 'read_only' else '--bind', grant.path, grant.path]
    for path in (*found.links, *found.gits):
        args += ['--ro-bind', path, path]
    for path in found.sockets:
        args += ['--ro-bind', '/dev/null', path]
    for path in found.guarded:
        args += ['--ro-bind', '/dev/null', path]
    for path in found.guarded_folders:
        args += ['--tmpfs', path, '--remount-ro', path]
    seen = [grant.path for grant in grants] + binds
    for own in folders.own:
        if system.is_dir(own) and (not _under(own, hidden) or _under(own, seen)):
            args += ['--tmpfs', own]
    args += ['--unshare-user', '--unshare-pid'] + ([] if call.network else ['--unshare-net'])
    args += ['--unshare-ipc', '--new-session', '--die-with-parent', '--cap-drop', 'ALL',
             '--chdir', call.cwd or working or '/', '--']
    return args


def form(call: Call, system: Optional[System] = None, cancel: Any = None, budget: int = MOST_BINDS) -> Form:
    """The runner's contained form for `call` (`prepared`)."""
    return prepared(call, system, cancel, budget)[0]


def prepared(call: Call, system: Optional[System] = None, cancel: Any = None, budget: int = MOST_BINDS) -> tuple:
    """(the runner's contained form for `call`, `tools.runner.Form`: the profile, then `/bin/sh -c`, and where it
    runs, in words; what the walk found, `Scan`, whose `covered` the shell tool tells). The run's folders are checked
    (`fit`) and walked (`scan`) first, and just before the arguments are made every path to be bound is looked at
    again (`_still`). Refused, in words, for a call with no working folder and for folders that cannot be
    contained."""
    folders, working = call.folders, call.folders.working
    if working is None:
        raise Refused('A command needs a working folder, and this run has none.', NO_FOLDER)
    fit(call, system)
    binds = _binds(call)
    found = scan(folders, cancel, budget=budget, binds=binds, guarded=call.guarded)
    _still(call, binds, found)
    where = NETWORK if call.network else NO_NETWORK

    def shown(items: list) -> str:
        named = [os.path.relpath(path, working) if paths.within(path, working) else path
                 for path in items]
        return ', '.join(named[:5]) + (f' and {len(named) - 5} more' if len(named) > 5 else '')
    if found.links:
        where += '; read-only there, since they hold files that also have names outside: ' + shown(list(found.links))
        covered = [grant.path for grant in folders.granted if grant.trust != 'read_only'
                   and any(paths.within(grant.path, unit) and grant.path != unit for unit in found.links)]
        if covered:
            where += '; so these folders of the run are read-only for commands too: ' + shown(covered)
    if found.sockets:
        where += (f'; {len(found.sockets)} Unix socket{"s" if len(found.sockets) > 1 else ""} in its folders '
                  'covered, out of reach')
    return Form(tuple(arguments(call, found, system) + ['/bin/sh', '-c']), where), found


def _real(path: str, folder: bool) -> bool:
    """Whether `path` is still what was checked: reached from `/` one part at a time through no link
    (`paths.open_checked`, `O_NOFOLLOW` at every part), and a folder (`folder`) or at least not a link."""
    try:
        fd = paths.open_checked(path, getattr(os, 'O_PATH', os.O_RDONLY))
    except (OSError, ValueError):
        return False
    try:
        mode = os.fstat(fd).st_mode
    finally:
        os.close(fd)
    return stat.S_ISDIR(mode) if folder else not stat.S_ISLNK(mode)


def _still(call: Call, binds: list, found: Scan):
    """Refused, in words, when a path to be bound is no longer what was granted or found: a folder of the run or a
    bind-back that a link stands in place of, or through a link; a read-only bind (a merged folder, a `.git`, a
    socket, a file or folder that may hold secrets) the same, or gone. A bind-back that is not there is left to bubblewrap (`--ro-bind-try`)."""
    changed = [grant.path for grant in call.folders.granted if not _real(grant.path, True)]
    changed += [path for path in binds if os.path.lexists(path) and not _real(path, True)]
    changed += [path for path in (*found.links, *found.gits, *found.sockets, *found.guarded) if not _real(path, False)]
    changed += [path for path in found.guarded_folders if not _real(path, True)]
    if changed:
        raise Refused(f'Commands cannot run: {changed[0]} is no longer the folder or file that was granted or found: '
                      'a link stands in its place, or on the way to it.', CHANGED,
                      _('Commands cannot run: {path} is no longer the folder that was granted, because a link '
                        'stands in its place.').format(path=changed[0]))


def decide(enabled: bool = True, folder: Optional[str] = None, home: Optional[str] = None, own: Iterable[str] = (),
           system: Optional[System] = None, seconds: float = CHECK_SECONDS) -> Check:
    """The mode commands are in, as the daemon decides it as it starts and when `agent.contain` changes: in the
    Flatpak no shell, whatever the setting; with the setting off, "ask by rule", with nothing started; else the
    check. With the kernel's Landlock ABI."""
    system = system or System()
    landlock = system.landlock_abi()
    if not enabled and not system.in_flatpak():
        return Check(ASK_BY_RULE, SWITCHED_OFF, _('Commands are not contained, because containing them is switched '
                                                  'off. Each command asks before it runs, by your rules.')
                     + ' ' + readable(), landlock=landlock)
    return check(folder, home, system, seconds, own)._replace(landlock=landlock)


def check(folder: Optional[str] = None, home: Optional[str] = None, system: Optional[System] = None,
          seconds: float = CHECK_SECONDS, own: Iterable[str] = ()) -> Check:
    """Run the profile once, in `folder` (a new empty one when none is given, removed after) with `home` hidden (the
    user's when none is given) and Tureen's `own` folders, and say what mode commands are in."""
    system = system or System()
    if system.in_flatpak():
        return Check(NO_SHELL, FLATPAK, _('Tureen runs as a Flatpak, where it cannot start its own sandbox for '
                                          'commands, so the agent has no shell tool there. The file tools still work.'))
    if not system.exists(BWRAP):
        return _ask(MISSING, _('Commands cannot be contained because bubblewrap is not installed at /usr/bin/bwrap. '
                               'Install the bubblewrap package to run them in a sandbox.'))
    made = folder is None
    folder = folder or tempfile.mkdtemp(prefix='tureen-check-')
    try:
        call = Call(paths.Folders(folder, (paths.Grant(folder, 'trusted'),), tuple(own)),
                    home or paths.home_folder())
        code, said = _run(arguments(call, Scan(), system) + ['true'], system, seconds)
    finally:
        if made:
            shutil.rmtree(folder, ignore_errors=True)
    if code == 0:
        return Check(CONTAINED)
    detail = f'bubblewrap did not end within {seconds:g} seconds' if code is None else \
        f'bubblewrap exited with {code}: {said}'
    if system.sysctl('user.max_user_namespaces') == '0' or system.sysctl('kernel.unprivileged_userns_clone') == '0':
        return _ask(USERNS_OFF, _('Commands cannot be contained because this system has user namespaces turned off '
                                  '(user.max_user_namespaces or kernel.unprivileged_userns_clone is 0).'), detail)
    path = system.real_path(BWRAP)
    if system.sysctl('kernel.apparmor_restrict_unprivileged_userns') == '1' and not system.apparmor_attaches(path):
        return _ask(APPARMOR, _('Commands cannot be contained because AppArmor does not allow {0} to create user '
                                'namespaces. Install the AppArmor profile for this path to run commands in a '
                                'sandbox.').format(path), detail)
    return _ask(OTHER, _('Commands cannot be contained because the sandbox did not start. Tureen’s log has '
                         'bubblewrap’s own message.'), detail)


def _ask(cause: str, reason: str, detail: str = '') -> Check:
    return Check(ASK_BY_RULE, cause, reason + ' ' + _('Until then, each command asks before it runs, by your rules.')
                 + ' ' + readable(), detail)


def readable() -> str:
    """What a person is told of commands that are not contained: nothing is hidden from them (WP-191)."""
    return _('Such a command can read every file you can, files that may hold secrets among them.')


def _run(args: list, system: System, seconds: float) -> tuple:
    """Start `args` and look at it until it ends, for at most `seconds`: (its exit status, the last line it wrote on
    standard error), or (None, '') when it was ended for outlasting that."""
    try:
        with open(os.devnull, 'r+b') as null:
            child = system.spawn(args, stdin=null, stdout=null, stderr=reaper.PIPE)
    except OSError as error:
        return -1, f'it could not be started: {error}'
    deadline = time.monotonic() + seconds
    pause = 0.002
    try:
        while (code := reaper.poll(child)) is None:
            if time.monotonic() >= deadline:
                reaper.end(child, ENDING_SECONDS, KILL_SECONDS)
                return None, ''
            time.sleep(pause)
            pause = min(pause * 2, 0.05)
        said = b''
        if child.stderr is not None:
            # Read without waiting: the child has ended, and what it wrote is in the pipe.
            os.set_blocking(child.stderr.fileno(), False)
            said = child.stderr.read() or b''
        lines = [line.strip() for line in said.decode('utf-8', 'replace').splitlines() if line.strip()]
        return code, lines[-1] if lines else ''
    finally:
        if child.stderr is not None:
            child.stderr.close()
