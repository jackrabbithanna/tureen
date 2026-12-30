"""`tureen complete WHAT [PREFIX]`: the names a shell's completion (`data/completions/`) offers for an argument, from
the daemon that serves the data folder. A hidden command: in no help, and not in `names.COMMANDS`.

It prints the names of `WHAT` that begin with `PREFIX`, one a line, and nothing else, and its status is 0 whatever
happens: a shell runs it as the user types. `WHAT` is one of `KINDS`: `hosts` (`hosts/list`: each host's short name
and name), `collections` (`collections/list`: each name), `tools` (`tools/list`: each name), `sessions`
(`sessions/list` of the history, of the commands' activity and of the outside clients', the newest `SESSIONS` of
each: each id), `settings`
(`settings/get`: each key), `chat-roles`, `decision-roles` and `image-roles` (`roles/list`: each name of a role of
that kind the user added; the scripts name the built-in ones), `recipes` (`recipes/list`: each name), `agents`
(`agents/list`: each saved agent's name, WP-273), `skills` (`skills/list`: the name of each skill outside a project,
WP-296), `library-skills` (of those, the ones in Tureen's library, which alone are updated and removed, WP-311), and `projects`
(`projects/list`: the name of each project that is not archived, WP-442). `variables
RECIPE [PREFIX]` gives the variables of the kept recipe named `RECIPE` (`recipes/get`), each as `NAME=`, what
`tureen recipe run --var` takes. Each is a Read call the daemon answers from its own stores; none makes it ask a host.
Models are not completed: `models/list` asks the host for its list whenever the daemon has none at hand.

**It never starts a daemon,** and never takes one over: it connects to the socket alone (`Connection`, never
`attach.attach`), and only while a daemon holds the lock beside it (`lock.held`, which creates nothing), since a
socket systemd listens on for a daemon that is not running (`tureen.socket`) would start one; it connects within
`CONNECT_SECONDS`, and every answer is waited for within `SECONDS` in all. With no runtime folder, no daemon running,
a daemon of another data folder (by its engine lock's identity, `attach.folder_identity`, which looks at that file
and reads nothing of it) or one that does not answer in time, it prints nothing. It reads no file of the data folder
and opens no database.

**What it prints** is text from the daemon, which a shell inserts on the command line. A name holding anything that
is not plain text there (a control character, a line break, a tab, a mark that turns text's direction: what
`output.clean` would change) or that standard output's encoding cannot hold is left out, never changed: a changed name
would name nothing. The scripts quote each name as one word."""
import os
import sys
import time
from typing import Any, Callable, Optional, Sequence

from .output import PROGRAM, clean

# How long the helper waits to connect, and for every answer together: a shell is waiting on it.
CONNECT_SECONDS = 0.3
SECONDS = 1.5
# How many sessions of each list (`sessions/list`'s own most, `own.PAGE_MOST`).
SESSIONS = 100
# The lists of sessions: the history's and the activity's, a command's and an MCP client's (`history.HISTORY`,
# `history.ACTIVITY`).
ORIGINS = ('window', 'cli', 'mcp')

Call = Callable[[str, Any], Any]


def _listed(found: Any, key: str) -> list:
    items = found.get(key) if isinstance(found, dict) else None
    return [item for item in items if isinstance(item, dict)] if isinstance(items, list) else []


def hosts(call: Call) -> list:
    return [name for host in _listed(call('hosts/list', {}), 'hosts')
            for name in (host.get('shortName'), host.get('name'))]


def collections(call: Call) -> list:
    return [collection.get('name') for collection in _listed(call('collections/list', {}), 'collections')]


def tools(call: Call) -> list:
    return [tool.get('name') for tool in _listed(call('tools/list', {}), 'tools')]


def sessions(call: Call) -> list:
    return [session.get('contextId') for origin in ORIGINS
            for session in _listed(call('sessions/list', {'origin': origin, 'limit': SESSIONS}), 'sessions')]


def settings(call: Call) -> list:
    found = call('settings/get', {})
    values = found.get('values') if isinstance(found, dict) else None
    return list(values) if isinstance(values, dict) else []


def roles_of(kind: str) -> Callable[[Call], list]:
    """The roles of `kind` the user added (`roles/list`: each name of a role not built in), which a script offers
    beside the built-in ones it names itself."""
    def roles(call: Call) -> list:
        return [role.get('name') for role in _listed(call('roles/list', {}), 'roles')
                if role.get('kind') == kind and role.get('builtin') is False]
    return roles


def recipes(call: Call) -> list:
    return [recipe.get('name') for recipe in _listed(call('recipes/list', {}), 'recipes')]


def agents(call: Call) -> list:
    return [agent.get('name') for agent in _listed(call('agents/list', {}), 'agents')]


def skills(call: Call) -> list:
    return [skill.get('name') for skill in _listed(call('skills/list', {}), 'skills')]


def library_skills(call: Call) -> list:
    return [skill.get('name') for skill in _listed(call('skills/list', {}), 'skills') if skill.get('place') == 'library']


def projects(call: Call) -> list:
    # One that begins with a dash would be read as an option after `--project`.
    return [project.get('name') for project in _listed(call('projects/list', {}), 'projects')
            if project.get('archivedAt') is None and not str(project.get('name')).startswith('-')]


def variables(call: Call, recipe: str) -> list:
    """The variables of the kept recipe named `recipe`, each as `NAME=`."""
    found = call('recipes/get', {'name': recipe})
    document = found.get('document') if isinstance(found, dict) else None
    return [f"{variable['name']}=" for variable in _listed(document, 'variables')
            if isinstance(variable.get('name'), str)]


KINDS = {'hosts': hosts, 'collections': collections, 'tools': tools, 'sessions': sessions, 'settings': settings,
         'chat-roles': roles_of('chat'), 'decision-roles': roles_of('decision'), 'image-roles': roles_of('image'),
         'recipes': recipes, 'agents': agents, 'skills': skills, 'library-skills': library_skills,
         'projects': projects}
# The kinds that take an argument before the prefix: the recipe whose variables are given.
GIVEN = {'variables': variables}


def safe(name: Any, encoding: Optional[str]) -> bool:
    """Whether `name` can be printed as it is, for a shell to insert: see the module."""
    if not isinstance(name, str) or not name or clean(name) != name or '\n' in name or '\t' in name:
        return False
    try:
        name.encode(encoding or 'utf-8')
    except (UnicodeError, LookupError):
        return False
    return True


def names(what: str, version: str, options: dict, given: Optional[str] = None) -> list:
    """The names of `what` the daemon serving the data folder gives, unchecked; [] when there is none to ask. `given`
    is the argument a kind of `GIVEN` takes. Raises whatever went wrong."""
    from ..engine import attach, lock
    from ..engine.connection import Connection, hello
    from ..engine.server import INITIALIZE
    environ = options.get('environ')
    runtime = options.get('runtime') or attach.runtime_folder(environ)
    data = os.path.abspath(options.get('data') or attach.data_folder(environ))
    if not lock.held(attach.lock_path(runtime)):
        return []
    end = time.monotonic() + SECONDS
    connection = Connection(attach.socket_path(runtime))
    connection.connect(CONNECT_SECONDS)
    try:
        def call(method: str, params: Any) -> Any:
            return connection.call(method, params, max(0.0, end - time.monotonic()))
        server = call(INITIALIZE, hello(PROGRAM, version, 'command'))
        served = server.get('dataFolder') if isinstance(server, dict) else None
        if served is None or served != attach.folder_identity(data):
            return []
        return GIVEN[what](call, given or '') if what in GIVEN else KINDS[what](call)
    finally:
        connection.close(CONNECT_SECONDS)


def main(argv: Sequence[str], version: str, options: Optional[dict] = None, out=None) -> int:
    """Print the names `argv` (`WHAT [PREFIX]`, or `WHAT GIVEN [PREFIX]` for a kind of `GIVEN`) asks for; 0,
    always."""
    out = out if out is not None else sys.stdout
    argv = list(argv)
    given = argv.pop(1) if len(argv) > 1 and argv[0] in GIVEN else None
    if not 1 <= len(argv) <= 2 or argv[0] not in KINDS and given is None:
        return 0
    prefix = argv[1] if len(argv) > 1 else ''
    try:
        found = names(argv[0], version, dict(options or {}), given)
    except Exception:
        return 0
    encoding = getattr(out, 'encoding', None)
    printed: set = set()
    try:
        for name in found:
            if safe(name, encoding) and name.startswith(prefix) and name not in printed:
                printed.add(name)
                out.write(name + '\n')
        out.flush()
    except (OSError, ValueError):
        pass
    return 0
