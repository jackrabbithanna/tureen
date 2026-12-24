"""The folders the user grants the agent (step 7, WP-171): each folder's row (`agent_folders`: its path, trust level,
network switch and environment values) and the folders bound back into its sandbox (`agent_folder_binds`).

**A folder is kept resolved,** every link followed, and must be a folder when it is granted. Refused: `/`; Tureen's
own folders and anything inside them (`tools.paths.own_folders`: its data, configuration, state, cache and runtime
folders, and the folder of this store); and the home folder, or a folder that holds it, without `home_confirmed`,
the second confirmation that says what it means. A folder that holds one of Tureen's own (`~/.local/share`) is not
refused: the path check keeps Tureen's folders outside it and protected (`tools.paths`). Each refusal has its own
`reason` (`REASONS`) and words.

**Trust levels** (S20): `read_only`, `ask`, `trusted`. **The network** is off unless the user turns it on.
**`show_secrets`** (WP-191, version 28): whether contained commands in the folder may read its files that may hold
secrets, which the sandbox otherwise covers (`tools.contain`); off unless the user turns it on.
**Environment values** are a JSON object of names and text, or `{"secret": true}` for a value the keyring holds
(`credentials`, by the folder's id; the engine's calls keep it there, `engine.folders`); a name that changes which
program runs (`mcp_servers.DENIED`, as for a server) is refused. This store keeps them and does nothing else with them:
`tools.runner` builds a command's environment from them (WP-175).
**Binds** are the folders the user confirmed to bind back into the sandbox, read-only (C32: a row is a confirmed one;
a suggestion is no row, `tools.contain.suggest`): each a full path as `normpath` leaves it, strictly inside the home
folder, and not one of Tureen's own folders, nor holding nor inside one. WP-176's profile uses them.

**Repositories** (WP-178, version 27): what the git tool rests on. `repositories` is every entry named `.git` the
folder held when it was granted, or when a window last had it looked at again (`set_repositories`, from
`tools.contain.repositories`), and None where nobody has looked (a folder granted before version 27, or one too large to
look through); `git_held` is what a check after a command found in it, in sentences (`hold_git`), and the git tool
refuses the folder until a window has had it looked at again, which clears them. **Remotes** (WP-179): the same
column keeps, beside those paths, where each `.git` folder's remotes were at that look (`remotes`: {its path: [[key,
value hash], …], with the remotes' names and addresses as a person is shown them and a hash of its config file;
`tools.git.remotes`), as `{"paths": […], "remotes": …}`; a column written before keeps the paths alone, and a row read
from it has `remotes` None, as one whose remotes could not be read. A recorded entry not named `.git` is a bare
repository (`bare_of`), protected as a `.git` is (`tools.paths.Grant.bare`).

**The path a row keeps is the folder's real one** (WP-186). In the Flatpak, a folder chosen in the file dialog is
opened at another path, under the document portal's mount: the row keeps that one too (`seen`, version 30), the
path given resolved, and its real path is the portal's attribute (`flatpak.host_path`); where that cannot be read,
the folder is kept under the path as seen, with no `seen`. The granted folders' pairs are `tools.paths`'s table
(`set_views`), kept again at each read and change here. A folder whose mount is read-only (a filesystem permission
given read-only) is a `read_only` grant whatever its row says (`grants`). Natively `seen` is NULL and nothing is
mapped. Callers write on the writer thread.

**A project's instructions** (WP-264, version 36): `instructions`, whether an agent's run whose working folder this
grant holds reads its `AGENTS.md` (`agent.instructions`): `ask` (the first such run asks, and its answer is kept here),
`yes` or `no`. Every folder starts at `ask`, one granted before version 36 and one a settings file brings alike: a file
never answers the question for the person (`settings_file` leaves it out).

**A project's skills** (step 13, WP-302, version 42): `skills`, whether an agent's run whose working folder this grant holds
is offered the skills its project has (`agent.project_skills`): the same three, from `ask`, kept and left out of a settings
file alike.

**What the folder keeps of skills by name** (step 13, WP-305, version 43): `skill_choices`, `{NAME: "off" | "always"}`
(`skill_choice.KEPT`), `skill_choice.MOST` names at most, which an agent's run in the folder goes by where its session says
nothing of the skill (`agent.loop`). `{}` for a folder granted, before that version too; changed by `update` alone, given
whole; left out of a settings file. A name is checked for its form alone: nothing here looks for the skill.
"""
import json
import os
import re
import sqlite3
import time
from gettext import gettext as _
from typing import Callable, Iterable, Mapping, Optional

from . import flatpak, skill_choice
from .mcp_servers import DENIED
from .settings_store import SET_BY
from .store_common import Repository
from .tools import paths
from .tools.paths import (BIND_FORM, BIND_HOME, BIND_OWN, TRUST, Folders, Grant, bind_fault, home_folder, owned,
                          own_folders, within, workspace_of)

SECRET = {'secret': True}
ENVIRONMENT_NAME = re.compile(r'[A-Za-z_][A-Za-z0-9_]*')
# What a caller may change of a folder; its path stays.
FIELDS = ('trust', 'network', 'environment', 'binds', 'show_secrets', 'instructions', 'skills', 'skill_choices')
# Whether a run reads the project's instructions file in the folder (WP-264): asked, read, not read.
INSTRUCTIONS = ('ask', 'yes', 'no')
# Whether a run is offered the project's skills (WP-302): asked, read, not read.
SKILLS = ('ask', 'yes', 'no')
# Why a folder is refused, as `FolderRefused.reason` gives it.
NOT_ABSOLUTE, MISSING, ROOT, OWN, HOME, TAKEN, UNFIT = 'notAbsolute', 'missing', 'root', 'own', 'home', 'taken', 'unfit'
MOVED = 'moved'  # the path resolves elsewhere than the folder the person was shown (WP-183)
REASONS = (NOT_ABSOLUTE, MISSING, ROOT, OWN, HOME, TAKEN, UNFIT, MOVED)


class FolderRefused(ValueError):
    """A folder that cannot be kept as given: the words say why, `reason` is one of `REASONS`, `field` names what;
    `path`, for `home`, the folder resolved that the second confirmation is for."""

    def __init__(self, message: str, reason: str, field: str = 'path', path: Optional[str] = None):
        super().__init__(message)
        self.reason, self.field, self.path = reason, field, path


class FolderNotFound(KeyError):
    """No folder of that id."""


def located(path: str, mounts: Optional[Iterable[str]] = None) -> tuple:
    """(the real path, the path opened, or None where they are the same) of a full `path`, real or seen, resolved
    (see the module): in the Flatpak, a path under the document portal's mount (`mounts`, `flatpak.doc_mounts` where
    None) has its real path from the portal's attribute, or none where that cannot be read."""
    opened = os.path.realpath(paths.seen(path))
    found = paths.real(opened)
    if found != opened or not flatpak.in_flatpak():
        return found, (opened if found != opened else None)
    if not flatpak.under_doc(opened, flatpak.doc_mounts() if mounts is None else mounts):
        return opened, None
    host = flatpak.host_path(opened)
    return (host, opened) if host is not None and host != opened else (opened, None)


def check_path(path, home_confirmed: bool = False, environ: Optional[Mapping[str, str]] = None,
               data: Optional[str] = None, shown: Optional[str] = None, workspace: Optional[str] = None) -> str:
    """`path` resolved, when it may be granted (see the module); FolderRefused, in words, when not. `environ` gives
    the home folder and Tureen's own folders (`os.environ` when None), `data` the store's folder; `workspace`, the
    Flatpak's (`workspace`, None natively), is the one folder of Tureen's own that may be granted, itself alone. Given
    `shown`, the folder resolved as a person was shown it, refused (`MOVED`) where `path` resolves elsewhere now: a
    link changed while the question was open. In the Flatpak the path given may be the one the file dialog gave: the
    real path is what is checked and answered (`located`)."""
    return _checked(path, home_confirmed, environ, data, shown, workspace)[0]


def _checked(path, home_confirmed: bool = False, environ: Optional[Mapping[str, str]] = None,
             data: Optional[str] = None, shown: Optional[str] = None, workspace: Optional[str] = None) -> tuple:
    """`check_path`'s (the real path, the path opened or None)."""
    if not isinstance(path, str) or '\0' in path or not os.path.isabs(path):
        raise FolderRefused(_('A folder is a full path, beginning with /.'), NOT_ABSOLUTE)
    found, opened = located(path)
    if shown is not None and shown not in (found, opened):
        raise FolderRefused(_('{path} now leads to {found}, not to the folder you were shown, so nothing was granted. '
                              'Choose the folder again.').format(path=path, found=found), MOVED)
    if not os.path.isdir(opened or found):
        raise FolderRefused(_('There is no folder at {path}.').format(path=found), MISSING)
    if found == '/':
        raise FolderRefused(_('The whole file system cannot be granted; choose a folder inside it.'), ROOT)
    own = own_folders(environ, data)
    if (owned(found, own) or opened is not None and owned(opened, own)) and found != workspace:
        raise FolderRefused(_('{path} holds Tureen’s own data or settings, which cannot be granted to an agent.')
                            .format(path=found), OWN)
    if not home_confirmed and within(home_folder(environ), found):
        raise FolderRefused(_('{path} holds your whole home folder, so an agent could reach every file of yours. '
                              'Confirm it to grant it all the same.').format(path=found), HOME, path=found)
    return found, opened


def _environment(values) -> dict:
    if not isinstance(values, dict):
        raise FolderRefused('environment is an object', UNFIT, 'environment')
    for name, value in values.items():
        if not isinstance(name, str) or not ENVIRONMENT_NAME.fullmatch(name):
            raise FolderRefused(_('{name} is not a valid name for an environment value.').format(name=name), UNFIT,
                                'environment')
        if value != SECRET and not isinstance(value, str) or isinstance(value, str) and '\0' in value:
            raise FolderRefused(_('The value of {name} is text, or marked secret.').format(name=name), UNFIT,
                                'environment')
        if name in DENIED:
            raise FolderRefused(_('{name} changes which program a command runs, so a folder may not give it.')
                                .format(name=name), UNFIT, 'environment')
    return dict(values)


def _skill_choices(values) -> dict:
    """What a folder keeps of skills by name (see the module)."""
    field = 'skill_choices'
    if not isinstance(values, dict):
        raise FolderRefused(f'{field} is an object', UNFIT, field)
    if len(values) > skill_choice.MOST:
        raise FolderRefused(_('A folder keeps a choice for at most {most} skills.').format(most=skill_choice.MOST), UNFIT,
                            field)
    for name, value in values.items():
        if not skill_choice.usable_name(name):
            raise FolderRefused(f'{field}: {name!a} is not the name of a skill', UNFIT, field)
        if not isinstance(value, str) or value not in skill_choice.KEPT:
            raise FolderRefused(f'{field}: {name} is one of {" and ".join(skill_choice.KEPT)}', UNFIT, field)
    return dict(values)


def secret_names(row: dict) -> set:
    """The names of a folder's environment values whose value is in the keyring."""
    return {name for name, value in row['environment'].items() if value == SECRET}


def _binds(paths, environ: Optional[Mapping[str, str]] = None, data: Optional[str] = None) -> list:
    """Folders bound back into the sandbox (C32): each a full path as `normpath` leaves it, strictly inside the
    home folder, and neither one of Tureen's own folders nor holding nor inside one (`tools.paths.bind_fault`)."""
    if not isinstance(paths, list):
        raise FolderRefused('binds are full paths', UNFIT, 'binds')
    home, own = home_folder(environ), own_folders(environ, data)
    for path in paths:
        fault = bind_fault(path, home, own)
        if fault == BIND_FORM:
            raise FolderRefused(_('{path} cannot be bound back: give a full path, with no . or .. in it and no / at '
                                  'its end.').format(path=path), UNFIT, 'binds')
        if fault == BIND_HOME:
            raise FolderRefused(_('{path} cannot be bound back: a folder bound back for a project’s tools lies '
                                  'inside your home folder.').format(path=path), UNFIT, 'binds')
        if fault == BIND_OWN:
            raise FolderRefused(_('{path} cannot be bound back: it is, holds or lies inside Tureen’s own data or '
                                  'settings.').format(path=path), UNFIT, 'binds')
    return sorted(set(paths))


def check(changes: dict, environ: Optional[Mapping[str, str]] = None, data: Optional[str] = None) -> dict:
    """What `changes` gives of `FIELDS`, checked; FolderRefused for the first that does not fit. `environ` and `data`
    give the home folder and Tureen's own folders, for the binds (as `check_path`)."""
    unknown = set(changes) - set(FIELDS)
    if unknown:
        raise FolderRefused(f'No field {sorted(unknown)[0]}', UNFIT, sorted(unknown)[0])
    made = dict(changes)
    if 'trust' in made and made['trust'] not in TRUST:
        raise FolderRefused(_('The trust level is one of read_only, ask and trusted.'), UNFIT, 'trust')
    for flag in ('network', 'show_secrets'):
        if flag in made and not isinstance(made[flag], bool):
            raise FolderRefused(f'{flag} is true or false', UNFIT, flag)
    if 'instructions' in made and made['instructions'] not in INSTRUCTIONS:
        raise FolderRefused('instructions is one of ask, yes and no', UNFIT, 'instructions')
    if 'skills' in made and made['skills'] not in SKILLS:
        raise FolderRefused('skills is one of ask, yes and no', UNFIT, 'skills')
    if 'skill_choices' in made:
        made['skill_choices'] = _skill_choices(made['skill_choices'])
    if 'environment' in made:
        made['environment'] = _environment(made['environment'])
    if 'binds' in made:
        made['binds'] = _binds(made['binds'], environ, data)
    return made


def _row(row, binds: Iterable[str]) -> dict:
    found = dict(row)
    found['network'] = bool(found['network'])
    found['show_secrets'] = bool(found['show_secrets'])
    found['environment'] = json.loads(found['environment'])
    found['skill_choices'] = json.loads(found['skill_choices'])
    found['binds'] = sorted(binds)
    kept = json.loads(found['repositories']) if found['repositories'] is not None else None
    found['repositories'] = kept['paths'] if isinstance(kept, dict) else kept
    found['remotes'] = kept.get('remotes') if isinstance(kept, dict) else None
    found['git_held'] = json.loads(found['git_held'])
    if found.get('seen') is None:  # natively always: a row as it was before version 30
        found.pop('seen', None)
    return found


def bare_of(row: dict) -> tuple:
    """The bare repositories a folder's record holds (every recorded entry not named `.git`, WP-179), protected as a
    `.git` is (`tools.paths.Grant.bare`)."""
    return tuple(entry for entry in row.get('repositories') or () if os.path.basename(entry) != '.git')


def migrate_folder_repositories(conn, progress=None):
    """Version 27: the repositories each granted folder held when it was looked at, and what a check after a command
    found in it (the git tool, WP-178). A folder granted before has none recorded, and is looked at again in a
    window before the git tool works in it."""
    conn.execute('ALTER TABLE agent_folders ADD COLUMN repositories TEXT')
    conn.execute("ALTER TABLE agent_folders ADD COLUMN git_held TEXT NOT NULL DEFAULT '[]'")


def migrate_folder_secrets(conn, progress=None):
    """Version 28: whether contained commands in each granted folder may read its files that may hold secrets (WP-191);
    off for every folder granted before, so they are covered."""
    conn.execute('ALTER TABLE agent_folders ADD COLUMN show_secrets INTEGER NOT NULL DEFAULT 0')


def migrate_folder_seen(conn, progress=None):
    """Version 30: the path a granted folder is opened at where it differs from its real one, in the Flatpak a folder
    chosen in the file dialog (WP-186); none for every folder granted before."""
    conn.execute('ALTER TABLE agent_folders ADD COLUMN seen TEXT')


def migrate_folder_instructions(conn, progress=None):
    """Version 36: whether an agent's run in each granted folder reads its project's instructions file (WP-264);
    every folder granted before is asked about, as a folder granted now is."""
    conn.execute("ALTER TABLE agent_folders ADD COLUMN instructions TEXT NOT NULL DEFAULT 'ask' "
                 "CHECK(instructions IN ('ask', 'yes', 'no'))")


def migrate_folder_skills(conn, progress=None):
    """Version 42: whether an agent's run in each granted folder is offered its project's skills (WP-302); every folder
    granted before is asked about, as a folder granted now is."""
    conn.execute("ALTER TABLE agent_folders ADD COLUMN skills TEXT NOT NULL DEFAULT 'ask' "
                 "CHECK(skills IN ('ask', 'yes', 'no'))")


def migrate_folder_skill_choices(conn, progress=None):
    """Version 43: what each granted folder keeps of skills by name (WP-305); nothing for every folder granted before."""
    conn.execute("ALTER TABLE agent_folders ADD COLUMN skill_choices TEXT NOT NULL DEFAULT '{}'")


def _text(value) -> str:
    return json.dumps(value, ensure_ascii=False, separators=(',', ':'))


class AgentFolderDatabase(Repository):
    """The folder tables over the shared connections. `data` is the folder of the store, one of Tureen's own;
    `environ` gives the home folder and Tureen's other folders (`os.environ` when None; a test sets its own)."""

    def __init__(self, connections, data: Optional[str] = None):
        super().__init__(connections)
        self.data = data
        self.environ: Optional[Mapping[str, str]] = None
        # Told, on the writer, when a run has changed a folder: a check after a command has kept what it found with it
        # (`hold_git`), or a run kept the answer about its instructions file (`keep_instructions`) or its project's
        # skills (`keep_skills`); the engine tells its clients the folders changed.
        self.changed: Callable[[], None] = lambda: None

    # Reading.

    def folders(self) -> list:
        """Every granted folder, by path."""
        with self._get_conn() as conn:
            rows = conn.execute('SELECT * FROM agent_folders ORDER BY path').fetchall()
            binds: dict = {}
            for folder_id, path in conn.execute('SELECT folder_id, path FROM agent_folder_binds'):
                binds.setdefault(folder_id, []).append(path)
        paths.set_views((row['path'], row['seen']) for row in rows if row['seen'] is not None)
        return [_row(row, binds.get(row['id'], ())) for row in rows]

    def views(self) -> tuple:
        """Keep the granted folders' (real, seen) pairs as `tools.paths`'s table again (see the module); the table."""
        with self._get_conn() as conn:
            found = conn.execute('SELECT path, seen FROM agent_folders WHERE seen IS NOT NULL').fetchall()
        paths.set_views((row['path'], row['seen']) for row in found)
        return paths.views()

    def get(self, folder_id: int) -> Optional[dict]:
        with self._get_conn() as conn:
            return self._get(conn, folder_id)

    @staticmethod
    def _get(conn, folder_id: int) -> Optional[dict]:
        row = conn.execute('SELECT * FROM agent_folders WHERE id=?', (folder_id,)).fetchone()
        if row is None:
            return None
        binds = [found[0] for found in conn.execute('SELECT path FROM agent_folder_binds WHERE folder_id=?',
                                                    (folder_id,))]
        return _row(row, binds)

    def own(self) -> tuple:
        """Tureen's own folders, resolved (`tools.paths.own_folders`)."""
        return own_folders(self.environ, self.data)

    def workspace(self) -> Optional[str]:
        """The Flatpak's workspace (`tools.paths.workspace_of`) in this store's folder, in the Flatpak alone; None
        natively, or with no folder."""
        return workspace_of(self.data) if self.data and flatpak.in_flatpak() else None

    def grants(self) -> list:
        """Every granted folder as `tools.paths` takes it, with the bare repositories its record holds."""
        flat = flatpak.in_flatpak()
        return [Grant(row['path'], flatpak.trust(row['trust'], row.get('seen') or row['path']) if flat
                      else row['trust'], row['id'], row['network'], bare_of(row), row['show_secrets'])
                for row in self.folders()]

    def holding(self, path: str) -> Optional[dict]:
        """The granted folder that holds `path` once resolved, the deepest where folders nest; None for a path no
        folder holds, or one in Tureen's own folders."""
        found = Folders(granted=tuple(self.grants()), own=self.own(), workspace=self.workspace()).where(path).grant
        return self.get(found.folder_id) if found is not None and found.folder_id is not None else None

    def check_path(self, path, home_confirmed: bool = False, shown: Optional[str] = None) -> str:
        """`check_path` with this store's folder and environment, and that no folder is granted at it already."""
        return self._check_path(path, home_confirmed, shown)[0]

    def _check_path(self, path, home_confirmed: bool = False, shown: Optional[str] = None) -> tuple:
        """`check_path`'s (the real path, the path opened or None), checked as `check_path` checks it."""
        found, opened = _checked(path, home_confirmed, self.environ, self.data, shown, self.workspace())
        with self._get_conn() as conn:
            if conn.execute('SELECT 1 FROM agent_folders WHERE path=? OR seen=? OR path=?',
                            (found, found, opened or found)).fetchone():
                raise FolderRefused(_('{path} is already granted.').format(path=found), TAKEN)
        return found, opened

    # Writing.

    def add(self, path, trust: str = 'ask', network: bool = False, environment: Optional[dict] = None,
            binds: Optional[list] = None, home_confirmed: bool = False, added_by: str = 'preferences',
            added_ref: Optional[str] = None, at: Optional[float] = None, shown: Optional[str] = None,
            show_secrets: bool = False) -> dict:
        """Grant a folder, resolved (see the module); its row. FolderRefused, in words, for one that may not be
        granted or does not fit."""
        if added_by not in SET_BY:
            raise ValueError(f'Unknown origin {added_by!r}')
        made = check({'trust': trust, 'network': network, 'environment': environment or {}, 'binds': binds or [],
                      'show_secrets': show_secrets}, self.environ, self.data)
        at = time.time() if at is None else at
        with self._get_conn() as conn:
            conn.execute('BEGIN IMMEDIATE')
            found, opened = self._check_path(path, home_confirmed, shown)
            try:
                folder_id = conn.execute('''INSERT INTO agent_folders(path, trust, network, environment, added_by,
                                            added_ref, added_at, show_secrets, seen)
                                            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)''',
                                         (found, made['trust'], int(made['network']), _text(made['environment']),
                                          added_by, added_ref, at, int(made['show_secrets']), opened)).lastrowid
            except sqlite3.IntegrityError:
                raise FolderRefused(_('{path} is already granted.').format(path=found), TAKEN) from None
            conn.executemany('INSERT INTO agent_folder_binds(folder_id, path) VALUES (?, ?)',
                             [(folder_id, bind) for bind in made['binds']])
            row = self._get(conn, folder_id)
            conn.commit()
        assert row is not None
        self.views()
        return row

    def update(self, folder_id: int, changes: dict) -> dict:
        """Change what `changes` gives of a folder (`FIELDS`; `binds` given whole); its row. FolderNotFound for an id
        no folder has; FolderRefused as `add`."""
        made = check(changes, self.environ, self.data)
        with self._get_conn() as conn:
            conn.execute('BEGIN IMMEDIATE')
            if self._get(conn, folder_id) is None:
                raise FolderNotFound(folder_id)
            columns = {field: (int(value) if field in ('network', 'show_secrets') else _text(value)
                               if field in ('environment', 'skill_choices') else value)
                       for field, value in made.items() if field != 'binds'}
            if columns:
                conn.execute(f'UPDATE agent_folders SET {", ".join(f"{field}=?" for field in columns)} WHERE id=?',
                             (*columns.values(), folder_id))
            if 'binds' in made:
                conn.execute('DELETE FROM agent_folder_binds WHERE folder_id=?', (folder_id,))
                conn.executemany('INSERT INTO agent_folder_binds(folder_id, path) VALUES (?, ?)',
                                 [(folder_id, bind) for bind in made['binds']])
            row = self._get(conn, folder_id)
            conn.commit()
        assert row is not None
        return row

    def set_repositories(self, folder_id: int, found: Optional[Iterable[str]],
                         remotes: Optional[dict] = None) -> Optional[dict]:
        """Record the repositories the folder holds now (`found`, the `.git` entries; None: it could not be looked
        through) and where their remotes are (`remotes`, None: not known), and forget what a check found in it; its
        row, None for an id no folder has."""
        kept = (_text({'paths': sorted(set(found)), 'remotes': remotes}) if found is not None else None)
        with self._get_conn() as conn:
            conn.execute('BEGIN IMMEDIATE')
            conn.execute("UPDATE agent_folders SET repositories=?, git_held='[]' WHERE id=?", (kept, folder_id))
            row = self._get(conn, folder_id)
            conn.commit()
        return row

    def hold_git(self, folder_id: int, found: Iterable[str]) -> Optional[dict]:
        """Add what a check after a command found in the folder (sentences), so that the git tool refuses it until it
        is looked at again; its row, None for an id no folder has."""
        with self._get_conn() as conn:
            conn.execute('BEGIN IMMEDIATE')
            row = self._get(conn, folder_id)
            if row is not None:
                held = list(dict.fromkeys([*row['git_held'], *found]))
                conn.execute('UPDATE agent_folders SET git_held=? WHERE id=?', (_text(held), folder_id))
                row = self._get(conn, folder_id)
            conn.commit()
        if row is not None:
            self.changed()
        return row

    def keep_instructions(self, folder_id: int, value: str) -> Optional[dict]:
        """Keep a run's answer about the project's instructions file in a folder (`INSTRUCTIONS`, WP-264); its row,
        None for an id no folder has."""
        try:
            row = self.update(folder_id, {'instructions': value})
        except FolderNotFound:
            return None
        self.changed()
        return row

    def keep_skills(self, folder_id: int, value: str) -> Optional[dict]:
        """Keep a run's answer about the project's skills in a folder (`SKILLS`, WP-302), as `keep_instructions`."""
        try:
            row = self.update(folder_id, {'skills': value})
        except FolderNotFound:
            return None
        self.changed()
        return row

    def remove(self, folder_id: int) -> bool:
        """Forget a granted folder, with its binds; whether there was one."""
        with self._get_conn() as conn:
            conn.execute('BEGIN IMMEDIATE')
            conn.execute('DELETE FROM agent_folder_binds WHERE folder_id=?', (folder_id,))
            removed = conn.execute('DELETE FROM agent_folders WHERE id=?', (folder_id,)).rowcount > 0
            conn.commit()
        self.views()
        return removed
