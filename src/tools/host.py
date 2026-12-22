"""Commands on this computer from inside the Flatpak (step 7, WP-187): where the user has given the Flatpak host
access (permission to talk to `org.freedesktop.Flatpak`), each command runs in this computer's own bubblewrap
(`/usr/bin/bwrap`) with WP-176's profile (`contain.arguments`), started by the Flatpak session helper's
`HostCommand` on a connection the daemon holds (`portal.Bus` with `HOST_SERVICE`, the watch-bus flag set, so that a
lost connection ends it); its end is taken from `HostCommandExited`, never from the end of its output; at its limit or
a stop it is ended by `HostCommandSignal(pid, SIGKILL, to_process_group=True)`.

**The interface** (introspected on the session bus with host access, Flatpak 1.16.6, object
`/org/freedesktop/Flatpak/Development`, interface `org.freedesktop.Flatpak.Development`, property `version` 1):
`HostCommand(in ay cwd_path, in aay argv, in a{uh} fds, in a{ss} envs, in u flags, out u pid)`,
`HostCommandSignal(in u pid, in u signal, in b to_process_group)`, the signal `HostCommandExited(u pid, u
exit_status)`, a wait status. The flags (D8's record and its run "gio_app_exits_watch_bus"): `CLEAR_ENV` 1, the host
process gets `envs` alone; `WATCH_BUS` 2, the helper ends the command when the caller's connection goes.

**One guarded function (CF8)**: `start` is the only place `HostCommand` is called. It takes a contained call
(`Contained`: the profile's inputs and the command; `GitCall`: the git tool's second fixed profile), builds the
bubblewrap arguments itself, and before it sends them asserts on the list it built what keeps the host safe
(`invariants`): the namespaces unshared, the PID one among them, `--die-with-parent`, `--new-session`, `/run` and the
home folder hidden, no network unless the folder's is on, every folder bound one the call was given. There is no way
to give it a program or a ready-made command line: the first argument is always `/usr/bin/bwrap`.

**The profile from inside the Flatpak.** `contain.arguments` asks a `System` about the computer; `HostSystem`
answers about the host: whether `/var/snap` is there and where `/etc/resolv.conf` leads, whether `/usr/bin/python3`
can be run (for WP-192's launcher) and the kernel's Landlock ABI, by a contained probe at the start-up check
(`probe`); Tureen's own folders, which the Flatpak shows at the host's own paths (`~/.var/app/<id>/…`,
`$XDG_RUNTIME_DIR/app/<id>`), and the run's folders through the folder as Tureen sees it (`paths.seen`). A folder of
the file dialog is bound at its real path, which Tureen has from the document portal's attribute and checks only
through the portal's view of it (`prepared`). A folder bound back (C32) that Tureen cannot see is left out, logged.
**Skills** (WP-301) are as `contain` has them, the home folder always hidden: a skill of the library or of the home
folder's places is at the same path on this computer. The administrator's place (`paths.SYSTEM_SKILLS`) the Flatpak
cannot see, so the probe says where it ends, and that is read once, as the daemon starts: one made later is not hidden
until Tureen is started again, and one removed later makes every command here fail until then, since bubblewrap cannot
make the folder its tmpfs needs on a read-only root. A further folder of skills is hidden where the Flatpak
sees it through a permission of its own; one under the runtime's own folders (`RUNTIME`) is not this computer's, and one
the Flatpak does not see cannot be told, so it stays in sight there, as any folder outside the home folder does.
The daemon's socket and the MCP bridge's (`$XDG_RUNTIME_DIR/app/<id>`, under `/run`) and Tureen's data (under the
home folder) are hidden by the profile's own `--tmpfs /run` and `--tmpfs $HOME`, and so are a native install's
folders on this computer (`NATIVE`, under the home folder: a granted folder that holds one gets its own `--tmpfs`, as
for Tureen's own, `native_folders`). With the network off a command has no way to the bridge's loopback listener. With it
on, where the launcher puts Landlock's rules on (the kernel has its network rules and this computer has
`/usr/bin/python3`), only through a port the rules let through; where they are not put on (no Landlock network
rules, or no Python on this computer), nothing holds a command back from the bridge's listener or any other service
on this computer, as natively without Landlock, and the folder's network switch says so (`contain.local_services`).

**A folder of the file dialog** is given to a command (and to the git tool) at its real place only where the
Documents portal on this computer is version 5 or later (`DOCUMENTS_LEAST`, read once at the start-up check: older
ones may take the attribute from the folder itself, where anything that could write it could have planted it), its
real place is known and ends in the name the dialog shows, and it does not lie inside another writable folder of the
run (whose folders above it Tureen cannot check through the portal's view); else it is as without host access, the
file tools alone (`dialog_fault`).

**What a host command inherits** besides `envs`: the session helper's user, its cgroup and limits (it runs under
`flatpak-session-helper.service`), a new session (the helper makes each command a session leader, and bubblewrap's
`--new-session` another), no terminal, and only the descriptors given: `/dev/null` (a pipe where the call keeps its input open, WP-266) and one
pipe. A command kept running past its call (WP-266) is as the portal's (`portal.launch`): started and watched on a
thread of its own, its process the session helper's, so no thread of the daemon's holds its life; the watch-bus flag
ends it if the daemon's connection goes.

**Headless**: Gio is loaded by `portal.Bus` alone, when a connection is made."""
import logging
import os
import re
import shutil
import tempfile
import threading
import time
from dataclasses import dataclass, replace
from gettext import gettext as _
from typing import Any, Callable, Iterable, NamedTuple, Optional

from . import contain, paths, portal, runner

log = logging.getLogger(__name__)

NAME = 'org.freedesktop.Flatpak'
PATH = '/org/freedesktop/Flatpak/Development'
INTERFACE = 'org.freedesktop.Flatpak.Development'
CLEAR_ENV = 1
WATCH_BUS = 2
FLAGS = CLEAR_ENV | WATCH_BUS
HOST_SERVICE = portal.Service(NAME, PATH, INTERFACE, 'HostCommandSignal')
HOST_EVENTS = {'HostCommandExited': 'exited'}
# The host's own tools: its PATH as a command is given it (the helper's own is not passed on).
HOST_PATH = '/usr/local/bin:/usr/bin:/bin'
SHELL = '/bin/sh'
GIT = '/usr/bin/git'
CHECK_SECONDS = 10.0
# The whole start-up check with host access, at most: connecting, the calls that read access and the Documents
# portal's version, `true` in the sandbox and the probe (`bounded`); past it, the Flatpak's own sandbox is checked.
CHECK_TOTAL = 30.0
# The Documents portal, whose `version` alone is read, once, at the start-up check (see the module).
DOCUMENTS = ('org.freedesktop.portal.Documents', '/org/freedesktop/portal/documents',
             'org.freedesktop.portal.Documents')
DOCUMENTS_LEAST = 5
# Folders that are the Flatpak's own where Tureen runs: what it sees there is not what this computer has.
RUNTIME = ('/usr', '/app', '/etc', '/bin', '/sbin', '/lib', '/lib64')
# What the git tool runs on the host, by its first word after the options (`GitCall`): the local operations it
# offers, and `ls-files` (the files an `add` would stage); its configuration read by `CONFIG_LISTING`.
LOCAL = ('status', 'diff', 'log', 'show', 'add', 'commit', 'branch', 'switch', 'restore', 'stash', 'ls-files')
CONFIG_LISTING = ('--no-pager', 'config', '--list', '-z', '--no-includes')
# A native install's own folders on this computer, under the home folder (XDG's defaults): hidden from host commands
# as Tureen's own are (see the module).
NATIVE = (('.local', 'share'), ('.config',), ('.local', 'state'), ('.cache',))
# Why the start-up check failed (`contain.Check.cause`).
NO_ACCESS, NO_BUS, MISSING, REFUSED, FOLDER = 'no_host_access', 'no_bus', 'no_bwrap', 'host_refused', 'folder'
USERNS, APPARMOR, TIMED_OUT, OTHER, PROBE_FAILED = 'userns', 'apparmor', 'timed_out', 'other', 'probe'

LOST = ('The connection to the session bus was lost while the command ran on this computer. The Flatpak ends a '
        'command whose connection is gone; Tureen did not see this one end.')
MAY_HAVE_STARTED = ('This computer did not say it started the command ({said}). It may have started it, so the '
                    'connection it was asked on was closed: the Flatpak ends a command whose connection is gone. The '
                    'next command is asked for on a new connection.')
NOT_ENDED = ('This computer did not take the signal that ends the command ({why}), and it was not seen to end: it '
             'may still be running in the sandbox on this computer. Commands in {folder} are refused until Tureen '
             'starts again.')
UNREACHABLE = ('No command can run now: Tureen cannot reach the session bus, through which it starts commands on '
               'this computer.')
WAY = portal.Way(False, LOST, False, NOT_ENDED, True, UNREACHABLE, 'This computer did not start the command: {said}')
ON_HOST = 'in a sandbox on this computer, with this computer\'s own programs,'
NO_NETWORK_WHERE = ON_HOST + ' and no network'


def where(network: bool, rules: contain.Rules = contain.Rules()) -> str:
    """Where a host command runs, in words for the model and the record (CF6), with the network's rules."""
    return contain.network_where(rules, ON_HOST) if network else NO_NETWORK_WHERE


class Facts(NamedTuple):
    """What the start-up check found on the host (`PROBE`): whether `/var/snap` is a folder, where
    `/etc/resolv.conf` leads, whether `/usr/bin/python3` can be run, git's version at `/usr/bin/git` (None for
    none), and the kernel's Landlock ABI (0 for none); the Documents portal's version (0 where it was not read); and where
    the administrator's folder of skills ends there (None for none)."""
    snap: bool = False
    resolv: str = contain.RESOLV_CONF
    python: bool = False
    git: Optional[tuple] = None
    landlock: int = 0
    documents: int = 0
    skills: Optional[str] = None

    @property
    def has_git(self) -> bool:
        """Whether the host's git is there and new enough for the git tool (WP-178's floor)."""
        from .git import FLOOR  # git imports this module's callers; nothing here needs it sooner
        return self.git is not None and tuple(self.git[:2]) >= FLOOR


class HostSystem(contain.System):
    """The facts the profile reads (`contain.System`), answered about this computer from inside the Flatpak: from
    the probe's `facts` where the Flatpak cannot see the host (see the module), else as the Flatpak sees it, at the
    same path. It starts nothing."""

    def __init__(self, facts: Facts):
        self.facts = facts

    def in_flatpak(self) -> bool:
        return True

    def is_dir(self, path: str) -> bool:
        if path == contain.SNAP_DATA:
            return self.facts.snap
        return os.path.isdir(paths.seen(path))

    def plain_folder(self, path: str) -> bool:
        return path == self.facts.skills or (not contain._under(path, RUNTIME)
                                             and super().plain_folder(paths.seen(path)))

    def real_path(self, path: str) -> str:
        if path == contain.RESOLV_CONF:
            return self.facts.resolv
        return path if path == contain.PYTHON else os.path.realpath(path)

    def landlock_abi(self) -> int:
        return self.facts.landlock

    def executable(self) -> str:
        return ''  # the Flatpak's own interpreter is not this computer's

    def runnable(self, path: str) -> bool:
        return path == contain.PYTHON and self.facts.python

    def spawn(self, args: list, **options) -> Any:
        raise OSError('Nothing is started on this computer but through the guarded start')


@dataclass(frozen=True)
class Contained:
    """A command for this computer's sandbox: the profile's inputs (`contain.Call`, with real paths), what the walk
    found to cover (`contain.Scan`), the command line for `/bin/sh -c`, and the probe's facts."""
    call: contain.Call
    found: contain.Scan
    command: str
    facts: Facts


@dataclass(frozen=True)
class GitCall:
    """A git operation for the git tool's second fixed profile: the working folder (real) with its `.git`, writable
    (read-only where `read_only`, the folder's trust); the home folder and Tureen's own folders, hidden; no network;
    git's words after the program (`git.front`'s options then a local operation, `LOCAL`, or the configuration
    listing, `CONFIG_LISTING`); and the run's `writable` folders, none of which may hold this computer's tools."""
    working: str
    home: str
    own: tuple
    words: tuple
    facts: Facts
    read_only: bool = False
    writable: tuple = ()


def native_folders(home: str) -> tuple:
    """A native install's own folders on this computer (`NATIVE`): `tureen` under each XDG default in `home` (its
    runtime folder lies under `/run`, which the profile hides whole)."""
    return tuple(os.path.join(home, *parts, paths.NAME) for parts in NATIVE)


def _own(own: Iterable[str], home: str) -> tuple:
    return tuple(dict.fromkeys((*own, *native_folders(home))))


def git_arguments(call: GitCall) -> list:
    """The git tool's second fixed profile (see the module): `contain.head` (the root read-only, `/tmp`, `/run`,
    the home folder and `/var/snap` hidden), the working folder writable (read-only, `read_only`), Tureen's own
    folders hidden where they would show, then `contain.tail` with the network unshared; then this computer's git
    with the words."""
    system = HostSystem(call.facts)
    hidden = contain.hidden_folders(call.home, system)
    args = contain.head(hidden) + ['--ro-bind' if call.read_only else '--bind', call.working, call.working]
    for own in _own(call.own, call.home):
        if system.is_dir(own) and (not contain._under(own, hidden) or paths.within(own, call.working)):
            args += ['--tmpfs', own]
    return args + contain.tail(False, call.working) + [GIT, *call.words]


# The words after a local operation, as the git tool builds them (`git.arguments`, `git.listing`, its previews):
# each form a list of fixed words, `('?', word)` for one that may be left out, `('|', words)` for one of several,
# and the kinds `_REF`, `_NAME`, `_MESSAGE`, `_COUNT`, `_SPECS` (pathspecs after `--`, to the end), checked as the tool
# checks a call's fields (`git._revision`, `git._branch`, `git._value`) and as it makes pathspecs.
_REF, _NAME, _MESSAGE, _COUNT, _SPECS = 'ref', 'name', 'message', 'count', 'specs'


def _forms() -> dict:
    from .git import LOG_FORMAT, PATCH, SHOW_FORMAT, STASH_FORMAT
    submodules = '--ignore-submodules=all'
    return {
        'status': [['--short', '--branch', submodules], ['--porcelain', '-z', submodules],
                   ['--porcelain', '-z', '--no-renames', '--untracked-files=all', submodules, '--', _SPECS]],
        'diff': [[*PATCH, submodules, ('?', '--cached'), '--', _SPECS],
                 ['--name-only', '-z', '--no-renames', *PATCH, submodules, ('?', '--cached'), '--', _SPECS]],
        'log': [[_COUNT, '--no-color', '--date=short', LOG_FORMAT, ('?', _REF), '--', _SPECS]],
        'show': [[*PATCH, submodules, SHOW_FORMAT, _REF, '--', _SPECS],
                 ['--name-only', '-z', '--no-renames', '--format=', *PATCH, submodules, _REF, '--', _SPECS]],
        'add': [['--', _SPECS]],
        'commit': [['--no-verify', '--no-gpg-sign', _MESSAGE]],
        'branch': [['--list', '--no-color', '--no-column'], ['--no-track', '--', _NAME]],
        'switch': [['--no-guess', '--no-recurse-submodules', ('?', '--create'), _NAME]],
        'restore': [[('|', ('--staged', '--worktree')), '--no-recurse-submodules', '--', _SPECS]],
        'stash': [['push', ('?', _MESSAGE)], ['list', '--no-color', STASH_FORMAT], ['pop'], ['apply']],
        'ls-files': [['-z', '--modified', '--others', '--deleted', '--exclude-standard', '--', _SPECS]],
    }


SPEC_MAGIC = (':(literal)', ':(exclude,literal)', ':(exclude,glob,icase)')


def _word(kind: str, word: str) -> bool:
    """Whether `word` is one the git tool would give for `kind` (see `_forms`)."""
    from .git import LOG_MOST, _branch, _revision
    if kind == _REF:
        return word.endswith('^{commit}') and _revision(word[:-len('^{commit}')]) is None
    if kind == _NAME:
        return _branch(word) is None
    if kind == _MESSAGE:
        return word.startswith('--message=') and bool(word[len('--message='):].strip())
    if kind == _COUNT:
        number = word[len('--max-count='):]
        return word.startswith('--max-count=') and number.isdigit() and number == str(int(number)) and \
            1 <= int(number) <= LOG_MOST
    return False


def _fits(form: list, words: list) -> bool:
    """Whether `words` are `form`'s (see `_forms`)."""
    if not form:
        return not words
    item, rest = form[0], form[1:]
    if item == _SPECS:
        return all(any(word.startswith(magic) and len(word) > len(magic) for magic in SPEC_MAGIC) for word in words)
    if isinstance(item, tuple) and item[0] == '?':
        return _fits([item[1], *rest], words) or _fits(rest, words)
    if not words:
        return False
    if isinstance(item, tuple):
        return words[0] in item[1] and _fits(rest, words[1:])
    if item in (_REF, _NAME, _MESSAGE, _COUNT):
        return _word(item, words[0]) and _fits(rest, words[1:])
    return words[0] == item and _fits(rest, words[1:])


def _git_words(words: tuple) -> Optional[str]:
    """Why git's `words` are not the tool's own (see `GitCall`, `_forms`), or None: its options, then a local
    operation with every word after it as the tool builds it, or its configuration listing."""
    from .git import front
    if tuple(words) == CONFIG_LISTING:
        return None
    options = front(GIT)[1:]
    if list(words[:len(options)]) != options:
        return 'git is given only the git tool\'s own options'
    rest = list(words[len(options):])
    if not rest or rest[0] not in LOCAL:
        return f'git {rest[0] if rest else ""} is not a local operation of the git tool'.replace('  ', ' ')
    if not any(_fits(form, rest[1:]) for form in _forms()[rest[0]]):
        return f'git {rest[0]} is not given as the git tool gives it'
    return None


ALLOWED_FLAGS = ('--unshare-user', '--unshare-pid', '--unshare-net', '--unshare-ipc', '--new-session',
                 '--die-with-parent')
ALLOWED_TAKING = ('--tmpfs', '--remount-ro', '--chdir', '--dev', '--proc', '--cap-drop')
BINDS = ('--bind', '--ro-bind', '--ro-bind-try')


def _pairs(args: list) -> Optional[list]:
    """(option, source or value, destination or '') for each option of bubblewrap's in `args` (after the program, to
    `--`); None where one is not an option the profiles use."""
    found, index = [], 1
    while index < len(args) and args[index] != '--':
        word = args[index]
        if word in BINDS and index + 2 < len(args):
            found.append((word, args[index + 1], args[index + 2]))
            index += 3
        elif word in ALLOWED_TAKING and index + 1 < len(args):
            found.append((word, args[index + 1], ''))
            index += 2
        elif word in ALLOWED_FLAGS:
            found.append((word, '', ''))
            index += 1
        else:
            return None
    return found


def invariants(args: list, home: str, network: bool, writable: Iterable[str], readable: Iterable[str],
               extra: Iterable[str] = (), own: Iterable[str] = ()) -> Optional[str]:
    """Why the bubblewrap arguments `args` may not be sent to this computer, in words, or None (see the module): the
    program is `/usr/bin/bwrap`; only the options the profiles use; the user, PID and IPC namespaces unshared, the
    network's too unless `network`, never shared; `--die-with-parent`, `--new-session`, `--cap-drop ALL`; the root
    bound read-only first, then `/tmp`, `/run` and `home` hidden by an empty tmpfs; each other bind's source its own
    destination, writable only within `writable`, read-only only within those or `readable` or one of `extra` (the
    resolver's file, the bound-back folders, the skills shown), or `/dev/null` over a file; nothing bound at the home
    folder or above it, and nothing at or under `/run` but `/dev/null` and the resolver's file; and each of Tureen's `own` folders that
    lies in a folder bound has its own `--tmpfs` after that bind."""
    if not args or args[0] != contain.BWRAP:
        return f'the program is not {contain.BWRAP}'
    if '--' not in args:
        return 'the arguments do not end before the command'
    end = args.index('--')
    if args[1:8] != ['--ro-bind', '/', '/', '--dev', '/dev', '--proc', '/proc']:
        return 'the root is not bound read-only first'
    pairs = _pairs(args[:end + 1])
    if pairs is None:
        return 'an option is not one of the profile\'s'
    options = [pair[0] for pair in pairs]
    for needed in ('--unshare-user', '--unshare-pid', '--unshare-ipc', '--die-with-parent', '--new-session'):
        if needed not in options:
            return f'{needed} is missing'
    if not network and '--unshare-net' not in options:
        return 'the network is not unshared'
    if ('--cap-drop', 'ALL', '') not in pairs:
        return '--cap-drop ALL is missing'
    tmpfs = [pair[1] for pair in pairs if pair[0] == '--tmpfs']
    for folder in ('/tmp', '/run', home):
        if folder not in tmpfs:
            return f'{folder} is not hidden'
    writable, readable, extra = list(writable), list(readable), list(extra)
    first = True
    for option, source, destination in pairs:
        if option not in BINDS:
            continue
        if first:
            first = False
            continue  # the root, checked above
        if source == '/dev/null' and option == '--ro-bind':
            if destination == home or paths.within(home, destination):
                return f'{destination} may not be covered'
            continue
        if source != destination:
            return f'{source} is bound at another place, {destination}'
        if destination == home or paths.within(home, destination) or destination == '/':
            return f'{destination} would show the home folder'
        if option == '--bind':
            if not any(paths.within(destination, folder) for folder in writable):
                return f'{destination} is bound writable, and is not a writable folder of the run'
        elif not any(paths.within(destination, folder) for folder in (*writable, *readable)) and destination not in \
                extra:
            return f'{destination} is bound, and is not a folder of the run'
        if paths.within(destination, '/run') and destination not in extra:
            return f'{destination} lies under /run, which is hidden'
    return _shown_own(pairs, own)


def _shown_own(pairs: list, own: Iterable[str]) -> Optional[str]:
    """Why one of Tureen's `own` folders would show (see `invariants`): it lies in a folder bound (not the root,
    not `/dev/null` over a file) and no `--tmpfs` of its own follows that bind; else None."""
    for folder in own:
        bound = -1
        for index, (option, source, destination) in enumerate(pairs):
            if index and option in BINDS and source != '/dev/null' and paths.within(folder, destination):
                bound = index
        if bound >= 0 and ('--tmpfs', folder, '') not in pairs[bound + 1:]:
            return f'{folder}, one of Tureen\'s own folders, would show in a folder bound'
    return None


def _contained_args(given: Contained) -> tuple:
    """(the arguments for a `Contained` call, why they may not be sent or None)."""
    call = replace(given.call, hide_home=True)
    system = HostSystem(given.facts)
    args = contain.arguments(call, given.found, system) + [SHELL, '-c', given.command]
    writable = [grant.path for grant in call.folders.granted if grant.trust != 'read_only']
    readable = [grant.path for grant in call.folders.granted if grant.trust == 'read_only']
    extra = [*contain._binds(call), *contain._skills(call)]
    resolv = given.facts.resolv
    if call.network and resolv != contain.RESOLV_CONF:
        extra.append(resolv)
    own = [folder for folder in call.folders.own if system.is_dir(folder)]
    why = invariants(args, call.home, call.network, writable, readable, extra, own)
    if why is None:
        tail = args[args.index('--') + 1:]
        launcher = [contain.PYTHON, '-I', '-S', '-c', contain.LAUNCHER, call.rules.spec(), '--']
        if tail[:len(launcher)] == launcher and call.network and call.rules.active:
            tail = tail[len(launcher):]
        if tail != [SHELL, '-c', given.command]:
            why = 'the command is not given to /bin/sh alone'
    return args, why


def _git_args(given: GitCall) -> tuple:
    args = git_arguments(given)
    system = HostSystem(given.facts)
    own = [folder for folder in _own(given.own, given.home) if system.is_dir(folder)]
    writable, readable = ([], [given.working]) if given.read_only else ([given.working], [])
    why = _git_words(given.words) or invariants(args, given.home, False, writable, readable, (), own)
    if why is None and args[args.index('--') + 1] != GIT:
        why = f'the program in the sandbox is not {GIT}'
    tools = next((folder for folder in (*HOST_PATH.split(':'), GIT) for place in given.writable
                  if paths.within(folder, place)), None)
    if why is None and tools is not None:
        why = f'{tools} lies in a writable folder of the run'
    return args, why


def arguments(given: Any) -> list:
    """The bubblewrap arguments `start` would send for `given` (a `Contained` or a `GitCall`); contain.Refused, in
    words, where they may not be sent. Starts nothing."""
    if isinstance(given, Contained):
        args, why = _contained_args(given)
    elif isinstance(given, GitCall):
        args, why = _git_args(given)
    else:
        raise contain.Refused('Nothing but a contained command or a git operation of the git tool is started on this '
                              'computer.', contain.UNSEEN)
    if why is not None:
        log.error('A command for this computer was refused by its guard: %s', why)
        raise contain.Refused(f'The command was not run: its sandbox on this computer would not hold ({why}).',
                              contain.UNSEEN)
    return args


def _variables_fault(variables: Any) -> Optional[str]:
    """Why `variables` may not be the environment of this computer's bubblewrap, which is not contained (see
    `start`), or None: not a dictionary; a name or a value that is not a plain string (`str` itself); a name the
    runner never passes on (`runner`'s deny-list, `mcp_servers.DENIED`), or that is empty or holds `=`."""
    from ..mcp_servers import DENIED  # the runner's own list (`runner.environment`)
    if type(variables) is not dict:
        return 'the environment is not a list of names and values'
    for name, value in variables.items():
        if type(name) is not str or type(value) is not str:
            return 'a name or a value of the environment is not text'
        if not name or '=' in name:
            return f'{name!r} is not a name for the environment'
        if name in DENIED:
            return f'{name} is never passed on to a command'
    return None


def refusal(given: Any, variables: Any) -> list:
    """The bubblewrap arguments `start` sends for `given` (`arguments`); contain.Refused, in words, where they or
    `variables` may not be sent: the one check of both, the NUL character's among them."""
    args = arguments(given)
    why = _variables_fault(variables)
    if why is not None:
        log.error('A command for this computer was refused by its guard: %s', why)
        raise contain.Refused(f'The command was not run: its environment on this computer would not hold ({why}).',
                              contain.UNSEEN)
    if any('\0' in f'{name}{value}' for name, value in variables.items()) or any('\0' in word for word in args):
        raise contain.Refused('The command, or a value it would be given, holds a NUL character, which no command line '
                              'can carry; it was not run.', contain.UNSEEN)
    return args


def start(bus: Any, given: Any, variables: dict, fds: dict) -> int:
    """THE ONE PLACE `HostCommand` IS CALLED (CF8, see the module): the bubblewrap arguments for `given` (a
    `Contained` or a `GitCall`), built here and checked with `variables` (`refusal`; contain.Refused, in words, for
    anything else, for arguments that would not hold, and for an environment with a name the runner never passes on
    or anything that is not plain text), sent on `bus` (a `portal.Bus` for `HOST_SERVICE`) from `/` with
    `variables` alone as the environment (`CLEAR_ENV`), the command ended with the connection (`WATCH_BUS`), and the
    descriptors `fds` (number -> descriptor), each appended once for each number. The helper's number for it."""
    args = refusal(given, variables)
    from gi.repository import Gio, GLib
    listed = Gio.UnixFDList.new()
    handles = {number: listed.append(fd) for number, fd in fds.items()}
    params = GLib.Variant('(ayaaya{uh}a{ss}u)', (b'/\0', [os.fsencode(word) + b'\0' for word in args], handles,
                                                 dict(variables), FLAGS))
    result, _fds = bus.connection.call_with_unix_fd_list_sync(NAME, PATH, INTERFACE, 'HostCommand', params,
                                                              GLib.VariantType('(u)'), Gio.DBusCallFlags.NONE,
                                                              portal.CALL_MS, listed, None)
    return int(result.unpack()[0])


# The daemon's one connection for commands on this computer.
_shared: Optional[portal.Portal] = None
_shared_lock = threading.Lock()


def opener(told: Callable[[str, tuple], None]) -> portal.Bus:
    return portal.Bus(told, service=HOST_SERVICE)


def shared() -> portal.Portal:
    """The daemon's one way to the host's commands (`portal.Portal` with this module's service)."""
    global _shared
    with _shared_lock:
        if _shared is None:
            _shared = portal.Portal(opener, HOST_EVENTS)
        return _shared


def close():
    """Close the daemon's connection for commands on this computer, where one was made (the daemon's stop)."""
    with _shared_lock:
        found = _shared
    if found is not None:
        found.close()


def environment(folder: Optional[dict], secrets: Any, home: str) -> tuple:
    """`runner.environment` for a command on this computer: this computer's `PATH` (`HOST_PATH`) and `home` given in
    place of the daemon's, no user's names, then the fixed list and the folder's own values."""
    return runner.environment(folder, secrets, environ={'PATH': HOST_PATH, 'HOME': home})


def git_environment(working: str, home: str) -> dict:
    """WP-178's environment for git (`git.environment`), with this computer's `PATH` and `home`."""
    from .git import environment as pinned
    return pinned(working, {'PATH': HOST_PATH, 'HOME': home})


# Preparing a command (see the module).

class _Seen(paths.Folders):
    """The run's folders at the paths Tureen opens them at, for the walk: resolved as they are, not mapped back."""

    def resolve(self, path: str) -> str:
        return os.path.realpath(path)


def _seen_folders(folders: paths.Folders) -> paths.Folders:
    """The run's folders for the walk, at the paths Tureen opens them at (the walk enters Tureen's own folders only
    where one holds the folder it began at, the workspace's case: `contain._Walk`)."""
    granted = tuple(replace(grant, path=paths.seen(grant.path), bare=tuple(paths.seen(path) for path in grant.bare))
                    for grant in folders.granted)
    return _Seen(paths.seen(folders.working) if folders.working else None, granted, folders.own, folders.workspace)


def _mapped(found: contain.Scan) -> contain.Scan:
    def real(items: tuple) -> tuple:
        return tuple(paths.real(path) for path in items)
    return found._replace(gits=real(found.gits), links=real(found.links), sockets=real(found.sockets),
                          skills=real(found.skills),
                          guarded=real(found.guarded), guarded_folders=real(found.guarded_folders))


def visible(folders: paths.Folders) -> paths.Folders:
    """The run's `folders` as a host command is given them (see the module): each with the trust the grants give it
    in the Flatpak (`flatpak.trust`: read-only where the Flatpak's permission for it is); contain.Refused, in words,
    for one Tureen cannot see now (a folder of the file dialog the portal no longer shows), whose files it could not
    check."""
    from .. import flatpak
    kept = []
    for grant in folders.granted:
        opened = paths.seen(grant.path)
        if not os.path.isdir(opened):
            raise contain.Refused(f'Commands cannot run with {grant.path} among their folders: Tureen cannot see it '
                                  'now, so what it holds cannot be checked, and it is not given to a command '
                                  'unchecked.', contain.UNREADABLE,
                                  _('Commands cannot run with {folder} among their folders: Tureen cannot see it '
                                    'now.').format(folder=grant.path))
        kept.append(replace(grant, trust=flatpak.trust(grant.trust, opened)))
    return replace(folders, granted=tuple(kept))


# Why a folder of the file dialog is not given to a command on this computer (`dialog_fault`).
OLD_PORTAL, UNKNOWN, INSIDE = 'old_portal', 'unknown', 'inside'


def dialog_fault(path: str, facts: Facts, writable: Iterable[str]) -> Optional[tuple]:
    """(why, in words for the model; its kind, `OLD_PORTAL`, `UNKNOWN` or `INSIDE`; the folder it lies in, for
    `INSIDE`) where the folder of the file dialog `path` (as Tureen keeps it: its real path where known) is not given
    to a command or the git tool on this computer (see the module), with the run's (or the granted) `writable`
    folders; None where it is."""
    seen = paths.seen(path)
    if facts.documents < DOCUMENTS_LEAST:
        return (f'this computer\'s Documents portal is version {facts.documents}, older than {DOCUMENTS_LEAST}, so '
                'where the folder really is cannot be told surely', OLD_PORTAL, None)
    if seen == path or os.path.basename(path) != os.path.basename(seen):
        return 'its real place on this computer is not known', UNKNOWN, None
    holder = next((folder for folder in writable if folder != path and paths.within(path, folder)), None)
    if holder is not None:
        return (f'it lies inside {holder}, another folder of the run that commands may change, and the folders '
                'above it cannot be checked through the file dialog\'s view', INSIDE, holder)
    return None


def in_reach(folders: paths.Folders, facts: Facts) -> tuple:
    """(the run's `folders` without the folders of the file dialog a command on this computer is not given, those
    left out as (path, why) for the model) (`dialog_fault`); contain.Refused, in words, where the working folder is one
    of them."""
    from .. import flatpak
    writable = [grant.path for grant in folders.granted if grant.trust != 'read_only']
    kept, out = [], []
    for grant in folders.granted:
        fault = dialog_fault(grant.path, facts, writable) if folders.place(grant.path) == flatpak.DIALOG else None
        if fault is None:
            kept.append(grant)
        else:
            out.append((grant.path, fault[0]))
    working = folders.working
    why = next((said for path, said in out if path == working), None)
    if working is not None and why is not None:
        raise contain.Refused(dialog_refused(working, why), contain.UNSEEN)
    return replace(folders, granted=tuple(kept)), out


def dialog_refused(working: str, why: str) -> str:
    """Why neither a command nor the git tool runs in `working`, a folder chosen in the file dialog (`why`, from
    `dialog_fault`), in words for the model: what would let them."""
    from .. import flatpak
    real = working if paths.seen(working) != working else 'FOLDER'
    return (f'Commands and the git tool cannot run in {working}: it was chosen in the file dialog, and {why}. The '
            'file tools work there. The user can give Tureen a filesystem permission for it '
            f'({flatpak.override_command(real)}) and start Tureen again, or the run can work in the workspace.')


def seeable(path: str) -> bool:
    """Whether a folder bound back (C32) can be given to a command on this computer: Tureen sees it, a folder and
    not a link, at its path."""
    return os.path.isdir(path) and not os.path.islink(path)


def prepared(call: contain.Call, facts: Facts, cancel: Any = None) -> tuple:
    """(the call as it is sent, with the home folder hidden and only bound-back folders Tureen can see; what the walk
    found to cover, at real paths; where it runs, in words): `contain.prepared`'s checks for this computer, the walk
    made through the folders as Tureen sees them (see the module). contain.Refused, in words."""
    folders = call.folders
    if folders.working is None:
        raise contain.Refused('A command needs a working folder, and this run has none.', contain.NO_FOLDER)
    folders, _out = in_reach(visible(folders), facts)
    folders = replace(folders, own=_own(folders.own, call.home))
    binds = tuple(path for path in call.binds if seeable(path))  # the others are said where the user sees them
    places = (*call.places, *([facts.skills] if facts.skills else []))
    call = replace(call, folders=folders, hide_home=True, binds=binds, places=places)
    system = HostSystem(facts)
    contain.fit(call, system)
    kept = contain._binds(call)
    found = _mapped(contain.scan(_seen_folders(folders), cancel, binds=kept, guarded=call.guarded,
                                 places=[paths.seen(path) for path in places], skills=contain._skills(call)))
    contain._still(call, kept, found)
    return call, found, contain.found_words(where(call.network, call.rules), folders, found)


def rules(abi: int, ports: Any, facts: Facts, avoid: Iterable[str]) -> contain.Rules:
    """The Landlock rules for a host command with the network on (`contain.network_rules`, with this computer's
    Python, `/usr/bin/python3`, as the probe found it)."""
    return contain.network_rules(abi, ports, avoid, HostSystem(facts))


# Running (see the module, `portal.launch`).

def _launch(given: Any, folder: str, variables: dict, seconds: float, cancel: Any, hidden: Iterable[str],
            progress: Optional[Callable[[dict], None]], started: Optional[Callable[[], None]],
            holder: Optional[portal.Portal], keep: Optional[Callable[[Any], str]] = None, life: Optional[float] = None,
            stdin: bool = False) -> tuple:
    began = time.monotonic()
    if portal._still_unended(folder):
        raise runner.NotRun(f'A command in {folder} may still be running on this computer, unseen since Tureen lost '
                            'sight of it, so no other command runs there until Tureen starts again.', runner.BUSY)

    def spawn(bus: Any, fds: dict) -> int:
        try:
            return start(bus, given, variables, fds)
        except contain.Refused as exc:
            raise runner.NotRun(str(exc), runner.UNFIT) from None
        except Exception as error:  # failed or not answered in time: it may have started, and the connection ends it
            said = portal._said(error)
            log.warning('HostCommand gave no number (%s); its connection is closed, which ends what it may have '
                        'started', said)
            bus.close()
            raise runner.NotRun(MAY_HAVE_STARTED.format(said=said), runner.UNSTARTED) from None
    try:
        refusal(given, variables)  # refused before anything is started
    except contain.Refused as exc:
        raise runner.NotRun(str(exc), runner.UNFIT) from None
    running = portal.launch(holder or shared(), folder, began, seconds, cancel, hidden, progress, started, spawn, WAY,
                            keep, life, stdin)
    return running, began


def run(given: Contained, folder: str, *, where: str, seconds: float = runner.COMMAND_SECONDS,
        variables: Optional[dict] = None, hidden: Iterable[str] = (), cancel: Any = None,
        progress: Optional[Callable[[dict], None]] = None, store: Optional[Callable[..., str]] = None,
        started: Optional[Callable[[], None]] = None, holder: Optional[portal.Portal] = None,
        keep: Optional[Callable[[Any], str]] = None, life: Optional[float] = None, stdin: bool = False) -> runner.Ran:
    """Run a contained command on this computer (see the module) in `folder`, said as `runner.run` says it, kept
    running past `seconds` and its input a pipe as `runner.run`'s (`keep`, `life`, `stdin`, WP-266); NotRun, in words,
    where it was not started; ValueError for `seconds` that is not a finite number above 0."""
    if not runner._fits(seconds):
        raise ValueError(f'A time limit is a finite number of seconds above 0, not {seconds!r}')
    if variables is None:
        variables = environment(None, None, given.call.home)[0]
    running, began = _launch(given, folder, variables, seconds, cancel, hidden, progress, started, holder, keep, life,
                             stdin)
    return runner._result(running, given.command, folder, runner.Form((), where), seconds,
                          (running.ended_at or time.monotonic()) - running.started_at, running.started_at - began,
                          store, running.handle is not None)


GIT_WHERE = ('on this computer, in a sandbox with this computer\'s git, the working folder alone writable (read-only '
             'where it is) and no network, as Tureen\'s git tool')


def run_git(words: list, shown: str, working: str, *, facts: Facts, own: Iterable[str], home: str,
            seconds: float, cancel: Any = None, progress: Optional[Callable[[dict], None]] = None,
            store: Optional[Callable[..., str]] = None, holder: Optional[portal.Portal] = None,
            read_only: bool = False, writable: Iterable[str] = ()) -> runner.Ran:
    """Run this computer's git with `words` (git's arguments after the program) in the working folder `working` (real),
    in the git tool's second profile (`GitCall`; the folder bound read-only where `read_only`, with the run's
    `writable` folders), with WP-178's environment (`git_environment`). NotRun, in words."""
    if not facts.has_git:
        raise runner.NotRun('There is no git tool here: this computer has no git at /usr/bin/git of version 2.36 or '
                            'later.', runner.UNSTARTED)
    given = GitCall(working, home, tuple(own), tuple(words), facts, read_only, tuple(writable))
    running, began = _launch(given, working, git_environment(working, home), seconds, cancel, (), progress, None,
                             holder)
    return runner._result(running, shown, working, runner.Form((), GIT_WHERE), seconds,
                          (running.ended_at or time.monotonic()) - running.started_at, running.started_at - began,
                          store)


# The start-up check (see the module).

# The probe: every line always, in this order, the last `end=1`; anything else, or more than `PROBE_BYTES`, is no
# answer (`facts_of`).
PROBE = ('if test -d /var/snap; then echo snap=1; else echo snap=0; fi; '
         'echo "resolv=$(readlink -m /etc/resolv.conf)"; '
         'if test -x /usr/bin/python3; then echo python=1; /usr/bin/python3 -I -S -c "import ctypes; '
         'f = ctypes.CDLL(None, use_errno=True).syscall; '
         'print(\'landlock=%d\' % max(0, f(444, None, ctypes.c_size_t(0), ctypes.c_uint32(1))))"; '
         'else echo python=0; echo landlock=0; fi; '
         'if test -x /usr/bin/git; then echo "git=$(/usr/bin/git --version)"; else echo git=none; fi; '
         f'if test -d {paths.SYSTEM_SKILLS}; then printf "skills=%s\\n" "$(readlink -m {paths.SYSTEM_SKILLS})"; '
         'else echo skills=none; fi; '
         'echo end=1')
PROBE_KEYS = ('snap', 'resolv', 'python', 'landlock', 'git', 'skills', 'end')
PROBE_BYTES = 4096
_GIT_VERSION = re.compile(r'git version [0-9]+\.[0-9]+(?:\.[0-9]+)?[ -~]*')
_LANDLOCK = re.compile(r'0|[1-9][0-9]?')


def _failed(cause: str, reason: str, detail: str = '') -> contain.Check:
    return contain.Check(contain.NO_SHELL, cause, reason, detail, kind=contain.HOST)


def _check_call(folder: str, home: str, own: Iterable[str], command: str, facts: Facts) -> Contained:
    folders = paths.Folders(folder, (paths.Grant(folder, 'trusted'),), tuple(own))
    return Contained(contain.Call(folders, home, folder), contain.Scan(), command, facts)


def _said(running: Any) -> list:
    return [line.strip() for line in runner._text(running.output.last(runner.TAIL_BYTES)).splitlines() if line.strip()]


def facts_of(data: bytes) -> Facts:
    """What the probe printed (`PROBE`), as `Facts`; ValueError, in words, for anything but its whole answer: each of
    `PROBE_KEYS` once, in order, on its own line, each value well formed, nothing more (another line, an error, a
    cut), at most `PROBE_BYTES`. Plain text (ASCII), but for the path of `skills`, which an administrator names: any
    bytes of a path but control characters, as `os.fsdecode` gives them."""
    if len(data) > PROBE_BYTES:
        raise ValueError(f'it printed more than {PROBE_BYTES} bytes')
    if not data.endswith(b'\n') or any(byte < 0x20 or byte == 0x7f for byte in data.replace(b'\n', b'')):
        raise ValueError('its answer is cut or holds a control character')
    try:
        lines = [os.fsdecode(line) if line.startswith(b'skills=') else line.decode('ascii')
                 for line in data[:-1].split(b'\n')]
    except UnicodeDecodeError:
        raise ValueError('it printed what is not plain text') from None
    if len(lines) != len(PROBE_KEYS):
        raise ValueError(f'it printed {len(lines)} lines, not {len(PROBE_KEYS)}')
    found = {}
    for key, line in zip(PROBE_KEYS, lines):
        name, sep, value = line.partition('=')
        if name != key or not sep:
            raise ValueError(f'a line is not {key}=')
        found[key] = value
    resolv, git, skills = found['resolv'], found['git'], found['skills']
    if found['snap'] not in ('0', '1') or found['python'] not in ('0', '1') or found['end'] != '1':
        raise ValueError('snap, python or end is not 0 or 1')
    if not resolv.startswith('/') or os.path.normpath(resolv) != resolv:
        raise ValueError('resolv is not a whole path')
    if skills != 'none' and (not skills.startswith('/') or os.path.normpath(skills) != skills):
        raise ValueError('skills is not a whole path')
    if not _LANDLOCK.fullmatch(found['landlock']) or found['python'] == '0' and found['landlock'] != '0':
        raise ValueError('landlock is not a number the kernel gives')
    from .git import version_of
    version = None if git == 'none' else version_of(git) if _GIT_VERSION.fullmatch(git) else None
    if git != 'none' and version is None:
        raise ValueError('git is not a version git gives')
    return Facts(found['snap'] == '1', resolv, found['python'] == '1', version, int(found['landlock']),
                 skills=None if skills == 'none' else skills)


def accessible(holder: portal.Portal) -> Optional[contain.Check]:
    """None where the Flatpak has host access, else why not (see the module): the session bus reached, the name
    `org.freedesktop.Flatpak` owned as the Flatpak's proxy of the bus answers, and its property `version` read, a call
    the proxy refuses without the permission. Nothing is started."""
    try:
        bus = holder.connected()
    except Exception as error:
        return _failed(NO_BUS, _('Commands cannot run on this computer: Tureen cannot reach the session bus.'),
                       portal._said(error))
    try:
        if not bus.owned(NAME):
            return _failed(NO_ACCESS, '', f'{NAME} has no owner that Tureen may see')
        version = bus.version()
    except Exception as error:
        return _failed(NO_ACCESS, '', portal._said(error))
    return None if version >= 1 else _failed(NO_ACCESS, '', f'version {version}')


def documents(holder: portal.Portal) -> int:
    """The Documents portal's `version` on this computer (see the module), read once by `Properties.Get` within the
    bus's bound, nothing else asked of it; 0 where it cannot be read or is not a number."""
    try:
        found = holder.connected().property(*DOCUMENTS, 'version')
    except Exception as error:
        log.warning('The Documents portal\'s version could not be read: %s', portal._said(error))
        return 0
    return found if type(found) is int and found >= 0 else 0


class _Stop:
    """A check given up (`bounded`): what it starts after is stopped as a cancelled command is."""

    def __init__(self):
        self.event = threading.Event()

    def is_cancelled(self) -> bool:
        return self.event.is_set()


def bounded(workspaces: str, home: Optional[str] = None, own: Iterable[str] = (),
            total: Optional[float] = None) -> contain.Check:
    """`check` within `total` seconds in all (`CHECK_TOTAL`): connecting, the calls, `true` and the probe. Past it,
    or where it raised, no shell on this computer, in words (logged), what it may start after stopped and its
    connection closed: the daemon's decision is never left waiting or undecided (`contain.decide`)."""
    total = CHECK_TOTAL if total is None else total
    stop = _Stop()
    found: list = []

    def checking():
        try:
            found.append(check(workspaces, home, own, stop=stop))
        except Exception as error:
            log.exception('The check of commands on this computer failed')
            found.append(_failed(OTHER, _('Commands cannot run on this computer: their check failed '
                                          '({error}).').format(error=portal._said(error)), portal._said(error)))
    thread = threading.Thread(target=checking, name='tureen-host-check', daemon=True)
    thread.start()
    thread.join(total)
    if found:
        return found[0]
    stop.event.set()
    log.warning('The check of commands on this computer did not end within %g seconds; its connection is closed',
                total)
    close()
    return _failed(TIMED_OUT, _('Commands cannot run on this computer: their check did not end within {seconds} '
                                'seconds.').format(seconds=f'{total:g}'), f'no answer within {total:g} seconds')


def check(workspaces: str, home: Optional[str] = None, own: Iterable[str] = (), holder: Optional[portal.Portal] = None,
          seconds: float = CHECK_SECONDS, stop: Any = None) -> contain.Check:
    """The start-up check with host access (see the module): access, then the Documents portal's version, then `true`
    in this computer's bubblewrap with the profile, in a folder made for it in `workspaces` and removed after, within
    `seconds`; then the probe, whose whole answer is needed. The mode: contained, `kind` `HOST`, with the facts and
    the kernel's Landlock ABI; else no shell, with the cause and words (`NO_ACCESS`: the Flatpak has no host access,
    with no words). `stop` (`bounded`) stops what it would start once the check is given up."""
    holder = holder or shared()
    refused = accessible(holder)
    if refused is not None:
        return refused
    version = documents(holder)
    home = home or paths.home_folder()
    made = None
    try:
        os.makedirs(workspaces, 0o700, exist_ok=True)
        made = tempfile.mkdtemp(prefix='.check-', dir=workspaces)
        return _checked(made, home, tuple(own), holder, seconds, version, stop)
    except OSError as error:
        return _failed(FOLDER, _('Commands cannot run on this computer: the folder for the check could not be made '
                                 '({error}).').format(error=error.strerror or error), str(error))
    finally:
        if made is not None:
            shutil.rmtree(made, ignore_errors=True)


def _checked(folder: str, home: str, own: tuple, holder: portal.Portal, seconds: float, version: int = 0,
             stop: Any = None) -> contain.Check:
    variables = environment(None, None, home)[0]
    facts = Facts()  # /var/snap shown to the check: what it is is not known yet
    try:
        running, _began = _launch(_check_call(folder, home, own, 'true', facts), folder, variables, seconds, stop, (),
                                  None, None, holder)
    except runner.NotRun as exc:
        said = str(exc)
        if 'Failed to execute child process' in said or 'No such file' in said:
            return _failed(MISSING, _('Commands cannot run on this computer: bubblewrap is not installed at '
                                      '/usr/bin/bwrap there.'), said)
        if exc.reason == runner.UNSTARTED and 'session bus' in said:
            return _failed(NO_BUS, _('Commands cannot run on this computer: Tureen cannot reach the session bus.'),
                           said)
        return _failed(REFUSED, _('Commands cannot run on this computer: it refused to start the sandbox '
                                  '({said}).').format(said=said), said)
    if running.timed_out or running.code is None:
        return _failed(TIMED_OUT, _('The sandbox for commands on this computer did not start within {seconds} '
                                    'seconds.').format(seconds=f'{seconds:g}'), f'no exit within {seconds:g} seconds')
    if running.code != 0:
        lines = _said(running)
        line = lines[-1] if lines else f'exit status {running.code}'
        detail = f'bubblewrap exited with {running.code}: {line}'
        if any(words in line for words in ('setting up uid map', 'RTM_NEWADDR', 'No permissions to create',
                                           'Operation not permitted')):
            return _failed(APPARMOR, _('Commands cannot run on this computer: it does not let bubblewrap create user '
                                       'namespaces (AppArmor, or user namespaces switched off).'), detail)
        if any(words in line for words in ('Can\'t find source path', 'Can\'t chdir', 'Can\'t bind mount')):
            return _failed(FOLDER, _('Commands cannot run on this computer: the folder for the check could not be '
                                     'given to the sandbox.'), detail)
        return _failed(OTHER, _('Commands cannot run on this computer: the sandbox failed with “{line}”.').format(
            line=line), detail)
    try:
        probed, _began = _launch(_check_call(folder, home, own, PROBE, facts), folder, variables, seconds, stop, (),
                                 None, None, holder)
        if probed.timed_out or probed.cancelled or probed.failed or probed.code != 0:
            raise ValueError(f'it did not end with 0 (code {probed.code}, timed out {probed.timed_out}, stopped '
                             f'{probed.cancelled}, unwatched {probed.failed})')
        facts = facts_of(probed.output.last(PROBE_BYTES + 1))._replace(documents=version)
    except (runner.NotRun, ValueError) as exc:
        log.warning('This computer could not be probed: %s', exc)
        return _failed(PROBE_FAILED, _('Commands cannot run on this computer: what it has could not be found out, so '
                                       'its sandbox could not be made as it must be.'), f'the probe: {exc}')
    log.info('This computer, as the probe found it: %s', facts)
    return contain.Check(contain.CONTAINED, sentence=sentence(facts), landlock=facts.landlock, kind=contain.HOST,
                         facts=facts)


# Words (see the module).

def sentence(facts: Facts) -> str:
    """Where commands run with host access, as `folders/list` and the daemon say it (CF6, CF8)."""
    said = _('Commands run in a sandbox on this computer, with this computer’s own programs: they can change only the '
             'run’s folders, they see neither your home folder nor Tureen’s own data, and the network is off unless a '
             'folder turns it on. Tureen may run any program on this computer, as you allowed; it starts every '
             'command in the sandbox.')
    return said + ' ' + git_words(facts)


def git_words(facts: Facts) -> str:
    """The git tool with host access, for a person."""
    if facts.has_git:
        return _('The git tool uses this computer’s git, on this computer alone: fetch, pull and push are not offered '
                 'in the Flatpak.')
    return _('There is no git tool: this computer has no git at /usr/bin/git, version 2.36 or later.')


def tools_words() -> str:
    """What commands in a folder have with host access, for the folders' tab."""
    return _('Commands here run in a sandbox on this computer, with this computer’s own programs.')


def dialog_words() -> str:
    """What Tureen can check of a folder of the file dialog with host access, where it is given to commands."""
    return _('It was chosen in the file dialog: commands run in it at its real place, which Tureen checks only '
             'through the file dialog’s view of it.')


def dialog_place_words(path: str, facts: Facts, writable: Iterable[str]) -> str:
    """What the folders' tab says of the folder of the file dialog `path` with host access (`dialog_fault`, with the
    other granted `writable` folders): where commands run in it, or why neither they nor the git tool do, and what
    would let them."""
    from .. import flatpak
    fault = dialog_fault(path, facts, writable)
    if fault is None:
        return tools_words() + ' ' + dialog_words()
    kind, holder = fault[1], fault[2]
    if kind == OLD_PORTAL:
        said = _('Commands and the git tool cannot run in this folder: it was chosen in the file dialog, and this '
                 'computer’s document portal is too old to say surely where it really is. The file tools work here.')
    elif kind == INSIDE:
        said = _('Commands and the git tool cannot run in this folder: it was chosen in the file dialog, and it lies '
                 'inside {folder}, another granted folder that commands may change, whose folders above it Tureen '
                 'cannot check. The file tools work here.').format(folder=holder)
    else:
        said = _('Commands and the git tool cannot run in this folder: it was chosen in the file dialog, and its real '
                 'place on this computer is not known. The file tools work here.')
    return said + ' ' + flatpak.dialog_remedy(path if paths.seen(path) != path else None)


def unseen_binds_words(unseen: Iterable[str]) -> str:
    """What a person is told of folders bound back for a project's tools (C32) that Tureen cannot see from the
    Flatpak (`seeable`), once on the folder's tab and in a command's question: commands do not get them."""
    return _('Bound back for this folder, but not seen by Tureen from the Flatpak, so commands on this computer do not '
             'get them: {folders}.').format(folders=', '.join(unseen))


def mode(found: Any) -> Optional[Facts]:
    """The probe's facts where `found` (the daemon's `contain.Check`) says commands run on this computer, else None."""
    if getattr(found, 'mode', None) == contain.CONTAINED and getattr(found, 'kind', None) == contain.HOST:
        facts = getattr(found, 'facts', None)
        return facts if isinstance(facts, Facts) else Facts()
    return None


__all__ = ['CHECK_SECONDS', 'CHECK_TOTAL', 'CLEAR_ENV', 'Contained', 'DOCUMENTS', 'DOCUMENTS_LEAST', 'Facts', 'GIT',
           'GitCall', 'HOST_PATH', 'HOST_SERVICE', 'HostSystem', 'LOCAL', 'NATIVE', 'NO_ACCESS', 'WATCH_BUS',
           'arguments', 'bounded', 'check', 'close', 'dialog_fault', 'dialog_place_words', 'documents', 'environment',
           'facts_of', 'git_arguments', 'in_reach', 'invariants', 'mode', 'native_folders', 'prepared', 'refusal',
           'run', 'run_git', 'seeable', 'sentence', 'shared', 'start', 'unseen_binds_words', 'where']
