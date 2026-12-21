"""The home folder every test of a run has, a temporary one of the run's own, set by the suite's two entry points
(`run.py`, `run_core.py`) before anything of Tureen is loaded: an agent's run lists the skills kept in the home folder
(step 13), and no test may read a person's. A process a test starts inherits it, and Tureen reads no other name for
the home folder. `/etc/codex/skills`, the one place outside the home folder, is a constant of `skills.places`, which
`no_system_skills` makes a folder of that home in this process: the entry points call it, and so do the scripts that
are a daemon for the tests (`daemon_child.py`, `socket_daemon.py`), each a process of its own.

**Not covered:** a child that calls no `no_system_skills` and makes a `Runtime`, a script a test hands to `python3 -c`
or an application a test starts itself. It inherits the temporary `HOME` and keeps the real `SYSTEM`, which nothing
reads until a skill is listed there; WP-298 looks at each of them again before a run lists skills."""
import os


def take(folder: str) -> str:
    """Make `folder`/home this process's home folder, new and empty, and give it."""
    # Where X's own key is found by the home folder alone, a display is still reached.
    key = os.path.join(os.environ.get('HOME', ''), '.Xauthority')
    if 'XAUTHORITY' not in os.environ and os.path.isfile(key):
        os.environ['XAUTHORITY'] = key
    home = os.path.join(folder, 'home')
    os.mkdir(home, 0o700)
    os.environ['HOME'] = home
    return home


def no_system_skills():
    """Look for an administrator's skills under this process's home folder, where there are none, not in `/etc`."""
    from src.skills import places
    places.SYSTEM = os.path.join(os.environ['HOME'], 'etc', 'codex', 'skills')
