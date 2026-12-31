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

**Skills** (step 13, WP-301). *The places* skills are kept in outside a project (`Call.places`: the administrator's, each
further folder the person named, the home folder's three; as given and as each ends) are each hidden by an empty tmpfs
where the profile would leave it in sight (`_places`): not one the hidden folders cover already, unless a bind-back
would show it, nor one inside a folder of the run; only one that is a folder reached through no link. They come before
the run's folders, so that one of those inside a place is still shown. One that is or holds what every command needs
(`NEEDED`) cannot be hidden, and the command is refused (`fit`). *The skills shown* (`Call.skills`: the loaded ones whose
scripts may run, `MOST_SKILLS` at most, each by its real folder) are bound read-only at their own paths after everything
else, so over the tmpfs of a place and of Tureen's own folders: the library is in Tureen's data, of which nothing else is
shown (`skill_fault`). Each is looked at again before the start (`_still`), and the same walk finds its sockets and the
files in it that may hold secrets, covered after it is bound. *A folder of skills inside a writable folder of the run*
(`paths.SKILLS` by its two names, at any depth, or one of the places) is read-only, as a `.git` is, and unlike one it is
walked into, for what the walk looks for everywhere; the folder a link of such a name leads to is read-only too, where it
lies in a writable folder. *The folder that holds one* (`.agents`, `.claude`, `.codex`: `holder`) is bound writable onto
itself among the run's folders, in depth order, so that it is a mount too: a command can neither rename nor replace it,
and so cannot move it aside and write a folder of skills in its place; what else it holds is written as before.
**What that does not keep:** a folder of skills deeper in the tree (`pkg/.agents/skills`) can be moved by way of the
folder above (`mv pkg x`), as a nested `sub/.git` can; a link of such a name can be replaced; and where the run's folders
have none, a command can make one. One a command makes itself is found by the next command's walk. **Not told here:** a skill
whose folder is reached by a link and lies in no place, outside the home folder, stays in sight as any folder there does;
and another program that changes a skill's files between the look that allowed them and the start is not kept from it:
the bind is read-only to the command alone. **A command kept running** goes on with the profile it began with, the skills
shown among it, whatever is said of them meanwhile. **Tureen's own skills** are part of the installed program, seen where
that is and never hidden nor bound. None has a script; one that had would need its folder bound where the program is
installed under the home folder, and on this computer, from the Flatpak, a copy of it in a folder both see, since `/app`
is the Flatpak's alone (the Flatpak's own nested sandbox has it).

**The contained form** (`form`) is the runner's (`tools.runner.Form`): the profile, then `/bin/sh -c`, and where the
command runs, in words for the model: the network, the folders made read-only for linked files (and a writable folder
of the run that one of them covers), and how many sockets were covered. The ending is the runner's: `reaper.end` on bubblewrap's one PID, which takes
everything inside with it (`--unshare-pid`, `--die-with-parent`).

**Bind-backs** (C32): `BIND_BACKS` is the shipped table of toolchains and the folders each keeps in the home folder,
none of which holds credentials. `suggest` gives those whose marker is in a folder and whose folder exists, and that
the user has not confirmed. A confirmed bind-back is a row of `agent_folder_binds` (`agent_folders`); a suggestion is
none, made again each time it is asked for (WP-183 shows it and confirms it). Only confirmed ones reach the profile.

**Landlock under bubblewrap with the network on** (WP-192, decided by the user on 2026-12-05, from D15): where a
folder's network is on and the kernel's Landlock ABI (`System.landlock_abi`, read once with the start-up check and kept
on it) has the rules, the command runs in a Landlock domain put on inside the sandbox, after bubblewrap's `--` and
before `/bin/sh`, by `LAUNCHER`: a few lines of Python run by the system's own interpreter (`interpreter`) with `-I -S`
(no site, no user site, no `PYTHON*` variable, no import from the working folder), which imports only `ctypes`, `os`,
`struct` and `sys`, makes the ruleset, sets `no_new_privs` (bubblewrap has set it already; again is harmless),
restricts itself, closes the ruleset and `exec`s the command, adding nothing to the environment and printing nothing.
Its one argument, the spec, is made by Tureen from whole numbers alone (`Rules.spec`); the command follows `--`
untouched. Any step that fails (no Landlock after all, a rule refused, the restriction refused, a spec it cannot read)
prints one line beginning `LAUNCHER_MARK` and exits with `LAUNCHER_FAILED` without running the command: it never runs
it unrestricted (`failed_closed`). The rules (`network_rules`): at ABI `LANDLOCK_SCOPED` and later, abstract Unix
sockets made outside the domain cannot be connected to, and signals cannot reach a process outside it (the command's
own children are inside it; bubblewrap's own process 1 is not); at ABI `LANDLOCK_NET` and later, a TCP connect may go
only to the ports of `agent.network_ports` (none: no port rule), whatever the address. Binding a port is not held, so
a command may listen, but it cannot connect to its own listener on a port not in the list. Nothing about files is
handled (`handled_access_fs` 0: bubblewrap is the file boundary), UDP is not covered at these ABIs, so name lookup
works and a local UDP service is reachable, and a local service on an allowed port is reachable. Below ABI 4, with no
interpreter of the system to be had, or with nothing to put on (ABI 4 or 5 and no ports), nothing changes, and
`local_services` says what holds. With the network off nothing is added: bubblewrap's own empty network holds.

**The check** (`check`) runs the profile once, with a real folder and the command `true`, through `reaper.spawn`, for
at most `CHECK_SECONDS`; a sandbox that outlasts it is ended by `reaper.end`, its one PID. It answers with the mode:
contained; natively, where it fails, "ask by rule" (decision 2); in the Flatpak, where bubblewrap cannot start, no
`shell` (C38), and nothing is started. A failure's cause is told apart by what the system says (`System`), not by
bubblewrap's message, which differs for the same refusal with the arguments; that message is kept for the log only.
`decide` is the daemon's, as it starts and when `agent.contain` changes: the check, or "ask by rule" without starting
anything when that setting is off.

**A stdio MCP server, contained** (WP-188, step 6's servers, decided by the user on 2026-12-05): a profile of its own
(`server_arguments`), built from the same `arguments` with no walk: the system read-only; `/dev`, `/proc`, `/tmp` and
`/run` fresh, `/etc/resolv.conf`'s target bound back; the home folder hidden, and inside it, as everywhere, the
server's working folder bound writable and its further folders as the user set each, read-only or writable; Tureen's
own folders and `/var/snap` hidden; the network on unless the server's switch turns it off (WP-224: then its
namespace too is its own, as a command's is by default), every other namespace its own, a new session, ended with its
parent, no capabilities. A server with no working folder starts in `SERVER_CWD`, `/tmp`, the sandbox's own empty
one. No `.git` rule, no covering of files that may hold secrets (those are the agent's), no Landlock (the server
keeps the network and, with it, services on this computer, unless its switch is off). A folder that may not be given
(`server_folder_fault`: missing, `/`, the home folder or one that holds it, one of Tureen's own, what the profile
hides, a `.git`) is refused, in words, as it is
saved and again as the server starts; so is a command that would not be seen inside, under a hidden folder that no
folder of the server's shows, before anything is started. `server_suggestions` offers, for the user to confirm, the
folders the command's program needs and the folders its toolchain keeps in the home folder
(`SERVER_BIND_BACKS`, by `BIND_BACKS`' names and the caches each writes); nothing is bound until confirmed.
*What a program needs* (`server_needs`, WP-460) is one rule, for what is suggested, for the words of a refused start and
for what a failed one lacked (`server_missing`). Every link on the way to the program is looked at, and where the way
ends: a program in a virtual environment (a `bin` beside a `pyvenv.cfg`) needs the environment's folder, one in a
toolchain's folder that folder, one in an npm package the package's folder, any other its own. So is what runs it: the
environment's `python`, or the program a script's first line names (`FIRST_LINE` bytes at most), needs its installation's
folder, the one with its libraries. A link to a folder needs the folder it lies in, since a link's own path cannot be
bound. Never the home folder, `~/.local` or `~/.local/share` (`NEVER_WHOLE`), nor what `server_folder_fault` refuses: a
program only such a folder would show cannot run in a sandbox where it lies, and the words say so.
`server_sandbox_words` says, in words, why servers cannot run contained here, where the start-up check found so.

What the model reads is English; what a person reads is translated.
"""
import ctypes
import logging
import os
import re
import shutil
import stat
import sys
import tempfile
import time
from dataclasses import dataclass
from gettext import gettext as _, ngettext
from typing import Any, Callable, Iterable, NamedTuple, Optional

from .. import flatpak
from ..engine import reaper
from ..settings_registry import DEFAULT_NETWORK_PORTS, HIDE_HOME, MOST_NETWORK_PORTS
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
# The most skills shown to one command, the first loaded first.
MOST_SKILLS = 32
# What every command needs: a place of skills that is or holds one of these cannot be hidden.
NEEDED = ('/bin', '/sbin', '/lib', '/lib64', '/usr/bin', '/usr/lib', '/usr/lib64', '/etc/passwd', '/proc', '/dev', '/sys')
# The most files and folders that may hold secrets the profile covers, each one more mount and three more arguments.
MOST_COVERS = 2000
WALK_ENTRIES = 200_000
WALK_SECONDS = 10.0
# The bytes of a `.git` file read for the folder it names.
GITDIR_BYTES = 4096
# Landlock's call for its ABI and for a ruleset (444 on every architecture: asm-generic/unistd.h), asked with
# `LANDLOCK_CREATE_RULESET_VERSION` (linux/landlock.h); the ABIs that bring TCP port rules and scopes (landlock(7)).
LANDLOCK_CREATE_RULESET = 444
LANDLOCK_CREATE_RULESET_VERSION = 1
LANDLOCK_NET = 4
LANDLOCK_SCOPED = 6
# `LANDLOCK_SCOPE_ABSTRACT_UNIX_SOCKET | LANDLOCK_SCOPE_SIGNAL` (linux/landlock.h).
LANDLOCK_SCOPES = 1 | 2
# The interpreter tried when the daemon's own cannot be used, the launcher's exit status and first words when it puts
# nothing on and runs nothing.
PYTHON = '/usr/bin/python3'
LAUNCHER_FAILED = 125
LAUNCHER_MARK = 'tureen: the network rules could not be put on'
# The launcher (see the module), run as `python -I -S -c LAUNCHER SPEC -- PROGRAM ARGUMENT...`; SPEC is
# "SCOPED:PORT,PORT,...". Plain Python that any interpreter from 3.8 on runs. From linux/landlock.h: the struct
# landlock_ruleset_attr (handled_access_fs, handled_access_net, scoped: three __u64; 16 bytes, the first two, where
# nothing is scoped, so that a kernel of ABI 4 or 5 takes it), LANDLOCK_ACCESS_NET_CONNECT_TCP 1 << 1,
# LANDLOCK_RULE_NET_PORT 2 and struct landlock_net_port_attr (allowed_access, port: two __u64); landlock_add_rule 445
# and landlock_restrict_self 446 (asm-generic/unistd.h); PR_SET_NO_NEW_PRIVS 38 (linux/prctl.h). Python ignores
# SIGPIPE (13) and SIGXFSZ (25, asm-generic/signal.h) as it starts, and an ignored signal outlasts `exec`: both are
# given back their default, as the runner started it with them; and Python's start may add `LC_CTYPE` to its own
# environment (PEP 538), so the command is given the environment as the launcher was, from /proc/self/environ.
LAUNCHER = r'''import ctypes, os, struct, sys
def main():
    with open("/proc/self/environ", "rb") as given:
        environ = dict(item.partition(b"=")[::2] for item in given.read().split(b"\0") if item)
    scoped, ports = sys.argv[1].split(":")
    scoped, ports = int(scoped), [int(port) for port in ports.split(",") if port]
    if sys.argv[2:3] != ["--"] or len(sys.argv) < 4 or not (scoped or ports):
        raise ValueError("a malformed call")
    libc = ctypes.CDLL(None, use_errno=True)
    syscall = libc.syscall
    syscall.restype = libc.signal.restype = ctypes.c_long
    def done(result, what):
        if result < 0:
            raise OSError(ctypes.get_errno(), what + ": " + os.strerror(ctypes.get_errno()))
        return result
    abi = done(syscall(ctypes.c_long(444), None, ctypes.c_size_t(0), ctypes.c_uint32(1)), "landlock_create_ruleset")
    if abi < (6 if scoped else 4):
        raise ValueError("Landlock ABI %d is too old" % abi)
    attr = struct.pack("QQQ", 0, 2 if ports else 0, scoped) if scoped else struct.pack("QQ", 0, 2)
    fd = done(syscall(ctypes.c_long(444), attr, ctypes.c_size_t(len(attr)), ctypes.c_uint32(0)),
              "landlock_create_ruleset")
    for port in ports:
        done(syscall(ctypes.c_long(445), ctypes.c_int(fd), ctypes.c_int(2), struct.pack("QQ", 2, port),
                     ctypes.c_uint32(0)), "landlock_add_rule")
    done(libc.prctl(38, 1, 0, 0, 0), "prctl")
    done(syscall(ctypes.c_long(446), ctypes.c_int(fd), ctypes.c_uint32(0)), "landlock_restrict_self")
    os.close(fd)
    for number in (13, 25):
        done(libc.signal(number, None), "signal")
    os.execve(sys.argv[3], sys.argv[3:], environ)
try:
    main()
except BaseException as error:
    sys.stderr.write("tureen: the network rules could not be put on, so the command was not run: %s\n" % (error,))
    sys.stderr.flush()
    os._exit(125)
'''

CONTAINED, ASK_BY_RULE, NO_SHELL = 'contained', 'ask_by_rule', 'no_shell'
# Which sandbox contains commands (`Check.kind`): bubblewrap's, natively; the Flatpak's own, through its portal
# (WP-185, `tools.portal`); this computer's bubblewrap, from the Flatpak with host access (WP-187, `tools.host`).
BUBBLEWRAP, FLATPAK_SANDBOX, HOST = 'bubblewrap', 'flatpak', 'host'
FLATPAK, MISSING, USERNS_OFF, APPARMOR, OTHER, SWITCHED_OFF = (
    'flatpak', 'missing', 'userns_off', 'apparmor', 'other', 'switched_off')
# Why a folder is refused for commands (`Refused.reason`).
NO_FOLDER, TOO_LARGE, TOO_LINKED, STOPPED = 'no_folder', 'too_large', 'too_linked', 'stopped'
HIDES, GIT, OWN, CHANGED, UNREADABLE, SOCKETS = 'hides', 'git', 'own', 'changed', 'unreadable', 'sockets'
TOO_GUARDED = 'too_guarded'
UNSEEN = 'unseen'

# Where a contained command runs, in words for the model and the record (CF6).
SANDBOX = 'in a sandbox'
NO_NETWORK = SANDBOX + ' with no network'
_REACHED = (' with the network on, from which services on this computer and on the local network, a model server '
            'among them, can be reached')
NETWORK = SANDBOX + _REACHED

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


# Never shown whole for the sake of a program in them: these under the home folder, and the home folder itself.
NEVER_WHOLE = ('.local', '.local/share')
# The most read of a script's first line, as the kernel reads it, and of a `pyvenv.cfg`; the most links followed.
FIRST_LINE, CONFIG_BYTES, MOST_LINKS = 256, 4096, 40
PYTHONS = re.compile(r'(python|pypy)[0-9.]*t?')
# Where a contained server with no working folder starts: the sandbox's own empty `/tmp`.
SERVER_CWD = '/tmp'
# What a server's command needs from the home folder (C32, for servers): (the commands, by name; the names in
# `BIND_BACKS` whose folders hold their programs, shown read-only; the folders under the home folder each writes its
# downloads to, shown writable). None holds credentials: npm's tokens are in ~/.npmrc, which is not one of them; uv's
# and deno's come from the environment.
SERVER_BIND_BACKS = (
    (('node', 'npm', 'npx'), ('nvm',), ('.npm',)),
    (('uv', 'uvx'), (), ('.cache/uv', '.local/share/uv')),
    (('deno',), ('deno',), ('.cache/deno',)),
    (('python', 'python3'), ('pyenv',), ()),
    (('cargo',), ('rustup', 'cargo'), ()),
    (('go',), ('go',), ()),
)


class Check(NamedTuple):
    """What the start-up check found: the mode; on failure its cause and the words for the user; for the log, what
    the sandbox said (its exit status and last line, or that it ran out of time); the kernel's Landlock ABI, 0
    where it has none; and which sandbox it is (`kind`: `BUBBLEWRAP`, or `FLATPAK_SANDBOX` in the Flatpak, WP-185, or
    `HOST` there with host access, WP-187, with what its probe found, `facts`),
    so that whoever asks only whether commands are contained reads `mode` alone."""
    mode: str
    cause: Optional[str] = None
    sentence: str = ''
    detail: str = ''
    landlock: int = 0
    kind: str = BUBBLEWRAP
    facts: Any = None  # with host access (`HOST`, WP-187): what the probe found on this computer, `tools.host.Facts`


class Rules(NamedTuple):
    """The Landlock rules a contained command whose folder's network is on runs under (`network_rules`, see the
    module): whether abstract Unix sockets and signals outside its own domain are out of its reach (`scoped`); the
    only TCP ports it may connect to, sorted (`ports`; None: no port rule); the system's interpreter that puts them on
    (`python`; None: nothing is put on); whether the kernel has Landlock's network rules at all (`kernel`, ABI 4 or
    later); and, for a person, translated, what is not narrowed and why (`why`; None where all that may hold does)."""
    scoped: bool = False
    ports: Optional[tuple] = None
    python: Optional[str] = None
    kernel: bool = False
    why: Optional[str] = None

    @property
    def active(self) -> bool:
        """Whether the launcher is put in front of the command."""
        return self.python is not None and (self.scoped or bool(self.ports))

    def spec(self) -> str:
        """The launcher's one argument, made from whole numbers alone: "SCOPED:PORT,PORT,..."."""
        return f'{LANDLOCK_SCOPES if self.scoped else 0}:' + ','.join(str(int(port)) for port in self.ports or ())

    def record(self) -> dict:
        """As `folders/list`'s `containment.network` shows it: what is in force, and why not more."""
        return {'scoped': self.active and self.scoped,
                'ports': list(self.ports) if self.active and self.ports else None, 'why': self.why}


class Refused(Exception):
    """A folder in which commands cannot be contained: the words, in English, are for the model and the log;
    `sentence` is a person's, translated; `reason` is one of `NO_FOLDER`, `TOO_LARGE`, `TOO_LINKED`, `STOPPED`,
    `HIDES`, `GIT`, `OWN`, `CHANGED`, `UNREADABLE`, `SOCKETS`, `TOO_GUARDED`, `UNSEEN`; `folders`, for a server's
    program that would not be seen, those to add to its sandbox (`server_missing`)."""

    def __init__(self, words: str, reason: str, sentence: str = '', folders: Iterable[dict] = ()):
        super().__init__(words)
        self.reason, self.sentence, self.folders = reason, sentence or words, list(folders)


@dataclass(frozen=True)
class Call:
    """What one contained command is given: the run's folders (`paths.Folders`: the working folder, the grants, and
    Tureen's own folders), the home folder (resolved), where it starts (the working folder when None), whether its
    folder's network is on, whether the home folder is hidden (`agent.hide_home`), the bind-backs the user
    confirmed for the working folder, the patterns of files that hold secrets the user added
    (`agent.guarded_files`, beside `tools.os.SECRET_PATTERNS`), with the network on, the Landlock rules
    (`network_rules`; none by default), the places skills are kept in outside a project, hidden, and the real folders of
    the skills shown, read-only (see the module)."""
    folders: paths.Folders
    home: str
    cwd: Optional[str] = None
    network: bool = False
    hide_home: bool = True
    binds: tuple = ()
    guarded: tuple = ()
    rules: Rules = Rules()
    places: tuple = ()
    skills: tuple = ()


class Scan(NamedTuple):
    """What a walk of a run's folders found to cover: every `.git` (and the folder a `.git` file names), and the
    linked files merged into folders, to bind read-only; how many ordinary files those folders made read-only; the
    Unix sockets, each covered by `/dev/null`; and the files that may hold secrets, each covered by `/dev/null`, and
    the folders everything under which may, each covered by an empty read-only tmpfs; and the folders of skills in the
    writable folders, to bind read-only."""
    gits: tuple = ()
    links: tuple = ()
    made_read_only: int = 0
    sockets: tuple = ()
    guarded: tuple = ()
    guarded_folders: tuple = ()
    skills: tuple = ()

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

    def plain_folder(self, path: str) -> bool:
        """Whether `path` is a folder reached through no link."""
        return _real(path, True)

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

    def link(self, path: str) -> Optional[str]:
        """What the link at `path` says; None where there is no link."""
        try:
            return os.readlink(path)
        except OSError:
            return None

    def names(self, path: str) -> list:
        """What the folder `path` holds; nothing where it cannot be listed."""
        try:
            return os.listdir(path)
        except OSError:
            return []

    def start(self, path: str, most: int) -> bytes:
        """The first `most` bytes of the regular file at `path`; none of anything else."""
        try:
            fd = os.open(path, os.O_RDONLY | os.O_NONBLOCK | os.O_CLOEXEC)
        except (OSError, ValueError):
            return b''
        try:
            return os.read(fd, most) if stat.S_ISREG(os.fstat(fd).st_mode) else b''
        except OSError:
            return b''
        finally:
            os.close(fd)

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

    def executable(self) -> str:
        """The daemon's own interpreter."""
        return sys.executable or ''

    def runnable(self, path: str) -> bool:
        return os.path.isfile(path) and os.access(path, os.X_OK)

    def spawn(self, args: list, **options) -> reaper.Child:
        return reaper.spawn(args, **options)


def hides_home(settings: Optional[dict]) -> bool:
    """Whether a run's `settings` hide the home folder from its commands (`agent.hide_home`, on unless set off)."""
    return (settings or {}).get(HIDE_HOME) is not False


def allowed_ports(value: Any) -> tuple:
    """`agent.network_ports` as a run's settings give it: the ports, sorted; the default where the value is not one the
    setting takes (whole numbers from 1 to 65535, each once, at most `MOST_NETWORK_PORTS`), never fewer rules."""
    if isinstance(value, list) and len(value) <= MOST_NETWORK_PORTS and len(set(value)) == len(value) and all(
            isinstance(port, int) and not isinstance(port, bool) and 1 <= port <= 65535 for port in value):
        return tuple(sorted(value))
    return tuple(DEFAULT_NETWORK_PORTS)


def interpreter(avoid: Iterable[str] = (), system: Optional[System] = None) -> Optional[str]:
    """The system's Python that puts the network rules on (see the module): the daemon's own, resolved, else `PYTHON`
    resolved; each only an absolute path to a file that can be run, outside every path of `avoid` (the run's folders,
    the home folder, Tureen's own folders: what a run could change) and outside what the sandbox hides (`HIDDEN`), where
    it would not be seen. None where neither is. In the Flatpak (WP-185 and after) the sandbox's own interpreter is
    another: this is the one place to choose it."""
    system = system or System()
    avoid = tuple(path for path in avoid if path) + HIDDEN
    for candidate in (system.executable(), PYTHON):
        path = system.real_path(candidate) if candidate else ''
        if os.path.isabs(path) and not _under(path, avoid) and system.runnable(path):
            return path
    return None


def network_rules(abi: int, ports: Any = None, avoid: Iterable[str] = (), system: Optional[System] = None) -> Rules:
    """The Landlock rules for a contained command with the network on (see the module), from the kernel's Landlock
    `abi` (0 for none, or where commands are not contained), `agent.network_ports` (`allowed_ports`) and an interpreter
    of the system outside `avoid` (`interpreter`)."""
    if abi < LANDLOCK_NET:
        return Rules(why=_('This computer’s kernel cannot narrow what commands reach over the network: that needs '
                           'Landlock ABI 4 or later.'))
    ports = allowed_ports(ports)
    scoped = abi >= LANDLOCK_SCOPED
    if not scoped and not ports:
        return Rules(kernel=True, why=_('The list of ports is empty, and this computer’s kernel cannot keep commands '
                                        'from its abstract sockets (that needs Landlock ABI 6 or later), so nothing '
                                        'narrows what they reach over the network.'))
    python = interpreter(avoid, system)
    if python is None:
        return Rules(kernel=True, why=_('No Python of the system was found outside the run’s folders and the home '
                                        'folder to put the network rules on with, so nothing narrows what commands '
                                        'reach over the network.'))
    return Rules(scoped, ports or None, python, True,
                 None if scoped else _('This computer’s kernel cannot keep commands from its abstract sockets: that '
                                       'needs Landlock ABI 6 or later.'))


def failed_closed(code: Optional[int], output: str) -> bool:
    """Whether a command run behind the launcher was not run because its rules could not be put on: its exit status
    and the first words of its output are the launcher's (a command that printed them and exited so itself would be
    taken as not run)."""
    return code == LAUNCHER_FAILED and output.startswith(LAUNCHER_MARK)


def _ports(ports: tuple) -> str:
    return ', '.join(str(port) for port in ports)


def network_where(rules: Rules = Rules(), sandbox: str = SANDBOX) -> str:
    """Where a contained command with the network on runs, in words for the model (CF6), with the rules in force
    (`network_rules`): once, which ports it may connect to, so that a refused connect is not tried again blindly.
    `sandbox` names the sandbox (`tools.host`'s is on this computer)."""
    if not rules.active:
        return sandbox + _REACHED
    if not rules.ports:
        return sandbox + _REACHED + ', but not this computer\'s abstract Unix sockets'
    many = len(rules.ports) > 1
    where = (f'{sandbox} with the network on, where a TCP connection may go only to port{"s" if many else ""} '
             f'{_ports(rules.ports)}, on any computer (to any other it fails with "Permission denied")')
    if rules.scoped:
        return (where + ' and this computer\'s abstract Unix sockets cannot be reached; a service on this computer or '
                f'the local network on {"one of those ports" if many else "that port"}, and anything over UDP, can '
                'still be reached')
    return (where + f'; a service on this computer or the local network on {"one of those ports" if many else "that port"}, '
            'this computer\'s abstract Unix sockets and anything over UDP can still be reached')


def local_services(rules: Rules = Rules()) -> str:
    """What a person is told of a folder whose network is on, on its switch and on every card, by the rules in force
    (`network_rules`): with none, that services on this computer are reachable, and why where the kernel could have
    narrowed it."""
    if not rules.active:
        words = _('With the network on, commands in this folder can also reach services on this computer and on the '
                  'local network, a model server among them.')
        return words + ' ' + rules.why if rules.kernel and rules.why else words
    if not rules.ports:
        return _('With the network on, commands in this folder can also reach services on this computer and on the '
                 'local network, a model server among them, but not this computer’s abstract sockets.')
    count = len(rules.ports)
    if rules.scoped:
        return ngettext('With the network on, a command in this folder can connect to any computer, this one included, '
                        'on TCP port {ports} only, and cannot reach this computer’s abstract sockets; a local service '
                        'on that port is reachable, and so is anything over UDP.',
                        'With the network on, a command in this folder can connect to any computer, this one included, '
                        'on TCP ports {ports} only, and cannot reach this computer’s abstract sockets; a local service '
                        'on one of those ports is reachable, and so is anything over UDP.',
                        count).format(ports=_ports(rules.ports))
    return ngettext('With the network on, a command in this folder can connect to any computer, this one included, on '
                    'TCP port {ports} only; a local service on that port is reachable, and so are this computer’s '
                    'abstract sockets and anything over UDP.',
                    'With the network on, a command in this folder can connect to any computer, this one included, on '
                    'TCP ports {ports} only; a local service on one of those ports is reachable, and so are this '
                    'computer’s abstract sockets and anything over UDP.',
                    count).format(ports=_ports(rules.ports))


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


def command_path(command: str, search: str) -> Optional[str]:
    """The program a command names: itself when it holds a slash, else the first found in `search` (a `PATH`), looking
    only in its entries that are full paths (an empty or relative one would mean the daemon's folder); None where none
    is."""
    if '/' in command:
        return command
    searched = os.pathsep.join(entry for entry in search.split(os.pathsep) if os.path.isabs(entry))
    found = shutil.which(command, path=searched) if searched else None
    return found if found is not None and os.path.isabs(found) else None


def server_folder_fault(path: str, home: str, own: Iterable[str]) -> Optional[str]:
    """Why `path` (resolved) may not be a folder of a server's sandbox, in words for a person, or None: there is no
    folder there; it is `/`; it is or holds the home folder `home`, which the sandbox hides; it is, holds or lies inside
    one of Tureen's `own` folders; it is or holds what the profile hides or makes anew (`HIDDEN`), or lies inside
    `/proc`, `/dev`, `/sys` or `/run`; it is or lies inside a `.git`."""
    if not os.path.isdir(path):
        return _('There is no folder at {path}.').format(path=path)
    if path == '/':
        return _('The whole file system cannot be granted; choose a folder inside it.')
    kept = [home] if paths.within(home, path) else []
    kept += [folder for folder in own if paths.within(folder, path) or paths.within(path, folder)]
    kept += [folder for folder in HIDDEN if paths.within(folder, path)]
    kept += [folder for folder in SYSTEM if paths.within(path, folder)]
    if not kept and paths.is_git(path):
        kept = ['.git']
    if kept:
        return _('{path} cannot be given to a server’s sandbox: it is, holds or lies inside {folder}, which the '
                 'sandbox keeps from the server.').format(path=path, folder=kept[0])
    return None


def _toolchain_folders(home: str) -> list:
    """Every folder `SERVER_BIND_BACKS` names, full paths."""
    named = {name: under for name, _markers, under in BIND_BACKS}
    return [os.path.join(home, named[name] if name in named else name)
            for _commands, names, caches in SERVER_BIND_BACKS for name in (*names, *caches)]


class Place(NamedTuple):
    """A path met on the way to a program: a link, or where the way ends. `through`: a link to a folder on the way."""
    path: str
    through: bool = False


class Needs(NamedTuple):
    """What a server's program needs shown (`server_needs`): `folders`, read-only; `hidden`, the first of its places the
    sandbox hides and none of its folders shows, and `barred`, the first of those whose folder may not be given, with
    that folder."""
    folders: list
    hidden: Optional[str]
    barred: Optional[tuple]


def _way(path: str, system: System) -> list:
    """Each link met on the way to `path`, at its own place, and last where the way ends."""
    met: list = []
    at, left = '/', path.split('/')
    while left and len(met) < MOST_LINKS:
        part = left.pop(0)
        if part in ('', '.', '..'):
            at = os.path.dirname(at) if part == '..' else at
            continue
        at = os.path.join(at, part)
        target = system.link(at)
        if target is not None:
            met.append(Place(at, any(left)))
            at, left = '/' if target.startswith('/') else os.path.dirname(at), target.split('/') + left
    return [*met, Place(system.real_path(path))]


def _environment(path: str, system: System) -> Optional[str]:
    """The folder of the Python virtual environment whose program `path` is, or None."""
    folder = os.path.dirname(path)
    top = os.path.dirname(folder)
    inside = os.path.basename(folder) in ('bin', 'Scripts') and system.exists(os.path.join(top, 'pyvenv.cfg'))
    return top if inside else None


def _installation(path: str, system: System) -> Optional[str]:
    """The folder of the one installation the interpreter at `path` is of: that of its `bin`, where its libraries lie
    beside it; None for any other program."""
    folder = os.path.dirname(path)
    top = os.path.dirname(folder)
    if os.path.basename(folder) != 'bin':
        return None
    held = [name for lib in ('lib', 'lib64') for name in system.names(os.path.join(top, lib))]
    return top if any(name == 'node_modules' or PYTHONS.fullmatch(name) for name in held) else None


def _package(path: str) -> Optional[str]:
    """The folder of the npm package installed on its own that holds `path`: the outermost `node_modules/NAME`, or
    `node_modules/@SCOPE/NAME`, where its own packages lie too."""
    above, inside, rest = path.partition('/node_modules/')
    names = rest.split('/')
    count = 2 if names[0].startswith('@') else 1
    return above + inside + '/'.join(names[:count]) if inside and len(names) > count else None


def _script_runner(path: str, search: str, system: System) -> Optional[str]:
    """The program the first line of the script at `path` names, one named to `env` looked for in `search`; None where
    there is no such line, it is longer than `FIRST_LINE` or is not text."""
    data = system.start(path, FIRST_LINE)
    line, ended, _rest = data.partition(b'\n')
    if not line.startswith(b'#!') or not ended and len(data) == FIRST_LINE:
        return None
    try:
        words = line[2:].decode('utf-8').split()
    except UnicodeDecodeError:
        return None
    if words and os.path.basename(words[0]) == 'env':
        named = next((word for word in words[1:] if not word.startswith('-') and '=' not in word), None)
        found = command_path(named, search) if named and '\0' not in named else None
    else:
        found = words[0] if words else None
    return found if found and os.path.isabs(found) and '\0' not in found else None


def _python_of(folder: str, system: System) -> str:
    """The interpreter of the virtual environment `folder`: its `python`, or, where that leads nowhere or is a copy of
    its own, one in the folder the `home` line of its `pyvenv.cfg` names."""
    python = os.path.join(folder, 'bin', 'python')
    real = system.real_path(python)
    if not paths.within(real, folder) and system.runnable(real):
        return python
    for line in system.start(os.path.join(folder, 'pyvenv.cfg'), CONFIG_BYTES).decode('utf-8', 'replace').splitlines():
        name, _equals, value = line.partition('=')
        if name.strip().lower() == 'home' and os.path.isabs(value.strip()) and '\0' not in value:
            return os.path.join(value.strip(), 'python')
    return python


def server_needs(program: str, search: str, home: str, own: Iterable[str], shown: Iterable[str] = (),
                 system: Optional[System] = None) -> Needs:
    """What the program at `program` needs of what a server's sandbox hides (see the module): its folders, each that may
    be given, none inside another, whether or not the server's folders `shown` show it. `search` is the server's `PATH`."""
    system = system or System()
    own, shown = tuple(own), tuple(shown)
    hides = (home, '/tmp', '/run', SNAP_DATA, *own)
    never = (home, *(os.path.join(home, under) for under in NEVER_WHOLE))

    def may(folder: str) -> bool:
        return folder not in never and server_folder_fault(folder, home, own) is None

    def holder(place: Place, runner: bool) -> str:
        environment = _environment(place.path, system)
        if environment is not None:
            return environment
        if runner and place.through:
            return os.path.dirname(place.path)
        installation = _installation(place.path, system) if runner and system.link(place.path) is None else None
        if installation is not None and may(installation):
            return installation
        toolchain = next((folder for folder in _toolchain_folders(home) if paths.within(place.path, folder)), None)
        return toolchain or _package(place.path) or os.path.dirname(place.path)
    made: list = []
    hidden = barred = None
    way = _way(program, system)
    for place in way:
        if not _under(place.path, hides):
            continue
        folder = holder(place, PYTHONS.fullmatch(os.path.basename(way[-1].path)) is not None)
        if may(folder):
            made.append(folder)
        if not _under(place.path, shown) or _under(place.path, own):
            hidden = hidden or place.path
            barred = barred or (None if may(folder) else (place.path, folder))
    runners = [_script_runner(way[-1].path, search, system)]
    found = [_environment(place.path, system) for place in (*way, *(_way(runners[0], system) if runners[0] else ()))]
    runners += [_python_of(folder, system) for folder in dict.fromkeys(found) if folder is not None]
    for path in dict.fromkeys(runners):
        made += [folder for place in (_way(path, system) if path else ()) if _under(place.path, hides)
                 for folder in (holder(place, True),) if may(folder)]
    return Needs(_tops(made), hidden, barred)


def server_missing(program: str, search: str, home: str, own: Iterable[str], shown: Iterable[str] = (),
                   system: Optional[System] = None) -> list:
    """The folders the program at `program` needs (`server_needs`) that none of `shown` shows, each `{"path", "write"}`,
    read-only."""
    shown = tuple(shown)
    needs = server_needs(program, search, home, own, shown, system)
    return [{'path': path, 'write': False} for path in needs.folders if not _under(path, shown)]


def server_suggestions(command: str, search: str, home: str, folders: Iterable[str] = (),
                       system: Optional[System] = None, own: Iterable[str] = ()) -> list:
    """The folders to suggest for a server's sandbox, each `{"path", "write"}`, that exist and that none of its
    `folders` already shows: those the program of its `command` (looked for in `search`, a `PATH`) needs, read-only
    (`server_needs`); and for a command `SERVER_BIND_BACKS` names, its toolchain's folders, read-only, and the folders it
    writes its downloads to, writable. None that Tureen's `own` folders bar."""
    system = system or System()
    kept = [path for path in folders]
    found = command_path(command, search)
    made: list = []
    if found is not None and os.path.isabs(found):
        made += [(path, False) for path in server_needs(found, search, home, own, kept, system).folders]
    names = {os.path.basename(command), *([os.path.basename(found)] if found else [])}
    named = {name: under for name, _markers, under in BIND_BACKS}
    for commands, programs, caches in SERVER_BIND_BACKS:
        if names & set(commands):
            made += [(os.path.join(home, named[name]), False) for name in programs]
            made += [(os.path.join(home, cache), True) for cache in caches]
    suggested: dict = {}
    read = [path for path, write in made if not write]
    for path, write in made:
        if path not in suggested and system.is_dir(path) and not _under(path, kept) and (
                write or not _under(path, [other for other in read if other != path and system.is_dir(other)])):
            suggested[path] = write
    return [{'path': path, 'write': write} for path, write in suggested.items()]


def server_arguments(working: Optional[str], folders: Iterable[dict], home: str, own: Iterable[str],
                     program: str, system: Optional[System] = None, network: bool = True, search: str = '') -> list:
    """The arguments that start a stdio MCP server contained (see the module), its program and arguments to follow:
    its `working` folder (resolved; None for none, then it starts in `SERVER_CWD`) writable, its further `folders`
    (`{"path", "write"}`, resolved) as each says, `home` hidden, Tureen's `own` folders hidden, the network on unless
    `network` is off (the server's switch, WP-224: then `--unshare-net`, and `/etc/resolv.conf`'s target is not bound).
    Refused, in words for a person (`Refused.sentence`), for a folder that may not be given (`server_folder_fault`,
    then `fit`), a folder that a link now stands in place of, or a `program` (as it is found, and as its links lead)
    that the sandbox would hide, before anything is started: with the folders to add, all it needs, where some may be
    (`Refused.folders`; `search` is the server's `PATH`)."""
    system = system or System()
    own = tuple(own)
    grants = [paths.Grant(working, 'trusted')] if working else []
    grants += [paths.Grant(item['path'], 'trusted' if item['write'] else 'read_only') for item in folders]
    for grant in grants:
        fault = server_folder_fault(grant.path, home, own)
        if fault is not None:
            raise Refused(fault, HIDES, fault)
    call = Call(paths.Folders(working, tuple(grants), own), home, cwd=working or SERVER_CWD, network=network)
    try:
        fit(call, system)
    except Refused as refused:
        raise Refused(refused.sentence, refused.reason, refused.sentence) from None
    shown = [grant.path for grant in grants]
    needs = server_needs(program, search, home, own, shown, system)
    if needs.barred is not None:
        path, folder = needs.barred
        words = _('There is no folder at {path}.').format(path=folder) if not os.path.isdir(folder) else \
            _('The server’s command {command} lies in {folder}, which its sandbox hides and which cannot be added to it. '
              'To run in a sandbox, the command must lie in a folder of its own and be given by its full path there.'
              ).format(command=path, folder=folder)
        raise Refused(words, UNSEEN, words)
    if needs.hidden is not None:
        missing = [path for path in needs.folders if not _under(path, shown)]
        folder = next(path for path in needs.folders if paths.within(needs.hidden, path))
        words = _('The server’s command {command} lies in {folder}, which its sandbox hides; add {folders} to its '
                  'sandbox, read-only, to run it there.').format(command=needs.hidden, folder=folder,
                                                                 folders=', '.join(missing))
        raise Refused(words, UNSEEN, words, [{'path': path, 'write': False} for path in missing])
    try:
        _still(call, [], Scan())
    except Refused as refused:
        raise Refused(refused.sentence, refused.reason, refused.sentence) from None
    return arguments(call, Scan(), system)


def server_sandbox_words(found: Optional[Check]) -> Optional[str]:
    """Why a server cannot run in a sandbox here, in words, by the start-up check the daemon made for servers (`found`;
    None until it is made); None where it can."""
    if found is not None and found.mode == CONTAINED:
        return None
    if found is None:
        return _('Whether servers can run in a sandbox here is not known yet.')
    if found.cause == FLATPAK:
        return flatpak.stdio_refused()
    if found.cause == MISSING:
        return _('Servers cannot run in a sandbox because bubblewrap is not installed at /usr/bin/bwrap.')
    return _('Servers cannot run in a sandbox here, because the sandbox did not start. Tureen’s log has bubblewrap’s '
             'own message.')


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


def skill_fault(path: str, folders: paths.Folders, home: str, places: Iterable[str] = ()) -> bool:
    """Whether the real folder `path` of a skill may not be shown to a command: it is or holds the home folder, a folder
    of the run, one of Tureen's own, what the profile hides or one of the `places` skills are kept in, whose other skills
    it would show; it lies inside what is the system's own; or it lies in one of Tureen's own folders and not in the
    library there (`paths.LIBRARY`)."""
    kept = (home, *HIDDEN, *folders.own, *(grant.path for grant in folders.granted), *places)
    if any(paths.within(folder, path) for folder in kept) or _under(path, SYSTEM):
        return True
    holders = [folder for folder in folders.own if paths.within(path, folder)]
    if not holders:
        return False
    library = os.path.join(max(holders, key=len), paths.LIBRARY)
    return path == library or not paths.within(path, library)


def _skills(call: Call) -> list:
    """The skills of `call` the profile shows: each whose folder may be (`skill_fault`), once."""
    kept = []
    for path in dict.fromkeys(call.skills):
        if skill_fault(path, call.folders, call.home, call.places):
            log.warning('The skill in %r is not shown to a command: its folder may not be', path)
        else:
            kept.append(path)
    return kept


def _tops(folders: Iterable[str]) -> list:
    """`folders`, each once, but for those inside another of them."""
    kept: list = []
    for path in sorted(set(folders), key=lambda path: (path.count('/'), path)):
        if not _under(path, kept):
            kept.append(path)
    return kept


def holder(path: str, folders: paths.Folders, skills: Iterable[str]) -> Optional[str]:
    """The folder named `.agents`, `.claude` or `.codex` that holds the folder of skills `path` the walk found, which a
    command must not move aside (see the module); None for a `path` of another name (a place, a link's target), and for a
    folder that is a mount or read-only already: one granted, in a read-only folder of the run, or in one of `skills`."""
    above = os.path.dirname(path)
    if not _named_skills(path) or _under(above, skills):
        return None
    grant = max((grant for grant in folders.granted if paths.within(above, grant.path)),
                key=lambda grant: len(grant.path), default=None)
    return None if grant is None or grant.trust == 'read_only' or grant.path == above else above


def _holders(folders: paths.Folders, skills: Iterable[str]) -> list:
    """The `holder` of each of `skills`, once."""
    skills = tuple(skills)
    return [above for above in dict.fromkeys(holder(path, folders, skills) for path in skills) if above is not None]


def _named_skills(path: str) -> bool:
    """Whether the last two parts of `path` are those of a folder of skills (`paths.SKILLS`), case aside."""
    above, name = os.path.split(path)
    return (os.path.basename(above).casefold(), name.casefold()) in paths.SKILLS


def _places(call: Call, hidden: list, binds: list, system: 'System') -> tuple:
    """(the places of `call` to hide before the bind-backs `binds` are shown, those to hide after, since one of them
    would show them) (see the module), where the profile hides `hidden`."""
    granted = [grant.path for grant in call.folders.granted]
    found = [path for path in call.places if not _under(path, (*granted, '/proc', '/dev')) and system.plain_folder(path)]
    return (_tops(path for path in found if not _under(path, hidden) and not _under(path, binds)),
            _tops(path for path in found if _under(path, binds)))


class _TooLarge(Exception):
    pass


class _Unreadable(Exception):
    pass


def _stopped(cancel: Any) -> bool:
    return cancel is not None and cancel.is_cancelled()


def fit(call: Call, system: Optional[System] = None):
    """Refused, in words, for a run whose folders a command may not be given (see the module): one that is, holds or
    lies inside what the profile hides (`HIDDEN`, `SYSTEM`); one that is or lies inside a `.git`; a writable one that
    holds one of Tureen's own folders that exists; and for one with a place of skills to hide that every command needs
    (`NEEDED`)."""
    system = system or System()
    hidden_now = hidden_folders(call.home if call.hide_home else None, system)
    for path in _places(call, hidden_now, [], system)[0]:
        needed = next((folder for folder in NEEDED if paths.within(folder, path)), None)
        if needed is not None:
            raise Refused(f'Commands cannot run: {path} is a folder skills are kept in, which the sandbox hides from a '
                          f'command, and it is or holds {needed}, which every command needs. The user can take it off the '
                          'list of further folders of skills.', HIDES)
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
         most: int = MOST_COVERS, places: Iterable[str] = (), skills: Iterable[str] = ()) -> Scan:
    """Walk the folders of a run and say what to bind read-only and what to cover (see the module): in its writable
    folders `.git` and the files linked to outside; in those, its read-only folders and the bind-backs `binds`, Unix
    sockets; in the run's folders, the files that may hold secrets (`tools.os.SECRET_PATTERNS` and the user's
    `guarded`) where the deepest grant that holds them does not show them (`paths.Grant.show_secrets`); in its writable
    folders, the folders of skills, by name or one of `places`; and in the `skills` shown to the command, the sockets and
    the files that may hold secrets. Refused, in
    words, for a folder the walk cannot finish or list, whose linked files and sockets need more than `budget` binds,
    or whose files that may hold secrets are more than `most`; `cancel` (anything with `is_cancelled()`) stops it, as
    `Refused` too."""
    writable = sorted(dict.fromkeys(_writable(folders)))
    granted = {grant.path: grant for grant in folders.granted}
    read_only = sorted(path for path in granted if path not in writable)
    others = sorted(path for path in dict.fromkeys(binds) if path not in granted)
    walk = _Walk(writable, set(granted), tuple(folders.own), cancel, time.monotonic() + seconds, entries,
                 patterns(tuple(str(pattern) for pattern in guarded)), places)
    links: list = []
    made, root = 0, ''
    try:
        for root in writable:
            walk.folder(root, True, covering=not granted[root].show_secrets)
        for root in read_only:
            walk.folder(root, False, covering=not granted[root].show_secrets)
        for root in others:
            walk.folder(root, False, run=False)
        for root in skills:
            walk.folder(root, False, covering=True)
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
                tuple(dict.fromkeys(walk.sockets)), files, whole, tuple(_tops(walk.skills)))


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
                 guard: Any = None, places: Iterable[str] = ()):
        self.roots, self.skip, self.own, self.cancel = roots, skip, own, cancel
        self.deadline, self.most = deadline, most
        self.guard = guard
        self.places = frozenset(places)
        self.skills: list = []  # the folders of skills met in a writable folder, and those a link of such a name leads to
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

    def _own(self, path: str, root: str) -> bool:
        """Whether `path` lies in one of Tureen's own folders that the walk does not enter: every one but those that
        hold the folder the walk began at (`root`), whose folders are the run's (the Flatpak's workspace lies in its
        data folder, WP-185); an own folder inside that one is still not entered."""
        return any(paths.within(path, own) and not paths.within(root, own) for own in self.own)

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
            if writable and self._of_skills(path) and not self._own(path, root):
                self.skills.append(path)
            if path not in self.skip and not self._own(path, root):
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
            if writable:
                self._skills_link(path)
            if self.covering and folder not in self.hidden and (
                    self.whole.get(folder) or self.guard.name(path) or self.guard.ends(_parts(path))):
                self.pointing.append(path)
        elif stat.S_ISSOCK(entry.stat(follow_symlinks=False).st_mode):
            self.sockets.append(path)

    def _of_skills(self, path: str) -> bool:
        """Whether an entry met is a folder of skills by its two names, or one of the places."""
        return path in self.places or _named_skills(path)

    def _skills_link(self, path: str):
        """A link that stands for a folder of skills, or for the folder one is in (`.agents`): the folder it leads to is
        read-only too, when it lies in a writable folder of the run, as `_git` has a link's target."""
        name = os.path.basename(path).casefold()
        inner = next((second for first, second in paths.SKILLS if name == first), None)
        if not self._of_skills(path) and inner is None:
            return
        named = os.path.realpath(path if inner is None else os.path.join(path, inner))
        if os.path.isdir(named) and not paths.is_git(named) and any(paths.within(named, root) for root in self.roots):
            self.skills.append(named)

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


ROOT = ('--ro-bind', '/', '/', '--dev', '/dev', '--proc', '/proc')


def hidden_folders(home: Optional[str], system: 'System') -> list:
    """The folders the profile hides behind an empty tmpfs: `/tmp`, `/run`, `home` where it is hidden (not None),
    and `/var/snap` where `system` says it is a folder."""
    return ['/tmp', '/run'] + ([home] if home else []) + ([SNAP_DATA] if system.is_dir(SNAP_DATA) else [])


def head(hidden: Iterable[str]) -> list:
    """The profile's beginning, which every sandbox Tureen starts shares (`arguments`, and the git tool's from the
    Flatpak, `tools.host`): bubblewrap, the root read-only, `/dev` and `/proc` new, then each of `hidden` empty."""
    args = [BWRAP, *ROOT]
    for folder in hidden:
        args += ['--tmpfs', folder]
    return args


def tail(network: bool, chdir: str) -> list:
    """The profile's end before the command (see `head`): every namespace unshared, the network's unless `network`,
    a new session, ended with its parent, no capabilities, in `chdir`."""
    return (['--unshare-user', '--unshare-pid'] + ([] if network else ['--unshare-net'])
            + ['--unshare-ipc', '--new-session', '--die-with-parent', '--cap-drop', 'ALL', '--chdir', chdir, '--'])


def arguments(call: Call, found: Scan = Scan(), system: Optional[System] = None) -> list:
    """The arguments that start a command for `call`, contained (see the module), with what `scan` `found` covered;
    the command line follows them. Pure, but for the facts `system` gives: whether `/var/snap` and each of Tureen's
    own folders exist, where `/etc/resolv.conf` leads, and which places of skills are there; a stored bind-back that may
    not be bound, and a skill that may not be shown, are left out, and logged."""
    system = system or System()
    folders = call.folders
    working = folders.working
    hidden = hidden_folders(call.home if call.hide_home else None, system)
    binds = _binds(call)
    before, after = _places(call, hidden, binds, system)
    args = head([*hidden, *before])
    if call.network:
        target = system.real_path(RESOLV_CONF)
        if target != RESOLV_CONF and _under(target, hidden):
            args += ['--ro-bind-try', target, target]
    for path in binds:
        args += ['--ro-bind-try', path, path]
    for path in after:
        args += ['--tmpfs', path]
    grants = sorted(folders.granted, key=lambda grant: (grant.path.count('/'), grant.path != working, grant.path))
    shown = [(grant.path, '--ro-bind' if grant.trust == 'read_only' else '--bind') for grant in grants]
    shown += [(path, '--bind') for path in _holders(folders, found.skills)]
    for path, bind in sorted(shown, key=lambda one: one[0].count('/')):  # each after what it lies in
        args += [bind, path, path]
    for path in (*found.links, *found.gits, *found.skills):
        args += ['--ro-bind', path, path]
    skills = _skills(call)
    args += _covers(found, lambda path: not _under(path, skills))
    seen = [grant.path for grant in grants] + binds
    for own in folders.own:
        if system.is_dir(own) and (not _under(own, hidden) or _under(own, seen)):
            args += ['--tmpfs', own]
    for path in skills:
        args += ['--ro-bind', path, path]
    args += _covers(found, lambda path: _under(path, skills))
    args += tail(call.network, call.cwd or working or '/')
    if call.network and call.rules.active:
        args += [str(call.rules.python), '-I', '-S', '-c', LAUNCHER, call.rules.spec(), '--']
    return args


def _covers(found: Scan, wanted: Callable[[str], bool]) -> list:
    """The arguments that cover what the walk `found`, each path that is `wanted`: the sockets, then the files that may
    hold secrets, then the folders of such files."""
    args: list = []
    for path in filter(wanted, (*found.sockets, *found.guarded)):
        args += ['--ro-bind', '/dev/null', path]
    for path in filter(wanted, found.guarded_folders):
        args += ['--tmpfs', path, '--remount-ro', path]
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
    found = scan(folders, cancel, budget=budget, binds=binds, guarded=call.guarded, places=call.places,
                 skills=_skills(call))
    _still(call, binds, found)
    where = found_words(network_where(call.rules) if call.network else NO_NETWORK, folders, found)
    return Form(tuple(arguments(call, found, system) + ['/bin/sh', '-c']), where), found


def found_words(where: str, folders: paths.Folders, found: Scan) -> str:
    """`where` a contained command runs, with what the walk `found` changed for it, in words for the model and the
    record (CF6): the folders read-only because they hold files that also have names outside, and the Unix sockets
    covered."""
    working = folders.working or '/'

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
    return where


def _real(path: str, folder: bool) -> bool:
    """Whether `path` is still what was checked: reached from `/` one part at a time through no link
    (`paths.open_checked`, `O_NOFOLLOW` at every part), and a folder (`folder`) or at least not a link."""
    if path == '/':
        return True  # it has no parent to be opened from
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
    socket, a file or folder that may hold secrets, a folder of skills, a skill shown) the same, or gone. A bind-back that
    is not there is left to bubblewrap (`--ro-bind-try`)."""
    changed = [grant.path for grant in call.folders.granted if not _real(grant.path, True)]
    changed += [path for path in binds if os.path.lexists(path) and not _real(path, True)]
    changed += [path for path in (*found.links, *found.gits, *found.sockets, *found.guarded) if not _real(path, False)]
    changed += [path for path in (*found.guarded_folders, *_holders(call.folders, found.skills), *found.skills,
                                  *_skills(call)) if not _real(path, True)]
    if changed:
        raise Refused(f'Commands cannot run: {changed[0]} is no longer the folder or file that was granted or found: '
                      'a link stands in its place, or on the way to it.', CHANGED,
                      _('Commands cannot run: {path} is no longer the folder that was granted, because a link '
                        'stands in its place.').format(path=changed[0]))


def decide(enabled: bool = True, folder: Optional[str] = None, home: Optional[str] = None, own: Iterable[str] = (),
           system: Optional[System] = None, seconds: float = CHECK_SECONDS, workspaces: Optional[str] = None) -> Check:
    """The mode commands are in, as the daemon decides it as it starts and when `agent.contain` changes: in the
    Flatpak, whatever the setting, this computer's sandbox where the Flatpak has host access and its check passes
    (`tools.host.bounded`, WP-187: `tools.host.check` within `tools.host.CHECK_TOTAL` seconds in all), else its own
    sandbox's check (`tools.portal.check`, in a folder made in `workspaces`, the data folder's folder of
    workspaces), and no shell where there is none to make it there; a host check that raised falls through to the
    Flatpak's sandbox, logged; with the setting off, "ask by rule", with nothing started; else the check. With the
    kernel's Landlock ABI."""
    system = system or System()
    if system.in_flatpak() and workspaces is not None:
        from . import host, portal  # they load Gio, which nothing else here needs
        try:
            found = host.bounded(workspaces, home, own)
        except Exception as error:
            log.exception('The check of commands on this computer failed')
            found = host._failed(host.OTHER, _('Commands cannot run on this computer: their check failed '
                                               '({error}).').format(error=error), str(error))
        if found.mode == CONTAINED:
            return found
        inner = portal.check(workspaces)
        if found.cause == host.NO_ACCESS:
            return inner
        log.warning('Commands on this computer were not checked as able to run (%s: %s); the Flatpak\'s sandbox is '
                    'used instead', found.cause, found.detail)
        return inner._replace(sentence=' '.join(part for part in (inner.sentence, found.sentence) if part))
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
