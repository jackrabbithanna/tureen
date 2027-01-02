"""Tureen's own calls on the folders the user grants the agent (step 7, WP-171), as the engine makes them in process:
the list, and granting, changing and forgetting one (`agent_folders`).

Any client may list; only a window that is not marked may grant, change or forget (`calls.OWN_ACCESS`), as it does
outside servers. These are the calls that take and give a file path: a folder's, resolved as the daemon sees it. A
folder that may not be granted is refused with `FolderRefusedError`, its reason in `data.reason`
(`agent_folders.REASONS`): `home` asks for the second confirmation, which `folders/add` then carries as
`homeConfirmed`.

A folder's secret environment value crosses once, inwards (WP-175), as a server's does (`engine.servers`):
`{"secret": "<value>"}` keeps it in the keyring (`credentials`, by the folder's id), and `{"secret": true}` in a change
keeps the one kept. The row, every answer and every refusal hold only `{"secret": true}` in its place, and nothing here
logs one; a command run in the folder is given it (`tools.runner`). A folder's id is made as its row is, so a new
folder's secret values are kept just after it, and the folder is forgotten again when the keyring will not keep them.
A secret no longer there, or no longer secret, leaves the keyring; a folder whose secrets the keyring will not remove
is not forgotten. Forgetting a folder that has secret values clears every value the keyring keeps under its id (its
`folder` attribute alone), and a new folder's values are kept after whatever was left under its id is cleared; a folder
with none does not ask the keyring. A secret value is at least `SECRET_LEAST` bytes, on one
line.

**Repositories** (WP-178): a folder granted is looked through for the repositories it holds (`tools.contain
.repositories`, bounded), and the git tool works only on those (`agent_folders`); one too large to look through is
granted with none recorded. `folders/update` with `repositories: "rescan"` has it looked at again: that is the user's
look after a check found something in it, and it records what is there now and forgets what was found (`gitHeld`). A
folder that cannot be looked through then is refused, in words, and nothing of the call is changed. A record shows `repositories` (None where none is
recorded) and `gitHeld`. Each look also records where each repository's remotes are (`tools.git.remotes`, WP-179:
one git start per repository, one after another on the thread of the call, each bounded and all by
`tools.git.REMOTES_SECONDS`; a repository left unread is recorded as such, and the git tool refuses its remotes until
the folder is looked at again). A record shows them as `remotes` (`tools.git.remotes_shown`): for each repository
with remotes, its `repository`, its `remotes` as recorded (`name`, `address` with no user part), whether they were
`unread`, and `now`, the remotes as they are now where they differ (read again with one git start only where the
repository's config file changed since), for the window's Look Again question. `folders/list` reads again at most
`tools.git.LOOK_MOST` (8) such repositories in all, at once, each bounded by `LOOK_SECONDS` (5 s); one past the bound,
or that did not answer in time, has `notLooked`.

**For the window's page** (WP-183) a record also shows `suggestedBinds`, the bind-backs Tureen suggests for the folder
and the user has not confirmed (`tools.contain.suggest`, made again at each read: a suggestion is no row),
`holdsOwn`, whether the folder holds one of Tureen's own folders, which stay outside it and in which, while it is
writable, no command runs (`tools.contain.fit`), and `networkSentence`, what a person is told of its network when it
is on (`tools.contain.local_services`, with the Landlock rules a command there would have, WP-192:
`tools.contain.network_rules` from the kernel's ABI the daemon found, the global `agent.network_ports` and an
interpreter outside the folder, the home folder and Tureen's own). `folders/add` takes `shown`, the folder resolved as the person was shown it,
and refuses (`moved`) a path that resolves elsewhere now; a `home` refusal gives the folder it names in `data.path`,
for the second confirmation to send as it is.

**The level a new folder is granted at** (step 21, WP-410): `folders/list` gives it as `newTrust`, `trusted` where Writing
files (`approval.write`) resolves to Allow Without Asking for an agent of the window (profile `agent`), else `ask`, for
the window to say in its question. `folders/add` takes the level the person was shown (`trust`) and is not believed about
`trusted`: the setting is resolved again, with the settings of the session it names (`contextId`), and where that does not
allow without asking, or the folder needed the second confirmation (`homeConfirmed`), the folder is granted at `ask`. A
call that names no level grants at `ask`. The folders granted before keep their level, and `folders/update` takes any.

The contained mode's `sentence` is made here, as each list is read,
from `agent.hide_home` as an agent's runs get it (profile `agent`).

**Files that may hold secrets** (WP-191): `showSecrets`, given to `folders/add` and `folders/update` and shown in a
record, lets contained commands in the folder read them; off, as a folder is granted, they are covered
(`tools.contain`). The window asks before it turns it on.

**A project's instructions** (WP-264): `instructions`, shown in a record and given to `folders/update` (not to
`folders/add`: a folder starts at `ask`), whether an agent's run in the folder reads its `AGENTS.md`: `ask`, `yes`
or `no` (`agent_folders.INSTRUCTIONS`); any other value is the request's fault. **A project's skills** (step 13,
WP-302): `skills`, the same three, whether an agent's run in the folder is offered the skills of its project.
**What it keeps of skills by name** (WP-305): `skillChoices`, `{NAME: "off" | "always"}`, shown in a record and given whole to
`folders/update` alone, `{}` clearing it; an agent's run in the folder goes by it where its session says nothing of a skill.

**The notice** (WP-183): every listener of `listen_changes` is told `notifications/folders/list_changed` (`{}`: no
path) once for each folder granted, changed, looked at again or forgotten here, and whenever a check after a command
keeps what it found with a folder (`agent_folders.hold_git`), and whenever a run keeps the answer about a folder's
instructions file (`agent_folders.keep_instructions`) or its project's skills (`keep_skills`), through the store's
`changed`.

**A folder granted for one run alone** (WP-184, `tureen run --folder` answered yes on a terminal): the run's request
carries it (`runGrants`), checked here as the run starts as `folders/add` checks a folder (`_run_grants`), and nothing
is written: it is not in the list, and lasts while the run does.

**The Flatpak's workspace** (WP-185, `tools.workspace`): in the Flatpak, `folders/list` gives its path
(`workspace`), and `folders/add` of that path makes it on first use and grants it as any folder; it is the one folder
of Tureen's own that may be granted. `workspace/files` (a window) lists its files, bounded; `workspace/export` (a
window) copies them into a folder the person chose, refused in words (`FolderRefusedError`, its reason in
`data.reason`, the files it names in `data.paths`) where a file is there already unless `overwrite`, where there are
too many or too large, where the folder chosen does not fit, or is among Tureen's own folders. Natively there is none: the list gives no
`workspace`, and the two calls are refused. There the mode's sentence and a folder's network sentence are the
Flatpak's (`tools.portal`): the network is whole or none, with no Landlock under it.

**A granted folder in the Flatpak** (WP-186): `folders/add` takes the path the file dialog gave, which lies under the
document portal's mount; the folder is kept under its real path, and the path it is opened at beside it
(`agent_folders`). Every record, answer and refusal names the real path. In the Flatpak a record also shows `seen`,
the path opened where it is not the real one, `place` (`flatpak.place`: `workspace`, `dialog`, `permission`) and
`placeSentence`, the words of that place: for a folder of the file dialog, that commands cannot run there and what
would let them (a filesystem permission, as the command to type, or the workspace); for the others, where commands
run there, while they run in the Flatpak's sandbox. Natively a record is as it was. A folder is looked through for
its repositories at the path it is opened at, and they are recorded by their real paths.

**Who has an unfinished run in a folder** (step 23, WP-440): `folders/workers` tells the window which other sessions have an agent's run
that is not finished (queued, working, waiting or paused) in a folder, in one inside it or in one that holds it, whoever
started it, by the real paths of the runs' working folders (`tools.paths.resolve`). It is one query of the runs that are not
finished, and stops nothing."""
import logging
import os
from gettext import gettext as _
from typing import Any, Optional

from .. import flatpak
from ..agent_folders import SECRET, UNFIT, FolderNotFound, FolderRefused, check, check_path, secret_names
from ..credentials import CredentialError
from ..settings_policy import WRITE_ASKING
from ..settings_registry import HIDE_HOME, NETWORK_PORTS
from ..tools import contain, portal, workspace
from ..tools import git as git_tool
from ..tools import paths
from ..tools.paths import home_folder, owned, within
from . import own
from . import records as rec
from .errors import (CredentialRefusedError, FolderNotFoundError, FolderRefusedError, UnsupportedOperationError,
                     invalid)

log = logging.getLogger(__name__)

# A folder's fields as a call names them, and as its row does.
FIELDS = {'trust': 'trust', 'network': 'network', 'environment': 'environment', 'binds': 'binds',
          'showSecrets': 'show_secrets', 'instructions': 'instructions', 'skills': 'skills',
          'skillChoices': 'skill_choices'}
# The kinds of run that are an agent's in its folder: a tool run is one call a person typed.
AT_WORK = ('agent', 'recipe')


def folder(row: dict, suggested=(), holds_own: bool = False, remotes=(), rules: contain.Rules = contain.Rules(),
           network: Optional[str] = None) -> dict:
    """A granted folder's record from its row, with the bind-backs `suggested` for it, whether it `holds_own`, what
    its network switch says when it is on (`network`, or by the Landlock `rules` a command there would have), and its
    repositories' `remotes` (`tools.git.remotes_shown`)."""
    return {'id': str(row['id']), 'path': row['path'], 'trust': row['trust'], 'network': row['network'],
            'environment': row['environment'], 'binds': row['binds'], 'addedBy': row['added_by'],
            'addedRef': row['added_ref'], 'addedAt': rec.timestamp(row['added_at']),
            'showSecrets': row['show_secrets'], 'instructions': row['instructions'], 'skills': row['skills'],
            'skillChoices': row['skill_choices'],
            'repositories': row['repositories'], 'gitHeld': row['git_held'],
            'suggestedBinds': list(suggested),
            'holdsOwn': holds_own, 'networkSentence': network or contain.local_services(rules),
            'remotes': list(remotes)}


def _refused(exc: FolderRefused):
    if exc.reason == UNFIT:
        return invalid(str(exc), (exc.field,))
    return FolderRefusedError(str(exc), {'reason': exc.reason, **({'path': exc.path} if exc.path else {})})


# The shortest secret value a folder keeps: a shorter one could not be told apart in a command's output (the runner
# looks for none shorter, `tools.runner.HIDDEN_LEAST`).
SECRET_LEAST = 4


def _id(text: str) -> Optional[int]:
    return int(text) if text.isascii() and text.isdigit() else None


def _secrets_given(fields: dict, old: Optional[dict]) -> dict:
    """The secret values a call gives to keep, by name, its `environment` made as the row keeps it in their place. A
    value `{"secret": true}` keeps the one kept, and is refused where none is."""
    if 'environment' not in fields:
        return {}
    kept = secret_names(old) if old is not None else set()
    values, given = {}, {}
    for name, value in fields['environment'].items():
        if isinstance(value, dict) and value.get('secret') is True:
            if name not in kept:
                raise invalid(_('No secret is kept for {name}; enter its value.').format(name=name),
                              ('environment', name))
            values[name] = SECRET
        elif isinstance(value, dict):
            secret = value['secret']
            if len(secret.encode('utf-8')) < SECRET_LEAST or any(mark in secret for mark in '\0\n\r'):
                raise invalid(_('The secret value of {name} is at least {count} bytes long, on one line.')
                              .format(name=name, count=SECRET_LEAST), ('environment', name))
            values[name], given[name] = SECRET, secret
        else:
            values[name] = value
    fields['environment'] = values
    return given


def _repositories(path: str, own_folders) -> tuple:
    """`tools.contain.repositories` of a granted folder, looked through at the path it is opened at and named by real
    paths (see the module)."""
    return tuple(paths.real(found) for found in contain.repositories(paths.seen(path), own_folders))


class FolderCalls(own.Part):
    """The engine's calls on the granted folders (`Engine` is made of this)."""

    _changed: Any
    settings_store: Any
    run_store: Any

    def _folders_changed(self) -> None:
        self._changed(own.FOLDERS_CHANGED, {})

    def mode_decided(self, found: Any) -> None:
        """Where commands run, as the daemon decided it now (`containment`). Whoever shows it is told where it is another than before."""
        before, self.containment = self.containment, found
        if found != before:
            self._folders_changed()

    def _hides_home(self) -> bool:
        """`agent.hide_home` as an agent's commands get it from the store's global layers; hidden where it cannot
        be read, as the shell tool takes it."""
        try:
            value = self.settings_store.resolve_global(HIDE_HOME, 'agent')[0]
        except Exception:
            return True
        return contain.hides_home({HIDE_HOME: value})

    def _new_trust(self, context_id: Optional[str] = None) -> str:
        """The level a folder is granted at now, for an agent of the window, in the session `context_id` where one is
        given (see the module); `ask` where the setting cannot be read."""
        try:
            session = self.run_store.get_session(context_id) if context_id else None
            asking = self.settings_store.resolve(WRITE_ASKING, 'agent',
                                                 session=session['settings'] if session else None).value
        except Exception:
            log.warning('When to ask before writing could not be read', exc_info=True)
            return 'ask'
        return 'trusted' if asking == 'never' else 'ask'

    def _network_rules(self, folders) -> contain.Rules:
        """The Landlock rules a contained command with the network on would have in `folders` (see the module): none
        until the daemon has found commands contained."""
        mode = self.containment
        if mode is None or mode.mode != contain.CONTAINED or mode.kind == contain.FLATPAK_SANDBOX:
            return contain.Rules()
        try:
            ports = self.settings_store.resolve_global(NETWORK_PORTS, 'agent')[0]
        except Exception:
            ports = None
        store = self.folder_store
        avoid = (*folders, home_folder(store.environ), *store.own())
        if mode.kind == contain.HOST:  # this computer's Python, as the start-up check's probe found it (WP-187)
            from ..tools import host
            return host.rules(mode.landlock, ports, host.mode(mode) or host.Facts(), avoid)
        return contain.network_rules(mode.landlock, ports, avoid)

    def list_folders(self, params: Any = None) -> dict:
        """`folders/list`: every granted folder, by path; and, once the daemon has decided it, the mode commands are in
        (`containment`: `mode`, `cause`, the `sentence` a person reads, the kernel's `landlock` ABI, and `network`, the
        Landlock rules a contained command with the network on has in any of the granted folders: `scoped`, `ports`
        and `why`, `tools.contain.Rules.record`). `newTrust` is the level a folder is granted at now (see the module)."""
        own.params('folders/list', self._in(params or {}))
        rows = self.folder_store.folders()
        looked = git_tool.looked_again(git_tool.changed_configs(rows), self._unsafe())
        found: dict = {'folders': [self._folder_record(row, looked) for row in rows],
                       'newTrust': self._new_trust()}
        place = self.folder_store.workspace()
        if place is not None:
            found['workspace'] = place
        mode = self.containment
        if mode is not None:
            sentence = (contain.contained_sentence(self._hides_home()) if mode.mode == contain.CONTAINED
                        and mode.kind == contain.BUBBLEWRAP else mode.sentence)
            found['containment'] = {'mode': mode.mode, 'cause': mode.cause, 'sentence': sentence,
                                    'landlock': mode.landlock,
                                    'network': self._network_rules([row['path'] for row in rows]).record()}
            if mode.kind != contain.BUBBLEWRAP:
                found['containment']['kind'] = mode.kind
            if mode.kind == contain.FLATPAK_SANDBOX:
                found['containment']['network']['why'] = portal.network_words()
        return self._out(found)

    def add_folder(self, params: Any) -> dict:
        """`folders/add`: grant a folder, resolved; the folder. Refused, in words, where it may not be granted;
        the home folder, or one that holds it, only with `homeConfirmed`. The level `trusted` only where Writing files
        allows it (see the module)."""
        given = dict(own.params('folders/add', self._in(params)))
        context_id = given.pop('contextId', None)
        if given.get('trust') == 'trusted' and (given.get('homeConfirmed') is True
                                                or self._new_trust(context_id) != 'trusted'):
            given['trust'] = 'ask'
        return self._add_folder(given)

    def _add_folder(self, params: dict, added_by: str = 'preferences', added_ref: Optional[str] = None) -> dict:
        """`folders/add` of checked params, recorded as added by `added_by` with `added_ref` (an import of the
        settings file, `import` and the file's name, WP-228)."""
        fields = {column: params[name] for name, column in FIELDS.items() if name in params}
        given = _secrets_given(fields, None)
        store = self.folder_store
        place = store.workspace()
        if place is not None and os.path.normpath(params['path']) == place:
            try:
                workspace.make(store.data)  # on first use (C34)
            except OSError as error:
                raise FolderRefusedError(_('The workspace could not be made ({error}).').format(
                    error=error.strerror or error), {'reason': 'missing'}) from None
        try:
            row = self.write(lambda: store.add(params['path'], home_confirmed=params.get('homeConfirmed') is True,
                                               shown=params.get('shown'), added_by=added_by, added_ref=added_ref,
                                               **fields))
        except FolderRefused as exc:
            raise _refused(exc) from None
        try:
            self._keep_folder_secrets(row['id'], given, fresh=True)
        except CredentialRefusedError:
            folder_id = row['id']
            self.write(lambda: store.remove(folder_id))
            raise
        try:
            row = self._look_through(row)
        except contain.Refused as exc:
            log.info('The folder %s was granted with no repositories recorded: %s', row['path'], exc)
        self._folders_changed()
        return self._out(self._folder_record(row))

    def folder_workers(self, params: Any) -> dict:
        """`folders/workers`: the other sessions with an unfinished run of an agent in `folder`, one inside it or one that
        holds it (see the module), the oldest run first; the session `contextId`, which asks, is left out."""
        params = own.params('folders/workers', self._in(params))
        try:
            asked = paths.resolve(params['folder'])
        except (OSError, ValueError) as exc:
            raise invalid(str(exc), ('folder',)) from None
        found = []
        for row in self.run_store.open_in_folders(AT_WORK):
            if row['session_id'] == params.get('contextId') or not os.path.isabs(row['folder']):
                continue  # a run uses no folder that is not a full path
            try:
                folder = paths.resolve(row['folder'])
            except (OSError, ValueError):
                continue
            if within(folder, asked) or within(asked, folder):
                found.append({'contextId': row['session_id'], 'title': row['title'], 'folder': folder, 'state': row['state']})
        return self._out({'folder': asked, 'sessions': found})

    def _run_grants(self, record: dict) -> None:
        """Check a command's run's `runGrants` (WP-184) as it starts, before anything is kept: each a folder the
        person at its terminal granted for this run alone, refused as `folders/add` refuses a folder
        (`agent_folders.check_path`, its path as the person was shown it: one that resolves elsewhere now is
        `moved`; the home folder without `homeConfirmed`), and one of the run's own folders (`folder`,
        `allowedFolders`). FolderRefusedError, in words; invalid for a folder the run does not name. Nothing is
        written: the grant is the run's record's alone (`tools.paths.with_run_grants`)."""
        store = self.folder_store
        named = {record.get('folder'), *(record.get('allowedFolders') or ())}
        for number, entry in enumerate(record['runGrants']):
            path = entry['path']
            if store is None or path not in named:
                raise invalid(f'runGrants: {path} is not a folder of this run', ('metadata', rec.EXT, 'runGrants', number))
            try:
                check_path(path, entry.get('homeConfirmed') is True, store.environ, store.data, shown=path,
                           workspace=store.workspace())
            except FolderRefused as exc:
                raise _refused(exc) from None

    def _folder_record(self, row: dict, looked: Optional[dict] = None) -> dict:
        """A folder's record, with what the window's page shows of it beside its row (see the module); `looked`,
        the repositories `folders/list` read again for its records (`tools.git.looked_again`)."""
        store = self.folder_store
        held = any(within(own, row['path']) and os.path.isdir(own) for own in store.own())
        mode = self.containment
        flat = mode is not None and mode.kind == contain.FLATPAK_SANDBOX
        made = folder(row, contain.suggest(row['path'], home_folder(store.environ), row['binds']), held,
                      git_tool.remotes_shown(row, self._unsafe(), looked), self._network_rules([row['path']]),
                      portal.network_words() if flat else None)
        place = store.workspace()
        if place is not None:
            from ..tools import host
            facts = host.mode(mode)
            writable = tuple(other['path'] for other in store.folders()
                             if other['id'] != row['id'] and other['trust'] != 'read_only') if facts else ()
            made.update(self._place(row, place, flat and mode.mode == contain.CONTAINED, facts, writable))
        return made

    @staticmethod
    def _place(row: dict, workspace: str, contained: bool, on_host: Any = None, writable: tuple = ()) -> dict:
        """What a record shows in the Flatpak of where the folder lies (see the module); `contained`, whether commands
        run in the Flatpak's sandbox; `on_host`, the probe's facts where they run in this computer's (host access,
        WP-187, `tools.host.Facts`), with the other granted `writable` folders."""
        kind = paths.Folders(workspace=workspace).place(row['path'])
        found: dict = {'seen': row['seen']} if row.get('seen') else {}
        if on_host:
            from ..tools import host
            sentence = host.tools_words()
            if kind == flatpak.DIALOG:
                sentence = host.dialog_place_words(row['path'], on_host, writable)
            elif flatpak.read_only(row['path']):
                sentence = flatpak.permission_words(True, sentence)
            unseen = [path for path in row.get('binds') or () if not host.seeable(path)]
            if unseen:
                sentence += ' ' + host.unseen_binds_words(unseen)
        elif kind == flatpak.DIALOG:
            sentence = flatpak.dialog_words(row['path'] if row.get('seen') else None)
        elif contained:
            sentence = flatpak.permission_words(flatpak.read_only(row['path']))
        else:
            sentence = ''
        return {**found, 'place': kind, 'placeSentence': sentence}

    def _workspace(self) -> str:
        """The Flatpak's workspace; refused, in words, where there is none (natively)."""
        place = self.folder_store.workspace()
        if place is None:
            raise UnsupportedOperationError(_('There is a workspace only in the Flatpak.'))
        return place

    def workspace_files(self, params: Any = None) -> dict:
        """`workspace/files`: the workspace's files, bounded (`tools.workspace.files`), and its path."""
        own.params('workspace/files', self._in(params or {}))
        place = self._workspace()
        try:
            found = workspace.files(place)
        except OSError as error:
            raise FolderRefusedError(_('The workspace could not be read ({error}).').format(
                error=error.strerror or error), {'reason': 'missing'}) from None
        return self._out({'path': place, **found})

    def export_workspace(self, params: Any) -> dict:
        """`workspace/export`: copy the workspace's files into `folder`, a folder the person chose
        (`tools.workspace.export`); what was copied, and the words that say so. Refused, in words, as that says."""
        params = own.params('workspace/export', self._in(params))
        place = self._workspace()
        if owned(os.path.realpath(params['folder']), self.folder_store.own()):
            raise FolderRefusedError(_('The workspace cannot be exported into {path}: it is among Tureen’s own folders, '
                                       'which hold its data, settings and logs.').format(path=params['folder']),
                                     {'reason': 'own', 'paths': []})
        try:
            found = workspace.export(place, params['folder'], params.get('overwrite') is True)
        except workspace.Refused as exc:
            raise FolderRefusedError(str(exc), {'reason': exc.reason, 'paths': list(exc.named)}) from None
        except OSError as error:
            raise FolderRefusedError(_('The export stopped: {error}. What was copied before stays.').format(
                error=error.strerror or error), {'reason': 'failed'}) from None
        return self._out({**found, 'words': workspace.exported_words(found, params['folder'])})

    def _look_through(self, row: dict) -> dict:
        """Record the repositories the folder holds now, and forget what a check found in it; its row. Refused, in
        words, where it cannot be looked through."""
        store, folder_id = self.folder_store, row['id']
        found = _repositories(row['path'], store.own())
        remotes = git_tool.remotes(found, self._unsafe())
        return self.write(lambda: store.set_repositories(folder_id, found, remotes)) or row

    def _unsafe(self) -> list:
        """The folders a git may not come from as remotes are recorded (`tools.git.program`): every granted folder
        that is not read-only, and Tureen's own."""
        store = self.folder_store
        return [found['path'] for found in store.folders() if found['trust'] != 'read_only'] + list(store.own())

    def update_folder(self, params: Any) -> dict:
        """`folders/update`: change what is given of a folder (its binds whole); the folder."""
        params = own.params('folders/update', self._in(params))
        found = _id(params['id'])
        fields = {column: params[name] for name, column in FIELDS.items() if name in params}
        store = self.folder_store
        old = store.get(found) if found is not None else None
        if found is None or old is None:
            raise FolderNotFoundError(_('This folder is no longer granted.'), {'id': params['id']})
        folder_id = found
        rescan = params.get('repositories') == 'rescan'
        recorded = remotes = None
        if rescan:  # looked through first: refused, nothing changes
            try:
                recorded = _repositories(old['path'], store.own())
            except contain.Refused as exc:
                raise invalid(exc.sentence, ('repositories',)) from None
            remotes = git_tool.remotes(recorded, self._unsafe())
        given = _secrets_given(fields, old)
        try:
            check(fields, store.environ, store.data)
        except FolderRefused as exc:
            raise _refused(exc) from None
        self._keep_folder_secrets(folder_id, given)
        # Refused, the values kept for names that had none are removed again; one that replaced a value kept stays.
        new = [name for name in given if name not in secret_names(old)]
        try:
            row = self.write(lambda: store.update(folder_id, fields))
        except FolderNotFound:
            self._drop_folder_secrets(folder_id, new)
            raise FolderNotFoundError(_('This folder is no longer granted.'), {'id': params['id']}) from None
        except FolderRefused as exc:
            self._drop_folder_secrets(folder_id, new)
            raise _refused(exc) from None
        except BaseException:
            self._drop_folder_secrets(folder_id, new)
            raise
        self._drop_folder_secrets(folder_id, secret_names(old) - secret_names(row))
        if rescan:
            row = self.write(lambda: store.set_repositories(folder_id, recorded, remotes)) or row
        self._folders_changed()
        return self._out(self._folder_record(row))

    def remove_folder(self, params: Any) -> dict:
        """`folders/remove`: forget a granted folder, with its binds; whether there was one."""
        params = own.params('folders/remove', self._in(params))
        found = _id(params['id'])
        if found is None:
            return self._out({'removed': False})
        folder_id, store = found, self.folder_store
        row = store.get(folder_id)
        if row is None:
            return self._out({'removed': False})
        if secret_names(row):  # a folder with none does not ask the keyring, as a server with none does not
            try:
                self.storage.credentials.clear_folder_secrets(folder_id)  # every value kept under its id, by it alone
            except CredentialError:
                raise CredentialRefusedError(_('Could not remove the folder’s secret values from the keyring. Unlock '
                                               'the keyring and retry.')) from None
        removed = bool(self.write(lambda: store.remove(folder_id)))
        if removed:
            self._folders_changed()
        return self._out({'removed': removed})

    def _keep_folder_secrets(self, folder_id: int, given: dict, fresh: bool = False) -> None:
        """Keep the secret values given, in the keyring; refused, those kept here are removed again. `fresh`, for a
        new folder: first whatever was left under its id (an id a forgotten folder had)."""
        kept = []
        try:
            if fresh and given:
                self.storage.credentials.clear_folder_secrets(folder_id)
            for name, value in given.items():
                self.storage.credentials.save_folder_secret(folder_id, name, value)
                kept.append(name)
        except CredentialError:
            self._drop_folder_secrets(folder_id, kept)
            raise CredentialRefusedError(_('Could not keep the folder’s secret values in the keyring. Unlock the '
                                           'keyring and retry.')) from None

    def _drop_folder_secrets(self, folder_id: int, names) -> None:
        """Remove these secret values from the keyring; one it will not remove is logged by its name, and left."""
        for name in names:
            try:
                self.storage.credentials.clear_folder_secrets(folder_id, name)
            except CredentialError:
                log.warning('The keyring kept the secret %s of the folder %s', name, folder_id)
