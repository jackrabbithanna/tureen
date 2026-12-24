"""The home folder every test of a run has, a temporary one of the run's own, set by the suite's two entry points
(`run.py`, `run_core.py`) before anything of Tureen is loaded: an agent's run lists the skills kept in the home folder
(step 13), and no test may read a person's. A process a test starts inherits it, and Tureen reads no other name for
the home folder. `/etc/codex/skills`, the one place outside the home folder, is a constant of `skills.places`, which
`no_system_skills` makes a folder of that home in this process: the entry points call it, and so do the scripts that
are a daemon for the tests (`daemon_child.py`, `socket_daemon.py`), each a process of its own.

**And no built-in skill** (`no_builtin_skills`, called beside it everywhere): Tureen's own are on with nothing said, so
every agent's run of the suite would be offered them, and its events and requests, which many tests hold by hand,
would change with each skill written. A test that wants them says so: in its own process with `skill_kit.built_in`,
and in a daemon of the tests' own by starting it with `BUILTIN_SKILLS` set to 1, which the two child scripts read
(`skills_of_a_child`) and Tureen never does.

**And nobody reaches GitHub or SkillsMP** (`TESTS`, which `skills.reaching` reads): set for this process and all it starts, it
makes `skills.github` and `skills.skillsmp` refuse to connect at all but where a test has put a server of its own in their
place (`github_kit`, `skillsmp_kit`).

A child of a test's own that makes a `Runtime` or an application (a script handed to `python3 -c`) calls
`skills_of_a_child` too: it inherits the temporary `HOME` alone."""
import os

# `skills.reaching.TESTS`: in a process that has it, GitHub and SkillsMP are a test's own server or nothing.
TESTS = 'TUREEN_TESTS'
# Set to 1 by a test that starts a daemon of the tests' own which is to have Tureen's built-in skills.
BUILTIN_SKILLS = 'TUREEN_TEST_BUILTIN_SKILLS'


def take(folder: str) -> str:
    """Make `folder`/home this process's home folder, new and empty, and give it."""
    # Where X's own key is found by the home folder alone, a display is still reached.
    key = os.path.join(os.environ.get('HOME', ''), '.Xauthority')
    if 'XAUTHORITY' not in os.environ and os.path.isfile(key):
        os.environ['XAUTHORITY'] = key
    home = os.path.join(folder, 'home')
    os.mkdir(home, 0o700)
    os.environ['HOME'] = home
    os.environ[TESTS] = '1'
    return home


def no_system_skills():
    """Look for an administrator's skills under this process's home folder, where there are none, not in `/etc`."""
    from src.skills import places
    places.SYSTEM = os.path.join(os.environ['HOME'], 'etc', 'codex', 'skills')


def no_builtin_skills():
    """Find none of Tureen's own skills in this process."""
    from src.skills import places
    places.BUILTIN_FOLDER = None


def skills_of_a_child():
    """Both, for a process a test starts; Tureen's own skills are kept where the test asked for them. And no GitHub and
    no SkillsMP, whatever
    environment the test gave it."""
    os.environ[TESTS] = '1'
    no_system_skills()
    if os.environ.get(BUILTIN_SKILLS) != '1':
        no_builtin_skills()
