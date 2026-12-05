"""Containing commands (step 7): the bubblewrap profile a command runs in, and the start-up check that decides
whether commands are contained at all (WP-170). WP-176 grows this into the contained runner.

**The profile** (`profile`) is data, a list of arguments, in D2's order: a tmpfs comes before the binds that open
paths inside it. Only the distribution's `/usr/bin/bwrap` is used, never another path or a copy of Tureen's own,
which AppArmor refuses on Ubuntu (D2).

**The check** (`check`) runs that profile once, with a real folder and the command `true`, through `reaper.spawn`, for
at most `CHECK_SECONDS`; a sandbox that outlasts it is ended by `reaper.end`, its one PID. It answers with the mode:
contained; natively, where it fails, "ask by rule" (decision 2); in the Flatpak, where bubblewrap cannot start, no
`shell` (C38). A failure's cause is told apart by what the system says (`System`), not by bubblewrap's message, which
differs for the same refusal with the arguments; that message is kept for the log only. Nothing calls it yet.
"""
from gettext import gettext as _
import os
import re
import shutil
import tempfile
import time
from typing import NamedTuple, Optional

from .. import flatpak
from ..engine import reaper

BWRAP = '/usr/bin/bwrap'
CHECK_SECONDS = 5.0
# How long `reaper.end` waits after SIGTERM, and after SIGKILL, for a check that outlasted its time.
ENDING_SECONDS = (0.0, 1.0)
KILL_SECONDS = 2.0
APPARMOR_FOLDER = '/etc/apparmor.d'

CONTAINED, ASK_BY_RULE, NO_SHELL = 'contained', 'ask_by_rule', 'no_shell'
FLATPAK, MISSING, USERNS_OFF, APPARMOR, OTHER = 'flatpak', 'missing', 'userns_off', 'apparmor', 'other'


class Check(NamedTuple):
    """What the start-up check found: the mode; on failure its cause and the words for the user; and, for the log,
    what bubblewrap said (its exit status and last line, or that it ran out of time)."""
    mode: str
    cause: Optional[str] = None
    sentence: str = ''
    detail: str = ''


def profile(folder: str, home: str) -> list:
    """The arguments that run a command in `folder`, contained: the system read-only; private `/dev`, `/proc`, `/tmp`,
    `/run` and home; the folder writable at its own path; every namespace but the mounts' unshared, the network's
    included; a new session; ended with its parent; no capabilities. The command follows."""
    return [BWRAP, '--ro-bind', '/', '/', '--dev', '/dev', '--proc', '/proc', '--tmpfs', '/tmp', '--tmpfs', '/run',
            '--tmpfs', home, '--bind', folder, folder, '--unshare-user', '--unshare-pid', '--unshare-net',
            '--unshare-ipc', '--new-session', '--die-with-parent', '--cap-drop', 'ALL', '--chdir', folder, '--']


class System:
    """The facts the check reads, one method each, so that a test can give its own."""

    def in_flatpak(self) -> bool:
        return flatpak.in_flatpak()

    def exists(self, path: str) -> bool:
        return os.path.exists(path)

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

    def spawn(self, args: list, **options) -> reaper.Child:
        return reaper.spawn(args, **options)


def check(folder: Optional[str] = None, home: Optional[str] = None, system: Optional[System] = None,
          seconds: float = CHECK_SECONDS) -> Check:
    """Run the profile once, in `folder` (a new empty one when none is given, removed after) with `home` hidden (the
    user's when none is given), and say what mode commands are in."""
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
        code, said = _run(profile(folder, home or os.path.expanduser('~')) + ['true'], system, seconds)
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
    return Check(ASK_BY_RULE, cause, reason + ' ' + _('Until then, each command asks before it runs, by your rules.'),
                 detail)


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
